// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_tcu_v2_fp8_fedp_align #(
    parameter int   LANES           = 8,
    parameter int   KULISCH_MIN_EXP = -320,
    parameter int   KULISCH_W       = 640,
    parameter logic OUT_REG         = 1'b0
) (
    input  logic                            clk,
    input  logic                            reset,
    input  logic                            enable,
    input  logic                            valid_in,
    input  logic [LANES-1:0][21:0]          prod_sig22_in,
    input  logic [LANES-1:0][10:0]          prod_exp_s11_in,
    input  logic [LANES-1:0]                prod_sign_in,
    input  logic [LANES-1:0]                prod_zero_in,
    input  logic [LANES-1:0]                prod_inf_in,
    input  logic [LANES-1:0]                prod_nan_in,
    input  logic [31:0]                     c_fp32_in,
    input  logic                            accum_en,
    output logic                            valid_out,
    output logic [KULISCH_W-1:0]            lane_csa_sum_out,
    output logic [KULISCH_W-1:0]            lane_csa_carry_out,
    output logic                            lanes_active_out,
    output logic                            c_is_zero_out,
    output logic                            c_is_neg_zero_out,
    output logic                            c_is_inf_out,
    output logic                            c_is_nan_out,
    output logic                            c_is_snan_out,
    output logic                            c_sign_out,
    output logic signed [10:0]              c_exp_s11_out,
    output logic [23:0]                     c_norm_sig24_out,
    output logic                            c_active_out
);
    // -------------------------------------------------------------------------
    // Helper: Binary-Tree Leading-Zero Counter (24-bit for FP32 C subnormal)
    // -------------------------------------------------------------------------
    function automatic logic [4:0] clz24(
        input logic [23:0] vec_in
    );
        logic [23:0] v;
        logic [4:0]  cnt;
        logic [15:0] hi16;
        logic [7:0]  hi8;
        logic [3:0]  hi4;
        logic        hi2_msb;
        begin
            v   = vec_in;
            cnt = 5'd0;
            if (v[23:8] == 16'd0) begin
                cnt[4] = 1'b1;
                hi16   = {v[7:0], 8'd0};
            end else begin
                cnt[4] = 1'b0;
                hi16   = v[23:8];
            end
            if (hi16[15:8] == 8'd0) begin
                cnt[3] = 1'b1;
                hi8    = hi16[7:0];
            end else begin
                cnt[3] = 1'b0;
                hi8    = hi16[15:8];
            end
            if (hi8[7:4] == 4'd0) begin
                cnt[2] = 1'b1;
                hi4    = hi8[3:0];
            end else begin
                cnt[2] = 1'b0;
                hi4    = hi8[7:4];
            end
            if (hi4[3:2] == 2'd0) begin
                cnt[1]  = 1'b1;
                hi2_msb = hi4[1] | (hi4[0] & 1'b0);
            end else begin
                cnt[1]  = 1'b0;
                hi2_msb = hi4[3];
            end
            cnt[0] = ~hi2_msb;
            return cnt;
        end
    endfunction

    // -------------------------------------------------------------------------
    // Helpers: Wide Carry-Save Compressors (3:2 and 4:2)
    // -------------------------------------------------------------------------
    function automatic void csa_3to2_k(
        input  logic [KULISCH_W-1:0] x_in,
        input  logic [KULISCH_W-1:0] y_in,
        input  logic [KULISCH_W-1:0] z_in,
        output logic [KULISCH_W-1:0] sum_out,
        output logic [KULISCH_W-1:0] carry_out
    );
        logic [KULISCH_W-1:0] s_int;
        logic [KULISCH_W-2:0] c_int;
        begin
            s_int     = x_in ^ y_in ^ z_in;
            c_int     = (x_in[KULISCH_W-2:0] & y_in[KULISCH_W-2:0]) |
                        ((x_in[KULISCH_W-2:0] ^ y_in[KULISCH_W-2:0]) & z_in[KULISCH_W-2:0]);
            sum_out   = s_int;
            carry_out = {c_int, 1'b0};
        end
    endfunction

    function automatic void csa_4to2_k(
        input  logic [KULISCH_W-1:0] x_in,
        input  logic [KULISCH_W-1:0] y_in,
        input  logic [KULISCH_W-1:0] z_in,
        input  logic [KULISCH_W-1:0] d_in,
        output logic [KULISCH_W-1:0] sum_out,
        output logic [KULISCH_W-1:0] carry_out
    );
        logic [KULISCH_W-1:0] s1_int;
        logic [KULISCH_W-2:0] cout_int;
        logic [KULISCH_W-1:0] cin_vec;
        logic [KULISCH_W-1:0] sum_int;
        logic [KULISCH_W-2:0] carry_int;
        begin
            s1_int    = x_in ^ y_in ^ z_in;
            cout_int  = (x_in[KULISCH_W-2:0] & y_in[KULISCH_W-2:0]) |
                        (y_in[KULISCH_W-2:0] & z_in[KULISCH_W-2:0]) |
                        (x_in[KULISCH_W-2:0] & z_in[KULISCH_W-2:0]);
            cin_vec   = {cout_int, 1'b0};
            sum_int   = s1_int ^ d_in ^ cin_vec;
            carry_int = (s1_int[KULISCH_W-2:0] & d_in[KULISCH_W-2:0]) |
                        (d_in[KULISCH_W-2:0] & cin_vec[KULISCH_W-2:0]) |
                        (s1_int[KULISCH_W-2:0] & cin_vec[KULISCH_W-2:0]);
            sum_out   = sum_int;
            carry_out = {carry_int, 1'b0};
        end
    endfunction

    // -------------------------------------------------------------------------
    // Unpack FP32 Accumulator Input C with Subnormal Normalization
    // -------------------------------------------------------------------------
    logic        c_raw_sign;
    logic [7:0]  c_raw_exp;
    logic [22:0] c_raw_man;
    logic        c_exp_zero;
    logic        c_exp_max;
    logic        c_man_zero;
    logic        c_is_zero_raw;
    logic        c_is_subnorm_raw;
    logic        c_is_inf_raw;
    logic        c_is_nan_raw;
    logic        c_is_snan_raw;

    logic        comb_c_is_zero;
    logic        comb_c_is_neg_zero;
    logic        comb_c_is_inf;
    logic        comb_c_is_nan;
    logic        comb_c_is_snan;
    logic        comb_c_sign;

    logic [4:0]         c_sub_lzc;
    logic [23:0]        c_sub_sig24;
    logic [23:0]        c_norm_sig24;
    logic signed [10:0] c_exp_s11;
    logic               c_active;

    assign c_raw_sign = c_fp32_in[31];
    assign c_raw_exp  = c_fp32_in[30:23];
    assign c_raw_man  = c_fp32_in[22:0];

    assign c_exp_zero = (c_raw_exp == 8'h00);
    assign c_exp_max  = (c_raw_exp == 8'hFF);
    assign c_man_zero = (c_raw_man == 23'd0);

    assign c_is_zero_raw    = c_exp_zero && c_man_zero;
    assign c_is_subnorm_raw = c_exp_zero && !c_man_zero;
    assign c_is_inf_raw     = c_exp_max  && c_man_zero;
    assign c_is_nan_raw     = c_exp_max  && !c_man_zero;
    assign c_is_snan_raw    = c_is_nan_raw && !c_raw_man[22];

    assign comb_c_is_zero     = accum_en ? c_is_zero_raw : 1'b1;
    assign comb_c_is_neg_zero = accum_en && c_is_zero_raw && c_raw_sign;
    assign comb_c_is_inf      = accum_en && c_is_inf_raw;
    assign comb_c_is_nan      = accum_en && c_is_nan_raw;
    assign comb_c_is_snan     = accum_en && c_is_snan_raw;
    assign comb_c_sign        = accum_en ? c_raw_sign : 1'b0;

    always_comb begin
        c_sub_lzc   = clz24({c_raw_man, 1'b0});
        c_sub_sig24 = {c_raw_man, 1'b0} << c_sub_lzc;
        if (!accum_en || c_is_zero_raw || c_is_inf_raw || c_is_nan_raw) begin
            c_norm_sig24 = 24'd0;
            c_exp_s11    = 11'sd0;
            c_active     = 1'b0;
        end else if (c_is_subnorm_raw) begin
            c_norm_sig24 = c_sub_sig24;
            c_exp_s11    = -11'sd126 - $signed({6'd0, c_sub_lzc}) - 11'sd1;
            c_active     = 1'b1;
        end else begin
            c_norm_sig24 = {1'b1, c_raw_man};
            c_exp_s11    = $signed({3'd0, c_raw_exp}) - 11'sd127;
            c_active     = 1'b1;
        end
    end

    // -------------------------------------------------------------------------
    // Exact Fixed-Point Kulisch Alignment of All Finite Product Lanes
    // Bit 0 corresponds to 2^KULISCH_MIN_EXP; prod_sig22[0] has weight 2^(exp - 21).
    // -------------------------------------------------------------------------
    logic [LANES-1:0]                lane_finite_nz;
    logic [LANES-1:0][KULISCH_W-1:0] lane_kulisch_tc;

    for (genvar i = 0; i < LANES; ++i) begin : g_kulisch_align
        logic signed [10:0]   lsb_pos_s;
        logic [KULISCH_W-1:0] mag_vec;
        logic [KULISCH_W-1:0] tc_vec;

        assign lane_finite_nz[i] = !prod_zero_in[i] && !prod_inf_in[i] && !prod_nan_in[i];
        assign lsb_pos_s         = $signed(prod_exp_s11_in[i]) - 11'sd21 - $signed(11'(KULISCH_MIN_EXP));

        always_comb begin
            logic signed [10:0] rsh_s;
            rsh_s   = 11'sd0;
            mag_vec = {KULISCH_W{1'b0}};
            if (lane_finite_nz[i]) begin
                if ((lsb_pos_s >= 11'sd0) && (lsb_pos_s < $signed(11'(KULISCH_W - 22)))) begin
                    mag_vec = {{(KULISCH_W - 22){1'b0}}, prod_sig22_in[i]} << lsb_pos_s[9:0];
                end else if (lsb_pos_s < 11'sd0) begin
                    rsh_s = -lsb_pos_s;
                    if (rsh_s < 11'sd22) begin
                        mag_vec = {{(KULISCH_W - 22){1'b0}}, prod_sig22_in[i]} >> rsh_s[4:0];
                    end
                end
            end

            if (!lane_finite_nz[i]) begin
                tc_vec = {KULISCH_W{1'b0}};
            end else if (prod_sign_in[i]) begin
                tc_vec = (~mag_vec) + {{(KULISCH_W - 1){1'b0}}, 1'b1};
            end else begin
                tc_vec = mag_vec;
            end
        end

        `UNUSED_VAR (lsb_pos_s[10])
        assign lane_kulisch_tc[i] = tc_vec;
    end

    logic                 comb_lanes_active;
    logic [KULISCH_W-1:0] comb_lane_csa_sum;
    logic [KULISCH_W-1:0] comb_lane_csa_carry;

    assign comb_lanes_active = |lane_finite_nz;

    if (LANES == 8) begin : g_lane_csa_8
        logic [KULISCH_W-1:0] s1_a;
        logic [KULISCH_W-1:0] c1_a;
        logic [KULISCH_W-1:0] s1_b;
        logic [KULISCH_W-1:0] c1_b;

        always_comb begin
            csa_4to2_k(lane_kulisch_tc[0], lane_kulisch_tc[1], lane_kulisch_tc[2], lane_kulisch_tc[3], s1_a, c1_a);
            csa_4to2_k(lane_kulisch_tc[4], lane_kulisch_tc[5], lane_kulisch_tc[6], lane_kulisch_tc[7], s1_b, c1_b);
            csa_4to2_k(s1_a, c1_a, s1_b, c1_b, comb_lane_csa_sum, comb_lane_csa_carry);
        end
    end else begin : g_lane_csa_gen
        logic [LANES-1:0][KULISCH_W-1:0] l_s;
        logic [LANES-1:0][KULISCH_W-1:0] l_c;
        assign l_s[0] = lane_kulisch_tc[0];
        assign l_c[0] = {KULISCH_W{1'b0}};
        for (genvar lt = 1; lt < LANES; ++lt) begin : g_lt_step
            always_comb begin
                csa_3to2_k(l_s[lt-1], l_c[lt-1], lane_kulisch_tc[lt], l_s[lt], l_c[lt]);
            end
        end
        assign comb_lane_csa_sum   = l_s[LANES-1];
        assign comb_lane_csa_carry = l_c[LANES-1];
    end

    // -------------------------------------------------------------------------
    // Optional Registered Output Stage
    // -------------------------------------------------------------------------
    if (OUT_REG) begin : g_out_reg
        logic                 valid_r;
        logic [KULISCH_W-1:0] lane_csa_sum_r;
        logic [KULISCH_W-1:0] lane_csa_carry_r;
        logic                 lanes_active_r;
        logic                 c_is_zero_r;
        logic                 c_is_neg_zero_r;
        logic                 c_is_inf_r;
        logic                 c_is_nan_r;
        logic                 c_is_snan_r;
        logic                 c_sign_r;
        logic signed [10:0]   c_exp_s11_r;
        logic [23:0]          c_norm_sig24_r;
        logic                 c_active_r;

        always_ff @(posedge clk) begin
            if (reset) begin
                valid_r          <= 1'b0;
                lane_csa_sum_r   <= '0;
                lane_csa_carry_r <= '0;
                lanes_active_r   <= 1'b0;
                c_is_zero_r      <= 1'b1;
                c_is_neg_zero_r  <= 1'b0;
                c_is_inf_r       <= 1'b0;
                c_is_nan_r       <= 1'b0;
                c_is_snan_r      <= 1'b0;
                c_sign_r         <= 1'b0;
                c_exp_s11_r      <= 11'sd0;
                c_norm_sig24_r   <= 24'd0;
                c_active_r       <= 1'b0;
            end else if (enable) begin
                valid_r          <= valid_in;
                lane_csa_sum_r   <= comb_lane_csa_sum;
                lane_csa_carry_r <= comb_lane_csa_carry;
                lanes_active_r   <= comb_lanes_active;
                c_is_zero_r      <= comb_c_is_zero;
                c_is_neg_zero_r  <= comb_c_is_neg_zero;
                c_is_inf_r       <= comb_c_is_inf;
                c_is_nan_r       <= comb_c_is_nan;
                c_is_snan_r      <= comb_c_is_snan;
                c_sign_r         <= comb_c_sign;
                c_exp_s11_r      <= c_exp_s11;
                c_norm_sig24_r   <= c_norm_sig24;
                c_active_r       <= c_active;
            end
        end

        assign valid_out          = valid_r;
        assign lane_csa_sum_out   = lane_csa_sum_r;
        assign lane_csa_carry_out = lane_csa_carry_r;
        assign lanes_active_out   = lanes_active_r;
        assign c_is_zero_out      = c_is_zero_r;
        assign c_is_neg_zero_out  = c_is_neg_zero_r;
        assign c_is_inf_out       = c_is_inf_r;
        assign c_is_nan_out       = c_is_nan_r;
        assign c_is_snan_out      = c_is_snan_r;
        assign c_sign_out         = c_sign_r;
        assign c_exp_s11_out      = c_exp_s11_r;
        assign c_norm_sig24_out   = c_norm_sig24_r;
        assign c_active_out       = c_active_r;
    end else begin : g_out_comb
        `UNUSED_VAR (clk)
        `UNUSED_VAR (reset)
        `UNUSED_VAR (enable)

        assign valid_out          = valid_in;
        assign lane_csa_sum_out   = comb_lane_csa_sum;
        assign lane_csa_carry_out = comb_lane_csa_carry;
        assign lanes_active_out   = comb_lanes_active;
        assign c_is_zero_out      = comb_c_is_zero;
        assign c_is_neg_zero_out  = comb_c_is_neg_zero;
        assign c_is_inf_out       = comb_c_is_inf;
        assign c_is_nan_out       = comb_c_is_nan;
        assign c_is_snan_out      = comb_c_is_snan;
        assign c_sign_out         = comb_c_sign;
        assign c_exp_s11_out      = c_exp_s11;
        assign c_norm_sig24_out   = c_norm_sig24;
        assign c_active_out       = c_active;
    end

endmodule
