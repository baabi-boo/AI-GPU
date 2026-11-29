// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_crc_gen #(
    parameter bit PIPE_STAGE = 1'b1
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              in_valid,
    output logic                              in_ready,
    input  VX_ucie_pkg::ucie_flit_256b_t      flit_in,
    input  VX_ucie_pkg::ucie_fec_mode_e       fec_mode,
    input  logic                              crc_err_inj_en,
    input  logic                              crc_err_inj_hdr,
    input  logic [31:0]                       crc_err_inj_mask,
    output logic                              out_valid,
    input  logic                              out_ready,
    output VX_ucie_pkg::ucie_flit_256b_t      flit_out,
    output logic [VX_ucie_pkg::UCIE_CRC16_W-1:0] crc16_out,
    output logic [VX_ucie_pkg::UCIE_CRC32_W-1:0] crc32_out,
    output logic [31:0]                       crc_gen_cnt,
    output logic [31:0]                       err_inj_cnt
);
    import VX_ucie_pkg::*;

    function automatic logic [63:0] pack_hdr_for_crc16(
        input ucie_flit_256b_hdr_t h
    );
        logic [15:0] hdr_crc_ignored;
        hdr_crc_ignored = h.hdr_crc16;
        return {
            11'd0 ^ {11{&{1'b0, hdr_crc_ignored}}},
            h.proto,
            h.seq_num,
            h.ack_seq,
            h.ack_valid,
            h.nak_valid,
            h.slot_valid_mask,
            h.slot_types,
            h.credit_return
        };
    endfunction

    function automatic logic [UCIE_CRC32_W-1:0] compute_flit_crc32(
        input logic [UCIE_SLOTS_PER_FLIT-1:0][UCIE_SLOT_BITS-1:0] slots,
        input ucie_fec_mode_e                                     mode
    );
        logic [UCIE_CRC32_W-1:0] slot_crc [UCIE_SLOTS_PER_FLIT];
        logic [127:0]            digest_vec;
        logic [UCIE_CRC32_W-1:0] folded;
        logic [UCIE_CRC32_W-1:0] mode_salt;
        for (int s = 0; s < UCIE_SLOTS_PER_FLIT; ++s) begin
            slot_crc[s] = ucie_crc32_512b(slots[s]);
        end
        digest_vec = {slot_crc[0], slot_crc[1], slot_crc[2], slot_crc[3]};
        folded     = 32'hFFFF_FFFF;
        for (int b = 15; b >= 0; --b) begin
            folded = ucie_crc32_step(folded, digest_vec[b*8 +: 8]);
        end
        case (mode)
            UCIE_FEC_LITE: mode_salt = 32'h0000_A55A;
            UCIE_FEC_FULL: mode_salt = 32'h0000_5AA5;
            default:       mode_salt = 32'h0000_0000;
        endcase
        return (folded ^ 32'hFFFF_FFFF) ^ mode_salt;
    endfunction

    logic [63:0]               hdr_packed_w;
    logic [UCIE_CRC16_W-1:0]   calc_crc16_w;
    logic [UCIE_CRC32_W-1:0]   calc_crc32_w;
    ucie_flit_256b_t           comb_flit_w;
    logic                      inj_active_w;
    logic [31:0]               eff_inj_mask_w;

    assign hdr_packed_w   = pack_hdr_for_crc16(flit_in.hdr);
    assign calc_crc16_w   = ucie_crc16_64b(hdr_packed_w);
    assign calc_crc32_w   = compute_flit_crc32(flit_in.slots, fec_mode);
    assign inj_active_w   = crc_err_inj_en && in_valid && flit_in.valid;
    assign eff_inj_mask_w = (crc_err_inj_mask == 32'd0) ? 32'h0000_0001 : crc_err_inj_mask;

    always_comb begin
        comb_flit_w                 = flit_in;
        comb_flit_w.hdr.hdr_crc16   = calc_crc16_w;
        comb_flit_w.trailer_crc32   = calc_crc32_w;
        if (inj_active_w) begin
            if (crc_err_inj_hdr) begin
                comb_flit_w.hdr.hdr_crc16 = calc_crc16_w ^ eff_inj_mask_w[15:0];
            end else if (|flit_in.hdr.slot_valid_mask) begin
                comb_flit_w.slots[0][31:0] = flit_in.slots[0][31:0] ^ eff_inj_mask_w;
            end else begin
                comb_flit_w.hdr.hdr_crc16 = calc_crc16_w ^ 16'h0001;
            end
        end
    end

    logic [31:0]               gen_cnt_q;
    logic [31:0]               inj_cnt_q;

    generate
        if (PIPE_STAGE) begin : g_piped
            logic                    pipe_valid_q;
            ucie_flit_256b_t         pipe_flit_q;
            logic [UCIE_CRC16_W-1:0] pipe_crc16_q;
            logic [UCIE_CRC32_W-1:0] pipe_crc32_q;

            assign in_ready  = !pipe_valid_q || out_ready;
            assign out_valid = pipe_valid_q;
            assign flit_out  = pipe_flit_q;
            assign crc16_out = pipe_crc16_q;
            assign crc32_out = pipe_crc32_q;

            always_ff @(posedge clk) begin
                if (reset) begin
                    pipe_valid_q <= 1'b0;
                    pipe_flit_q  <= '0;
                    pipe_crc16_q <= '0;
                    pipe_crc32_q <= '0;
                    gen_cnt_q    <= '0;
                    inj_cnt_q    <= '0;
                end else begin
                    if (in_ready) begin
                        pipe_valid_q <= in_valid && flit_in.valid;
                        if (in_valid && flit_in.valid) begin
                            pipe_flit_q  <= comb_flit_w;
                            pipe_crc16_q <= calc_crc16_w;
                            pipe_crc32_q <= calc_crc32_w;
                            gen_cnt_q    <= gen_cnt_q + 32'd1;
                            if (inj_active_w) begin
                                inj_cnt_q <= inj_cnt_q + 32'd1;
                            end
                        end
                    end
                end
            end
        end else begin : g_comb
            assign in_ready  = out_ready;
            assign out_valid = in_valid && flit_in.valid;
            assign flit_out  = comb_flit_w;
            assign crc16_out = calc_crc16_w;
            assign crc32_out = calc_crc32_w;

            always_ff @(posedge clk) begin
                if (reset) begin
                    gen_cnt_q <= '0;
                    inj_cnt_q <= '0;
                end else if (out_valid && out_ready) begin
                    gen_cnt_q <= gen_cnt_q + 32'd1;
                    if (inj_active_w) begin
                        inj_cnt_q <= inj_cnt_q + 32'd1;
                    end
                end
            end
        end
    endgenerate

    assign crc_gen_cnt = gen_cnt_q;
    assign err_inj_cnt = inj_cnt_q;

endmodule
