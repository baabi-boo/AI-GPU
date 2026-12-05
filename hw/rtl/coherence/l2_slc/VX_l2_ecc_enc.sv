// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_ecc_enc #(
    parameter int NUM_WORDS   = 8,
    parameter int WORD_W      = VX_l2_moesi_pkg::L2_DATA_WORD_W,
    parameter int PARITY_W    = VX_l2_moesi_pkg::L2_ECC_PARITY_W,
    parameter int CODE_W      = VX_l2_moesi_pkg::L2_ECC_CODE_W,
    parameter bit OUT_REG     = 1'b0
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    valid_in,
    input  logic [NUM_WORDS*WORD_W-1:0]             data_in,
    input  logic                                    inj_en,
    input  logic [CODE_W-1:0]                       inj_mask,
    input  logic [NUM_WORDS-1:0]                    inj_word_mask,
    output logic                                    valid_out,
    output logic [NUM_WORDS*CODE_W-1:0]             codeword_out,
    output logic [NUM_WORDS-1:0][PARITY_W-1:0]      parity_out
);
    import VX_l2_moesi_pkg::*;

    `STATIC_ASSERT((WORD_W == L2_DATA_WORD_W), ("VX_l2_ecc_enc: WORD_W must be 64"))
    `STATIC_ASSERT((PARITY_W == L2_ECC_PARITY_W), ("VX_l2_ecc_enc: PARITY_W must be 8"))
    `STATIC_ASSERT((CODE_W == L2_ECC_CODE_W), ("VX_l2_ecc_enc: CODE_W must be 72"))
    `STATIC_ASSERT((NUM_WORDS >= 1), ("VX_l2_ecc_enc: NUM_WORDS must be >= 1"))

    // -------------------------------------------------------------------------
    // Parallel Balanced-XOR Hsiao (72,64) SECDED Encoding + Fault Mask
    // -------------------------------------------------------------------------
    logic [NUM_WORDS*CODE_W-1:0]        comb_codeword;
    logic [NUM_WORDS-1:0][PARITY_W-1:0] comb_parity;
    logic [NUM_WORDS-1:0]               comb_inj_active;
    logic [NUM_WORDS-1:0]               comb_parity_chk_ok;

    for (genvar w = 0; w < NUM_WORDS; ++w) begin : g_ecc_words
        logic [WORD_W-1:0]                word_data;
        logic [PARITY_W-1:0][31:0]        xor_l1_pair;
        logic [PARITY_W-1:0][15:0]        xor_l2_nib;
        logic [PARITY_W-1:0][3:0]         xor_l3_quad;
        logic [PARITY_W-1:0]              word_parity_tree;
        logic [PARITY_W-1:0]              word_parity_ref;
        logic [CODE_W-1:0]                word_cw_clean;
        logic [CODE_W-1:0]                word_eff_mask;
        logic [CODE_W-1:0]                word_cw_faulted;

        assign word_data = data_in[w*WORD_W +: WORD_W];

        for (genvar p = 0; p < PARITY_W; ++p) begin : g_par_tree
            logic [WORD_W-1:0] masked_word;
            always_comb begin
                masked_word = word_data & L2_HSIAO_P_MATRIX[p];
                for (int pair_i = 0; pair_i < 32; ++pair_i) begin
                    xor_l1_pair[p][pair_i] = ^masked_word[pair_i*2 +: 2];
                end
                for (int nib_i = 0; nib_i < 16; ++nib_i) begin
                    xor_l2_nib[p][nib_i] = ^xor_l1_pair[p][nib_i*2 +: 2];
                end
                for (int q_i = 0; q_i < 4; ++q_i) begin
                    xor_l3_quad[p][q_i] = ^xor_l2_nib[p][q_i*4 +: 4];
                end
                word_parity_tree[p] = ^xor_l3_quad[p];
            end
        end

        assign word_parity_ref       = l2_ecc_parity(word_data);
        assign comb_parity_chk_ok[w] = (word_parity_tree == word_parity_ref);
        assign word_cw_clean         = {word_parity_tree, word_data};

        always_comb begin
            if (inj_en && inj_word_mask[w]) begin
                word_eff_mask = inj_mask;
            end else begin
                word_eff_mask = {CODE_W{1'b0}};
            end
            word_cw_faulted    = word_cw_clean ^ word_eff_mask;
            comb_inj_active[w] = valid_in && (|word_eff_mask);
        end

        assign comb_parity[w]                   = word_cw_faulted[CODE_W-1:WORD_W];
        assign comb_codeword[w*CODE_W +: CODE_W] = word_cw_faulted;
    end

    `UNUSED_VAR (comb_parity_chk_ok)

    // -------------------------------------------------------------------------
    // Fault-Injection Diagnostics & Optional Pipeline Register Stage
    // -------------------------------------------------------------------------
    logic [31:0] enc_ops_cnt_r;
    logic [31:0] enc_inj_cnt_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            enc_ops_cnt_r <= 32'd0;
            enc_inj_cnt_r <= 32'd0;
        end else if (valid_in) begin
            enc_ops_cnt_r <= enc_ops_cnt_r + 32'd1;
            if (|comb_inj_active) begin
                enc_inj_cnt_r <= enc_inj_cnt_r + 32'd1;
            end
        end
    end

    `UNUSED_VAR (enc_ops_cnt_r)
    `UNUSED_VAR (enc_inj_cnt_r)

    if (OUT_REG) begin : g_out_reg
        logic                               valid_r;
        logic [NUM_WORDS*CODE_W-1:0]        codeword_r;
        logic [NUM_WORDS-1:0][PARITY_W-1:0] parity_r;

        always_ff @(posedge clk) begin
            if (reset) begin
                valid_r    <= 1'b0;
                codeword_r <= '0;
                parity_r   <= '0;
            end else begin
                valid_r <= valid_in;
                if (valid_in) begin
                    codeword_r <= comb_codeword;
                    parity_r   <= comb_parity;
                end
            end
        end

        assign valid_out    = valid_r;
        assign codeword_out = codeword_r;
        assign parity_out   = parity_r;
    end else begin : g_comb_out
        assign valid_out    = valid_in;
        assign codeword_out = comb_codeword;
        assign parity_out   = comb_parity;
    end

endmodule
