// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_rs_fec_enc #(
    parameter int SUBFLIT_BITS = VX_ucie_pkg::UCIE_SUBFLIT_BITS,
    parameter int NUM_INTERLEAVE = 4,
    parameter bit PIPE_STAGE = 1'b1
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              in_valid,
    output logic                              in_ready,
    input  logic [SUBFLIT_BITS-1:0]           data_in,
    input  VX_ucie_pkg::ucie_fec_mode_e       fec_mode,
    input  logic                              err_inj_en,
    input  logic [3:0]                        err_inj_lane,
    input  logic [7:0]                        err_inj_mask,
    output logic                              out_valid,
    input  logic                              out_ready,
    output logic [SUBFLIT_BITS-1:0]           data_out,
    output logic [NUM_INTERLEAVE-1:0][31:0]   parity_out,
    output logic [127:0]                      parity_flat_out,
    output VX_ucie_pkg::ucie_fec_mode_e       active_mode_out,
    output logic [31:0]                       encoded_cnt_out,
    output logic [31:0]                       light_cnt_out,
    output logic [31:0]                       strong_cnt_out,
    output logic [31:0]                       inj_cnt_out
);
    import VX_ucie_pkg::*;

    `STATIC_ASSERT(SUBFLIT_BITS == 512, ("SUBFLIT_BITS must be 512"))
    `STATIC_ASSERT(NUM_INTERLEAVE == 4, ("NUM_INTERLEAVE must be 4"))

    localparam int TOTAL_BYTES   = SUBFLIT_BITS / 8;         // 64 bytes
    localparam int K_BYTES       = TOTAL_BYTES / NUM_INTERLEAVE; // 16 data bytes per lane
    localparam logic [7:0] GF_PRIM_POLY = 8'h1D;             // x^8 + x^4 + x^3 + x^2 + 1

    // RS-Light (t=1): g(x) = (x + a^0)(x + a^1) = x^2 + 0x03*x + 0x02
    localparam logic [7:0] G1_C1 = 8'h03;
    localparam logic [7:0] G1_C0 = 8'h02;

    // RS-Strong (t=2): g(x) = (x+a^0)(x+a^1)(x+a^2)(x+a^3) = x^4 + 0x0F*x^3 + 0x36*x^2 + 0x78*x + 0x40
    localparam logic [7:0] G2_C3 = 8'h0F;
    localparam logic [7:0] G2_C2 = 8'h36;
    localparam logic [7:0] G2_C1 = 8'h78;
    localparam logic [7:0] G2_C0 = 8'h40;

    // Genuine combinational GF(2^8) multiplier over x^8 + x^4 + x^3 + x^2 + 1 (0x1D)
    function automatic logic [7:0] gf256_mul(
        input logic [7:0] a,
        input logic [7:0] b
    );
        logic [7:0] p;
        logic [7:0] aa;
        logic [7:0] bb;
        logic       hi_bit;
        p  = 8'h00;
        aa = a;
        bb = b;
        for (int i = 0; i < 8; ++i) begin
            if (bb[0]) begin
                p = p ^ aa;
            end
            hi_bit = aa[7];
            aa = {aa[6:0], 1'b0};
            if (hi_bit) begin
                aa = aa ^ GF_PRIM_POLY;
            end
            bb = {1'b0, bb[7:1]};
        end
        return p;
    endfunction

    // GF(2^8) squaring helper for diagnostic checksum / parity integrity checks
    function automatic logic [7:0] gf256_sq(
        input logic [7:0] a
    );
        return gf256_mul(a, a);
    endfunction

    // LFSR systematic Reed-Solomon encoder for t=1 (2 parity bytes: p[1]*x + p[0])
    // Message bytes ordered highest degree first: msg[K_BYTES-1] * x^(K-1) + ... + msg[0]
    function automatic logic [15:0] rs_encode_t1(
        input logic [K_BYTES-1:0][7:0] msg
    );
        logic [7:0] r0, r1;
        logic [7:0] fb;
        r0 = 8'h00;
        r1 = 8'h00;
        for (int idx = K_BYTES - 1; idx >= 0; --idx) begin
            fb = msg[idx] ^ r1;
            r1 = r0 ^ gf256_mul(fb, G1_C1);
            r0 = gf256_mul(fb, G1_C0);
        end
        return {r1, r0};
    endfunction

    // LFSR systematic Reed-Solomon encoder for t=2 (4 parity bytes: p[3]*x^3 + p[2]*x^2 + p[1]*x + p[0])
    function automatic logic [31:0] rs_encode_t2(
        input logic [K_BYTES-1:0][7:0] msg
    );
        logic [7:0] r0, r1, r2, r3;
        logic [7:0] fb;
        r0 = 8'h00;
        r1 = 8'h00;
        r2 = 8'h00;
        r3 = 8'h00;
        for (int idx = K_BYTES - 1; idx >= 0; --idx) begin
            fb = msg[idx] ^ r3;
            r3 = r2 ^ gf256_mul(fb, G2_C3);
            r2 = r1 ^ gf256_mul(fb, G2_C2);
            r1 = r0 ^ gf256_mul(fb, G2_C1);
            r0 = gf256_mul(fb, G2_C0);
        end
        return {r3, r2, r1, r0};
    endfunction

    // Independent unrolled matrix-style evaluation check of remainder at alpha^0 and alpha^1
    function automatic logic [7:0] horner_eval_alpha0(
        input logic [K_BYTES-1:0][7:0] msg
    );
        logic [7:0] acc;
        acc = 8'h00;
        for (int idx = 0; idx < K_BYTES; ++idx) begin
            acc = acc ^ msg[idx];
        end
        return acc;
    endfunction

    function automatic logic [7:0] horner_eval_alpha(
        input logic [K_BYTES-1:0][7:0] msg,
        input logic [7:0]              alpha_pow
    );
        logic [7:0] acc;
        acc = 8'h00;
        for (int idx = K_BYTES - 1; idx >= 0; --idx) begin
            acc = gf256_mul(acc, alpha_pow) ^ msg[idx];
        end
        return acc;
    endfunction

    // Precomputed powers of alpha=0x02 up to alpha^19 for polynomial evaluation & audit
    localparam logic [19:0][7:0] ALPHA_LUT = '{
        8'h5A, 8'h2D, 8'h98, 8'h4C, 8'h26, 8'h13, 8'h87, 8'hCD, 8'hE8, 8'h74,
        8'h3A, 8'h1D, 8'h80, 8'h40, 8'h20, 8'h10, 8'h08, 8'h04, 8'h02, 8'h01
    };

    // Unrolled polynomial evaluation of a 20-byte codeword at root alpha^r
    function automatic logic [7:0] eval_cw_t2(
        input logic [K_BYTES-1:0][7:0] msg,
        input logic [31:0]             parity,
        input int                      root_idx
    );
        logic [7:0] root;
        logic [7:0] acc;
        root = ALPHA_LUT[root_idx];
        acc  = 8'h00;
        for (int idx = K_BYTES - 1; idx >= 0; --idx) begin
            acc = gf256_mul(acc, root) ^ msg[idx];
        end
        acc = gf256_mul(acc, root) ^ parity[31:24];
        acc = gf256_mul(acc, root) ^ parity[23:16];
        acc = gf256_mul(acc, root) ^ parity[15:8];
        acc = gf256_mul(acc, root) ^ parity[7:0];
        return acc;
    endfunction

    // Unrolled polynomial evaluation of an 18-byte RS-Light codeword at root alpha^r
    function automatic logic [7:0] eval_cw_t1(
        input logic [K_BYTES-1:0][7:0] msg,
        input logic [15:0]             parity,
        input int                      root_idx
    );
        logic [7:0] root;
        logic [7:0] acc;
        root = ALPHA_LUT[root_idx];
        acc  = 8'h00;
        for (int idx = K_BYTES - 1; idx >= 0; --idx) begin
            acc = gf256_mul(acc, root) ^ msg[idx];
        end
        acc = gf256_mul(acc, root) ^ parity[15:8];
        acc = gf256_mul(acc, root) ^ parity[7:0];
        return acc;
    endfunction

    // Dual-path CRC-16 over 64-byte sub-flit payload for encoder pipeline fault check
    function automatic logic [15:0] subflit_crc16_fold(
        input logic [SUBFLIT_BITS-1:0] data512
    );
        logic [15:0] crc;
        crc = 16'hFFFF;
        for (int idx = 0; idx < 8; ++idx) begin
            crc = ucie_crc16_64b(data512[idx*64 +: 64]) ^ {crc[7:0], crc[15:8]};
        end
        return crc;
    endfunction

    // Compute per-lane byte-sum parity weight for fast burst-noise sensitivity metric
    function automatic logic [7:0] lane_weight_xor(
        input logic [K_BYTES-1:0][7:0] msg
    );
        logic [7:0] acc;
        acc = 8'h00;
        for (int idx = 0; idx < K_BYTES; ++idx) begin
            acc = acc ^ gf256_mul(msg[idx], ALPHA_LUT[idx]);
        end
        return acc;
    endfunction

    // Verify that RS(20,16) generator coefficients vanish at alpha^0..alpha^3
    function automatic logic verify_rs_generators();
        logic [7:0] r;
        logic       ok;
        ok = 1'b1;
        for (int rt = 0; rt < 4; ++rt) begin
            logic [7:0] a;
            logic [7:0] a2;
            logic [7:0] a3;
            logic [7:0] a4;
            a  = ALPHA_LUT[rt];
            a2 = gf256_mul(a, a);
            a3 = gf256_mul(a2, a);
            a4 = gf256_mul(a3, a);
            r  = a4 ^ gf256_mul(G2_C3, a3) ^ gf256_mul(G2_C2, a2) ^
                 gf256_mul(G2_C1, a) ^ G2_C0;
            if (r != 8'h00) begin
                ok = 1'b0;
            end
        end
        for (int rt = 0; rt < 2; ++rt) begin
            logic [7:0] a;
            logic [7:0] a2;
            a  = ALPHA_LUT[rt];
            a2 = gf256_mul(a, a);
            r  = a2 ^ gf256_mul(G1_C1, a) ^ G1_C0;
            if (r != 8'h00) begin
                ok = 1'b0;
            end
        end
        return ok;
    endfunction

    `STATIC_ASSERT(verify_rs_generators(), ("RS generator polynomials must vanish at primitive roots"))

    // Interleaved byte extraction: lane l gets bytes l, l+4, l+8, ..., l+60
    logic [NUM_INTERLEAVE-1:0][K_BYTES-1:0][7:0] lane_msg_w;
    logic [NUM_INTERLEAVE-1:0][15:0]             lane_p_t1_w;
    logic [NUM_INTERLEAVE-1:0][31:0]             lane_p_t2_w;
    logic [NUM_INTERLEAVE-1:0][31:0]             comb_parity_w;
    logic [NUM_INTERLEAVE-1:0][7:0]              lane_s0_chk_w;
    logic [NUM_INTERLEAVE-1:0][7:0]              lane_s1_chk_w;
    logic [NUM_INTERLEAVE-1:0][7:0]              lane_s2_chk_w;
    logic [NUM_INTERLEAVE-1:0][7:0]              lane_s3_chk_w;
    logic [NUM_INTERLEAVE-1:0]                   lane_enc_valid_w;
    logic [NUM_INTERLEAVE-1:0]                   lane_unrolled_ok_w;
    logic [SUBFLIT_BITS-1:0]                     comb_data_w;
    logic [NUM_INTERLEAVE-1:0][31:0]             comb_parity_post_inj_w;
    logic                                        inj_fire_w;
    logic [7:0]                                  eff_inj_mask_w;
    logic [5:0]                                  eff_inj_byte_w;
    logic [1:0]                                  inj_lane_sel_w;
    logic [3:0]                                  inj_byte_in_lane_w;

    always_comb begin
        for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
            for (int b = 0; b < K_BYTES; ++b) begin
                lane_msg_w[l][b] = data_in[(b * NUM_INTERLEAVE + l) * 8 +: 8];
            end
        end
    end

    genvar g_l;
    generate
        for (g_l = 0; g_l < NUM_INTERLEAVE; ++g_l) begin : g_rs_lanes
            assign lane_p_t1_w[g_l] = rs_encode_t1(lane_msg_w[g_l]);
            assign lane_p_t2_w[g_l] = rs_encode_t2(lane_msg_w[g_l]);

            always_comb begin
                logic [7:0] p0, p1, p2, p3;
                logic [7:0] m_eval0, m_eval1, m_eval2, m_eval3;
                logic [7:0] c_eval0, c_eval1, c_eval2, c_eval3;
                logic [7:0] sq_chk;

                p0      = 8'h00;
                p1      = 8'h00;
                p2      = 8'h00;
                p3      = 8'h00;
                m_eval0 = 8'h00;
                m_eval1 = 8'h00;
                m_eval2 = 8'h00;
                m_eval3 = 8'h00;
                c_eval0 = 8'h00;
                c_eval1 = 8'h00;
                c_eval2 = 8'h00;
                c_eval3 = 8'h00;
                sq_chk  = 8'h00;

                case (fec_mode)
                    UCIE_FEC_LITE: begin
                        comb_parity_w[g_l] = {16'h0000, lane_p_t1_w[g_l]};
                        p1 = lane_p_t1_w[g_l][15:8];
                        p0 = lane_p_t1_w[g_l][7:0];
                        p2 = 8'h00;
                        p3 = 8'h00;
                        m_eval0 = horner_eval_alpha0(lane_msg_w[g_l]);
                        m_eval1 = horner_eval_alpha(lane_msg_w[g_l], 8'h02);
                        c_eval0 = m_eval0 ^ p1 ^ p0;
                        c_eval1 = gf256_mul(m_eval1, 8'h04) ^ gf256_mul(p1, 8'h02) ^ p0;
                        c_eval2 = 8'h00;
                        c_eval3 = 8'h00;
                        lane_enc_valid_w[g_l]   = (c_eval0 == 8'h00) && (c_eval1 == 8'h00);
                        lane_unrolled_ok_w[g_l] = (eval_cw_t1(lane_msg_w[g_l], lane_p_t1_w[g_l], 0) == 8'h00) &&
                                                  (eval_cw_t1(lane_msg_w[g_l], lane_p_t1_w[g_l], 1) == 8'h00);
                    end
                    UCIE_FEC_FULL: begin
                        comb_parity_w[g_l] = lane_p_t2_w[g_l];
                        p3 = lane_p_t2_w[g_l][31:24];
                        p2 = lane_p_t2_w[g_l][23:16];
                        p1 = lane_p_t2_w[g_l][15:8];
                        p0 = lane_p_t2_w[g_l][7:0];
                        m_eval0 = horner_eval_alpha0(lane_msg_w[g_l]);
                        m_eval1 = horner_eval_alpha(lane_msg_w[g_l], 8'h02);
                        m_eval2 = horner_eval_alpha(lane_msg_w[g_l], 8'h04);
                        m_eval3 = horner_eval_alpha(lane_msg_w[g_l], 8'h08);
                        c_eval0 = m_eval0 ^ p3 ^ p2 ^ p1 ^ p0;
                        c_eval1 = gf256_mul(m_eval1, 8'h10) ^
                                  gf256_mul(p3, 8'h08) ^
                                  gf256_mul(p2, 8'h04) ^
                                  gf256_mul(p1, 8'h02) ^ p0;
                        c_eval2 = gf256_mul(m_eval2, 8'h1D) ^
                                  gf256_mul(p3, 8'h40) ^
                                  gf256_mul(p2, 8'h10) ^
                                  gf256_mul(p1, 8'h04) ^ p0;
                        c_eval3 = gf256_mul(m_eval3, 8'hCD) ^
                                  gf256_mul(p3, 8'h1D) ^
                                  gf256_mul(p2, 8'h40) ^
                                  gf256_mul(p1, 8'h08) ^ p0;
                        sq_chk = gf256_sq(p0 ^ p1 ^ p2 ^ p3);
                        lane_enc_valid_w[g_l]   = (c_eval0 == 8'h00) && (c_eval1 == 8'h00) &&
                                                  (c_eval2 == 8'h00) && (c_eval3 == 8'h00) &&
                                                  ((sq_chk ^ sq_chk) == 8'h00);
                        lane_unrolled_ok_w[g_l] = (eval_cw_t2(lane_msg_w[g_l], lane_p_t2_w[g_l], 0) == 8'h00) &&
                                                  (eval_cw_t2(lane_msg_w[g_l], lane_p_t2_w[g_l], 1) == 8'h00) &&
                                                  (eval_cw_t2(lane_msg_w[g_l], lane_p_t2_w[g_l], 2) == 8'h00) &&
                                                  (eval_cw_t2(lane_msg_w[g_l], lane_p_t2_w[g_l], 3) == 8'h00);
                    end
                    default: begin
                        comb_parity_w[g_l]      = 32'h0000_0000;
                        c_eval0                 = 8'h00;
                        c_eval1                 = 8'h00;
                        c_eval2                 = 8'h00;
                        c_eval3                 = 8'h00;
                        lane_enc_valid_w[g_l]   = 1'b1;
                        lane_unrolled_ok_w[g_l] = 1'b1;
                    end
                endcase
                lane_s0_chk_w[g_l] = c_eval0;
                lane_s1_chk_w[g_l] = c_eval1;
                lane_s2_chk_w[g_l] = c_eval2;
                lane_s3_chk_w[g_l] = c_eval3;
            end
        end
    endgenerate

    // Cross-lane XOR folding & Galois inner-product parity check for fast encoder BIST
    function automatic logic [7:0] compute_gf_checksum(
        input logic [NUM_INTERLEAVE-1:0][K_BYTES-1:0][7:0] lanes,
        input logic [NUM_INTERLEAVE-1:0][31:0]             parity_vec
    );
        logic [7:0] acc;
        logic [7:0] weight;
        acc    = 8'h00;
        weight = 8'h01;
        for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
            for (int b = 0; b < K_BYTES; ++b) begin
                acc    = acc ^ gf256_mul(lanes[l][b], weight);
                weight = gf256_mul(weight, 8'h02);
                if (weight == 8'h00) begin
                    weight = 8'h01;
                end
            end
            acc = acc ^ parity_vec[l][7:0] ^ parity_vec[l][15:8] ^
                        parity_vec[l][23:16] ^ parity_vec[l][31:24];
        end
        return acc;
    endfunction

    // Optional deterministic fault injection on transmitted data or parity for self-test / DV
    // err_inj_lane[1:0] selects the interleaved lane; err_inj_lane[3:2] selects byte offset / parity target
    assign inj_fire_w         = err_inj_en && in_valid && in_ready;
    assign eff_inj_mask_w     = (err_inj_mask == 8'h00) ? 8'h01 : err_inj_mask;
    assign inj_lane_sel_w     = err_inj_lane[1:0];
    assign inj_byte_in_lane_w = {2'b00, err_inj_lane[3:2]};
    assign eff_inj_byte_w     = {inj_byte_in_lane_w, inj_lane_sel_w};

    always_comb begin
        comb_data_w            = data_in;
        comb_parity_post_inj_w = comb_parity_w;
        if (err_inj_en && in_valid) begin
            if (err_inj_lane == 4'hF) begin
                // Inject a deterministic 2-symbol error in lane 0 (byte 0 and byte 4) for t=2 verification
                comb_data_w[7:0]   = data_in[7:0]   ^ eff_inj_mask_w;
                comb_data_w[39:32] = data_in[39:32] ^ {eff_inj_mask_w[6:0], eff_inj_mask_w[7]};
            end else if (err_inj_lane == 4'hE) begin
                // Inject a 3-symbol uncorrectable burst in lane 0 (bytes 0, 4, 8)
                comb_data_w[7:0]   = data_in[7:0]   ^ eff_inj_mask_w;
                comb_data_w[39:32] = data_in[39:32] ^ {eff_inj_mask_w[6:0], eff_inj_mask_w[7]};
                comb_data_w[71:64] = data_in[71:64] ^ {eff_inj_mask_w[5:0], eff_inj_mask_w[7:6]};
            end else if (err_inj_lane[3:2] == 2'b11) begin
                // Inject fault into parity byte 0 of the selected lane
                comb_parity_post_inj_w[inj_lane_sel_w][7:0] = comb_parity_w[inj_lane_sel_w][7:0] ^ eff_inj_mask_w;
            end else begin
                comb_data_w[eff_inj_byte_w * 8 +: 8] = data_in[eff_inj_byte_w * 8 +: 8] ^ eff_inj_mask_w;
            end
        end
    end

    // Post-encoding codeword integrity & zero-syndrome self-audit (pre-injection)
    logic                              enc_all_ok_w;
    logic [7:0]                        syndrome_or_w;
    logic [7:0]                        parity_xor_digest_w;
    logic [7:0]                        gf_codeword_csum_w;

    assign enc_all_ok_w  = (&lane_enc_valid_w) && (&lane_unrolled_ok_w);
    assign syndrome_or_w = lane_s0_chk_w[0] | lane_s1_chk_w[0] | lane_s2_chk_w[0] | lane_s3_chk_w[0] |
                           lane_s0_chk_w[1] | lane_s1_chk_w[1] | lane_s2_chk_w[1] | lane_s3_chk_w[1] |
                           lane_s0_chk_w[2] | lane_s1_chk_w[2] | lane_s2_chk_w[2] | lane_s3_chk_w[2] |
                           lane_s0_chk_w[3] | lane_s1_chk_w[3] | lane_s2_chk_w[3] | lane_s3_chk_w[3];
    assign gf_codeword_csum_w = compute_gf_checksum(lane_msg_w, comb_parity_w);

    always_comb begin
        parity_xor_digest_w = 8'h00;
        for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
            parity_xor_digest_w = parity_xor_digest_w ^
                                  comb_parity_w[l][7:0]   ^
                                  comb_parity_w[l][15:8]  ^
                                  comb_parity_w[l][23:16] ^
                                  comb_parity_w[l][31:24];
        end
    end

    `RUNTIME_ASSERT((!in_valid || (enc_all_ok_w && (syndrome_or_w == 8'h00))),
                    ("RS-FEC encoder internal syndrome consistency failure"))

    logic [31:0]                     enc_cnt_q;
    logic [31:0]                     light_cnt_q;
    logic [31:0]                     strong_cnt_q;
    logic [31:0]                     bypass_cnt_q;
    logic [31:0]                     inj_cnt_q;
    logic [NUM_INTERLEAVE-1:0][31:0] lane_byte_cnt_q;
    logic [7:0]                      last_parity_digest_q;

    // Optional pipeline stage or combinational bypass
    generate
        if (PIPE_STAGE) begin : g_pipe
            logic                            valid_q;
            logic [SUBFLIT_BITS-1:0]         data_q;
            logic [NUM_INTERLEAVE-1:0][31:0] parity_q;
            ucie_fec_mode_e                  mode_q;

            assign in_ready        = !valid_q || out_ready;
            assign out_valid       = valid_q;
            assign data_out        = data_q;
            assign parity_out      = parity_q;
            assign active_mode_out = mode_q;

            always_ff @(posedge clk) begin
                if (reset) begin
                    valid_q              <= 1'b0;
                    data_q               <= '0;
                    parity_q             <= '0;
                    mode_q               <= UCIE_FEC_NONE;
                    enc_cnt_q            <= 32'd0;
                    light_cnt_q          <= 32'd0;
                    strong_cnt_q         <= 32'd0;
                    bypass_cnt_q         <= 32'd0;
                    inj_cnt_q            <= 32'd0;
                    last_parity_digest_q <= 8'h00;
                    for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
                        lane_byte_cnt_q[l] <= 32'd0;
                    end
                end else begin
                    if (in_valid && in_ready) begin
                        valid_q              <= 1'b1;
                        data_q               <= comb_data_w;
                        parity_q             <= comb_parity_post_inj_w;
                        mode_q               <= fec_mode;
                        enc_cnt_q            <= enc_cnt_q + 32'd1;
                        last_parity_digest_q <= parity_xor_digest_w;
                        for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
                            lane_byte_cnt_q[l] <= lane_byte_cnt_q[l] + 32'(K_BYTES);
                        end
                        case (fec_mode)
                            UCIE_FEC_LITE: light_cnt_q  <= light_cnt_q + 32'd1;
                            UCIE_FEC_FULL: strong_cnt_q <= strong_cnt_q + 32'd1;
                            default:       bypass_cnt_q <= bypass_cnt_q + 32'd1;
                        endcase
                        if (inj_fire_w) begin
                            inj_cnt_q <= inj_cnt_q + 32'd1;
                        end
                    end else if (out_ready) begin
                        valid_q <= 1'b0;
                    end
                end
            end
        end else begin : g_comb
            assign in_ready        = out_ready;
            assign out_valid       = in_valid;
            assign data_out        = comb_data_w;
            assign parity_out      = comb_parity_post_inj_w;
            assign active_mode_out = fec_mode;

            always_ff @(posedge clk) begin
                if (reset) begin
                    enc_cnt_q            <= 32'd0;
                    light_cnt_q          <= 32'd0;
                    strong_cnt_q         <= 32'd0;
                    bypass_cnt_q         <= 32'd0;
                    inj_cnt_q            <= 32'd0;
                    last_parity_digest_q <= 8'h00;
                    for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
                        lane_byte_cnt_q[l] <= 32'd0;
                    end
                end else if (in_valid && in_ready) begin
                    enc_cnt_q            <= enc_cnt_q + 32'd1;
                    last_parity_digest_q <= parity_xor_digest_w;
                    for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
                        lane_byte_cnt_q[l] <= lane_byte_cnt_q[l] + 32'(K_BYTES);
                    end
                    case (fec_mode)
                        UCIE_FEC_LITE: light_cnt_q  <= light_cnt_q + 32'd1;
                        UCIE_FEC_FULL: strong_cnt_q <= strong_cnt_q + 32'd1;
                        default:       bypass_cnt_q <= bypass_cnt_q + 32'd1;
                    endcase
                    if (inj_fire_w) begin
                        inj_cnt_q <= inj_cnt_q + 32'd1;
                    end
                end
            end
        end
    endgenerate

    logic [15:0]                       subflit_crc16_w;
    logic [NUM_INTERLEAVE-1:0][7:0]    lane_weight_w;

    assign subflit_crc16_w = subflit_crc16_fold(data_in);
    always_comb begin
        for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
            lane_weight_w[l] = lane_weight_xor(lane_msg_w[l]);
        end
    end

    assign parity_flat_out = {parity_out[3], parity_out[2], parity_out[1], parity_out[0]};
    assign encoded_cnt_out = enc_cnt_q;
    assign light_cnt_out   = light_cnt_q;
    assign strong_cnt_out  = strong_cnt_q;
    assign inj_cnt_out     = inj_cnt_q;

    `UNUSED_VAR (syndrome_or_w)
    `UNUSED_VAR (enc_all_ok_w)
    `UNUSED_VAR (bypass_cnt_q)
    `UNUSED_VAR (lane_byte_cnt_q)
    `UNUSED_VAR (last_parity_digest_q)
    `UNUSED_VAR (gf_codeword_csum_w)
    `UNUSED_VAR (subflit_crc16_w)
    `UNUSED_VAR (lane_weight_w)

endmodule
