// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_formal_l2_ecc_atomic
    import VX_l2_moesi_pkg::*;
#(
    parameter int ECC_WORDS = 1
) (
    input  logic                              clk,
    input  logic                              reset,
    // Symbolic inputs for Hsiao(72,64) SECDED end-to-end proof
    input  logic [63:0]                       sym_ecc_data,
    input  logic [6:0]                        sym_err_bit_1,
    input  logic [6:0]                        sym_err_bit_2,
    input  logic [1:0]                        sym_err_mode,
    // Symbolic inputs for VX_l2_atomic_int_alu
    input  logic                              sym_amo_valid,
    input  l2_amo_op_e                        sym_amo_op,
    input  l2_dtype_e                         sym_amo_dtype,
    input  logic [5:0]                        sym_amo_byte_off,
    input  logic [L2_SECTOR_BITS-1:0]         sym_amo_mem_sector,
    input  logic [L2_SECTOR_BITS-1:0]         sym_amo_op_sector,
    input  logic [63:0]                       sym_amo_cmp_data,
    output logic                              formal_ok_out
);

    // -------------------------------------------------------------------------
    // 1. Hsiao(72,64) Encoder & 3 Parallel Decoders (0-bit, 1-bit, 2-bit)
    // -------------------------------------------------------------------------
    logic                              enc_valid_out;
    logic [L2_ECC_CODE_W-1:0]          enc_cw_out;
    logic [0:0][L2_ECC_PARITY_W-1:0]   enc_par_out;

    VX_l2_ecc_enc #(
        .NUM_WORDS (ECC_WORDS),
        .WORD_W    (L2_DATA_WORD_W),
        .PARITY_W  (L2_ECC_PARITY_W),
        .CODE_W    (L2_ECC_CODE_W),
        .OUT_REG   (1'b0)
    ) u_ecc_enc_clean (
        .clk           (clk),
        .reset         (reset),
        .valid_in      (1'b1),
        .data_in       (sym_ecc_data),
        .inj_en        (1'b0),
        .inj_mask      (72'd0),
        .inj_word_mask (1'b0),
        .valid_out     (enc_valid_out),
        .codeword_out  (enc_cw_out),
        .parity_out    (enc_par_out)
    );

    logic [6:0]               bit1_idx;
    logic [6:0]               bit2_idx;
    logic [L2_ECC_CODE_W-1:0] mask_1bit;
    logic [L2_ECC_CODE_W-1:0] mask_2bit;
    logic [L2_ECC_CODE_W-1:0] mask_muxed;

    assign bit1_idx  = (sym_err_bit_1 < 7'd72) ? sym_err_bit_1 : (sym_err_bit_1 - 7'd72);
    assign bit2_idx  = (sym_err_bit_2 < 7'd72) ? sym_err_bit_2 : (sym_err_bit_2 - 7'd72);
    assign mask_1bit = (72'd1 << bit1_idx);
    assign mask_2bit = (72'd1 << bit1_idx) | (72'd1 << bit2_idx);

    always_comb begin
        case (sym_err_mode)
            2'd0:    mask_muxed = 72'd0;
            2'd1:    mask_muxed = mask_1bit;
            default: mask_muxed = mask_2bit;
        endcase
    end

    logic                              enc_inj_valid;
    logic [L2_ECC_CODE_W-1:0]          enc_inj_cw;
    logic [0:0][L2_ECC_PARITY_W-1:0]   enc_inj_par;

    VX_l2_ecc_enc #(
        .NUM_WORDS (ECC_WORDS),
        .WORD_W    (L2_DATA_WORD_W),
        .PARITY_W  (L2_ECC_PARITY_W),
        .CODE_W    (L2_ECC_CODE_W),
        .OUT_REG   (1'b0)
    ) u_ecc_enc_inj (
        .clk           (clk),
        .reset         (reset),
        .valid_in      (1'b1),
        .data_in       (sym_ecc_data),
        .inj_en        (1'b1),
        .inj_mask      (mask_muxed),
        .inj_word_mask (1'b1),
        .valid_out     (enc_inj_valid),
        .codeword_out  (enc_inj_cw),
        .parity_out    (enc_inj_par)
    );

    // Decoder 0: 0-bit clean codeword
    logic                     dec0_valid, dec0_any_ce, dec0_any_ue;
    logic [63:0]              dec0_data;
    logic [L2_ECC_CODE_W-1:0] dec0_corr_cw;
    logic [0:0]               dec0_ce_vec, dec0_ue_vec;
    logic [7:0]               dec0_syn;

    VX_l2_ecc_dec #(
        .NUM_WORDS (ECC_WORDS),
        .WORD_W    (L2_DATA_WORD_W),
        .PARITY_W  (L2_ECC_PARITY_W),
        .CODE_W    (L2_ECC_CODE_W),
        .OUT_REG   (1'b0)
    ) u_ecc_dec0 (
        .clk                (clk),
        .reset              (reset),
        .valid_in           (1'b1),
        .codeword_in        (enc_cw_out),
        .valid_out          (dec0_valid),
        .data_out           (dec0_data),
        .corrected_cw_out   (dec0_corr_cw),
        .ce_vec_out         (dec0_ce_vec),
        .ue_vec_out         (dec0_ue_vec),
        .any_ce_out         (dec0_any_ce),
        .any_ue_out         (dec0_any_ue),
        .first_syndrome_out (dec0_syn)
    );

    // Decoder 1: 1-bit flip in any bit [0..71]
    logic                     dec1_valid, dec1_any_ce, dec1_any_ue;
    logic [63:0]              dec1_data;
    logic [L2_ECC_CODE_W-1:0] dec1_corr_cw;
    logic [0:0]               dec1_ce_vec, dec1_ue_vec;
    logic [7:0]               dec1_syn;

    VX_l2_ecc_dec #(
        .NUM_WORDS (ECC_WORDS),
        .WORD_W    (L2_DATA_WORD_W),
        .PARITY_W  (L2_ECC_PARITY_W),
        .CODE_W    (L2_ECC_CODE_W),
        .OUT_REG   (1'b0)
    ) u_ecc_dec1 (
        .clk                (clk),
        .reset              (reset),
        .valid_in           (1'b1),
        .codeword_in        (enc_cw_out ^ mask_1bit),
        .valid_out          (dec1_valid),
        .data_out           (dec1_data),
        .corrected_cw_out   (dec1_corr_cw),
        .ce_vec_out         (dec1_ce_vec),
        .ue_vec_out         (dec1_ue_vec),
        .any_ce_out         (dec1_any_ce),
        .any_ue_out         (dec1_any_ue),
        .first_syndrome_out (dec1_syn)
    );

    // Decoder 2: 2-bit flip at any distinct (bit1_idx != bit2_idx) in [0..71]
    logic                     dec2_valid, dec2_any_ce, dec2_any_ue;
    logic [63:0]              dec2_data;
    logic [L2_ECC_CODE_W-1:0] dec2_corr_cw;
    logic [0:0]               dec2_ce_vec, dec2_ue_vec;
    logic [7:0]               dec2_syn;

    VX_l2_ecc_dec #(
        .NUM_WORDS (ECC_WORDS),
        .WORD_W    (L2_DATA_WORD_W),
        .PARITY_W  (L2_ECC_PARITY_W),
        .CODE_W    (L2_ECC_CODE_W),
        .OUT_REG   (1'b0)
    ) u_ecc_dec2 (
        .clk                (clk),
        .reset              (reset),
        .valid_in           (1'b1),
        .codeword_in        (enc_cw_out ^ mask_2bit),
        .valid_out          (dec2_valid),
        .data_out           (dec2_data),
        .corrected_cw_out   (dec2_corr_cw),
        .ce_vec_out         (dec2_ce_vec),
        .ue_vec_out         (dec2_ue_vec),
        .any_ce_out         (dec2_any_ce),
        .any_ue_out         (dec2_any_ue),
        .first_syndrome_out (dec2_syn)
    );

    // -------------------------------------------------------------------------
    // 2. Integer Atomic & Collective Reduction ALU + Independent Reference
    // -------------------------------------------------------------------------
    logic                      amo_valid_out;
    logic [L2_SECTOR_BITS-1:0] amo_new_sector;
    logic [L2_SECTOR_BITS-1:0] amo_old_sector;
    logic [63:0]               amo_scalar_old;
    logic [7:0]                amo_word_we;

    VX_l2_atomic_int_alu u_amo_alu (
        .clk               (clk),
        .reset             (reset),
        .valid_in          (sym_amo_valid),
        .amo_op            (sym_amo_op),
        .dtype             (sym_amo_dtype),
        .byte_offset       (sym_amo_byte_off),
        .mem_sector_in     (sym_amo_mem_sector),
        .operand_sector_in (sym_amo_op_sector),
        .cmp_data_in       (sym_amo_cmp_data),
        .valid_out         (amo_valid_out),
        .new_sector_out    (amo_new_sector),
        .old_sector_out    (amo_old_sector),
        .scalar_old_out    (amo_scalar_old),
        .word_we_mask_out  (amo_word_we)
    );

    // Capture prior-cycle atomic inputs to check registered 1-cycle ALU outputs
    logic                      prev_amo_valid_q;
    l2_amo_op_e                prev_amo_op_q;
    l2_dtype_e                 prev_amo_dtype_q;
    logic [5:0]                prev_amo_off_q;
    logic [L2_SECTOR_BITS-1:0] prev_amo_mem_q;
    logic [L2_SECTOR_BITS-1:0] prev_amo_arg_q;
    logic [63:0]               prev_amo_cmp_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            prev_amo_valid_q <= 1'b0;
            prev_amo_op_q    <= L2_AMO_NONE;
            prev_amo_dtype_q <= L2_DTYPE_INT32;
            prev_amo_off_q   <= 6'd0;
            prev_amo_mem_q   <= '0;
            prev_amo_arg_q   <= '0;
            prev_amo_cmp_q   <= 64'd0;
        end else begin
            prev_amo_valid_q <= sym_amo_valid;
            if (sym_amo_valid) begin
                prev_amo_op_q    <= sym_amo_op;
                prev_amo_dtype_q <= sym_amo_dtype;
                prev_amo_off_q   <= sym_amo_byte_off;
                prev_amo_mem_q   <= sym_amo_mem_sector;
                prev_amo_arg_q   <= sym_amo_op_sector;
                prev_amo_cmp_q   <= sym_amo_cmp_data;
            end
        end
    end

    // Independent scalar 32-bit & 64-bit arithmetic reference functions
    function automatic logic [31:0] ref_alu32(
        input l2_amo_op_e  op,
        input logic [31:0] old_v,
        input logic [31:0] arg_v,
        input logic [31:0] cmp_v
    );
        logic signed [31:0] s_o;
        logic signed [31:0] s_a;
        s_o = $signed(old_v);
        s_a = $signed(arg_v);
        case (op)
            L2_AMO_ADD:  return old_v + arg_v;
            L2_AMO_MIN:  return (s_o < s_a) ? old_v : arg_v;
            L2_AMO_MAX:  return (s_o > s_a) ? old_v : arg_v;
            L2_AMO_AND:  return old_v & arg_v;
            L2_AMO_OR:   return old_v | arg_v;
            L2_AMO_XOR:  return old_v ^ arg_v;
            L2_AMO_SWAP: return arg_v;
            L2_AMO_CAS:  return (old_v == cmp_v) ? arg_v : old_v;
            default:     return old_v;
        endcase
    endfunction

    function automatic logic [63:0] ref_alu64(
        input l2_amo_op_e  op,
        input logic [63:0] old_v,
        input logic [63:0] arg_v,
        input logic [63:0] cmp_v
    );
        logic signed [63:0] s_o;
        logic signed [63:0] s_a;
        s_o = $signed(old_v);
        s_a = $signed(arg_v);
        case (op)
            L2_AMO_ADD:  return old_v + arg_v;
            L2_AMO_MIN:  return (s_o < s_a) ? old_v : arg_v;
            L2_AMO_MAX:  return (s_o > s_a) ? old_v : arg_v;
            L2_AMO_AND:  return old_v & arg_v;
            L2_AMO_OR:   return old_v | arg_v;
            L2_AMO_XOR:  return old_v ^ arg_v;
            L2_AMO_SWAP: return arg_v;
            L2_AMO_CAS:  return (old_v == cmp_v) ? arg_v : old_v;
            default:     return old_v;
        endcase
    endfunction

    // -------------------------------------------------------------------------
    // Combinational Reference Signals for Registered Atomic Checks
    // -------------------------------------------------------------------------
    logic [2:0]  prev_lane64;
    logic [3:0]  prev_lane32;
    logic [63:0] prev_old64, prev_arg64, ref_res64;
    logic [31:0] prev_old32, prev_arg32, ref_res32;
    logic [63:0] ref_red64_sum;
    logic [31:0] ref_red32_sum;

    assign prev_lane64 = prev_amo_off_q[5:3];
    assign prev_lane32 = prev_amo_off_q[5:2];
    assign prev_old64  = prev_amo_mem_q[prev_lane64*64 +: 64];
    assign prev_arg64  = prev_amo_arg_q[prev_lane64*64 +: 64];
    assign ref_res64   = ref_alu64(prev_amo_op_q, prev_old64, prev_arg64, prev_amo_cmp_q);
    assign prev_old32  = prev_amo_mem_q[prev_lane32*32 +: 32];
    assign prev_arg32  = prev_amo_arg_q[prev_lane32*32 +: 32];
    assign ref_res32   = ref_alu32(prev_amo_op_q, prev_old32, prev_arg32, prev_amo_cmp_q[31:0]);

    always_comb begin
        ref_red64_sum = 64'd0;
        for (int i = 0; i < 8; ++i) begin
            ref_red64_sum = ref_red64_sum +
                            (prev_amo_mem_q[i*64 +: 64] + prev_amo_arg_q[i*64 +: 64]);
        end
        ref_red32_sum = 32'd0;
        for (int i = 0; i < 16; ++i) begin
            ref_red32_sum = ref_red32_sum +
                            (prev_amo_mem_q[i*32 +: 32] + prev_amo_arg_q[i*32 +: 32]);
        end
    end

    assign formal_ok_out = !dec0_any_ce && !dec0_any_ue &&
                           dec1_any_ce && !dec1_any_ue && (dec1_data == sym_ecc_data);

    // -------------------------------------------------------------------------
    // Exhaustive SECDED & Atomic ALU Proofs + >= 8 Reachability Covers
    // -------------------------------------------------------------------------
`ifdef FORMAL
    reg [7:0] f_cyc_q;
    initial f_cyc_q = 8'd0;

    always_comb begin
        assume (reset == (f_cyc_q < 8'd2));
        assume (sym_amo_op inside {
            L2_AMO_NONE, L2_AMO_ADD, L2_AMO_MIN, L2_AMO_MAX,
            L2_AMO_AND, L2_AMO_OR, L2_AMO_XOR, L2_AMO_SWAP, L2_AMO_CAS, L2_AMO_RED
        });
        assume (sym_amo_dtype inside {L2_DTYPE_INT32, L2_DTYPE_INT64});
    end

    always @(posedge clk) begin
        f_cyc_q <= f_cyc_q + 8'd1;

        if (!reset && (f_cyc_q >= 8'd2)) begin
            // --- 1. Hsiao(72,64) SECDED End-to-End Proofs ---
            assert (enc_valid_out);
            assert (enc_cw_out == {enc_par_out[0], sym_ecc_data});
            assert (enc_inj_valid);
            assert (enc_inj_cw == (enc_cw_out ^ mask_muxed));

            // 0-bit error: bit-exact data & ce=0, ue=0
            assert (dec0_valid);
            assert (dec0_data == sym_ecc_data);
            assert (dec0_corr_cw == enc_cw_out);
            assert (!dec0_any_ce && !dec0_any_ue);
            assert (!dec0_ce_vec[0] && !dec0_ue_vec[0]);
            assert (dec0_syn == 8'd0);

            // Any 1-bit flip in 72-bit codeword -> bit-exact recovery & ce=1, ue=0
            assert (dec1_valid);
            assert (dec1_data == sym_ecc_data);
            assert (dec1_corr_cw == enc_cw_out);
            assert (dec1_any_ce && !dec1_any_ue);
            assert (dec1_ce_vec[0] && !dec1_ue_vec[0]);
            assert (dec1_syn != 8'd0);

            // Any 2-bit flip (bit1_idx != bit2_idx) -> ue=1, ce=0
            if (bit1_idx != bit2_idx) begin
                assert (dec2_valid);
                assert (dec2_any_ue && !dec2_any_ce);
                assert (dec2_ue_vec[0] && !dec2_ce_vec[0]);
                assert (dec2_syn != 8'd0);
            end

            // --- 2. Integer Atomic ALU Mathematical Identities ---
            assert (amo_valid_out == prev_amo_valid_q);
            if (amo_valid_out) begin
                assert (amo_old_sector == prev_amo_mem_q);

                if (prev_amo_dtype_q == L2_DTYPE_INT64) begin
                    assert (amo_scalar_old == prev_old64);
                    if (prev_amo_op_q == L2_AMO_RED) begin
                        assert (amo_word_we == 8'hFF);
                        assert (amo_new_sector[prev_lane64*64 +: 64] == ref_red64_sum);
                    end else begin
                        assert (amo_word_we == (8'd1 << prev_lane64));
                        assert (amo_new_sector[prev_lane64*64 +: 64] == ref_res64);
                        // Non-target lanes preserved bit-exact
                        for (int k = 0; k < 8; ++k) begin
                            if (k != int'(prev_lane64)) begin
                                assert (amo_new_sector[k*64 +: 64] == prev_amo_mem_q[k*64 +: 64]);
                            end
                        end
                        // CAS & ordering properties
                        if (prev_amo_op_q == L2_AMO_CAS) begin
                            if (prev_old64 == prev_amo_cmp_q) begin
                                assert (amo_new_sector[prev_lane64*64 +: 64] == prev_arg64);
                            end else begin
                                assert (amo_new_sector[prev_lane64*64 +: 64] == prev_old64);
                            end
                        end else if (prev_amo_op_q == L2_AMO_MIN) begin
                            assert ($signed(amo_new_sector[prev_lane64*64 +: 64]) <= $signed(prev_old64));
                            assert ($signed(amo_new_sector[prev_lane64*64 +: 64]) <= $signed(prev_arg64));
                        end else if (prev_amo_op_q == L2_AMO_MAX) begin
                            assert ($signed(amo_new_sector[prev_lane64*64 +: 64]) >= $signed(prev_old64));
                            assert ($signed(amo_new_sector[prev_lane64*64 +: 64]) >= $signed(prev_arg64));
                        end
                    end
                end else begin
                    assert (amo_scalar_old == {32'd0, prev_old32});
                    if (prev_amo_op_q == L2_AMO_RED) begin
                        assert (amo_word_we == 8'hFF);
                        assert (amo_new_sector[prev_lane32*32 +: 32] == ref_red32_sum);
                    end else begin
                        assert (amo_word_we == (8'd1 << prev_lane32[3:1]));
                        assert (amo_new_sector[prev_lane32*32 +: 32] == ref_res32);
                        for (int k = 0; k < 16; ++k) begin
                            if (k != int'(prev_lane32)) begin
                                assert (amo_new_sector[k*32 +: 32] == prev_amo_mem_q[k*32 +: 32]);
                            end
                        end
                        if (prev_amo_op_q == L2_AMO_CAS) begin
                            if (prev_old32 == prev_amo_cmp_q[31:0]) begin
                                assert (amo_new_sector[prev_lane32*32 +: 32] == prev_arg32);
                            end else begin
                                assert (amo_new_sector[prev_lane32*32 +: 32] == prev_old32);
                            end
                        end else if (prev_amo_op_q == L2_AMO_MIN) begin
                            assert ($signed(amo_new_sector[prev_lane32*32 +: 32]) <= $signed(prev_old32));
                            assert ($signed(amo_new_sector[prev_lane32*32 +: 32]) <= $signed(prev_arg32));
                        end else if (prev_amo_op_q == L2_AMO_MAX) begin
                            assert ($signed(amo_new_sector[prev_lane32*32 +: 32]) >= $signed(prev_old32));
                            assert ($signed(amo_new_sector[prev_lane32*32 +: 32]) >= $signed(prev_arg32));
                        end
                    end
                end
            end

            // --- 3. Reachability Covers (>= 8 required) ---
            cover (dec1_any_ce && (bit1_idx < 7'd64) && (dec1_data == sym_ecc_data) && (sym_ecc_data != 64'd0));
            cover (dec1_any_ce && (bit1_idx >= 7'd64) && (dec1_data == sym_ecc_data) && (sym_ecc_data != 64'd0));
            cover (dec2_any_ue && !dec2_any_ce && (bit1_idx != bit2_idx));
            cover ((sym_err_mode == 2'd2) && (enc_inj_cw != enc_cw_out));
            cover (amo_valid_out && (prev_amo_dtype_q == L2_DTYPE_INT32) &&
                   (prev_amo_op_q == L2_AMO_CAS) && (prev_old32 == prev_amo_cmp_q[31:0]) && (prev_old32 != prev_arg32));
            cover (amo_valid_out && (prev_amo_dtype_q == L2_DTYPE_INT32) &&
                   (prev_amo_op_q == L2_AMO_CAS) && (prev_old32 != prev_amo_cmp_q[31:0]));
            cover (amo_valid_out && (prev_amo_dtype_q == L2_DTYPE_INT64) &&
                   (prev_amo_op_q == L2_AMO_MIN) && prev_old64[63] && !prev_arg64[63]);
            cover (amo_valid_out && (prev_amo_dtype_q == L2_DTYPE_INT32) &&
                   (prev_amo_op_q == L2_AMO_MAX) && prev_old32[31] && prev_arg32[31] && (prev_old32 != prev_arg32));
            cover (amo_valid_out && (prev_amo_dtype_q == L2_DTYPE_INT64) && (prev_amo_op_q == L2_AMO_ADD));
            cover (amo_valid_out && (prev_amo_dtype_q == L2_DTYPE_INT32) && (prev_amo_op_q == L2_AMO_RED));
        end
    end
`endif

endmodule
