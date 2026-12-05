// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_ecc_dec #(
    parameter int NUM_WORDS   = 8,
    parameter int WORD_W      = VX_l2_moesi_pkg::L2_DATA_WORD_W,
    parameter int PARITY_W    = VX_l2_moesi_pkg::L2_ECC_PARITY_W,
    parameter int CODE_W      = VX_l2_moesi_pkg::L2_ECC_CODE_W,
    parameter bit OUT_REG     = 1'b0
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    valid_in,
    input  logic [NUM_WORDS*CODE_W-1:0]             codeword_in,
    output logic                                    valid_out,
    output logic [NUM_WORDS*WORD_W-1:0]             data_out,
    output logic [NUM_WORDS*CODE_W-1:0]             corrected_cw_out,
    output logic [NUM_WORDS-1:0]                    ce_vec_out,
    output logic [NUM_WORDS-1:0]                    ue_vec_out,
    output logic                                    any_ce_out,
    output logic                                    any_ue_out,
    output logic [PARITY_W-1:0]                     first_syndrome_out
);
    import VX_l2_moesi_pkg::*;

    `STATIC_ASSERT((WORD_W == L2_DATA_WORD_W), ("VX_l2_ecc_dec: WORD_W must be 64"))
    `STATIC_ASSERT((PARITY_W == L2_ECC_PARITY_W), ("VX_l2_ecc_dec: PARITY_W must be 8"))
    `STATIC_ASSERT((CODE_W == L2_ECC_CODE_W), ("VX_l2_ecc_dec: CODE_W must be 72"))
    `STATIC_ASSERT((NUM_WORDS >= 1), ("VX_l2_ecc_dec: NUM_WORDS must be >= 1"))

    // -------------------------------------------------------------------------
    // Parallel Hsiao(72,64) Syndrome Evaluation & Column-Matched SECDED Decode
    // -------------------------------------------------------------------------
    // Every data column j in [0..63] has a unique odd-weight (3 or 5) column
    // signature; every parity column p in [0..7] has weight-1 signature (1 << p).
    //   - syndrome == 0                  -> clean
    //   - syndrome != 0 && ^syndrome==1  -> single-bit CE if column matches;
    //                                       unmapped odd syndrome -> multi-bit UE
    //   - syndrome != 0 && ^syndrome==0  -> even nonzero syndrome -> multi-bit UE
    logic [NUM_WORDS*WORD_W-1:0]        comb_data;
    logic [NUM_WORDS*CODE_W-1:0]        comb_corrected_cw;
    logic [NUM_WORDS-1:0]               comb_ce_vec;
    logic [NUM_WORDS-1:0]               comb_ue_vec;
    logic [NUM_WORDS-1:0][PARITY_W-1:0] comb_syndrome;
    logic [NUM_WORDS-1:0][6:0]          comb_err_bit_idx;
    logic [NUM_WORDS-1:0]               comb_err_in_parity;

    for (genvar w = 0; w < NUM_WORDS; ++w) begin : g_dec_words
        logic [CODE_W-1:0]                cw_raw;
        logic [WORD_W-1:0]                data_raw;
        logic [PARITY_W-1:0]              parity_raw;
        logic [PARITY_W-1:0][31:0]        xor_l1_pair;
        logic [PARITY_W-1:0][15:0]        xor_l2_nib;
        logic [PARITY_W-1:0][3:0]         xor_l3_quad;
        logic [PARITY_W-1:0]              recomp_parity;
        logic [PARITY_W-1:0]              syn;
        logic                             syn_nonzero;
        logic                             syn_odd_weight;

        logic [WORD_W-1:0]                data_err_mask;
        logic [PARITY_W-1:0]              par_err_mask;
        logic                             data_col_matched;
        logic                             par_col_matched;
        logic                             single_bit_matched;
        logic [5:0]                       matched_data_bit;
        logic [2:0]                       matched_par_bit;
        logic [CODE_W-1:0]                cand_corrected_cw;
        logic [PARITY_W-1:0]              verify_syn;

        assign cw_raw     = codeword_in[w*CODE_W +: CODE_W];
        assign data_raw   = cw_raw[WORD_W-1:0];
        assign parity_raw = cw_raw[CODE_W-1:WORD_W];

        for (genvar p = 0; p < PARITY_W; ++p) begin : g_syn_tree
            logic [WORD_W-1:0] masked_data;
            always_comb begin
                masked_data = data_raw & L2_HSIAO_P_MATRIX[p];
                for (int pair_i = 0; pair_i < 32; ++pair_i) begin
                    xor_l1_pair[p][pair_i] = ^masked_data[pair_i*2 +: 2];
                end
                for (int nib_i = 0; nib_i < 16; ++nib_i) begin
                    xor_l2_nib[p][nib_i] = ^xor_l1_pair[p][nib_i*2 +: 2];
                end
                for (int q_i = 0; q_i < 4; ++q_i) begin
                    xor_l3_quad[p][q_i] = ^xor_l2_nib[p][q_i*4 +: 4];
                end
                recomp_parity[p] = ^xor_l3_quad[p];
                syn[p]           = parity_raw[p] ^ recomp_parity[p];
            end
        end

        assign syn_nonzero    = (syn != {PARITY_W{1'b0}});
        assign syn_odd_weight = ^syn;

        for (genvar b = 0; b < WORD_W; ++b) begin : g_data_cols
            localparam logic [PARITY_W-1:0] DATA_COL_SIG = {
                L2_HSIAO_P_MATRIX[7][b],
                L2_HSIAO_P_MATRIX[6][b],
                L2_HSIAO_P_MATRIX[5][b],
                L2_HSIAO_P_MATRIX[4][b],
                L2_HSIAO_P_MATRIX[3][b],
                L2_HSIAO_P_MATRIX[2][b],
                L2_HSIAO_P_MATRIX[1][b],
                L2_HSIAO_P_MATRIX[0][b]
            };
            assign data_err_mask[b] = (syn == DATA_COL_SIG);
        end

        for (genvar p = 0; p < PARITY_W; ++p) begin : g_par_cols
            localparam logic [PARITY_W-1:0] PAR_COL_SIG = (8'h01 << p);
            assign par_err_mask[p] = (syn == PAR_COL_SIG);
        end

        always_comb begin
            matched_data_bit = 6'd0;
            for (int b = 0; b < WORD_W; ++b) begin
                if (data_err_mask[b]) begin
                    matched_data_bit = 6'(b);
                end
            end
            matched_par_bit = 3'd0;
            for (int p = 0; p < PARITY_W; ++p) begin
                if (par_err_mask[p]) begin
                    matched_par_bit = 3'(p);
                end
            end
        end

        assign data_col_matched   = |data_err_mask;
        assign par_col_matched    = |par_err_mask;
        assign single_bit_matched = syn_odd_weight && (data_col_matched || par_col_matched);

        assign cand_corrected_cw = {
            parity_raw ^ par_err_mask,
            data_raw   ^ data_err_mask
        };
        assign verify_syn = l2_ecc_syndrome(cand_corrected_cw);

        always_comb begin
            comb_syndrome[w] = syn;
            if (!syn_nonzero) begin
                comb_ce_vec[w]                        = 1'b0;
                comb_ue_vec[w]                        = 1'b0;
                comb_err_in_parity[w]                 = 1'b0;
                comb_err_bit_idx[w]                   = 7'd0;
                comb_data[w*WORD_W +: WORD_W]         = data_raw;
                comb_corrected_cw[w*CODE_W +: CODE_W] = cw_raw;
            end else if (single_bit_matched && (verify_syn == {PARITY_W{1'b0}})) begin
                comb_ce_vec[w]                        = 1'b1;
                comb_ue_vec[w]                        = 1'b0;
                comb_err_in_parity[w]                 = par_col_matched;
                comb_err_bit_idx[w]                   = par_col_matched ? (7'd64 + {4'd0, matched_par_bit})
                                                                        : {1'b0, matched_data_bit};
                comb_data[w*WORD_W +: WORD_W]         = data_raw ^ data_err_mask;
                comb_corrected_cw[w*CODE_W +: CODE_W] = cand_corrected_cw;
            end else begin
                comb_ce_vec[w]                        = 1'b0;
                comb_ue_vec[w]                        = 1'b1;
                comb_err_in_parity[w]                 = 1'b0;
                comb_err_bit_idx[w]                   = 7'd0;
                comb_data[w*WORD_W +: WORD_W]         = data_raw;
                comb_corrected_cw[w*CODE_W +: CODE_W] = cw_raw;
            end
        end
    end

    logic                comb_any_ce;
    logic                comb_any_ue;
    logic [PARITY_W-1:0] comb_first_syn;

    always_comb begin
        comb_any_ce    = |comb_ce_vec;
        comb_any_ue    = |comb_ue_vec;
        comb_first_syn = '0;
        for (int w = NUM_WORDS - 1; w >= 0; --w) begin
            if (comb_ce_vec[w] || comb_ue_vec[w]) begin
                comb_first_syn = comb_syndrome[w];
            end
        end
    end

    `UNUSED_VAR (comb_err_bit_idx)
    `UNUSED_VAR (comb_err_in_parity)

    // -------------------------------------------------------------------------
    // Decode Telemetry & Optional Pipeline Output Register Stage
    // -------------------------------------------------------------------------
    logic [31:0] dec_ops_cnt_r;
    logic [31:0] dec_ce_cnt_r;
    logic [31:0] dec_ue_cnt_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            dec_ops_cnt_r <= 32'd0;
            dec_ce_cnt_r  <= 32'd0;
            dec_ue_cnt_r  <= 32'd0;
        end else if (valid_in) begin
            dec_ops_cnt_r <= dec_ops_cnt_r + 32'd1;
            if (comb_any_ce) begin
                dec_ce_cnt_r <= dec_ce_cnt_r + 32'd1;
            end
            if (comb_any_ue) begin
                dec_ue_cnt_r <= dec_ue_cnt_r + 32'd1;
            end
        end
    end

    `UNUSED_VAR (dec_ops_cnt_r)
    `UNUSED_VAR (dec_ce_cnt_r)
    `UNUSED_VAR (dec_ue_cnt_r)

    if (OUT_REG) begin : g_out_reg
        logic                        valid_r;
        logic [NUM_WORDS*WORD_W-1:0] data_r;
        logic [NUM_WORDS*CODE_W-1:0] corrected_cw_r;
        logic [NUM_WORDS-1:0]        ce_vec_r;
        logic [NUM_WORDS-1:0]        ue_vec_r;
        logic                        any_ce_r;
        logic                        any_ue_r;
        logic [PARITY_W-1:0]         first_syn_r;

        always_ff @(posedge clk) begin
            if (reset) begin
                valid_r        <= 1'b0;
                data_r         <= '0;
                corrected_cw_r <= '0;
                ce_vec_r       <= '0;
                ue_vec_r       <= '0;
                any_ce_r       <= 1'b0;
                any_ue_r       <= 1'b0;
                first_syn_r    <= '0;
            end else begin
                valid_r <= valid_in;
                if (valid_in) begin
                    data_r         <= comb_data;
                    corrected_cw_r <= comb_corrected_cw;
                    ce_vec_r       <= comb_ce_vec;
                    ue_vec_r       <= comb_ue_vec;
                    any_ce_r       <= comb_any_ce;
                    any_ue_r       <= comb_any_ue;
                    first_syn_r    <= comb_first_syn;
                end
            end
        end

        assign valid_out          = valid_r;
        assign data_out           = data_r;
        assign corrected_cw_out   = corrected_cw_r;
        assign ce_vec_out         = ce_vec_r;
        assign ue_vec_out         = ue_vec_r;
        assign any_ce_out         = any_ce_r;
        assign any_ue_out         = any_ue_r;
        assign first_syndrome_out = first_syn_r;
    end else begin : g_comb_out
        assign valid_out          = valid_in;
        assign data_out           = comb_data;
        assign corrected_cw_out   = comb_corrected_cw;
        assign ce_vec_out         = comb_ce_vec;
        assign ue_vec_out         = comb_ue_vec;
        assign any_ce_out         = comb_any_ce;
        assign any_ue_out         = comb_any_ue;
        assign first_syndrome_out = comb_first_syn;
    end

endmodule
