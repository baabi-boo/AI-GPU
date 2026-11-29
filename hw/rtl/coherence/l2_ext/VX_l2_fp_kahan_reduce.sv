// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_fp_kahan_reduce #(
    parameter int NUM_SLOTS = 16,
    parameter int SLOT_W    = (NUM_SLOTS > 1) ? $clog2(NUM_SLOTS) : 1
) (
    input  logic                            clk,
    input  logic                            reset,
    input  logic                            enable,

    // Reduction request handshake from barrier/collective sequencer
    input  logic                            req_valid,
    output logic                            req_ready,
    input  logic [SLOT_W-1:0]               req_slot_id,
    input  VX_l2_moesi_pkg::l2_dtype_e      req_dtype,
    input  logic [1:0]                      req_op, // 0=KAHAN_SUM, 1=MIN, 2=MAX, 3=PASS
    input  logic                            req_first_term,
    input  logic [31:0]                     req_acc_in,
    input  logic [31:0]                     req_operand,

    // Reduction response back to sequencer & top-level observables
    output logic                            rsp_valid,
    output logic [SLOT_W-1:0]               rsp_slot_id,
    output logic [31:0]                     rsp_result,
    output logic [31:0]                     rsp_comp_out,
    output logic                            rsp_nan_flag,
    output logic                            rsp_inf_flag,
    output logic                            rsp_subnorm_flag,

    // Telemetry counters
    output logic [31:0]                     kahan_ops_cnt,
    output logic [31:0]                     nan_events_cnt,
    output logic [31:0]                     inf_events_cnt,
    output logic [31:0]                     subnorm_events_cnt,
    output logic [NUM_SLOTS-1:0]            slot_comp_nonzero_vec
);
    import VX_l2_moesi_pkg::*;

    `STATIC_ASSERT((NUM_SLOTS >= 2) && `IS_POW2(NUM_SLOTS), ("NUM_SLOTS must be pow2 >= 2"))

    localparam logic [31:0] FP32_CANON_QNAN = 32'h7FC0_0000;
    localparam logic [15:0] FP16_CANON_QNAN = 16'h7E00;
    localparam logic [15:0] BF16_CANON_QNAN = 16'h7FC0;

    localparam logic [1:0] KOP_SUM  = 2'd0;
    localparam logic [1:0] KOP_MIN  = 2'd1;
    localparam logic [1:0] KOP_MAX  = 2'd2;
    localparam logic [1:0] KOP_PASS = 2'd3;

    // Running Neumaier/Kahan compensation register per collective slot (stored in FP32)
    logic [NUM_SLOTS-1:0][31:0] comp_reg_r;

    // -------------------------------------------------------------------------
    // Format Unpackers (FP16 / BF16 -> Canonical Normalized FP32)
    // -------------------------------------------------------------------------
    function automatic logic [31:0] unpack_fp16_to_fp32(input logic [15:0] h);
        logic        s;
        logic [4:0]  e;
        logic [9:0]  m;
        logic [7:0]  exp32;
        logic [22:0] man32;

        s = h[15];
        e = h[14:10];
        m = h[9:0];

        if (e == 5'd0) begin
            if (m == 10'd0) begin
                return {s, 31'd0};
            end else begin
                int sh;
                logic [9:0] norm_m;
                sh     = 0;
                norm_m = m;
                for (int k = 9; k >= 0; --k) begin
                    if (norm_m[9] == 1'b0) begin
                        norm_m = norm_m << 1;
                        sh     = sh + 1;
                    end
                end
                exp32 = 8'(127 - 15 - sh);
                man32 = {norm_m[8:0], 14'd0};
                return {s, exp32, man32};
            end
        end else if (e == 5'h1F) begin
            if (m == 10'd0) begin
                return {s, 8'hFF, 23'd0};
            end else begin
                return {s, 8'hFF, 1'b1, m[8:0], 13'd0};
            end
        end else begin
            exp32 = 8'({3'b0, e} + 8'd112);
            man32 = {m, 13'd0};
            return {s, exp32, man32};
        end
    endfunction

    function automatic logic [31:0] unpack_bf16_to_fp32(input logic [15:0] b);
        logic       s;
        logic [7:0] e;
        logic [6:0] m;
        s = b[15];
        e = b[14:7];
        m = b[6:0];
        if ((e == 8'hFF) && (m != 7'd0)) begin
            return {s, 8'hFF, 1'b1, m[5:0], 16'd0};
        end else begin
            return {b, 16'd0};
        end
    endfunction

    function automatic logic [31:0] unpack_to_fp32(
        input l2_dtype_e   dt,
        input logic [31:0] raw
    );
        case (dt)
            L2_DTYPE_FP16: return unpack_fp16_to_fp32(raw[15:0]);
            L2_DTYPE_BF16: return unpack_bf16_to_fp32(raw[15:0]);
            default:       return raw;
        endcase
    endfunction

    // -------------------------------------------------------------------------
    // IEEE-754 RNE Packers (FP32 -> FP16 / BF16)
    // -------------------------------------------------------------------------
    function automatic logic [15:0] pack_fp32_to_fp16_rne(input logic [31:0] f);
        logic        s;
        logic [7:0]  e;
        logic [22:0] m;
        logic signed [9:0] e_unbiased;
        logic [23:0] sig24;

        s = f[31];
        e = f[30:23];
        m = f[22:0];

        if (e == 8'hFF) begin
            if (m == 23'd0) begin
                return {s, 5'h1F, 10'd0};
            end else begin
                return FP16_CANON_QNAN;
            end
        end else if (e == 8'h00) begin
            return {s, 15'd0};
        end

        e_unbiased = $signed({2'b00, e}) - 10'sd127;
        if (e_unbiased > 10'sd15) begin
            return {s, 5'h1F, 10'd0};
        end else if (e_unbiased < -10'sd25) begin
            return {s, 15'd0};
        end else if (e_unbiased >= -10'sd14) begin
            logic [9:0]  mant10;
            logic        g_bit, r_bit, s_bit, rnd_up;
            logic [10:0] rounded;
            mant10  = m[22:13];
            g_bit   = m[12];
            r_bit   = m[11];
            s_bit   = |m[10:0];
            rnd_up  = g_bit && (r_bit || s_bit || mant10[0]);
            rounded = {1'b0, mant10} + {10'd0, rnd_up};
            if (rounded[10]) begin
                if (e_unbiased == 10'sd15) begin
                    return {s, 5'h1F, 10'd0};
                end else begin
                    return {s, 5'(e_unbiased + 10'sd16), rounded[9:0]};
                end
            end else begin
                return {s, 5'(e_unbiased + 10'sd15), rounded[9:0]};
            end
        end else begin
            int          rsh;
            logic [24:0] ext_sig;
            logic [24:0] shifted;
            logic        sticky, g_bit, r_bit, rnd_up;
            logic [10:0] rounded;
            sig24   = {1'b1, m};
            rsh     = -14 - int'(e_unbiased);
            ext_sig = {sig24, 1'b0};
            sticky  = 1'b0;
            for (int b = 0; b < 25; ++b) begin
                if ((b < rsh) && ext_sig[b]) begin
                    sticky = 1'b1;
                end
            end
            shifted = ext_sig >> rsh;
            g_bit   = shifted[14];
            r_bit   = shifted[13];
            sticky  = sticky | (|shifted[12:0]);
            rnd_up  = g_bit && (r_bit || sticky || shifted[15]);
            rounded = {1'b0, shifted[24:15]} + {10'd0, rnd_up};
            if (rounded[10]) begin
                return {s, 5'd1, rounded[9:0]};
            end else begin
                return {s, 5'd0, rounded[9:0]};
            end
        end
    endfunction

    function automatic logic [15:0] pack_fp32_to_bf16_rne(input logic [31:0] f);
        logic        s;
        logic [7:0]  e;
        logic [22:0] m;
        logic        g_bit, r_bit, s_bit, rnd_up;
        logic [15:0] upper16;

        s = f[31];
        e = f[30:23];
        m = f[22:0];

        if ((e == 8'hFF) && (m != 23'd0)) begin
            return BF16_CANON_QNAN;
        end else if (e == 8'hFF) begin
            return {s, 8'hFF, 7'd0};
        end

        upper16 = f[31:16];
        g_bit   = f[15];
        r_bit   = f[14];
        s_bit   = |f[13:0];
        rnd_up  = g_bit && (r_bit || s_bit || upper16[0]);
        return upper16 + {15'd0, rnd_up};
    endfunction

    function automatic logic [31:0] pack_from_fp32(
        input l2_dtype_e   dt,
        input logic [31:0] f
    );
        case (dt)
            L2_DTYPE_FP16: return {16'd0, pack_fp32_to_fp16_rne(f)};
            L2_DTYPE_BF16: return {16'd0, pack_fp32_to_bf16_rne(f)};
            default:       return f;
        endcase
    endfunction

    // -------------------------------------------------------------------------
    // Synthesizable IEEE-754 FP32 Adder / Subtractor (Full Special Cases + RNE)
    // -------------------------------------------------------------------------
    function automatic logic [31:0] fp32_add_rne(
        input logic [31:0] a,
        input logic [31:0] b
    );
        logic        sa, sb;
        logic [7:0]  ea, eb;
        logic [22:0] ma, mb;
        logic        a_zero, b_zero, a_inf, b_inf, a_nan, b_nan;
        logic [23:0] siga, sigb;
        logic [7:0]  expa, expb;

        sa = a[31]; ea = a[30:23]; ma = a[22:0];
        sb = b[31]; eb = b[30:23]; mb = b[22:0];

        a_zero = (ea == 8'd0) && (ma == 23'd0);
        b_zero = (eb == 8'd0) && (mb == 23'd0);
        a_inf  = (ea == 8'hFF) && (ma == 23'd0);
        b_inf  = (eb == 8'hFF) && (mb == 23'd0);
        a_nan  = (ea == 8'hFF) && (ma != 23'd0);
        b_nan  = (eb == 8'hFF) && (mb != 23'd0);

        if (a_nan || b_nan) begin
            return FP32_CANON_QNAN;
        end else if (a_inf && b_inf) begin
            if (sa != sb) begin
                return FP32_CANON_QNAN;
            end else begin
                return {sa, 8'hFF, 23'd0};
            end
        end else if (a_inf) begin
            return a;
        end else if (b_inf) begin
            return b;
        end else if (a_zero && b_zero) begin
            return {(sa & sb), 31'd0};
        end else if (a_zero) begin
            return b;
        end else if (b_zero) begin
            return a;
        end

        siga = (ea == 8'd0) ? {1'b0, ma} : {1'b1, ma};
        sigb = (eb == 8'd0) ? {1'b0, mb} : {1'b1, mb};
        expa = (ea == 8'd0) ? 8'd1 : ea;
        expb = (eb == 8'd0) ? 8'd1 : eb;

        begin
            logic        s_big, s_sml;
            logic [7:0]  e_big, e_sml;
            logic [23:0] m_big, m_sml;
            logic        a_ge_b;
            logic [7:0]  exp_diff;
            logic [27:0] big_ext, sml_ext, sml_aligned;
            logic        sticky_align, eff_sub, res_sign;
            logic [28:0] sum_ext;

            a_ge_b = (expa > expb) || ((expa == expb) && (siga >= sigb));
            if (a_ge_b) begin
                s_big = sa; e_big = expa; m_big = siga;
                s_sml = sb; e_sml = expb; m_sml = sigb;
            end else begin
                s_big = sb; e_big = expb; m_big = sigb;
                s_sml = sa; e_sml = expa; m_sml = siga;
            end

            res_sign = s_big;
            eff_sub  = (s_big != s_sml);
            exp_diff = e_big - e_sml;
            big_ext  = {1'b0, m_big, 3'b000};
            sml_ext  = {1'b0, m_sml, 3'b000};

            if (exp_diff >= 8'd28) begin
                sml_aligned  = 28'd0;
                sticky_align = |sml_ext;
            end else begin
                sticky_align = 1'b0;
                for (int k = 0; k < 28; ++k) begin
                    if ((k < int'(exp_diff)) && sml_ext[k]) begin
                        sticky_align = 1'b1;
                    end
                end
                sml_aligned = sml_ext >> exp_diff;
                if (sticky_align) begin
                    sml_aligned[0] = 1'b1;
                end
            end

            sum_ext = eff_sub ? ({1'b0, big_ext} - {1'b0, sml_aligned})
                              : ({1'b0, big_ext} + {1'b0, sml_aligned});

            if (sum_ext == 29'd0) begin
                return 32'd0;
            end else begin
                logic [26:0] norm_sig;
                logic signed [9:0] norm_exp;
                logic        g_bit, r_bit, s_bit, rnd_up;
                logic [24:0] rounded_sig;

                norm_exp = $signed({2'b00, e_big});
                if (sum_ext[27]) begin
                    norm_sig = {sum_ext[27:2], (sum_ext[1] | sum_ext[0])};
                    norm_exp = norm_exp + 10'sd1;
                end else begin
                    logic [26:0] scan_v;
                    scan_v = sum_ext[26:0];
                    for (int k = 26; k >= 0; --k) begin
                        if ((scan_v[26] == 1'b0) && (norm_exp > 10'sd1)) begin
                            scan_v   = scan_v << 1;
                            norm_exp = norm_exp - 10'sd1;
                        end
                    end
                    norm_sig = scan_v;
                end

                g_bit       = norm_sig[2];
                r_bit       = norm_sig[1];
                s_bit       = norm_sig[0];
                rnd_up      = g_bit && (r_bit || s_bit || norm_sig[3]);
                rounded_sig = {1'b0, norm_sig[26:3]} + {24'd0, rnd_up};

                if (rounded_sig[24]) begin
                    norm_exp    = norm_exp + 10'sd1;
                    rounded_sig = rounded_sig >> 1;
                end

                if (norm_exp >= 10'sd255) begin
                    return {res_sign, 8'hFF, 23'd0};
                end else if ((norm_exp <= 10'sd1) && !rounded_sig[23]) begin
                    return {res_sign, 8'd0, rounded_sig[22:0]};
                end else begin
                    return {res_sign, norm_exp[7:0], rounded_sig[22:0]};
                end
            end
        end
    endfunction

    function automatic logic [31:0] fp32_neg(input logic [31:0] a);
        return {~a[31], a[30:0]};
    endfunction

    function automatic logic fp32_is_nan(input logic [31:0] a);
        logic sign_unused;
        sign_unused = a[31];
        return (!sign_unused || sign_unused) && (a[30:23] == 8'hFF) && (a[22:0] != 23'd0);
    endfunction

    function automatic logic fp32_is_inf(input logic [31:0] a);
        logic sign_unused;
        sign_unused = a[31];
        return (!sign_unused || sign_unused) && (a[30:23] == 8'hFF) && (a[22:0] == 23'd0);
    endfunction

    function automatic logic [31:0] fp32_minmax(
        input logic [31:0] a,
        input logic [31:0] b,
        input logic        is_max
    );
        logic        sa, sb;
        logic [7:0]  ea, eb;
        logic [22:0] ma, mb;
        logic        a_nan, b_nan, a_zero, b_zero, a_lt_b;

        sa = a[31]; ea = a[30:23]; ma = a[22:0];
        sb = b[31]; eb = b[30:23]; mb = b[22:0];
        a_nan  = (ea == 8'hFF) && (ma != 23'd0);
        b_nan  = (eb == 8'hFF) && (mb != 23'd0);
        a_zero = (ea == 8'd0)  && (ma == 23'd0);
        b_zero = (eb == 8'd0)  && (mb == 23'd0);

        if (a_nan && b_nan) begin
            return FP32_CANON_QNAN;
        end else if (a_nan) begin
            return b;
        end else if (b_nan) begin
            return a;
        end else if (a_zero && b_zero) begin
            return is_max ? {(sa & sb), 31'd0} : {(sa | sb), 31'd0};
        end else begin
            if (sa != sb) begin
                a_lt_b = sa;
            end else if (!sa) begin
                a_lt_b = (a[30:0] < b[30:0]);
            end else begin
                a_lt_b = (a[30:0] > b[30:0]);
            end
            return is_max ? (a_lt_b ? b : a) : (a_lt_b ? a : b);
        end
    endfunction

    // -------------------------------------------------------------------------
    // Stage 1: Unpack Inputs & Perform Neumaier/Kahan Step 1 (s_next = sum + x)
    // -------------------------------------------------------------------------
    logic               s1_valid_r;
    logic [SLOT_W-1:0]  s1_slot_r;
    l2_dtype_e          s1_dtype_r;
    logic [1:0]         s1_op_r;
    logic               s1_first_r;
    logic [31:0]        s1_sum_r;
    logic [31:0]        s1_x_r;
    logic [31:0]        s1_c_r;
    logic [31:0]        s1_t_r;

    logic [31:0]        in_acc_fp32_w;
    logic [31:0]        in_op_fp32_w;
    logic [31:0]        in_comp_fp32_w;
    logic [31:0]        step1_sum_w;

    assign in_acc_fp32_w  = unpack_to_fp32(req_dtype, req_acc_in);
    assign in_op_fp32_w   = unpack_to_fp32(req_dtype, req_operand);
    assign in_comp_fp32_w = req_first_term ? 32'd0 : comp_reg_r[req_slot_id];

    always_comb begin
        if (req_first_term || (req_op == KOP_PASS)) begin
            step1_sum_w = in_op_fp32_w;
        end else if (req_op == KOP_MIN) begin
            step1_sum_w = fp32_minmax(in_acc_fp32_w, in_op_fp32_w, 1'b0);
        end else if (req_op == KOP_MAX) begin
            step1_sum_w = fp32_minmax(in_acc_fp32_w, in_op_fp32_w, 1'b1);
        end else begin
            // Neumaier step: t = sum + x
            step1_sum_w = fp32_add_rne(in_acc_fp32_w, in_op_fp32_w);
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            s1_valid_r <= 1'b0;
            s1_slot_r  <= '0;
            s1_dtype_r <= L2_DTYPE_FP32;
            s1_op_r    <= KOP_SUM;
            s1_first_r <= 1'b0;
            s1_sum_r   <= 32'd0;
            s1_x_r     <= 32'd0;
            s1_c_r     <= 32'd0;
            s1_t_r     <= 32'd0;
        end else begin
            s1_valid_r <= enable && req_valid;
            if (enable && req_valid) begin
                s1_slot_r  <= req_slot_id;
                s1_dtype_r <= req_dtype;
                s1_op_r    <= req_op;
                s1_first_r <= req_first_term;
                s1_sum_r   <= req_first_term ? in_op_fp32_w : in_acc_fp32_w;
                s1_x_r     <= in_op_fp32_w;
                s1_c_r     <= in_comp_fp32_w;
                s1_t_r     <= step1_sum_w;
            end
        end
    end

    // -------------------------------------------------------------------------
    // Stage 2: Neumaier Compensation Update + Final Compensated Sum & Packing
    // -------------------------------------------------------------------------
    // Neumaier algorithm:
    //   if |sum| >= |x|:  c_next = c + ((sum - t) + x)
    //   else:             c_next = c + ((x - t) + sum)
    //   final_out = t + c_next (unless t is NaN or Inf, which propagate cleanly)
    logic [31:0] s2_c_next_w;
    logic [31:0] s2_final_fp32_w;
    logic [31:0] s2_packed_out_w;
    logic        s2_nan_w;
    logic        s2_inf_w;
    logic        s2_subnorm_w;
    logic        s2_sum_ge_x_t;
    logic [31:0] s2_major_t;
    logic [31:0] s2_minor_t;
    logic [31:0] s2_err_diff_t;
    logic [31:0] s2_err_term_t;
    logic [31:0] s2_c_upd_t;

    always_comb begin
        s2_sum_ge_x_t = (s1_sum_r[30:0] >= s1_x_r[30:0]);
        s2_major_t    = s2_sum_ge_x_t ? s1_sum_r : s1_x_r;
        s2_minor_t    = s2_sum_ge_x_t ? s1_x_r   : s1_sum_r;
        s2_err_diff_t = 32'd0;
        s2_err_term_t = 32'd0;
        s2_c_upd_t    = 32'd0;

        if (s1_first_r || (s1_op_r != KOP_SUM) || fp32_is_nan(s1_t_r) || fp32_is_inf(s1_t_r)) begin
            s2_c_next_w     = 32'd0;
            s2_final_fp32_w = s1_t_r;
        end else begin
            s2_err_diff_t   = fp32_add_rne(s2_major_t, fp32_neg(s1_t_r));
            s2_err_term_t   = fp32_add_rne(s2_err_diff_t, s2_minor_t);
            s2_c_upd_t      = fp32_add_rne(s1_c_r, s2_err_term_t);
            s2_c_next_w     = (fp32_is_nan(s2_c_upd_t) || fp32_is_inf(s2_c_upd_t)) ? 32'd0 : s2_c_upd_t;
            s2_final_fp32_w = fp32_add_rne(s1_t_r, s2_c_next_w);
        end

        s2_nan_w        = fp32_is_nan(s2_final_fp32_w);
        s2_inf_w        = fp32_is_inf(s2_final_fp32_w);
        s2_subnorm_w    = (s2_final_fp32_w[30:23] == 8'd0) && (s2_final_fp32_w[22:0] != 23'd0);
        s2_packed_out_w = pack_from_fp32(s1_dtype_r, s2_final_fp32_w);
    end

    logic               rsp_valid_r;
    logic [SLOT_W-1:0]  rsp_slot_r;
    logic [31:0]        rsp_result_r;
    logic [31:0]        rsp_comp_r;
    logic               rsp_nan_r;
    logic               rsp_inf_r;
    logic               rsp_subnorm_r;
    logic [31:0]        ops_cnt_r;
    logic [31:0]        nan_cnt_r;
    logic [31:0]        inf_cnt_r;
    logic [31:0]        subnorm_cnt_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            comp_reg_r    <= '0;
            rsp_valid_r   <= 1'b0;
            rsp_slot_r    <= '0;
            rsp_result_r  <= 32'd0;
            rsp_comp_r    <= 32'd0;
            rsp_nan_r     <= 1'b0;
            rsp_inf_r     <= 1'b0;
            rsp_subnorm_r <= 1'b0;
            ops_cnt_r     <= 32'd0;
            nan_cnt_r     <= 32'd0;
            inf_cnt_r     <= 32'd0;
            subnorm_cnt_r <= 32'd0;
        end else begin
            rsp_valid_r <= s1_valid_r;
            if (s1_valid_r) begin
                comp_reg_r[s1_slot_r] <= s2_c_next_w;
                rsp_slot_r            <= s1_slot_r;
                rsp_result_r          <= s2_packed_out_w;
                rsp_comp_r            <= s2_c_next_w;
                rsp_nan_r             <= s2_nan_w;
                rsp_inf_r             <= s2_inf_w;
                rsp_subnorm_r         <= s2_subnorm_w;
                ops_cnt_r             <= ops_cnt_r + 32'd1;
                if (s2_nan_w) begin
                    nan_cnt_r <= nan_cnt_r + 32'd1;
                end
                if (s2_inf_w) begin
                    inf_cnt_r <= inf_cnt_r + 32'd1;
                end
                if (s2_subnorm_w) begin
                    subnorm_cnt_r <= subnorm_cnt_r + 32'd1;
                end
            end
        end
    end

    for (genvar s = 0; s < NUM_SLOTS; ++s) begin : g_comp_nz
        assign slot_comp_nonzero_vec[s] = (comp_reg_r[s][30:0] != 31'd0);
    end

    assign req_ready          = enable;
    assign rsp_valid          = rsp_valid_r;
    assign rsp_slot_id        = rsp_slot_r;
    assign rsp_result         = rsp_result_r;
    assign rsp_comp_out       = rsp_comp_r;
    assign rsp_nan_flag       = rsp_nan_r;
    assign rsp_inf_flag       = rsp_inf_r;
    assign rsp_subnorm_flag   = rsp_subnorm_r;
    assign kahan_ops_cnt      = ops_cnt_r;
    assign nan_events_cnt     = nan_cnt_r;
    assign inf_events_cnt     = inf_cnt_r;
    assign subnorm_events_cnt = subnorm_cnt_r;

endmodule
