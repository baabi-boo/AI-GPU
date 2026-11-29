// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_tcu_v2_fp8_csa_reduce #(
    parameter int   ACC_MAG_W       = 64,
    parameter int   ACC_SIGN_W      = 72,
    parameter int   KULISCH_MIN_EXP = -320,
    parameter int   KULISCH_W       = 640,
    parameter logic OUT_REG         = 1'b1
) (
    input  logic                        clk,
    input  logic                        reset,
    input  logic                        enable,
    input  logic                        valid_in,
    input  logic                        lanes_active_in,
    input  logic [KULISCH_W-1:0]        lane_csa_sum_in,
    input  logic [KULISCH_W-1:0]        lane_csa_carry_in,
    input  logic signed [10:0]          c_exp_s11_in,
    input  logic [23:0]                 c_norm_sig24_in,
    input  logic                        c_active_in,
    input  logic                        c_sign_in,
    output logic                        valid_out,
    output logic [ACC_SIGN_W-1:0]       sum_tc_out,
    output logic [ACC_SIGN_W-1:0]       abs_mag_out,
    output logic                        sum_sign_out,
    output logic                        sum_is_zero_out,
    output logic                        sticky_out,
    output logic                        sticky_pos_out,
    output logic                        sticky_neg_out,
    output logic signed [10:0]          eff_max_exp_s11_out,
    output logic [ACC_SIGN_W-1:0]       csa_sum_dbg_out,
    output logic [ACC_SIGN_W-1:0]       csa_carry_dbg_out
);
    localparam int HEADROOM_W = ACC_SIGN_W - ACC_MAG_W;
    localparam int NUM_CHUNKS = (KULISCH_W + 31) / 32;

    // -------------------------------------------------------------------------
    // Helpers: Wide 3:2 CSA & 32-bit MSB Index Binary Tree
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

    function automatic logic [4:0] msb32(
        input logic [31:0] v_in
    );
        logic [4:0]  idx;
        logic [15:0] hi16;
        logic [7:0]  hi8;
        logic [3:0]  hi4;
        begin
            idx = 5'd0;
            if (v_in[31:16] != 16'd0) begin
                idx[4] = 1'b1;
                hi16   = v_in[31:16];
            end else begin
                idx[4] = 1'b0;
                hi16   = v_in[15:0];
            end
            if (hi16[15:8] != 8'd0) begin
                idx[3] = 1'b1;
                hi8    = hi16[15:8];
            end else begin
                idx[3] = 1'b0;
                hi8    = hi16[7:0];
            end
            if (hi8[7:4] != 4'd0) begin
                idx[2] = 1'b1;
                hi4    = hi8[7:4];
            end else begin
                idx[2] = 1'b0;
                hi4    = hi8[3:0];
            end
            if (hi4[3:2] != 2'd0) begin
                idx[1] = 1'b1;
                idx[0] = hi4[3];
            end else begin
                idx[1] = 1'b0;
                idx[0] = hi4[1] | (hi4[0] & 1'b0);
            end
            return idx;
        end
    endfunction

    // -------------------------------------------------------------------------
    // Exact Kulisch Alignment of FP32 Accumulator C & Final 3-Input Sum
    // Bit 0 corresponds to 2^KULISCH_MIN_EXP; c_norm_sig24[0] has weight 2^(exp - 23).
    // -------------------------------------------------------------------------
    logic signed [10:0]   c_lsb_pos_s;
    logic [KULISCH_W-1:0] c_mag_vec;
    logic [KULISCH_W-1:0] c_tc_vec;
    logic [KULISCH_W-1:0] final_csa_s;
    logic [KULISCH_W-1:0] final_csa_c;
    logic [KULISCH_W-1:0] exact_sum;
    logic                 exact_is_zero;
    logic                 exact_sign;
    logic [KULISCH_W-1:0] exact_mag;

    assign c_lsb_pos_s = $signed(c_exp_s11_in) - 11'sd23 - $signed(11'(KULISCH_MIN_EXP));

    always_comb begin
        logic signed [10:0] c_rsh_s;
        c_rsh_s   = 11'sd0;
        c_mag_vec = {KULISCH_W{1'b0}};
        if (c_active_in) begin
            if ((c_lsb_pos_s >= 11'sd0) && (c_lsb_pos_s < $signed(11'(KULISCH_W - 24)))) begin
                c_mag_vec = {{(KULISCH_W - 24){1'b0}}, c_norm_sig24_in} << c_lsb_pos_s[9:0];
            end else if (c_lsb_pos_s < 11'sd0) begin
                c_rsh_s = -c_lsb_pos_s;
                if (c_rsh_s < 11'sd24) begin
                    c_mag_vec = {{(KULISCH_W - 24){1'b0}}, c_norm_sig24_in} >> c_rsh_s[4:0];
                end
            end
        end

        if (!c_active_in) begin
            c_tc_vec = {KULISCH_W{1'b0}};
        end else if (c_sign_in) begin
            c_tc_vec = (~c_mag_vec) + {{(KULISCH_W - 1){1'b0}}, 1'b1};
        end else begin
            c_tc_vec = c_mag_vec;
        end

        csa_3to2_k(lane_csa_sum_in, lane_csa_carry_in, c_tc_vec, final_csa_s, final_csa_c);
        exact_sum     = final_csa_s + final_csa_c;
        exact_is_zero = (!lanes_active_in && !c_active_in) || (exact_sum == {KULISCH_W{1'b0}});
        exact_sign    = exact_is_zero ? 1'b0 : exact_sum[KULISCH_W-1];
        exact_mag     = exact_sign ? ((~exact_sum) + {{(KULISCH_W - 1){1'b0}}, 1'b1}) : exact_sum;
    end

    `UNUSED_VAR (c_lsb_pos_s[10])

    // -------------------------------------------------------------------------
    // Hierarchical MSB Index Detection, 64-Bit Window Extraction & Exact Sticky
    // -------------------------------------------------------------------------
    logic [NUM_CHUNKS-1:0]      chunk_nz;
    logic [NUM_CHUNKS-1:0][4:0] chunk_msb;
    logic [4:0]                 top_chunk_idx;
    logic [9:0]                 msb_idx;
    logic signed [10:0]         msb_exp_s11;
    logic [ACC_MAG_W-1:0]       top_mag64;
    logic                       exact_sticky;
    logic [KULISCH_W-1:0]       shifted_dn;

    for (genvar c = 0; c < NUM_CHUNKS; ++c) begin : g_msb_chunks
        logic [31:0] slice32;
        if ((c * 32 + 32) <= KULISCH_W) begin : g_full_chunk
            assign slice32 = exact_mag[c*32 +: 32];
        end else begin : g_part_chunk
            localparam int REM_W = KULISCH_W - c * 32;
            assign slice32 = {{(32 - REM_W){1'b0}}, exact_mag[KULISCH_W-1 : c*32]};
        end
        assign chunk_nz[c]  = (slice32 != 32'd0);
        assign chunk_msb[c] = msb32(slice32);
    end

    always_comb begin
        logic                 hit;
        logic [9:0]           rsh;
        logic [9:0]           lsh_rem;
        logic [5:0]           lsh_sub;
        logic [KULISCH_W-1:0] rem_shifted;

        hit           = 1'b0;
        top_chunk_idx = 5'd0;
        for (int c = NUM_CHUNKS - 1; c >= 0; --c) begin
            if (chunk_nz[c] && !hit) begin
                top_chunk_idx = 5'(c);
                hit           = 1'b1;
            end
        end

        msb_idx     = {top_chunk_idx, chunk_msb[top_chunk_idx]};
        msb_exp_s11 = $signed({1'b0, msb_idx}) + $signed(11'(KULISCH_MIN_EXP));

        rsh         = 10'd0;
        lsh_rem     = 10'd0;
        lsh_sub     = 6'd0;
        shifted_dn  = {KULISCH_W{1'b0}};
        rem_shifted = {KULISCH_W{1'b0}};

        if (exact_is_zero || !hit) begin
            top_mag64    = {ACC_MAG_W{1'b0}};
            exact_sticky = 1'b0;
        end else if (msb_idx >= 10'(ACC_MAG_W - 1)) begin
            rsh          = msb_idx - 10'(ACC_MAG_W - 1);
            shifted_dn   = exact_mag >> rsh;
            top_mag64    = shifted_dn[ACC_MAG_W-1:0];
            lsh_rem      = 10'(KULISCH_W) - rsh;
            rem_shifted  = (rsh != 10'd0) ? (exact_mag << lsh_rem) : {KULISCH_W{1'b0}};
            exact_sticky = (rsh != 10'd0) && (rem_shifted != {KULISCH_W{1'b0}});
        end else begin
            lsh_sub      = 6'(ACC_MAG_W - 1) - msb_idx[5:0];
            top_mag64    = exact_mag[ACC_MAG_W-1:0] << lsh_sub;
            exact_sticky = 1'b0;
        end
    end

    `UNUSED_VAR (shifted_dn[KULISCH_W-1:ACC_MAG_W])

    logic [ACC_SIGN_W-1:0] comb_abs_mag;
    logic [ACC_SIGN_W-1:0] comb_sum_tc;
    logic                  comb_sum_sign;
    logic                  comb_sum_is_zero;
    logic                  comb_sticky;
    logic                  comb_sticky_pos;
    logic                  comb_sticky_neg;
    logic signed [10:0]    comb_eff_max_exp;

    assign comb_abs_mag     = {{HEADROOM_W{1'b0}}, top_mag64};
    assign comb_sum_sign    = exact_sign;
    assign comb_sum_is_zero = exact_is_zero;
    assign comb_sum_tc      = exact_sign ? ((~comb_abs_mag) + {{(ACC_SIGN_W - 1){1'b0}}, 1'b1}) : comb_abs_mag;
    assign comb_sticky_pos  = exact_sticky && !exact_sign;
    assign comb_sticky_neg  = exact_sticky &&  exact_sign;
    assign comb_sticky      = exact_sticky;
    assign comb_eff_max_exp = exact_is_zero ? 11'sd0 : msb_exp_s11;

    // -------------------------------------------------------------------------
    // Optional Pipeline Register Stage
    // -------------------------------------------------------------------------
    if (OUT_REG) begin : g_out_reg
        logic                  valid_r;
        logic [ACC_SIGN_W-1:0] sum_tc_r;
        logic [ACC_SIGN_W-1:0] abs_mag_r;
        logic                  sum_sign_r;
        logic                  sum_is_zero_r;
        logic                  sticky_r;
        logic                  sticky_pos_r;
        logic                  sticky_neg_r;
        logic signed [10:0]    eff_max_exp_r;
        logic [ACC_SIGN_W-1:0] csa_sum_dbg_r;
        logic [ACC_SIGN_W-1:0] csa_carry_dbg_r;

        always_ff @(posedge clk) begin
            if (reset) begin
                valid_r         <= 1'b0;
                sum_tc_r        <= '0;
                abs_mag_r       <= '0;
                sum_sign_r      <= 1'b0;
                sum_is_zero_r   <= 1'b1;
                sticky_r        <= 1'b0;
                sticky_pos_r    <= 1'b0;
                sticky_neg_r    <= 1'b0;
                eff_max_exp_r   <= 11'sd0;
                csa_sum_dbg_r   <= '0;
                csa_carry_dbg_r <= '0;
            end else if (enable) begin
                valid_r         <= valid_in;
                sum_tc_r        <= comb_sum_tc;
                abs_mag_r       <= comb_abs_mag;
                sum_sign_r      <= comb_sum_sign;
                sum_is_zero_r   <= comb_sum_is_zero;
                sticky_r        <= comb_sticky;
                sticky_pos_r    <= comb_sticky_pos;
                sticky_neg_r    <= comb_sticky_neg;
                eff_max_exp_r   <= comb_eff_max_exp;
                csa_sum_dbg_r   <= final_csa_s[ACC_SIGN_W-1:0];
                csa_carry_dbg_r <= final_csa_c[ACC_SIGN_W-1:0];
            end
        end

        assign valid_out           = valid_r;
        assign sum_tc_out          = sum_tc_r;
        assign abs_mag_out         = abs_mag_r;
        assign sum_sign_out        = sum_sign_r;
        assign sum_is_zero_out     = sum_is_zero_r;
        assign sticky_out          = sticky_r;
        assign sticky_pos_out      = sticky_pos_r;
        assign sticky_neg_out      = sticky_neg_r;
        assign eff_max_exp_s11_out = eff_max_exp_r;
        assign csa_sum_dbg_out     = csa_sum_dbg_r;
        assign csa_carry_dbg_out   = csa_carry_dbg_r;
    end else begin : g_out_comb
        `UNUSED_VAR (clk)
        `UNUSED_VAR (reset)
        `UNUSED_VAR (enable)

        assign valid_out           = valid_in;
        assign sum_tc_out          = comb_sum_tc;
        assign abs_mag_out         = comb_abs_mag;
        assign sum_sign_out        = comb_sum_sign;
        assign sum_is_zero_out     = comb_sum_is_zero;
        assign sticky_out          = comb_sticky;
        assign sticky_pos_out      = comb_sticky_pos;
        assign sticky_neg_out      = comb_sticky_neg;
        assign eff_max_exp_s11_out = comb_eff_max_exp;
        assign csa_sum_dbg_out     = final_csa_s[ACC_SIGN_W-1:0];
        assign csa_carry_dbg_out   = final_csa_c[ACC_SIGN_W-1:0];
    end

endmodule
