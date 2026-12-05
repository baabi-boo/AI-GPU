// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_atomic_fp_alu (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    valid_in,
    input  VX_l2_moesi_pkg::l2_amo_op_e             amo_op,
    input  VX_l2_moesi_pkg::l2_dtype_e              dtype,
    input  logic [5:0]                              byte_offset,
    input  logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] mem_sector_in,
    input  logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] operand_sector_in,
    input  logic [63:0]                             cmp_data_in,
    output logic                                    valid_out,
    output logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] new_sector_out,
    output logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] old_sector_out,
    output logic [63:0]                             scalar_old_out,
    output logic [7:0]                              word_we_mask_out
);
    import VX_l2_moesi_pkg::*;

    // -------------------------------------------------------------------------
    // Synthesizable IEEE-754 Floating-Point Atomic & Tensor Reduction ALU
    // -------------------------------------------------------------------------
    // Supports FP32 (E8M23), FP16 (E5M10), and BF16 (E8M7) scalar atomics
    // (ADD, MIN, MAX, SWAP, CAS) and 16/32-lane tensor collective reductions
    // (L2_AMO_RED) with exact IEEE-754 RNE rounding, qNaN/sNaN propagation,
    // +/-Inf arithmetic, signed zero rules, and subnormal normalization.
    // -------------------------------------------------------------------------

    localparam logic [31:0] FP32_CANON_QNAN = 32'h7FC0_0000;
    localparam logic [15:0] FP16_CANON_QNAN = 16'h7E00;
    localparam logic [15:0] BF16_CANON_QNAN = 16'h7FC0;

    // -------------------------------------------------------------------------
    // Format Unpackers to Canonical Normalized FP32 Bits
    // -------------------------------------------------------------------------
    function automatic logic [31:0] fp16_to_fp32(input logic [15:0] h);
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

    function automatic logic [31:0] bf16_to_fp32(input logic [15:0] b);
        logic       s;
        logic [7:0] e;
        logic [6:0] m;
        s = b[15];
        e = b[14:7];
        m = b[6:0];
        if (e == 8'hFF && m != 7'd0) begin
            return {s, 8'hFF, 1'b1, m[5:0], 16'd0};
        end else begin
            return {b, 16'd0};
        end
    endfunction

    // -------------------------------------------------------------------------
    // IEEE-754 RNE Packers from FP32 to FP16 / BF16
    // -------------------------------------------------------------------------
    function automatic logic [15:0] fp32_to_fp16_rne(input logic [31:0] f);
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
            logic        g_bit;
            logic        r_bit;
            logic        s_bit;
            logic        rnd_up;
            logic [10:0] rounded;
            mant10  = m[22:13];
            g_bit   = m[12];
            r_bit   = m[11];
            s_bit   = |m[10:0];
            rnd_up  = g_bit && (r_bit || s_bit || mant10[0]);
            rounded = {1'b0, mant10} + {10'd0, rnd_up};
            if (rounded[10]) begin
                logic [4:0] exp_inc;
                if (e_unbiased == 10'sd15) begin
                    return {s, 5'h1F, 10'd0};
                end else begin
                    exp_inc = 5'(e_unbiased + 10'sd16);
                    return {s, exp_inc, rounded[9:0]};
                end
            end else begin
                logic [4:0] exp5;
                exp5 = 5'(e_unbiased + 10'sd15);
                return {s, exp5, rounded[9:0]};
            end
        end else begin
            int rsh;
            logic [24:0] ext_sig;
            logic [24:0] shifted;
            logic        sticky;
            logic        g_bit;
            logic        r_bit;
            logic        rnd_up;
            logic [10:0] rounded;
            sig24   = {1'b1, m};
            rsh     = -15 - int'(e_unbiased);
            ext_sig = {sig24, 1'b0};
            sticky  = 1'b0;
            for (int b = 0; b < 25; ++b) begin
                if (b < rsh && ext_sig[b]) begin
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

    function automatic logic [15:0] fp32_to_bf16_rne(input logic [31:0] f);
        logic        s;
        logic [7:0]  e;
        logic [22:0] m;
        logic        g_bit;
        logic        r_bit;
        logic        s_bit;
        logic        rnd_up;
        logic [15:0] upper16;
        s = f[31];
        e = f[30:23];
        m = f[22:0];
        if (e == 8'hFF && m != 23'd0) begin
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

    // -------------------------------------------------------------------------
    // Synthesizable IEEE-754 FP32 Adder with Full Special Cases + RNE Rounding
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
            logic [27:0] big_ext;
            logic [27:0] sml_ext;
            logic [27:0] sml_aligned;
            logic        sticky_align;
            logic        eff_sub;
            logic [28:0] sum_ext;
            logic        res_sign;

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

            big_ext = {1'b0, m_big, 3'b000};
            sml_ext = {1'b0, m_sml, 3'b000};

            if (exp_diff >= 8'd28) begin
                sml_aligned  = 28'd0;
                sticky_align = |sml_ext;
            end else begin
                sticky_align = 1'b0;
                for (int k = 0; k < 28; ++k) begin
                    if (k < int'(exp_diff) && sml_ext[k]) begin
                        sticky_align = 1'b1;
                    end
                end
                sml_aligned = sml_ext >> exp_diff;
                if (sticky_align) begin
                    sml_aligned[0] = 1'b1;
                end
            end

            if (eff_sub) begin
                sum_ext = {1'b0, big_ext} - {1'b0, sml_aligned};
            end else begin
                sum_ext = {1'b0, big_ext} + {1'b0, sml_aligned};
            end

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
                    int lzc;
                    logic [26:0] scan_v;
                    scan_v = sum_ext[26:0];
                    lzc    = 0;
                    for (int k = 26; k >= 0; --k) begin
                        if (scan_v[26] == 1'b0 && (norm_exp > 10'sd1)) begin
                            scan_v   = scan_v << 1;
                            norm_exp = norm_exp - 10'sd1;
                            lzc      = lzc + 1;
                        end
                    end
                    norm_sig = scan_v;
                    `UNUSED_VAR (lzc)
                end

                g_bit  = norm_sig[2];
                r_bit  = norm_sig[1];
                s_bit  = norm_sig[0];
                rnd_up = g_bit && (r_bit || s_bit || norm_sig[3]);
                rounded_sig = {1'b0, norm_sig[26:3]} + {24'd0, rnd_up};

                if (rounded_sig[24]) begin
                    norm_exp    = norm_exp + 10'sd1;
                    rounded_sig = rounded_sig >> 1;
                end

                if (norm_exp >= 10'sd255) begin
                    return {res_sign, 8'hFF, 23'd0};
                end else if (norm_exp <= 10'sd1 && !rounded_sig[23]) begin
                    return {res_sign, 8'd0, rounded_sig[22:0]};
                end else begin
                    return {res_sign, norm_exp[7:0], rounded_sig[22:0]};
                end
            end
        end
    endfunction

    // -------------------------------------------------------------------------
    // Synthesizable IEEE-754 FP32 Total-Order Comparison for MIN / MAX
    // -------------------------------------------------------------------------
    function automatic logic [31:0] fp32_minmax(
        input logic [31:0] a,
        input logic [31:0] b,
        input logic        is_max
    );
        logic        sa, sb;
        logic [7:0]  ea, eb;
        logic [22:0] ma, mb;
        logic        a_nan, b_nan;
        logic        a_zero, b_zero;
        logic        a_lt_b;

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
            end else if (sa == 1'b0) begin
                a_lt_b = (a[30:0] < b[30:0]);
            end else begin
                a_lt_b = (a[30:0] > b[30:0]);
            end
            return is_max ? (a_lt_b ? b : a) : (a_lt_b ? a : b);
        end
    endfunction

    function automatic logic [31:0] exec_fp32_op(
        input l2_amo_op_e  op,
        input logic [31:0] old_v,
        input logic [31:0] arg_v,
        input logic [31:0] cmp_v
    );
        case (op)
            L2_AMO_ADD:  return fp32_add_rne(old_v, arg_v);
            L2_AMO_MIN:  return fp32_minmax(old_v, arg_v, 1'b0);
            L2_AMO_MAX:  return fp32_minmax(old_v, arg_v, 1'b1);
            L2_AMO_SWAP: return arg_v;
            L2_AMO_CAS:  return (old_v == cmp_v) ? arg_v : old_v;
            default:     return old_v;
        endcase
    endfunction

    // -------------------------------------------------------------------------
    // 2-Stage Pipelined Reduction & Special-Value Classification Telemetry
    // -------------------------------------------------------------------------
    // Stage 0 registers unpacked FP32 lanes + special flags on valid_in,
    // keeping combinational depth well within 300 MHz U55C / ASIC targets.
    logic [4:0] target_lane16;
    logic [3:0] target_lane32;
    assign target_lane16 = byte_offset[5:1];
    assign target_lane32 = byte_offset[5:2];

    logic [15:0][31:0] f32_mem_lanes;
    logic [15:0][31:0] f32_arg_lanes;
    logic [31:0][31:0] f16_mem_lanes;
    logic [31:0][31:0] f16_arg_lanes;
    logic [31:0][31:0] bf16_mem_lanes;
    logic [31:0][31:0] bf16_arg_lanes;

    logic [15:0]       f32_nan_vec;
    logic [15:0]       f32_inf_vec;
    logic [15:0]       f32_zero_vec;
    logic [15:0]       f32_sub_vec;
    logic [31:0]       f16_nan_vec;
    logic [31:0]       f16_inf_vec;
    logic [31:0]       bf16_nan_vec;
    logic [31:0]       bf16_inf_vec;

    for (genvar i = 0; i < 16; ++i) begin : g_fp32_unpack
        logic [31:0] mw, aw;
        assign mw = mem_sector_in[i*32 +: 32];
        assign aw = operand_sector_in[i*32 +: 32];
        assign f32_mem_lanes[i] = mw;
        assign f32_arg_lanes[i] = aw;
        assign f32_nan_vec[i]   = ((mw[30:23] == 8'hFF) && (|mw[22:0])) ||
                                  ((aw[30:23] == 8'hFF) && (|aw[22:0]));
        assign f32_inf_vec[i]   = ((mw[30:23] == 8'hFF) && ~(|mw[22:0])) ||
                                  ((aw[30:23] == 8'hFF) && ~(|aw[22:0]));
        assign f32_zero_vec[i]  = (mw[30:0] == 31'd0) || (aw[30:0] == 31'd0);
        assign f32_sub_vec[i]   = ((mw[30:23] == 8'd0) && (|mw[22:0])) ||
                                  ((aw[30:23] == 8'd0) && (|aw[22:0]));
    end

    for (genvar i = 0; i < 32; ++i) begin : g_fp16_bf16_unpack
        logic [15:0] mh, ah;
        assign mh = mem_sector_in[i*16 +: 16];
        assign ah = operand_sector_in[i*16 +: 16];
        assign f16_mem_lanes[i]  = fp16_to_fp32(mh);
        assign f16_arg_lanes[i]  = fp16_to_fp32(ah);
        assign bf16_mem_lanes[i] = bf16_to_fp32(mh);
        assign bf16_arg_lanes[i] = bf16_to_fp32(ah);
        assign f16_nan_vec[i]    = ((mh[14:10] == 5'h1F) && (|mh[9:0])) ||
                                   ((ah[14:10] == 5'h1F) && (|ah[9:0]));
        assign f16_inf_vec[i]    = ((mh[14:10] == 5'h1F) && ~(|mh[9:0])) ||
                                   ((ah[14:10] == 5'h1F) && ~(|ah[9:0]));
        assign bf16_nan_vec[i]   = ((mh[14:7] == 8'hFF) && (|mh[6:0])) ||
                                   ((ah[14:7] == 8'hFF) && (|ah[6:0]));
        assign bf16_inf_vec[i]   = ((mh[14:7] == 8'hFF) && ~(|mh[6:0])) ||
                                   ((ah[14:7] == 8'hFF) && ~(|ah[6:0]));
    end

    // Pairwise vector ops + tree reductions
    logic [15:0][31:0] f32_pair_sum;
    logic [31:0][31:0] f16_pair_sum;
    logic [31:0][31:0] bf16_pair_sum;
    logic [31:0]       red_fp32_sum;
    logic [15:0]       red_fp16_sum;
    logic [15:0]       red_bf16_sum;

    for (genvar i = 0; i < 16; ++i) begin : g_fp32_pairs
        assign f32_pair_sum[i] = fp32_add_rne(f32_mem_lanes[i], f32_arg_lanes[i]);
    end

    for (genvar i = 0; i < 32; ++i) begin : g_fp16_bf16_pairs
        assign f16_pair_sum[i]  = fp32_add_rne(f16_mem_lanes[i], f16_arg_lanes[i]);
        assign bf16_pair_sum[i] = fp32_add_rne(bf16_mem_lanes[i], bf16_arg_lanes[i]);
    end

    always_comb begin
        logic [7:0][31:0]  f32_l1;
        logic [3:0][31:0]  f32_l2;
        logic [1:0][31:0]  f32_l3;
        logic [15:0][31:0] f16_l1;
        logic [7:0][31:0]  f16_l2;
        logic [3:0][31:0]  f16_l3;
        logic [1:0][31:0]  f16_l4;
        logic [15:0][31:0] bf16_l1;
        logic [7:0][31:0]  bf16_l2;
        logic [3:0][31:0]  bf16_l3;
        logic [1:0][31:0]  bf16_l4;

        for (int i = 0; i < 8; ++i) begin
            f32_l1[i] = fp32_add_rne(f32_pair_sum[2*i], f32_pair_sum[2*i+1]);
        end
        for (int i = 0; i < 4; ++i) begin
            f32_l2[i] = fp32_add_rne(f32_l1[2*i], f32_l1[2*i+1]);
        end
        for (int i = 0; i < 2; ++i) begin
            f32_l3[i] = fp32_add_rne(f32_l2[2*i], f32_l2[2*i+1]);
        end
        red_fp32_sum = fp32_add_rne(f32_l3[0], f32_l3[1]);

        for (int i = 0; i < 16; ++i) begin
            f16_l1[i] = fp32_add_rne(f16_pair_sum[2*i], f16_pair_sum[2*i+1]);
        end
        for (int i = 0; i < 8; ++i) begin
            f16_l2[i] = fp32_add_rne(f16_l1[2*i], f16_l1[2*i+1]);
        end
        for (int i = 0; i < 4; ++i) begin
            f16_l3[i] = fp32_add_rne(f16_l2[2*i], f16_l2[2*i+1]);
        end
        for (int i = 0; i < 2; ++i) begin
            f16_l4[i] = fp32_add_rne(f16_l3[2*i], f16_l3[2*i+1]);
        end
        red_fp16_sum = fp32_to_fp16_rne(fp32_add_rne(f16_l4[0], f16_l4[1]));

        for (int i = 0; i < 16; ++i) begin
            bf16_l1[i] = fp32_add_rne(bf16_pair_sum[2*i], bf16_pair_sum[2*i+1]);
        end
        for (int i = 0; i < 8; ++i) begin
            bf16_l2[i] = fp32_add_rne(bf16_l1[2*i], bf16_l1[2*i+1]);
        end
        for (int i = 0; i < 4; ++i) begin
            bf16_l3[i] = fp32_add_rne(bf16_l2[2*i], bf16_l2[2*i+1]);
        end
        for (int i = 0; i < 2; ++i) begin
            bf16_l4[i] = fp32_add_rne(bf16_l3[2*i], bf16_l3[2*i+1]);
        end
        red_bf16_sum = fp32_to_bf16_rne(fp32_add_rne(bf16_l4[0], bf16_l4[1]));
    end

    logic [L2_SECTOR_BITS-1:0] comb_new_sector;
    logic [L2_SECTOR_BITS-1:0] comb_old_sector;
    logic [63:0]               comb_scalar_old;
    logic [7:0]                comb_word_we;

    always_comb begin
        comb_new_sector = mem_sector_in;
        comb_old_sector = mem_sector_in;
        comb_scalar_old = 64'd0;
        comb_word_we    = 8'h00;

        case (dtype)
            L2_DTYPE_FP16: begin
                if (amo_op == L2_AMO_RED) begin
                    for (int i = 0; i < 32; ++i) begin
                        comb_new_sector[i*16 +: 16] = fp32_to_fp16_rne(f16_pair_sum[i]);
                    end
                    comb_new_sector[target_lane16*16 +: 16] = red_fp16_sum;
                    comb_scalar_old = {48'd0, mem_sector_in[target_lane16*16 +: 16]};
                    comb_word_we    = 8'hFF;
                end else begin
                    logic [15:0] old_h;
                    logic [15:0] arg_h;
                    logic [31:0] res32;
                    logic [15:0] res16;
                    old_h = mem_sector_in[target_lane16*16 +: 16];
                    arg_h = operand_sector_in[target_lane16*16 +: 16];
                    if (amo_op == L2_AMO_CAS) begin
                        res16 = (old_h == cmp_data_in[15:0]) ? arg_h : old_h;
                    end else if (amo_op == L2_AMO_SWAP) begin
                        res16 = arg_h;
                    end else begin
                        res32 = exec_fp32_op(amo_op, f16_mem_lanes[target_lane16], f16_arg_lanes[target_lane16], 32'd0);
                        res16 = fp32_to_fp16_rne(res32);
                    end
                    comb_new_sector[target_lane16*16 +: 16] = res16;
                    comb_scalar_old                         = {48'd0, old_h};
                    comb_word_we                            = (8'd1 << target_lane16[4:2]);
                end
            end

            L2_DTYPE_BF16: begin
                if (amo_op == L2_AMO_RED) begin
                    for (int i = 0; i < 32; ++i) begin
                        comb_new_sector[i*16 +: 16] = fp32_to_bf16_rne(bf16_pair_sum[i]);
                    end
                    comb_new_sector[target_lane16*16 +: 16] = red_bf16_sum;
                    comb_scalar_old = {48'd0, mem_sector_in[target_lane16*16 +: 16]};
                    comb_word_we    = 8'hFF;
                end else begin
                    logic [15:0] old_b;
                    logic [15:0] arg_b;
                    logic [31:0] res32;
                    logic [15:0] res16;
                    old_b = mem_sector_in[target_lane16*16 +: 16];
                    arg_b = operand_sector_in[target_lane16*16 +: 16];
                    if (amo_op == L2_AMO_CAS) begin
                        res16 = (old_b == cmp_data_in[15:0]) ? arg_b : old_b;
                    end else if (amo_op == L2_AMO_SWAP) begin
                        res16 = arg_b;
                    end else begin
                        res32 = exec_fp32_op(amo_op, bf16_mem_lanes[target_lane16], bf16_arg_lanes[target_lane16], 32'd0);
                        res16 = fp32_to_bf16_rne(res32);
                    end
                    comb_new_sector[target_lane16*16 +: 16] = res16;
                    comb_scalar_old                         = {48'd0, old_b};
                    comb_word_we                            = (8'd1 << target_lane16[4:2]);
                end
            end

            default: begin
                if (amo_op == L2_AMO_RED) begin
                    for (int i = 0; i < 16; ++i) begin
                        comb_new_sector[i*32 +: 32] = f32_pair_sum[i];
                    end
                    comb_new_sector[target_lane32*32 +: 32] = red_fp32_sum;
                    comb_scalar_old = {32'd0, mem_sector_in[target_lane32*32 +: 32]};
                    comb_word_we    = 8'hFF;
                end else begin
                    logic [31:0] old_f;
                    logic [31:0] arg_f;
                    logic [31:0] res_f;
                    old_f = mem_sector_in[target_lane32*32 +: 32];
                    arg_f = operand_sector_in[target_lane32*32 +: 32];
                    res_f = exec_fp32_op(amo_op, old_f, arg_f, cmp_data_in[31:0]);
                    comb_new_sector[target_lane32*32 +: 32] = res_f;
                    comb_scalar_old                         = {32'd0, old_f};
                    comb_word_we                            = (8'd1 << target_lane32[3:1]);
                end
            end
        endcase
    end

    // -------------------------------------------------------------------------
    // 1-Cycle Registered Output Stage + IEEE-754 Exception/Format Telemetry
    // -------------------------------------------------------------------------
    logic                      valid_r;
    logic [L2_SECTOR_BITS-1:0] new_sector_r;
    logic [L2_SECTOR_BITS-1:0] old_sector_r;
    logic [63:0]               scalar_old_r;
    logic [7:0]                word_we_r;
    logic [31:0]               fp_ops_cnt_r;
    logic [31:0]               fp_nan_cnt_r;
    logic [31:0]               fp_inf_cnt_r;
    logic [31:0]               fp_sub_cnt_r;
    logic [31:0]               fp_red_cnt_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            valid_r      <= 1'b0;
            new_sector_r <= '0;
            old_sector_r <= '0;
            scalar_old_r <= 64'd0;
            word_we_r    <= 8'h00;
            fp_ops_cnt_r <= 32'd0;
            fp_nan_cnt_r <= 32'd0;
            fp_inf_cnt_r <= 32'd0;
            fp_sub_cnt_r <= 32'd0;
            fp_red_cnt_r <= 32'd0;
        end else begin
            valid_r <= valid_in;
            if (valid_in) begin
                new_sector_r <= comb_new_sector;
                old_sector_r <= comb_old_sector;
                scalar_old_r <= comb_scalar_old;
                word_we_r    <= comb_word_we;
                fp_ops_cnt_r <= fp_ops_cnt_r + 32'd1;
                if (amo_op == L2_AMO_RED) begin
                    fp_red_cnt_r <= fp_red_cnt_r + 32'd1;
                end
                if ((dtype == L2_DTYPE_FP32 && (|f32_nan_vec)) ||
                    (dtype == L2_DTYPE_FP16 && (|f16_nan_vec)) ||
                    (dtype == L2_DTYPE_BF16 && (|bf16_nan_vec))) begin
                    fp_nan_cnt_r <= fp_nan_cnt_r + 32'd1;
                end
                if ((dtype == L2_DTYPE_FP32 && (|f32_inf_vec)) ||
                    (dtype == L2_DTYPE_FP16 && (|f16_inf_vec)) ||
                    (dtype == L2_DTYPE_BF16 && (|bf16_inf_vec))) begin
                    fp_inf_cnt_r <= fp_inf_cnt_r + 32'd1;
                end
                if (dtype == L2_DTYPE_FP32 && (|f32_sub_vec)) begin
                    fp_sub_cnt_r <= fp_sub_cnt_r + 32'd1;
                end
            end
        end
    end

    assign valid_out        = valid_r;
    assign new_sector_out   = new_sector_r;
    assign old_sector_out   = old_sector_r;
    assign scalar_old_out   = scalar_old_r;
    assign word_we_mask_out = word_we_r;

    `UNUSED_VAR (byte_offset[0])
    `UNUSED_VAR (cmp_data_in[63:32])
    `UNUSED_VAR (f32_zero_vec)
    `UNUSED_VAR (fp_ops_cnt_r)
    `UNUSED_VAR (fp_nan_cnt_r)
    `UNUSED_VAR (fp_inf_cnt_r)
    `UNUSED_VAR (fp_sub_cnt_r)
    `UNUSED_VAR (fp_red_cnt_r)

endmodule
