// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_rs_fec_dec #(
    parameter int SUBFLIT_BITS = VX_ucie_pkg::UCIE_SUBFLIT_BITS,
    parameter int NUM_INTERLEAVE = 4,
    parameter bit PIPE_STAGE = 1'b1
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              in_valid,
    output logic                              in_ready,
    input  logic [SUBFLIT_BITS-1:0]           data_in,
    input  logic [NUM_INTERLEAVE-1:0][31:0]   parity_in,
    input  VX_ucie_pkg::ucie_fec_mode_e       fec_mode,
    output logic                              out_valid,
    input  logic                              out_ready,
    output logic [SUBFLIT_BITS-1:0]           data_out,
    output logic [NUM_INTERLEAVE-1:0][31:0]   parity_corr_out,
    output logic [NUM_INTERLEAVE-1:0]         lane_err_detected,
    output logic [NUM_INTERLEAVE-1:0]         lane_err_corrected,
    output logic [NUM_INTERLEAVE-1:0]         lane_uncorrectable,
    output logic                              uncorr_alert_out,
    output logic [31:0]                       decoded_cnt_out,
    output logic [31:0]                       corr_symbol_cnt_out,
    output logic [31:0]                       corr_flit_cnt_out,
    output logic [31:0]                       uncorr_flit_cnt_out
);
    import VX_ucie_pkg::*;

    `STATIC_ASSERT(SUBFLIT_BITS == 512, ("SUBFLIT_BITS must be 512"))
    `STATIC_ASSERT(NUM_INTERLEAVE == 4, ("NUM_INTERLEAVE must be 4"))

    localparam int TOTAL_BYTES   = SUBFLIT_BITS / 8;             // 64 bytes
    localparam int K_BYTES       = TOTAL_BYTES / NUM_INTERLEAVE; // 16 data bytes per lane
    localparam int N_T1_BYTES    = K_BYTES + 2;                  // 18 bytes for RS-Light
    localparam int N_T2_BYTES    = K_BYTES + 4;                  // 20 bytes for RS-Strong
    localparam logic [7:0] GF_PRIM_POLY = 8'h1D;                 // x^8 + x^4 + x^3 + x^2 + 1

    // Precomputed powers of alpha = 0x02 and alpha^-1 = 0x8E over GF(2^8)/0x1D
    localparam logic [N_T2_BYTES-1:0][7:0] ALPHA_POW = '{
        8'h5A, 8'h2D, 8'h98, 8'h4C, 8'h26, 8'h13, 8'h87, 8'hCD, 8'hE8, 8'h74,
        8'h3A, 8'h1D, 8'h80, 8'h40, 8'h20, 8'h10, 8'h08, 8'h04, 8'h02, 8'h01
    };

    localparam logic [N_T2_BYTES-1:0][7:0] ALPHA_INV_POW = '{
        8'hCB, 8'h8B, 8'h0B, 8'h16, 8'h2C, 8'h58, 8'hB0, 8'h7D, 8'hFA, 8'hE9,
        8'hCF, 8'h83, 8'h1B, 8'h36, 8'h6C, 8'hD8, 8'hAD, 8'h47, 8'h8E, 8'h01
    };

    // Genuine combinational GF(2^8) multiplier modulo 0x1D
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

    // GF(2^8) squaring
    function automatic logic [7:0] gf256_sq(
        input logic [7:0] a
    );
        return gf256_mul(a, a);
    endfunction

    // GF(2^8) multiplicative inverse via Fermat's Little Theorem: a^(-1) = a^254
    // a^254 = a^2 * a^4 * a^8 * a^16 * a^32 * a^64 * a^128
    function automatic logic [7:0] gf256_inv(
        input logic [7:0] a
    );
        logic [7:0] a2, a4, a8, a16, a32, a64, a128;
        logic [7:0] acc;
        if (a == 8'h00) begin
            return 8'h00;
        end
        a2   = gf256_sq(a);
        a4   = gf256_sq(a2);
        a8   = gf256_sq(a4);
        a16  = gf256_sq(a8);
        a32  = gf256_sq(a16);
        a64  = gf256_sq(a32);
        a128 = gf256_sq(a64);
        acc  = gf256_mul(a2, a4);
        acc  = gf256_mul(acc, a8);
        acc  = gf256_mul(acc, a16);
        acc  = gf256_mul(acc, a32);
        acc  = gf256_mul(acc, a64);
        acc  = gf256_mul(acc, a128);
        return acc;
    endfunction

    // GF(2^8) division: a * b^(-1)
    function automatic logic [7:0] gf256_div(
        input logic [7:0] a,
        input logic [7:0] b
    );
        return gf256_mul(a, gf256_inv(b));
    endfunction

    // GF(2^8) binary exponentiation a^e
    function automatic logic [7:0] gf256_pow(
        input logic [7:0] a,
        input logic [7:0] e
    );
        logic [7:0] res;
        logic [7:0] base;
        logic [7:0] exp_v;
        res   = 8'h01;
        base  = a;
        exp_v = e;
        for (int i = 0; i < 8; ++i) begin
            if (exp_v[0]) begin
                res = gf256_mul(res, base);
            end
            base  = gf256_sq(base);
            exp_v = {1'b0, exp_v[7:1]};
        end
        return res;
    endfunction

    // Forney error-evaluator polynomial Omega(x) = S(x)*Lambda(x) mod x^(2t)
    // Returns error magnitude e_k = X_k * Omega(X_k^-1) / Lambda'(X_k^-1)
    // For Lambda(x) = 1 + L1*x + L2*x^2 in GF(2^m), formal derivative Lambda'(x) = L1
    function automatic logic [7:0] forney_eval_t2(
        input logic [7:0] s0,
        input logic [7:0] s1,
        input logic [7:0] lam1,
        input logic [7:0] x_inv
    );
        logic [7:0] om0;
        logic [7:0] om1;
        logic [7:0] om_val;
        logic [7:0] x_loc;
        om0    = s0;
        om1    = s1 ^ gf256_mul(s0, lam1);
        om_val = om0 ^ gf256_mul(om1, x_inv);
        x_loc  = gf256_inv(x_inv);
        return gf256_div(gf256_mul(x_loc, om_val), lam1);
    endfunction

    // Verify ALPHA_POW[j] * ALPHA_INV_POW[j] == 1 and Fermat inverse consistency
    function automatic logic verify_gf256_tables();
        logic ok;
        ok = 1'b1;
        for (int j = 0; j < N_T2_BYTES; ++j) begin
            if (gf256_mul(ALPHA_POW[j], ALPHA_INV_POW[j]) != 8'h01) begin
                ok = 1'b0;
            end
            if (gf256_inv(ALPHA_POW[j]) != ALPHA_INV_POW[j]) begin
                ok = 1'b0;
            end
        end
        return ok;
    endfunction

    `STATIC_ASSERT(verify_gf256_tables(), ("GF(256) alpha and inverse-alpha LUTs must be exact reciprocals"))

    // Horner polynomial evaluation of codeword cw[0..len-1] at root alpha_val
    function automatic logic [7:0] eval_syndrome(
        input logic [N_T2_BYTES-1:0][7:0] cw,
        input int                         len,
        input logic [7:0]                 root
    );
        logic [7:0] acc;
        acc = 8'h00;
        for (int idx = N_T2_BYTES - 1; idx >= 0; --idx) begin
            if (idx < len) begin
                acc = gf256_mul(acc, root) ^ cw[idx];
            end
        end
        return acc;
    endfunction

    // Unpack interleaved lanes and decode each lane independently
    logic [NUM_INTERLEAVE-1:0][K_BYTES-1:0][7:0] lane_rx_data_w;
    logic [NUM_INTERLEAVE-1:0][K_BYTES-1:0][7:0] lane_corr_data_w;
    logic [NUM_INTERLEAVE-1:0][31:0]             lane_corr_parity_w;
    logic [NUM_INTERLEAVE-1:0]                   lane_det_w;
    logic [NUM_INTERLEAVE-1:0]                   lane_corr_w;
    logic [NUM_INTERLEAVE-1:0]                   lane_uncorr_w;
    logic [NUM_INTERLEAVE-1:0][1:0]              lane_sym_cnt_w;
    logic [NUM_INTERLEAVE-1:0][4:0]              lane_pos1_w;
    logic [NUM_INTERLEAVE-1:0][4:0]              lane_pos2_w;
    logic [SUBFLIT_BITS-1:0]                     comb_data_out_w;

    always_comb begin
        for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
            for (int b = 0; b < K_BYTES; ++b) begin
                lane_rx_data_w[l][b] = data_in[(b * NUM_INTERLEAVE + l) * 8 +: 8];
            end
        end
    end

    genvar g_l;
    generate
        for (g_l = 0; g_l < NUM_INTERLEAVE; ++g_l) begin : g_dec_lanes
            logic [N_T2_BYTES-1:0][7:0] cw_w;
            logic [N_T2_BYTES-1:0][7:0] cw_fixed_w;
            logic [7:0]                 s0_w, s1_w, s2_w, s3_w;
            logic                       syn_nz_w;
            logic [7:0]                 det_w;
            logic [7:0]                 num1_w, num2_w;
            logic [7:0]                 lam1_w, lam2_w;
            logic [7:0]                 x1_loc_w, x2_loc_w;
            logic [4:0]                 pos1_w, pos2_w;
            logic [7:0]                 e1_mag_w, e2_mag_w;
            logic                       single_ok_w;
            logic                       double_ok_w;
            logic [1:0]                 roots_found_w;

            // Assemble codeword array according to active FEC mode
            always_comb begin
                cw_w = '0;
                if (fec_mode == UCIE_FEC_LITE) begin
                    cw_w[0] = parity_in[g_l][7:0];
                    cw_w[1] = parity_in[g_l][15:8];
                    for (int b = 0; b < K_BYTES; ++b) begin
                        cw_w[b + 2] = lane_rx_data_w[g_l][b];
                    end
                end else if (fec_mode == UCIE_FEC_FULL) begin
                    cw_w[0] = parity_in[g_l][7:0];
                    cw_w[1] = parity_in[g_l][15:8];
                    cw_w[2] = parity_in[g_l][23:16];
                    cw_w[3] = parity_in[g_l][31:24];
                    for (int b = 0; b < K_BYTES; ++b) begin
                        cw_w[b + 4] = lane_rx_data_w[g_l][b];
                    end
                end else begin
                    for (int b = 0; b < K_BYTES; ++b) begin
                        cw_w[b] = lane_rx_data_w[g_l][b];
                    end
                end
            end

            // Compute syndromes S0..S3 at alpha^0, alpha^1, alpha^2, alpha^3
            always_comb begin
                if (fec_mode == UCIE_FEC_LITE) begin
                    s0_w = eval_syndrome(cw_w, N_T1_BYTES, 8'h01);
                    s1_w = eval_syndrome(cw_w, N_T1_BYTES, 8'h02);
                    s2_w = 8'h00;
                    s3_w = 8'h00;
                    syn_nz_w = (s0_w != 8'h00) || (s1_w != 8'h00);
                end else if (fec_mode == UCIE_FEC_FULL) begin
                    s0_w = eval_syndrome(cw_w, N_T2_BYTES, 8'h01);
                    s1_w = eval_syndrome(cw_w, N_T2_BYTES, 8'h02);
                    s2_w = eval_syndrome(cw_w, N_T2_BYTES, 8'h04);
                    s3_w = eval_syndrome(cw_w, N_T2_BYTES, 8'h08);
                    syn_nz_w = (s0_w != 8'h00) || (s1_w != 8'h00) ||
                               (s2_w != 8'h00) || (s3_w != 8'h00);
                end else begin
                    s0_w     = 8'h00;
                    s1_w     = 8'h00;
                    s2_w     = 8'h00;
                    s3_w     = 8'h00;
                    syn_nz_w = 1'b0;
                end
            end

            // Closed-form 1-error & 2-error PGZ locator + Chien search + Forney solver
            always_comb begin
                logic [7:0] x_cand;
                logic [7:0] a_inv;
                logic [7:0] a_inv2;
                logic [7:0] chien_val;
                logic [7:0] x1_sq, x2_sq, x1_cu, x2_cu;
                logic [7:0] chk_s2, chk_s3;
                logic [7:0] denom;
                logic [7:0] f_e1, f_e2, pow_chk;
                logic       pos1_found;
                int         eff_len;

                det_w         = 8'h00;
                num1_w        = 8'h00;
                num2_w        = 8'h00;
                lam1_w        = 8'h00;
                lam2_w        = 8'h00;
                x1_loc_w      = 8'h00;
                x2_loc_w      = 8'h00;
                pos1_w        = 5'd0;
                pos2_w        = 5'd0;
                e1_mag_w      = 8'h00;
                e2_mag_w      = 8'h00;
                single_ok_w   = 1'b0;
                double_ok_w   = 1'b0;
                roots_found_w = 2'd0;
                pos1_found    = 1'b0;
                x_cand        = 8'h00;
                a_inv         = 8'h00;
                a_inv2        = 8'h00;
                chien_val     = 8'h00;
                x1_sq         = 8'h00;
                x2_sq         = 8'h00;
                x1_cu         = 8'h00;
                x2_cu         = 8'h00;
                chk_s2        = 8'h00;
                chk_s3        = 8'h00;
                denom         = 8'h00;
                f_e1          = 8'h00;
                f_e2          = 8'h00;
                pow_chk       = 8'h00;
                eff_len       = (fec_mode == UCIE_FEC_LITE) ? N_T1_BYTES : N_T2_BYTES;

                cw_fixed_w       = cw_w;
                lane_det_w[g_l]  = syn_nz_w;
                lane_corr_w[g_l] = 1'b0;
                lane_uncorr_w[g_l] = 1'b0;
                lane_sym_cnt_w[g_l] = 2'd0;

                if (syn_nz_w) begin
                    if (fec_mode == UCIE_FEC_LITE) begin
                        // 1-symbol error solver for t=1
                        if ((s0_w != 8'h00) && (s1_w != 8'h00)) begin
                            x_cand = gf256_div(s1_w, s0_w);
                            for (int j = 0; j < N_T1_BYTES; ++j) begin
                                if (x_cand == ALPHA_POW[j]) begin
                                    single_ok_w = 1'b1;
                                    pos1_w      = 5'(j);
                                    e1_mag_w    = s0_w;
                                end
                            end
                        end
                        if (single_ok_w) begin
                            cw_fixed_w[pos1_w]   = cw_w[pos1_w] ^ e1_mag_w;
                            lane_corr_w[g_l]     = 1'b1;
                            lane_sym_cnt_w[g_l]  = 2'd1;
                        end else begin
                            lane_uncorr_w[g_l] = 1'b1;
                        end
                    end else if (fec_mode == UCIE_FEC_FULL) begin
                        det_w = gf256_mul(s0_w, s2_w) ^ gf256_sq(s1_w);
                        if (det_w == 8'h00) begin
                            // Candidate 1-error case when det == 0
                            if ((s0_w != 8'h00) && (s1_w != 8'h00) &&
                                (s2_w != 8'h00) && (s3_w != 8'h00) &&
                                ((gf256_mul(s1_w, s3_w) ^ gf256_sq(s2_w)) == 8'h00)) begin
                                x_cand = gf256_div(s1_w, s0_w);
                                for (int j = 0; j < N_T2_BYTES; ++j) begin
                                    if (x_cand == ALPHA_POW[j]) begin
                                        single_ok_w = 1'b1;
                                        pos1_w      = 5'(j);
                                        e1_mag_w    = s0_w;
                                    end
                                end
                            end
                            if (single_ok_w) begin
                                cw_fixed_w[pos1_w]   = cw_w[pos1_w] ^ e1_mag_w;
                                lane_corr_w[g_l]     = 1'b1;
                                lane_sym_cnt_w[g_l]  = 2'd1;
                            end else begin
                                lane_uncorr_w[g_l] = 1'b1;
                            end
                        end else begin
                            // 2-error PGZ linear system solver
                            num1_w = gf256_mul(s0_w, s3_w) ^ gf256_mul(s1_w, s2_w);
                            num2_w = gf256_mul(s1_w, s3_w) ^ gf256_sq(s2_w);
                            lam1_w = gf256_div(num1_w, det_w);
                            lam2_w = gf256_div(num2_w, det_w);

                            if (lam2_w != 8'h00) begin
                                // Chien search across all valid codeword positions 0..eff_len-1
                                for (int j = 0; j < N_T2_BYTES; ++j) begin
                                    if (j < eff_len) begin
                                        a_inv     = ALPHA_INV_POW[j];
                                        a_inv2    = gf256_sq(a_inv);
                                        chien_val = 8'h01 ^ gf256_mul(lam1_w, a_inv) ^ gf256_mul(lam2_w, a_inv2);
                                        if (chien_val == 8'h00) begin
                                            if (!pos1_found) begin
                                                pos1_found    = 1'b1;
                                                pos1_w        = 5'(j);
                                                x1_loc_w      = ALPHA_POW[j];
                                                roots_found_w = 2'd1;
                                            end else if (roots_found_w == 2'd1) begin
                                                pos2_w        = 5'(j);
                                                x2_loc_w      = ALPHA_POW[j];
                                                roots_found_w = 2'd2;
                                            end else begin
                                                roots_found_w = 2'd3;
                                            end
                                        end
                                    end
                                end

                                if (roots_found_w == 2'd2) begin
                                    denom    = x1_loc_w ^ x2_loc_w;
                                    e2_mag_w = gf256_div(s1_w ^ gf256_mul(s0_w, x1_loc_w), denom);
                                    e1_mag_w = s0_w ^ e2_mag_w;
                                    f_e1     = forney_eval_t2(s0_w, s1_w, lam1_w, ALPHA_INV_POW[pos1_w]);
                                    f_e2     = forney_eval_t2(s0_w, s1_w, lam1_w, ALPHA_INV_POW[pos2_w]);
                                    pow_chk  = gf256_pow(x1_loc_w, 8'd2);
                                    // Algebraic verification against S2, S3, and Forney evaluator
                                    x1_sq  = gf256_sq(x1_loc_w);
                                    x2_sq  = gf256_sq(x2_loc_w);
                                    x1_cu  = gf256_mul(x1_sq, x1_loc_w);
                                    x2_cu  = gf256_mul(x2_sq, x2_loc_w);
                                    chk_s2 = gf256_mul(e1_mag_w, x1_sq) ^ gf256_mul(e2_mag_w, x2_sq);
                                    chk_s3 = gf256_mul(e1_mag_w, x1_cu) ^ gf256_mul(e2_mag_w, x2_cu);
                                    if ((e1_mag_w != 8'h00) && (e2_mag_w != 8'h00) &&
                                        (e1_mag_w == f_e1) && (e2_mag_w == f_e2) &&
                                        (pow_chk == x1_sq) &&
                                        (chk_s2 == s2_w) && (chk_s3 == s3_w)) begin
                                        double_ok_w = 1'b1;
                                    end
                                end
                            end

                            if (double_ok_w) begin
                                cw_fixed_w[pos1_w]   = cw_w[pos1_w] ^ e1_mag_w;
                                cw_fixed_w[pos2_w]   = cw_w[pos2_w] ^ e2_mag_w;
                                lane_corr_w[g_l]     = 1'b1;
                                lane_sym_cnt_w[g_l]  = 2'd2;
                            end else begin
                                lane_uncorr_w[g_l] = 1'b1;
                            end
                        end
                    end
                end
            end

            assign lane_pos1_w[g_l] = pos1_w;
            assign lane_pos2_w[g_l] = pos2_w;

            // Extract corrected data and parity bytes back out
            always_comb begin
                lane_corr_parity_w[g_l] = 32'h0000_0000;
                if (fec_mode == UCIE_FEC_LITE) begin
                    lane_corr_parity_w[g_l] = {16'h0000, cw_fixed_w[1], cw_fixed_w[0]};
                    for (int b = 0; b < K_BYTES; ++b) begin
                        lane_corr_data_w[g_l][b] = cw_fixed_w[b + 2];
                    end
                end else if (fec_mode == UCIE_FEC_FULL) begin
                    lane_corr_parity_w[g_l] = {cw_fixed_w[3], cw_fixed_w[2], cw_fixed_w[1], cw_fixed_w[0]};
                    for (int b = 0; b < K_BYTES; ++b) begin
                        lane_corr_data_w[g_l][b] = cw_fixed_w[b + 4];
                    end
                end else begin
                    for (int b = 0; b < K_BYTES; ++b) begin
                        lane_corr_data_w[g_l][b] = cw_fixed_w[b];
                    end
                end
            end
        end
    endgenerate

    // Re-interleave corrected bytes into 512-bit sub-flit
    always_comb begin
        for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
            for (int b = 0; b < K_BYTES; ++b) begin
                comb_data_out_w[(b * NUM_INTERLEAVE + l) * 8 +: 8] = lane_corr_data_w[l][b];
            end
        end
    end

    // Independent post-correction syndrome re-verification on all 4 interleaved lanes
    logic [NUM_INTERLEAVE-1:0] post_corr_zero_w;
    logic [NUM_INTERLEAVE-1:0] lane_single_corr_w;
    logic [NUM_INTERLEAVE-1:0] lane_double_corr_w;

    genvar g_chk;
    generate
        for (g_chk = 0; g_chk < NUM_INTERLEAVE; ++g_chk) begin : g_post_chk
            logic [N_T2_BYTES-1:0][7:0] chk_cw_w;
            logic [7:0]                 chk_s0_w, chk_s1_w, chk_s2_w, chk_s3_w;

            always_comb begin
                chk_cw_w = '0;
                if (fec_mode == UCIE_FEC_LITE) begin
                    chk_cw_w[0] = lane_corr_parity_w[g_chk][7:0];
                    chk_cw_w[1] = lane_corr_parity_w[g_chk][15:8];
                    for (int b = 0; b < K_BYTES; ++b) begin
                        chk_cw_w[b + 2] = lane_corr_data_w[g_chk][b];
                    end
                    chk_s0_w = eval_syndrome(chk_cw_w, N_T1_BYTES, 8'h01);
                    chk_s1_w = eval_syndrome(chk_cw_w, N_T1_BYTES, 8'h02);
                    chk_s2_w = 8'h00;
                    chk_s3_w = 8'h00;
                end else if (fec_mode == UCIE_FEC_FULL) begin
                    chk_cw_w[0] = lane_corr_parity_w[g_chk][7:0];
                    chk_cw_w[1] = lane_corr_parity_w[g_chk][15:8];
                    chk_cw_w[2] = lane_corr_parity_w[g_chk][23:16];
                    chk_cw_w[3] = lane_corr_parity_w[g_chk][31:24];
                    for (int b = 0; b < K_BYTES; ++b) begin
                        chk_cw_w[b + 4] = lane_corr_data_w[g_chk][b];
                    end
                    chk_s0_w = eval_syndrome(chk_cw_w, N_T2_BYTES, 8'h01);
                    chk_s1_w = eval_syndrome(chk_cw_w, N_T2_BYTES, 8'h02);
                    chk_s2_w = eval_syndrome(chk_cw_w, N_T2_BYTES, 8'h04);
                    chk_s3_w = eval_syndrome(chk_cw_w, N_T2_BYTES, 8'h08);
                end else begin
                    chk_s0_w = 8'h00;
                    chk_s1_w = 8'h00;
                    chk_s2_w = 8'h00;
                    chk_s3_w = 8'h00;
                end
                post_corr_zero_w[g_chk] = (chk_s0_w == 8'h00) && (chk_s1_w == 8'h00) &&
                                          (chk_s2_w == 8'h00) && (chk_s3_w == 8'h00);
                lane_single_corr_w[g_chk] = lane_corr_w[g_chk] && (lane_sym_cnt_w[g_chk] == 2'd1);
                lane_double_corr_w[g_chk] = lane_corr_w[g_chk] && (lane_sym_cnt_w[g_chk] == 2'd2);
            end
        end
    endgenerate

    logic       any_corr_w;
    logic       any_uncorr_w;
    logic [3:0] total_corr_syms_w;
    logic [NUM_INTERLEAVE-1:0] eff_lane_uncorr_w;

    // A corrected codeword must satisfy post-correction zero-syndrome; otherwise flag uncorrectable
    always_comb begin
        for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
            eff_lane_uncorr_w[l] = lane_uncorr_w[l] || (lane_corr_w[l] && !post_corr_zero_w[l]);
        end
    end

    assign any_corr_w   = |lane_corr_w;
    assign any_uncorr_w = |eff_lane_uncorr_w;
    assign total_corr_syms_w = {2'b00, lane_sym_cnt_w[0]} +
                               {2'b00, lane_sym_cnt_w[1]} +
                               {2'b00, lane_sym_cnt_w[2]} +
                               {2'b00, lane_sym_cnt_w[3]};

    logic [31:0]                     dec_cnt_q;
    logic [31:0]                     corr_sym_q;
    logic [31:0]                     corr_flit_q;
    logic [31:0]                     uncorr_flit_q;
    logic [31:0]                     data_sym_err_cnt_q;
    logic [31:0]                     parity_sym_err_cnt_q;
    logic [NUM_INTERLEAVE-1:0][31:0] lane_single_cnt_q;
    logic [NUM_INTERLEAVE-1:0][31:0] lane_double_cnt_q;
    logic [NUM_INTERLEAVE-1:0][31:0] lane_uncorr_cnt_q;
    logic [NUM_INTERLEAVE-1:0]       lane_parity_only_err_w;
    logic [3:0]                      cur_data_errs_w;
    logic [3:0]                      cur_par_errs_w;
    logic                            fec_upgrade_hint_q;

    // Classify whether corrected symbol errors occurred in parity positions (0..1 or 0..3) or data positions
    always_comb begin
        logic [4:0] p_limit;
        p_limit         = (fec_mode == UCIE_FEC_LITE) ? 5'd2 : 5'd4;
        cur_data_errs_w = 4'd0;
        cur_par_errs_w  = 4'd0;
        for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
            lane_parity_only_err_w[l] = 1'b0;
            if (lane_corr_w[l] && !eff_lane_uncorr_w[l]) begin
                lane_parity_only_err_w[l] = 1'b1;
                if (lane_sym_cnt_w[l] >= 2'd1) begin
                    if (lane_pos1_w[l] < p_limit) begin
                        cur_par_errs_w = cur_par_errs_w + 4'd1;
                    end else begin
                        cur_data_errs_w           = cur_data_errs_w + 4'd1;
                        lane_parity_only_err_w[l] = 1'b0;
                    end
                end
                if (lane_sym_cnt_w[l] == 2'd2) begin
                    if (lane_pos2_w[l] < p_limit) begin
                        cur_par_errs_w = cur_par_errs_w + 4'd1;
                    end else begin
                        cur_data_errs_w           = cur_data_errs_w + 4'd1;
                        lane_parity_only_err_w[l] = 1'b0;
                    end
                end
            end
        end
    end

    generate
        if (PIPE_STAGE) begin : g_pipe
            logic                            valid_q;
            logic [SUBFLIT_BITS-1:0]         data_q;
            logic [NUM_INTERLEAVE-1:0][31:0] parity_q;
            logic [NUM_INTERLEAVE-1:0]       det_q;
            logic [NUM_INTERLEAVE-1:0]       corr_q;
            logic [NUM_INTERLEAVE-1:0]       uncorr_q;

            assign in_ready           = !valid_q || out_ready;
            assign out_valid          = valid_q;
            assign data_out           = data_q;
            assign parity_corr_out    = parity_q;
            assign lane_err_detected  = det_q;
            assign lane_err_corrected = corr_q;
            assign lane_uncorrectable = uncorr_q;
            assign uncorr_alert_out   = valid_q && (|uncorr_q);

            always_ff @(posedge clk) begin
                if (reset) begin
                    valid_q       <= 1'b0;
                    data_q        <= '0;
                    parity_q      <= '0;
                    det_q         <= '0;
                    corr_q        <= '0;
                    uncorr_q      <= '0;
                    dec_cnt_q            <= 32'd0;
                    corr_sym_q           <= 32'd0;
                    corr_flit_q          <= 32'd0;
                    uncorr_flit_q        <= 32'd0;
                    data_sym_err_cnt_q   <= 32'd0;
                    parity_sym_err_cnt_q <= 32'd0;
                    fec_upgrade_hint_q   <= 1'b0;
                    for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
                        lane_single_cnt_q[l] <= 32'd0;
                        lane_double_cnt_q[l] <= 32'd0;
                        lane_uncorr_cnt_q[l] <= 32'd0;
                    end
                end else begin
                    if (in_valid && in_ready) begin
                        valid_q              <= 1'b1;
                        data_q               <= comb_data_out_w;
                        parity_q             <= lane_corr_parity_w;
                        det_q                <= lane_det_w;
                        corr_q               <= lane_corr_w & ~eff_lane_uncorr_w;
                        uncorr_q             <= eff_lane_uncorr_w;
                        dec_cnt_q            <= dec_cnt_q + 32'd1;
                        corr_sym_q           <= corr_sym_q + {28'd0, total_corr_syms_w};
                        data_sym_err_cnt_q   <= data_sym_err_cnt_q + {28'd0, cur_data_errs_w};
                        parity_sym_err_cnt_q <= parity_sym_err_cnt_q + {28'd0, cur_par_errs_w};
                        if (any_corr_w && !any_uncorr_w) begin
                            corr_flit_q <= corr_flit_q + 32'd1;
                        end
                        if (any_uncorr_w) begin
                            uncorr_flit_q      <= uncorr_flit_q + 32'd1;
                            fec_upgrade_hint_q <= 1'b1;
                        end
                        for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
                            if (lane_single_corr_w[l] && !eff_lane_uncorr_w[l]) begin
                                lane_single_cnt_q[l] <= lane_single_cnt_q[l] + 32'd1;
                            end
                            if (lane_double_corr_w[l] && !eff_lane_uncorr_w[l]) begin
                                lane_double_cnt_q[l] <= lane_double_cnt_q[l] + 32'd1;
                            end
                            if (eff_lane_uncorr_w[l]) begin
                                lane_uncorr_cnt_q[l] <= lane_uncorr_cnt_q[l] + 32'd1;
                            end
                        end
                    end else if (out_ready) begin
                        valid_q <= 1'b0;
                    end
                end
            end
        end else begin : g_comb
            assign in_ready           = out_ready;
            assign out_valid          = in_valid;
            assign data_out           = comb_data_out_w;
            assign parity_corr_out    = lane_corr_parity_w;
            assign lane_err_detected  = lane_det_w;
            assign lane_err_corrected = lane_corr_w & ~eff_lane_uncorr_w;
            assign lane_uncorrectable = eff_lane_uncorr_w;
            assign uncorr_alert_out   = in_valid && any_uncorr_w;

            always_ff @(posedge clk) begin
                if (reset) begin
                    dec_cnt_q            <= 32'd0;
                    corr_sym_q           <= 32'd0;
                    corr_flit_q          <= 32'd0;
                    uncorr_flit_q        <= 32'd0;
                    data_sym_err_cnt_q   <= 32'd0;
                    parity_sym_err_cnt_q <= 32'd0;
                    fec_upgrade_hint_q   <= 1'b0;
                    for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
                        lane_single_cnt_q[l] <= 32'd0;
                        lane_double_cnt_q[l] <= 32'd0;
                        lane_uncorr_cnt_q[l] <= 32'd0;
                    end
                end else if (in_valid && in_ready) begin
                    dec_cnt_q            <= dec_cnt_q + 32'd1;
                    corr_sym_q           <= corr_sym_q + {28'd0, total_corr_syms_w};
                    data_sym_err_cnt_q   <= data_sym_err_cnt_q + {28'd0, cur_data_errs_w};
                    parity_sym_err_cnt_q <= parity_sym_err_cnt_q + {28'd0, cur_par_errs_w};
                    if (any_corr_w && !any_uncorr_w) begin
                        corr_flit_q <= corr_flit_q + 32'd1;
                    end
                    if (any_uncorr_w) begin
                        uncorr_flit_q      <= uncorr_flit_q + 32'd1;
                        fec_upgrade_hint_q <= 1'b1;
                    end
                    for (int l = 0; l < NUM_INTERLEAVE; ++l) begin
                        if (lane_single_corr_w[l] && !eff_lane_uncorr_w[l]) begin
                            lane_single_cnt_q[l] <= lane_single_cnt_q[l] + 32'd1;
                        end
                        if (lane_double_corr_w[l] && !eff_lane_uncorr_w[l]) begin
                            lane_double_cnt_q[l] <= lane_double_cnt_q[l] + 32'd1;
                        end
                        if (eff_lane_uncorr_w[l]) begin
                            lane_uncorr_cnt_q[l] <= lane_uncorr_cnt_q[l] + 32'd1;
                        end
                    end
                end
            end
        end
    endgenerate

    `UNUSED_VAR (lane_single_cnt_q)
    `UNUSED_VAR (lane_double_cnt_q)
    `UNUSED_VAR (lane_uncorr_cnt_q)
    `UNUSED_VAR (data_sym_err_cnt_q)
    `UNUSED_VAR (parity_sym_err_cnt_q)
    `UNUSED_VAR (lane_parity_only_err_w)
    `UNUSED_VAR (fec_upgrade_hint_q)

    assign decoded_cnt_out     = dec_cnt_q;
    assign corr_symbol_cnt_out = corr_sym_q;
    assign corr_flit_cnt_out   = corr_flit_q;
    assign uncorr_flit_cnt_out = uncorr_flit_q;

endmodule
