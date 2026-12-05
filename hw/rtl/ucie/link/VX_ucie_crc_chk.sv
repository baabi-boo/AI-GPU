// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_crc_chk #(
    parameter bit PIPE_STAGE = 1'b1
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              in_valid,
    output logic                              in_ready,
    input  VX_ucie_pkg::ucie_flit_256b_t      flit_in,
    input  VX_ucie_pkg::ucie_fec_mode_e       fec_mode,
    output logic                              out_valid,
    input  logic                              out_ready,
    output VX_ucie_pkg::ucie_flit_256b_t      flit_out,
    output logic                              hdr_crc_err,
    output logic                              payload_crc_err,
    output logic                              crc_err_any,
    output logic [VX_ucie_pkg::UCIE_CRC16_W-1:0] last_hdr_syndrome,
    output logic [VX_ucie_pkg::UCIE_CRC32_W-1:0] last_crc32_calc,
    output logic [31:0]                       crc_pass_cnt,
    output logic [31:0]                       crc_err_cnt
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

    logic [63:0]             hdr_packed_w;
    logic [UCIE_CRC16_W-1:0] exp_crc16_w;
    logic [UCIE_CRC32_W-1:0] exp_crc32_w;
    logic                    is_data_flit_w;
    logic                    hdr_err_w;
    logic                    pay_err_w;
    logic                    any_err_w;
    logic [UCIE_CRC16_W-1:0] hdr_syn_w;

    assign hdr_packed_w   = pack_hdr_for_crc16(flit_in.hdr);
    assign exp_crc16_w    = ucie_crc16_64b(hdr_packed_w);
    assign exp_crc32_w    = compute_flit_crc32(flit_in.slots, fec_mode);
    assign is_data_flit_w = |flit_in.hdr.slot_valid_mask;
    assign hdr_syn_w      = exp_crc16_w ^ flit_in.hdr.hdr_crc16;
    assign hdr_err_w      = (hdr_syn_w != 16'd0);
    assign pay_err_w      = is_data_flit_w && (exp_crc32_w != flit_in.trailer_crc32);
    assign any_err_w      = hdr_err_w || pay_err_w;

    logic                    pipe_valid_q;
    ucie_flit_256b_t         pipe_flit_q;
    logic                    pipe_hdr_err_q;
    logic                    pipe_pay_err_q;
    logic [UCIE_CRC16_W-1:0] last_syn_q;
    logic [UCIE_CRC32_W-1:0] last_crc32_q;
    logic [31:0]             pass_cnt_q;
    logic [31:0]             err_cnt_q;

    generate
        if (PIPE_STAGE) begin : g_piped
            assign in_ready        = !pipe_valid_q || out_ready;
            assign out_valid       = pipe_valid_q;
            assign flit_out        = pipe_flit_q;
            assign hdr_crc_err     = pipe_hdr_err_q;
            assign payload_crc_err = pipe_pay_err_q;
            assign crc_err_any     = pipe_hdr_err_q || pipe_pay_err_q;

            always_ff @(posedge clk) begin
                if (reset) begin
                    pipe_valid_q   <= 1'b0;
                    pipe_flit_q    <= '0;
                    pipe_hdr_err_q <= 1'b0;
                    pipe_pay_err_q <= 1'b0;
                    last_syn_q     <= '0;
                    last_crc32_q   <= '0;
                    pass_cnt_q     <= '0;
                    err_cnt_q      <= '0;
                end else begin
                    if (in_ready) begin
                        pipe_valid_q <= in_valid && flit_in.valid;
                        if (in_valid && flit_in.valid) begin
                            pipe_flit_q    <= flit_in;
                            pipe_hdr_err_q <= hdr_err_w;
                            pipe_pay_err_q <= pay_err_w;
                            last_syn_q     <= hdr_syn_w;
                            last_crc32_q   <= exp_crc32_w;
                            if (any_err_w) begin
                                err_cnt_q <= err_cnt_q + 32'd1;
                            end else begin
                                pass_cnt_q <= pass_cnt_q + 32'd1;
                            end
                        end
                    end
                end
            end
        end else begin : g_comb
            `UNUSED_VAR (pipe_valid_q)
            `UNUSED_VAR (pipe_flit_q)
            `UNUSED_VAR (pipe_hdr_err_q)
            `UNUSED_VAR (pipe_pay_err_q)

            assign in_ready        = out_ready;
            assign out_valid       = in_valid && flit_in.valid;
            assign flit_out        = flit_in;
            assign hdr_crc_err     = hdr_err_w;
            assign payload_crc_err = pay_err_w;
            assign crc_err_any     = any_err_w;

            always_ff @(posedge clk) begin
                if (reset) begin
                    last_syn_q   <= '0;
                    last_crc32_q <= '0;
                    pass_cnt_q   <= '0;
                    err_cnt_q    <= '0;
                end else if (out_valid && out_ready) begin
                    last_syn_q   <= hdr_syn_w;
                    last_crc32_q <= exp_crc32_w;
                    if (any_err_w) begin
                        err_cnt_q <= err_cnt_q + 32'd1;
                    end else begin
                        pass_cnt_q <= pass_cnt_q + 32'd1;
                    end
                end
            end
        end
    endgenerate

    assign last_hdr_syndrome = last_syn_q;
    assign last_crc32_calc   = last_crc32_q;
    assign crc_pass_cnt      = pass_cnt_q;
    assign crc_err_cnt       = err_cnt_q;

endmodule
