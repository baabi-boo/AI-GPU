// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_line_codec #(
    parameter int SECTOR_BITS = VX_l2_moesi_pkg::L2_SECTOR_BITS,
    parameter int COMP_DATA_W = 512,
    parameter bit PIPELINE_STAGES = 1'b1
) (
    input  logic                    clk,
    input  logic                    reset,
    input  logic                    enable,

    // Mode configuration & policy enables
    input  logic                    allow_zero_mode,
    input  logic                    allow_repeat64_mode,
    input  logic                    allow_bdi_mode,
    input  logic                    roundtrip_chk_en,

    // Encoder ingress (512-bit uncompressed L2 cache sector)
    input  logic                    enc_valid_in,
    input  logic [SECTOR_BITS-1:0]  enc_sector_in,
    input  logic [7:0]              enc_tag_id_in,

    // Encoder egress (compressed representation + metadata)
    output logic                    enc_valid_out,
    output logic [1:0]              enc_mode_out,
    output logic [COMP_DATA_W-1:0]  enc_comp_data_out,
    output logic [6:0]              enc_comp_bytes_out,
    output logic [7:0]              enc_tag_id_out,
    output logic [7:0]              enc_chk_crc8_out,
    output logic                    enc_compressed_out,

    // External Decoder ingress
    input  logic                    dec_valid_in,
    input  logic [1:0]              dec_mode_in,
    input  logic [COMP_DATA_W-1:0]  dec_comp_data_in,
    input  logic [6:0]              dec_comp_bytes_in,
    input  logic [7:0]              dec_chk_crc8_in,
    input  logic                    dec_chk_en_in,

    // External Decoder egress (reconstructed 512-bit sector)
    output logic                    dec_valid_out,
    output logic [SECTOR_BITS-1:0]  dec_sector_out,
    output logic                    dec_err_out,
    output logic                    dec_crc_err_out,
    output logic                    dec_fmt_err_out,

    // Integrated Roundtrip Self-Verify Status & Telemetry
    output logic                    codec_roundtrip_ok,
    output logic [31:0]             roundtrip_fail_cnt,
    output logic [31:0]             dec_err_cnt,
    output logic [31:0]             cnt_zero_lines,
    output logic [31:0]             cnt_repeat64_lines,
    output logic [31:0]             cnt_bdi_lines,
    output logic [31:0]             cnt_raw_lines,
    output logic [47:0]             uncomp_bytes_total,
    output logic [47:0]             comp_bytes_total,
    output logic [47:0]             bw_saved_bytes_total,
    output logic [15:0]             comp_ratio_q8_8,
    output logic [15:0]             recent_comp_ratio_q8_8
);
    import VX_l2_moesi_pkg::*;

    `STATIC_ASSERT((SECTOR_BITS == 512), ("VX_l2_line_codec requires 512-bit sectors"))
    `STATIC_ASSERT((COMP_DATA_W == 512), ("VX_l2_line_codec requires 512-bit comp container"))

    localparam int NUM_WORDS64 = SECTOR_BITS / 64; // 8 words
    localparam int WIN_DEPTH   = 16;

    typedef enum logic [1:0] {
        CODEC_ZERO_LINE        = 2'd0,
        CODEC_REPEAT_64        = 2'd1,
        CODEC_BDI_BASE8_DELTA2 = 2'd2,
        CODEC_RAW_UNCOMP       = 2'd3
    } codec_mode_e;

    // Compact byte footprints (including 1B framing metadata for compressed modes)
    localparam logic [6:0] BYTES_ZERO_LINE = 7'd1;
    localparam logic [6:0] BYTES_REPEAT_64 = 7'd9;   // 1B hdr + 8B pattern
    localparam logic [6:0] BYTES_BDI_MODE  = 7'd25;  // 1B hdr + 8B base + 8*2B deltas
    localparam logic [6:0] BYTES_RAW_LINE  = 7'd64;  // 64B uncompressed

    // -------------------------------------------------------------------------
    // CRC-8 (poly 0x07) Integrity Check Over Compressed Payload
    // -------------------------------------------------------------------------
    function automatic logic [7:0] crc8_step(
        input logic [7:0] crc_in,
        input logic [7:0] data_byte
    );
        logic [7:0] c;
        c = crc_in ^ data_byte;
        for (int b = 0; b < 8; ++b) begin
            if (c[7]) begin
                c = {c[6:0], 1'b0} ^ 8'h07;
            end else begin
                c = {c[6:0], 1'b0};
            end
        end
        return c;
    endfunction

    function automatic logic [7:0] calc_sector_crc8(
        input logic [SECTOR_BITS-1:0] sec
    );
        logic [7:0] c;
        c = 8'hFF;
        for (int w = 0; w < NUM_WORDS64; ++w) begin
            logic [63:0] wd;
            logic [7:0]  folded;
            wd     = sec[w*64 +: 64];
            folded = wd[7:0] ^ wd[15:8] ^ wd[23:16] ^ wd[31:24] ^
                     wd[39:32] ^ wd[47:40] ^ wd[55:48] ^ wd[63:56];
            c      = crc8_step(c, folded);
        end
        return c;
    endfunction

    // -------------------------------------------------------------------------
    // Lossless Sector Decoder Function (Pure Combinational)
    // -------------------------------------------------------------------------
    typedef struct packed {
        logic [SECTOR_BITS-1:0] sector;
        logic                   fmt_err;
    } dec_result_t;

    function automatic dec_result_t decode_sector(
        input codec_mode_e          mode,
        input logic [COMP_DATA_W-1:0] payload,
        input logic [6:0]           comp_bytes
    );
        dec_result_t res;
        res.sector  = '0;
        res.fmt_err = 1'b0;

        case (mode)
            CODEC_ZERO_LINE: begin
                res.sector = '0;
                if (comp_bytes != BYTES_ZERO_LINE) begin
                    res.fmt_err = 1'b1;
                end
            end

            CODEC_REPEAT_64: begin
                logic [63:0] pat;
                pat = payload[63:0];
                for (int w = 0; w < NUM_WORDS64; ++w) begin
                    res.sector[w*64 +: 64] = pat;
                end
                if (comp_bytes != BYTES_REPEAT_64) begin
                    res.fmt_err = 1'b1;
                end
            end

            CODEC_BDI_BASE8_DELTA2: begin
                logic [63:0] base_w;
                base_w = payload[63:0];
                for (int w = 0; w < NUM_WORDS64; ++w) begin
                    logic [15:0] d16;
                    logic [63:0] sext_d;
                    d16    = payload[64 + w*16 +: 16];
                    sext_d = {{48{d16[15]}}, d16};
                    res.sector[w*64 +: 64] = base_w + sext_d;
                end
                if (comp_bytes != BYTES_BDI_MODE) begin
                    res.fmt_err = 1'b1;
                end
            end

            CODEC_RAW_UNCOMP: begin
                res.sector = payload;
                if (comp_bytes != BYTES_RAW_LINE) begin
                    res.fmt_err = 1'b1;
                end
            end

            default: begin
                res.sector  = payload;
                res.fmt_err = 1'b1;
            end
        endcase

        return res;
    endfunction

    // Helper: Q8.8 fixed-point restoring divider (num << 8) / den
    function automatic logic [15:0] calc_ratio_q8_8(
        input logic [47:0] num,
        input logic [47:0] den
    );
        logic [15:0] q;
        logic [47:0] rem;
        logic        bit_in;
        if (den == 48'd0) begin
            return 16'h0100;
        end
        q   = 16'd0;
        rem = 48'd0;
        for (int b = 15; b >= 0; --b) begin
            bit_in = (b >= 8) ? num[b - 8] : 1'b0;
            rem    = {rem[46:0], bit_in};
            if (rem >= den) begin
                rem  = rem - den;
                q[b] = 1'b1;
            end
        end
        if (num >= {den[41:0], 6'd0}) begin
            return 16'h4000;
        end else if (q == 16'd0) begin
            return 16'h0100;
        end else begin
            return q;
        end
    endfunction

    // -------------------------------------------------------------------------
    // Stage 1 (Combinational): Multi-Base Pattern Analysis & Candidate Encoding
    // -------------------------------------------------------------------------
    logic [NUM_WORDS64-1:0][63:0] enc_words_w;
    logic                         is_zero_line_w;
    logic                         is_repeat64_w;
    logic                         is_bdi_delta2_w;
    logic [63:0]                  bdi_base_w;
    logic [NUM_WORDS64-1:0][15:0] bdi_deltas_w;
    logic [7:0]                   enc_crc8_comb_w;

    codec_mode_e                  sel_mode_w;
    logic [COMP_DATA_W-1:0]       sel_payload_w;
    logic [6:0]                   sel_bytes_w;

    // Pre-declared combinational temporaries for pattern check
    logic [NUM_WORDS64-1:0]       word_zero_vec_t;
    logic [NUM_WORDS64-1:0]       word_eq0_vec_t;
    logic [NUM_WORDS64-1:0]       delta_fit_w0_t;
    logic [NUM_WORDS64-1:0]       delta_fit_mid_t;
    logic [NUM_WORDS64-1:0][15:0] bdi_deltas_w0_t;
    logic [NUM_WORDS64-1:0][15:0] bdi_deltas_mid_t;
    logic [63:0]                  bdi_base_mid_t;
    logic [63:0]                  diff_w0_t;
    logic [63:0]                  diff_mid_t;
    logic [48:0]                  sext_w0_t;
    logic [48:0]                  sext_mid_t;

    always_comb begin
        for (int w = 0; w < NUM_WORDS64; ++w) begin
            enc_words_w[w] = enc_sector_in[w*64 +: 64];
        end

        // Evaluate both word[0] and midpoint word[4] as BDI base candidates
        bdi_base_mid_t = enc_words_w[4];
        diff_w0_t      = 64'd0;
        diff_mid_t     = 64'd0;
        sext_w0_t      = 49'd0;
        sext_mid_t     = 49'd0;

        for (int w = 0; w < NUM_WORDS64; ++w) begin
            word_zero_vec_t[w] = (enc_words_w[w] == 64'd0);
            word_eq0_vec_t[w]  = (enc_words_w[w] == enc_words_w[0]);

            diff_w0_t           = enc_words_w[w] - enc_words_w[0];
            sext_w0_t           = diff_w0_t[63:15];
            delta_fit_w0_t[w]   = (sext_w0_t == 49'd0) || (sext_w0_t == {49{1'b1}});
            bdi_deltas_w0_t[w]  = diff_w0_t[15:0];

            diff_mid_t          = enc_words_w[w] - bdi_base_mid_t;
            sext_mid_t          = diff_mid_t[63:15];
            delta_fit_mid_t[w]  = (sext_mid_t == 49'd0) || (sext_mid_t == {49{1'b1}});
            bdi_deltas_mid_t[w] = diff_mid_t[15:0];
        end

        if (&delta_fit_w0_t) begin
            bdi_base_w   = enc_words_w[0];
            bdi_deltas_w = bdi_deltas_w0_t;
        end else begin
            bdi_base_w   = bdi_base_mid_t;
            bdi_deltas_w = bdi_deltas_mid_t;
        end

        is_zero_line_w  = allow_zero_mode && (&word_zero_vec_t);
        is_repeat64_w   = allow_repeat64_mode && (&word_eq0_vec_t);
        is_bdi_delta2_w = allow_bdi_mode && ((&delta_fit_w0_t) || (&delta_fit_mid_t));
        enc_crc8_comb_w = calc_sector_crc8(enc_sector_in);

        if (!enable) begin
            sel_mode_w    = CODEC_RAW_UNCOMP;
            sel_bytes_w   = BYTES_RAW_LINE;
            sel_payload_w = enc_sector_in;
        end else if (is_zero_line_w) begin
            sel_mode_w    = CODEC_ZERO_LINE;
            sel_bytes_w   = BYTES_ZERO_LINE;
            sel_payload_w = '0;
        end else if (is_repeat64_w) begin
            sel_mode_w          = CODEC_REPEAT_64;
            sel_bytes_w         = BYTES_REPEAT_64;
            sel_payload_w       = '0;
            sel_payload_w[63:0] = enc_words_w[0];
        end else if (is_bdi_delta2_w) begin
            sel_mode_w          = CODEC_BDI_BASE8_DELTA2;
            sel_bytes_w         = BYTES_BDI_MODE;
            sel_payload_w       = '0;
            sel_payload_w[63:0] = bdi_base_w;
            for (int w = 0; w < NUM_WORDS64; ++w) begin
                sel_payload_w[64 + w*16 +: 16] = bdi_deltas_w[w];
            end
        end else begin
            sel_mode_w    = CODEC_RAW_UNCOMP;
            sel_bytes_w   = BYTES_RAW_LINE;
            sel_payload_w = enc_sector_in;
        end
    end

    // -------------------------------------------------------------------------
    // Stage 2: Pipeline Registers (Encoder -> Roundtrip Verifier)
    // -------------------------------------------------------------------------
    logic                    st1_valid_r;
    codec_mode_e             st1_mode_r;
    logic [COMP_DATA_W-1:0]  st1_payload_r;
    logic [6:0]              st1_bytes_r;
    logic [7:0]              st1_tag_r;
    logic [7:0]              st1_crc8_r;
    logic [SECTOR_BITS-1:0]  st1_orig_sector_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            st1_valid_r       <= 1'b0;
            st1_mode_r        <= CODEC_RAW_UNCOMP;
            st1_payload_r     <= '0;
            st1_bytes_r       <= BYTES_RAW_LINE;
            st1_tag_r         <= 8'd0;
            st1_crc8_r        <= 8'd0;
            st1_orig_sector_r <= '0;
        end else begin
            st1_valid_r <= enc_valid_in;
            if (enc_valid_in) begin
                st1_mode_r        <= sel_mode_w;
                st1_payload_r     <= sel_payload_w;
                st1_bytes_r       <= sel_bytes_w;
                st1_tag_r         <= enc_tag_id_in;
                st1_crc8_r        <= enc_crc8_comb_w;
                st1_orig_sector_r <= enc_sector_in;
            end
        end
    end

    // Roundtrip decoder verification on encoded output
    dec_result_t rt_dec_w;
    logic        rt_crc_ok_w;
    logic        rt_data_ok_w;
    logic        rt_pass_w;

    assign rt_dec_w     = decode_sector(st1_mode_r, st1_payload_r, st1_bytes_r);
    assign rt_crc_ok_w  = (calc_sector_crc8(rt_dec_w.sector) == st1_crc8_r);
    assign rt_data_ok_w = (rt_dec_w.sector == st1_orig_sector_r);
    assign rt_pass_w    = (!st1_valid_r) || (!roundtrip_chk_en) ||
                          (!rt_dec_w.fmt_err && rt_crc_ok_w && rt_data_ok_w);

    // Optional output pipeline register stage for encoder outputs
    logic                    enc_valid_r;
    codec_mode_e             enc_mode_r;
    logic [COMP_DATA_W-1:0]  enc_payload_r;
    logic [6:0]              enc_bytes_r;
    logic [7:0]              enc_tag_r;
    logic [7:0]              enc_crc8_r;
    logic                    rt_ok_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            enc_valid_r   <= 1'b0;
            enc_mode_r    <= CODEC_RAW_UNCOMP;
            enc_payload_r <= '0;
            enc_bytes_r   <= BYTES_RAW_LINE;
            enc_tag_r     <= 8'd0;
            enc_crc8_r    <= 8'd0;
            rt_ok_r       <= 1'b1;
        end else begin
            enc_valid_r   <= st1_valid_r;
            enc_mode_r    <= st1_mode_r;
            enc_payload_r <= st1_payload_r;
            enc_bytes_r   <= st1_bytes_r;
            enc_tag_r     <= st1_tag_r;
            enc_crc8_r    <= st1_crc8_r;
            rt_ok_r       <= rt_pass_w;
        end
    end

    generate
        if (PIPELINE_STAGES) begin : g_pipe_out
            assign enc_valid_out      = enc_valid_r;
            assign enc_mode_out       = enc_mode_r;
            assign enc_comp_data_out  = enc_payload_r;
            assign enc_comp_bytes_out = enc_bytes_r;
            assign enc_tag_id_out     = enc_tag_r;
            assign enc_chk_crc8_out   = enc_crc8_r;
            assign enc_compressed_out = (enc_mode_r != CODEC_RAW_UNCOMP);
            assign codec_roundtrip_ok = rt_ok_r;
        end else begin : g_comb_out
            assign enc_valid_out      = st1_valid_r;
            assign enc_mode_out       = st1_mode_r;
            assign enc_comp_data_out  = st1_payload_r;
            assign enc_comp_bytes_out = st1_bytes_r;
            assign enc_tag_id_out     = st1_tag_r;
            assign enc_chk_crc8_out   = st1_crc8_r;
            assign enc_compressed_out = (st1_mode_r != CODEC_RAW_UNCOMP);
            assign codec_roundtrip_ok = rt_pass_w;
        end
    endgenerate

    // -------------------------------------------------------------------------
    // Dedicated External Decoder Path (1-Cycle Registered Output)
    // -------------------------------------------------------------------------
    dec_result_t ext_dec_comb_w;
    logic        ext_crc_mismatch_w;

    assign ext_dec_comb_w = decode_sector(
        codec_mode_e'(dec_mode_in),
        dec_comp_data_in,
        dec_comp_bytes_in
    );
    assign ext_crc_mismatch_w = dec_chk_en_in &&
                                (calc_sector_crc8(ext_dec_comb_w.sector) != dec_chk_crc8_in);

    logic                    dec_valid_r;
    logic [SECTOR_BITS-1:0]  dec_sector_r;
    logic                    dec_err_r;
    logic                    dec_crc_err_r;
    logic                    dec_fmt_err_r;
    logic [31:0]             dec_err_cnt_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            dec_valid_r   <= 1'b0;
            dec_sector_r  <= '0;
            dec_err_r     <= 1'b0;
            dec_crc_err_r <= 1'b0;
            dec_fmt_err_r <= 1'b0;
            dec_err_cnt_r <= 32'd0;
        end else begin
            dec_valid_r <= dec_valid_in;
            if (dec_valid_in) begin
                dec_sector_r  <= ext_dec_comb_w.sector;
                dec_crc_err_r <= ext_crc_mismatch_w;
                dec_fmt_err_r <= ext_dec_comb_w.fmt_err;
                dec_err_r     <= ext_dec_comb_w.fmt_err || ext_crc_mismatch_w;
                if (ext_dec_comb_w.fmt_err || ext_crc_mismatch_w) begin
                    dec_err_cnt_r <= dec_err_cnt_r + 32'd1;
                end
            end
        end
    end

    assign dec_valid_out   = dec_valid_r;
    assign dec_sector_out  = dec_sector_r;
    assign dec_err_out     = dec_err_r;
    assign dec_crc_err_out = dec_crc_err_r;
    assign dec_fmt_err_out = dec_fmt_err_r;
    assign dec_err_cnt     = dec_err_cnt_r;

    // -------------------------------------------------------------------------
    // Telemetry & Moving-Window + Lifetime Compression Ratio Computation
    // -------------------------------------------------------------------------
    logic [31:0] rt_fail_cnt_r;
    logic [31:0] cnt_zero_r;
    logic [31:0] cnt_rep64_r;
    logic [31:0] cnt_bdi_r;
    logic [31:0] cnt_raw_r;
    logic [47:0] uncomp_bytes_r;
    logic [47:0] comp_bytes_r;
    logic [47:0] saved_bytes_r;

    logic [WIN_DEPTH-1:0][6:0] win_comp_bytes_r;
    logic [3:0]                win_ptr_r;
    logic [4:0]                win_fill_r;
    logic [15:0]               win_comp_sum_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            rt_fail_cnt_r    <= 32'd0;
            cnt_zero_r       <= 32'd0;
            cnt_rep64_r      <= 32'd0;
            cnt_bdi_r        <= 32'd0;
            cnt_raw_r        <= 32'd0;
            uncomp_bytes_r   <= 48'd0;
            comp_bytes_r     <= 48'd0;
            saved_bytes_r    <= 48'd0;
            win_comp_bytes_r <= '0;
            win_ptr_r        <= 4'd0;
            win_fill_r       <= 5'd0;
            win_comp_sum_r   <= 16'd0;
        end else if (st1_valid_r) begin
            logic [6:0] delta_saved;
            logic [6:0] old_win_val;
            delta_saved = (BYTES_RAW_LINE > st1_bytes_r) ? (BYTES_RAW_LINE - st1_bytes_r) : 7'd0;
            old_win_val = (win_fill_r == 5'(WIN_DEPTH)) ? win_comp_bytes_r[win_ptr_r] : 7'd0;

            if (!rt_pass_w) begin
                rt_fail_cnt_r <= rt_fail_cnt_r + 32'd1;
            end

            case (st1_mode_r)
                CODEC_ZERO_LINE:        cnt_zero_r  <= cnt_zero_r + 32'd1;
                CODEC_REPEAT_64:        cnt_rep64_r <= cnt_rep64_r + 32'd1;
                CODEC_BDI_BASE8_DELTA2: cnt_bdi_r   <= cnt_bdi_r + 32'd1;
                default:                cnt_raw_r   <= cnt_raw_r + 32'd1;
            endcase

            uncomp_bytes_r <= uncomp_bytes_r + 48'(BYTES_RAW_LINE);
            comp_bytes_r   <= comp_bytes_r   + {41'd0, st1_bytes_r};
            saved_bytes_r  <= saved_bytes_r  + {41'd0, delta_saved};

            win_comp_bytes_r[win_ptr_r] <= st1_bytes_r;
            win_ptr_r                   <= win_ptr_r + 4'd1;
            win_comp_sum_r              <= win_comp_sum_r + {9'd0, st1_bytes_r} - {9'd0, old_win_val};
            if (win_fill_r < 5'(WIN_DEPTH)) begin
                win_fill_r <= win_fill_r + 5'd1;
            end
        end
    end

    logic [47:0] win_uncomp_num_w;
    assign win_uncomp_num_w       = {37'd0, win_fill_r, 6'd0}; // win_fill_r * 64B
    assign roundtrip_fail_cnt     = rt_fail_cnt_r;
    assign cnt_zero_lines         = cnt_zero_r;
    assign cnt_repeat64_lines     = cnt_rep64_r;
    assign cnt_bdi_lines          = cnt_bdi_r;
    assign cnt_raw_lines          = cnt_raw_r;
    assign uncomp_bytes_total     = uncomp_bytes_r;
    assign comp_bytes_total       = comp_bytes_r;
    assign bw_saved_bytes_total   = saved_bytes_r;
    assign comp_ratio_q8_8        = calc_ratio_q8_8(uncomp_bytes_r, comp_bytes_r);
    assign recent_comp_ratio_q8_8 = calc_ratio_q8_8(win_uncomp_num_w, {32'd0, win_comp_sum_r});

endmodule
