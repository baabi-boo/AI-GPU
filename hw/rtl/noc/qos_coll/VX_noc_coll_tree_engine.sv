// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Hardware Collective Reduction & Barrier Tree Engine:
// - Supports ALLREDUCE, BROADCAST, REDUCE_SCATTER, and BARRIER across up to
//   MAX_GROUPS (8) concurrent collective group IDs.
// - Tracks per-group expected child arrival bitmasks, partial payload state,
//   reduction opcode/datatype (INT32 16-lane, FP32 16-lane IEEE-754 RNE,
//   BF16 32-lane IEEE-754 RNE, INT32 MIN/MAX/AND/OR/XOR), and scatter slices.
// - Generates upstream parent reduction flits, root broadcast/scatter flits,
//   and barrier release notifications with full pipeline and error reporting.
module VX_noc_coll_tree_engine #(
    parameter int MESH_X     = VX_noc_pkg::NOC_ARCH_MESH_X,
    parameter int MESH_Y     = VX_noc_pkg::NOC_ARCH_MESH_Y,
    parameter int MAX_GROUPS = 8,
    parameter int NODE_ID    = 0
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    die_id,

    // Collective configuration / topology registration port
    input  logic                                    cfg_valid,
    input  logic [2:0]                              cfg_group_id,
    input  logic [1:0]                              cfg_coll_op,     // 0=ALLREDUCE, 1=BROADCAST, 2=REDUCE_SCATTER, 3=BARRIER
    input  logic [1:0]                              cfg_red_op,      // 0=ADD, 1=MIN, 2=MAX, 3=BITXOR
    input  VX_l2_moesi_pkg::l2_dtype_e              cfg_dtype,       // INT32, FP32, FP16, BF16
    input  logic [VX_noc_pkg::NOC_MAX_NODES-1:0]    cfg_child_mask,
    input  logic [VX_noc_pkg::NOC_MAX_NODES-1:0]    cfg_member_mask,
    input  VX_noc_pkg::noc_coord_t                  cfg_parent_coord,
    input  logic                                    cfg_is_root,
    input  logic [3:0]                              cfg_scatter_slice,
    input  logic [2:0]                              cfg_tree_depth,
    input  logic [15:0]                             cfg_timeout_cycles,

    // Local node partial vector injection (combines with arriving children)
    input  logic                                    local_contrib_valid,
    input  logic [2:0]                              local_contrib_group_id,
    input  logic [VX_noc_pkg::NOC_FLIT_DATA_W-1:0]  local_contrib_payload,

    // Ingress collective flit from NoC fabric / NIU
    input  VX_noc_pkg::noc_flit_t                   in_flit,
    output logic                                    in_ready,

    // Egress collective flit to NoC fabric / NIU
    output logic                                    coll_out_valid,
    output VX_noc_pkg::noc_flit_t                   coll_out_flit,
    input  logic                                    coll_out_ready,

    // Group completion, timeout & telemetry outputs
    output logic [MAX_GROUPS-1:0]                   group_active_out,
    output logic [MAX_GROUPS-1:0]                   group_done_pulse_out,
    output logic [MAX_GROUPS-1:0]                   group_err_out,
    output logic [MAX_GROUPS-1:0]                   group_timeout_out,
    output logic [MAX_GROUPS-1:0][15:0]             group_age_out,
    output logic [31:0]                             coll_ops_done_out,
    output logic [31:0]                             coll_flits_reduced_out,
    output logic [31:0]                             coll_barriers_done_out,
    output logic [31:0]                             coll_timeouts_out,
    output logic [3:0][31:0]                        coll_op_hist_out,
    output logic [31:0]                             coll_nan_events_out,
    output logic [31:0]                             coll_ecc_errors_out
);
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;

    localparam int NUM_NODES = MESH_X * MESH_Y;
    localparam int GRP_W     = (MAX_GROUPS > 1) ? $clog2(MAX_GROUPS) : 1;

    `STATIC_ASSERT(MAX_GROUPS >= 2 && MAX_GROUPS <= 8, ("MAX_GROUPS must be in 2..8"))
    `STATIC_ASSERT(NUM_NODES >= 1 && NUM_NODES <= NOC_MAX_NODES, ("NUM_NODES out of range"))

    // Collective operation encodings
    typedef enum logic [1:0] {
        COLL_ALLREDUCE      = 2'd0,
        COLL_BROADCAST      = 2'd1,
        COLL_REDUCE_SCATTER = 2'd2,
        COLL_BARRIER        = 2'd3
    } coll_op_e;

    typedef enum logic [1:0] {
        RED_ADD    = 2'd0,
        RED_MIN    = 2'd1,
        RED_MAX    = 2'd2,
        RED_BITXOR = 2'd3
    } red_op_e;

    typedef enum logic [2:0] {
        GRP_IDLE      = 3'd0,
        GRP_GATHER    = 3'd1,
        GRP_WAIT_ROOT = 3'd2,
        GRP_EMIT_UP   = 3'd3,
        GRP_EMIT_DOWN = 3'd4,
        GRP_DONE      = 3'd5
    } grp_state_e;

    localparam logic [31:0] FP32_CANON_QNAN = 32'h7FC0_0000;
    localparam logic [15:0] FP16_CANON_QNAN = 16'h7E00;
    localparam logic [15:0] BF16_CANON_QNAN = 16'h7FC0;
    localparam noc_coord_t  SELF_COORD      = noc_node_id_to_coord(NOC_NODE_ID_W'(NODE_ID), MESH_X);

    // -------------------------------------------------------------------------
    // Synthesizable IEEE-754 FP32 / FP16 / BF16 & INT32 Reduction Helpers
    // -------------------------------------------------------------------------
    function automatic logic payload_has_fp_nan(
        input l2_dtype_e                  dtype,
        input logic [NOC_FLIT_DATA_W-1:0] pay
    );
        logic found_nan;
        found_nan = 1'b0;
        if (dtype == L2_DTYPE_FP32) begin
            for (int lane = 0; lane < 16; ++lane) begin
                logic [30:0] mag32;
                mag32 = pay[lane*32 +: 31];
                if ((mag32[30:23] == 8'hFF) && (mag32[22:0] != 23'd0)) begin
                    found_nan = 1'b1;
                end
            end
        end else if (dtype == L2_DTYPE_BF16) begin
            for (int lane = 0; lane < 32; ++lane) begin
                logic [14:0] mag_bf16;
                mag_bf16 = pay[lane*16 +: 15];
                if ((mag_bf16[14:7] == 8'hFF) && (mag_bf16[6:0] != 7'd0)) begin
                    found_nan = 1'b1;
                end
            end
        end else if (dtype == L2_DTYPE_FP16) begin
            for (int lane = 0; lane < 32; ++lane) begin
                logic [14:0] mag_fp16;
                mag_fp16 = pay[lane*16 +: 15];
                if ((mag_fp16[14:10] == 5'h1F) && (mag_fp16[9:0] != 10'd0)) begin
                    found_nan = 1'b1;
                end
            end
        end
        return found_nan;
    endfunction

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
                if (m[9])      sh = 0;
                else if (m[8]) sh = 1;
                else if (m[7]) sh = 2;
                else if (m[6]) sh = 3;
                else if (m[5]) sh = 4;
                else if (m[4]) sh = 5;
                else if (m[3]) sh = 6;
                else if (m[2]) sh = 7;
                else if (m[1]) sh = 8;
                else           sh = 9;
                norm_m = m << sh;
                exp32  = 8'(127 - 15 - sh);
                man32  = norm_m[9] ? {norm_m[8:0], 14'd0} : 23'd0;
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

    function automatic logic [15:0] fp32_to_fp16_rne(input logic [31:0] f);
        logic              s;
        logic [7:0]        e;
        logic [22:0]       m;
        logic signed [9:0] e_unbiased;
        s = f[31];
        e = f[30:23];
        m = f[22:0];
        if (e == 8'hFF) begin
            return (m == 23'd0) ? {s, 5'h1F, 10'd0} : FP16_CANON_QNAN;
        end else if (e == 8'h00) begin
            return {s, 15'd0};
        end
        e_unbiased = $signed({2'b00, e}) - 10'sd127;
        if (e_unbiased > 10'sd15) begin
            return {s, 5'h1F, 10'd0};
        end else if (e_unbiased < -10'sd14) begin
            return {s, 15'd0};
        end else begin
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
        end
    endfunction

    function automatic logic [31:0] bf16_to_fp32(input logic [15:0] b);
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

    function automatic logic [4:0] lzc27(input logic [26:0] v);
        if (v[26])      return 5'd0;
        else if (v[25]) return 5'd1;
        else if (v[24]) return 5'd2;
        else if (v[23]) return 5'd3;
        else if (v[22]) return 5'd4;
        else if (v[21]) return 5'd5;
        else if (v[20]) return 5'd6;
        else if (v[19]) return 5'd7;
        else if (v[18]) return 5'd8;
        else if (v[17]) return 5'd9;
        else if (v[16]) return 5'd10;
        else if (v[15]) return 5'd11;
        else if (v[14]) return 5'd12;
        else if (v[13]) return 5'd13;
        else if (v[12]) return 5'd14;
        else if (v[11]) return 5'd15;
        else if (v[10]) return 5'd16;
        else if (v[9])  return 5'd17;
        else if (v[8])  return 5'd18;
        else if (v[7])  return 5'd19;
        else if (v[6])  return 5'd20;
        else if (v[5])  return 5'd21;
        else if (v[4])  return 5'd22;
        else if (v[3])  return 5'd23;
        else if (v[2])  return 5'd24;
        else if (v[1])  return 5'd25;
        else if (v[0])  return 5'd26;
        else            return 5'd27;
    endfunction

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
            return (sa != sb) ? FP32_CANON_QNAN : {sa, 8'hFF, 23'd0};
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

            if (eff_sub) begin
                sum_ext = {1'b0, big_ext} - {1'b0, sml_aligned};
            end else begin
                sum_ext = {1'b0, big_ext} + {1'b0, sml_aligned};
            end

            if (sum_ext == 29'd0) begin
                return 32'd0;
            end else begin
                logic [26:0]       norm_sig;
                logic signed [9:0] norm_exp;
                logic              g_bit, r_bit, s_bit, rnd_up;
                logic [24:0]       rounded_sig;

                norm_exp = $signed({2'b00, e_big});
                if (sum_ext[27]) begin
                    norm_sig = {sum_ext[27:2], (sum_ext[1] | sum_ext[0])};
                    norm_exp = norm_exp + 10'sd1;
                end else begin
                    logic [4:0]        lzc_raw;
                    logic signed [9:0] max_sh;
                    logic [4:0]        eff_sh;
                    lzc_raw = lzc27(sum_ext[26:0]);
                    max_sh  = (norm_exp > 10'sd1) ? (norm_exp - 10'sd1) : 10'sd0;
                    eff_sh  = ($signed({5'd0, lzc_raw}) > max_sh) ? max_sh[4:0] : lzc_raw;
                    norm_sig = sum_ext[26:0] << eff_sh;
                    norm_exp = norm_exp - $signed({5'd0, eff_sh});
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

    function automatic logic [31:0] int32_reduce_lane(
        input red_op_e     op,
        input logic [31:0] acc,
        input logic [31:0] inc
    );
        logic signed [31:0] s_acc;
        logic signed [31:0] s_inc;
        s_acc = $signed(acc);
        s_inc = $signed(inc);
        case (op)
            RED_ADD:    return acc + inc;
            RED_MIN:    return (s_acc < s_inc) ? acc : inc;
            RED_MAX:    return (s_acc > s_inc) ? acc : inc;
            RED_BITXOR: return acc ^ inc;
            default:    return acc + inc;
        endcase
    endfunction

    function automatic logic [63:0] int64_reduce_lane(
        input red_op_e     op,
        input logic [63:0] acc,
        input logic [63:0] inc
    );
        logic signed [63:0] s_acc;
        logic signed [63:0] s_inc;
        s_acc = $signed(acc);
        s_inc = $signed(inc);
        case (op)
            RED_ADD:    return acc + inc;
            RED_MIN:    return (s_acc < s_inc) ? acc : inc;
            RED_MAX:    return (s_acc > s_inc) ? acc : inc;
            RED_BITXOR: return acc ^ inc;
            default:    return acc + inc;
        endcase
    endfunction

    function automatic logic [31:0] fp32_reduce_lane(
        input red_op_e     op,
        input logic [31:0] acc,
        input logic [31:0] inc
    );
        case (op)
            RED_ADD:    return fp32_add_rne(acc, inc);
            RED_MIN:    return fp32_minmax(acc, inc, 1'b0);
            RED_MAX:    return fp32_minmax(acc, inc, 1'b1);
            RED_BITXOR: return acc ^ inc;
            default:    return fp32_add_rne(acc, inc);
        endcase
    endfunction

    function automatic logic [NOC_FLIT_DATA_W-1:0] reduce_payload(
        input l2_dtype_e                  dtype,
        input red_op_e                    op,
        input logic [NOC_FLIT_DATA_W-1:0] acc_pay,
        input logic [NOC_FLIT_DATA_W-1:0] new_pay
    );
        logic [NOC_FLIT_DATA_W-1:0] out_pay;
        out_pay = acc_pay;
        if (dtype == L2_DTYPE_FP32) begin
            for (int lane = 0; lane < 16; ++lane) begin
                out_pay[lane*32 +: 32] = fp32_reduce_lane(
                    op, acc_pay[lane*32 +: 32], new_pay[lane*32 +: 32]);
            end
        end else if (dtype == L2_DTYPE_INT64) begin
            for (int lane = 0; lane < 8; ++lane) begin
                out_pay[lane*64 +: 64] = int64_reduce_lane(
                    op, acc_pay[lane*64 +: 64], new_pay[lane*64 +: 64]);
            end
        end else if (dtype == L2_DTYPE_FP16) begin
            for (int lane = 0; lane < 32; ++lane) begin
                logic [31:0] a32;
                logic [31:0] b32;
                logic [31:0] r32;
                a32 = fp16_to_fp32(acc_pay[lane*16 +: 16]);
                b32 = fp16_to_fp32(new_pay[lane*16 +: 16]);
                r32 = fp32_reduce_lane(op, a32, b32);
                out_pay[lane*16 +: 16] = fp32_to_fp16_rne(r32);
            end
        end else if (dtype == L2_DTYPE_BF16) begin
            for (int lane = 0; lane < 32; ++lane) begin
                logic [31:0] a32;
                logic [31:0] b32;
                logic [31:0] r32;
                a32 = bf16_to_fp32(acc_pay[lane*16 +: 16]);
                b32 = bf16_to_fp32(new_pay[lane*16 +: 16]);
                r32 = fp32_reduce_lane(op, a32, b32);
                out_pay[lane*16 +: 16] = fp32_to_bf16_rne(r32);
            end
        end else begin
            // Default and INT32: 16-lane 32-bit integer reduction
            for (int lane = 0; lane < 16; ++lane) begin
                out_pay[lane*32 +: 32] = int32_reduce_lane(
                    op, acc_pay[lane*32 +: 32], new_pay[lane*32 +: 32]);
            end
        end
        return out_pay;
    endfunction

    // -------------------------------------------------------------------------
    // Per-Group State Storage (8 Concurrent Collective Tree Contexts)
    // -------------------------------------------------------------------------
    grp_state_e [MAX_GROUPS-1:0]                     grp_state_r;
    coll_op_e   [MAX_GROUPS-1:0]                     grp_coll_op_r;
    red_op_e    [MAX_GROUPS-1:0]                     grp_red_op_r;
    l2_dtype_e  [MAX_GROUPS-1:0]                     grp_dtype_r;
    logic       [MAX_GROUPS-1:0][NOC_MAX_NODES-1:0]  grp_exp_child_r;
    logic       [MAX_GROUPS-1:0][NOC_MAX_NODES-1:0]  grp_arr_child_r;
    logic       [MAX_GROUPS-1:0][NOC_MAX_NODES-1:0]  grp_member_mask_r;
    noc_coord_t [MAX_GROUPS-1:0]                     grp_parent_r;
    logic       [MAX_GROUPS-1:0]                     grp_is_root_r;
    logic       [MAX_GROUPS-1:0][3:0]                grp_scatter_slice_r;
    logic       [MAX_GROUPS-1:0][2:0]                grp_tree_depth_r;
    logic       [MAX_GROUPS-1:0]                     grp_has_data_r;
    logic       [MAX_GROUPS-1:0]                     grp_local_done_r;
    logic       [MAX_GROUPS-1:0]                     grp_err_r;
    logic       [MAX_GROUPS-1:0]                     grp_timeout_r;
    logic       [MAX_GROUPS-1:0][15:0]               grp_age_r;
    logic       [MAX_GROUPS-1:0][NOC_SEQ_W-1:0]      grp_seq_r;
    logic       [MAX_GROUPS-1:0][NOC_FLIT_DATA_W-1:0] grp_acc_pay_r;

    logic [15:0]                                     timeout_limit_r;
    logic [MAX_GROUPS-1:0]                           grp_done_pulse_r;
    logic [31:0]                                     ops_done_cnt_r;
    logic [31:0]                                     flits_red_cnt_r;
    logic [31:0]                                     barriers_done_cnt_r;
    logic [31:0]                                     timeouts_cnt_r;
    logic [3:0][31:0]                                op_hist_cnt_r;
    logic [31:0]                                     nan_events_cnt_r;
    logic [31:0]                                     ecc_err_cnt_r;

    // Decoded incoming flit fields
    logic [GRP_W-1:0]           in_grp_id;
    logic [NOC_NODE_ID_W-1:0]   in_src_node;
    logic                       in_is_coll;
    logic                       in_is_bcast_dn;
    logic                       in_is_valid_src;
    logic [NOC_MAX_NODES-1:0]   in_src_onehot;
    logic                       in_accept;

    // Egress arbitration across ready-to-emit groups
    logic                       emit_cand_valid;
    logic [GRP_W-1:0]           emit_cand_grp;
    logic                       emit_is_down;
    logic [GRP_W-1:0]           emit_rr_r;

    // Output skid/holding register
    logic                       out_valid_r;
    noc_flit_t                  out_flit_r;

    always_comb begin
        in_grp_id       = in_flit.hdr.pkt_id[GRP_W-1:0];
        in_src_node     = noc_coord_to_node_id(in_flit.hdr.src, MESH_X);
        // Cache tensor reductions share this opcode, but carry a separate
        // HEAD and TAIL. Collectives carry their entire contribution in one flit.
        in_is_coll      = in_flit.valid && (in_flit.hdr.vn == VN_REQ) &&
                          (in_flit.hdr.flit_type == FLIT_HEAD_TAIL) &&
                          ((in_flit.hdr.coh_op == NOC_COH_OP_W'(COH_REQ_TENSOR_RED)) ||
                           (in_flit.hdr.mcast_en && (grp_state_r[in_grp_id] != GRP_IDLE)));
        in_is_bcast_dn  = in_flit.hdr.pkt_id[7];
        in_is_valid_src = (int'(in_src_node) < NOC_MAX_NODES);
        in_src_onehot   = '0;
        if (in_is_valid_src) begin
            in_src_onehot[in_src_node[3:0]] = 1'b1;
        end

        in_ready  = 1'b1;
        in_accept = in_is_coll && in_ready;

        // Round-robin select among groups in GRP_EMIT_UP or GRP_EMIT_DOWN
        emit_cand_valid = 1'b0;
        emit_cand_grp   = '0;
        emit_is_down    = 1'b0;
        for (int off = 0; off < MAX_GROUPS; ++off) begin
            logic [GRP_W-1:0] g_idx;
            g_idx = GRP_W'((int'(emit_rr_r) + off) % MAX_GROUPS);
            if (!emit_cand_valid &&
                ((grp_state_r[g_idx] == GRP_EMIT_UP) || (grp_state_r[g_idx] == GRP_EMIT_DOWN))) begin
                emit_cand_valid = 1'b1;
                emit_cand_grp   = g_idx;
                emit_is_down    = (grp_state_r[g_idx] == GRP_EMIT_DOWN);
            end
        end
    end

    // Build collective egress flit for selected group
    function automatic noc_flit_t build_coll_flit(
        input logic [GRP_W-1:0]           g_id,
        input coll_op_e                   c_op,
        input logic                       is_down,
        input noc_coord_t                 parent_c,
        input logic [NOC_MAX_NODES-1:0]   member_m,
        input logic [NOC_MAX_NODES-1:0]   child_m,
        input logic [3:0]                 scatter_s,
        input logic [2:0]                 tree_d,
        input logic [NOC_SEQ_W-1:0]       seq_n,
        input logic [NOC_FLIT_DATA_W-1:0] pay,
        input logic                       d_id
    );
        noc_flit_t fl;
        noc_flit_hdr_t hdr;
        logic [NOC_FLIT_DATA_W-1:0] masked_pay;
        logic [63:0] acc_xor;

        fl  = '0;
        hdr = '0;

        hdr.flit_type = FLIT_HEAD_TAIL;
        hdr.vn        = VN_REQ;
        hdr.qos       = QOS_HIGH;
        hdr.die_id    = d_id;
        hdr.src       = SELF_COORD;
        hdr.seq_num   = seq_n;
        hdr.coh_op    = NOC_COH_OP_W'(COH_REQ_TENSOR_RED);
        hdr.pkt_id    = {is_down, tree_d[0], c_op, tree_d[2] ^ tree_d[1], g_id};

        if (is_down) begin
            hdr.route_mode = ROUTE_MCAST_XY;
            hdr.dst        = SELF_COORD;
            hdr.mcast_en   = 1'b1;
            hdr.mcast_mask = (member_m != '0) ? member_m : child_m;
        end else begin
            hdr.route_mode = ROUTE_XY;
            hdr.dst        = parent_c;
            hdr.mcast_en   = 1'b0;
            hdr.mcast_mask = '0;
        end

        if ((c_op == COLL_REDUCE_SCATTER) && is_down) begin
            masked_pay = '0;
            masked_pay[31:0] = pay[int'(scatter_s)*32 +: 32];
        end else if (c_op == COLL_BARRIER) begin
            masked_pay = '0;
            masked_pay[NOC_MAX_NODES-1:0] = member_m | child_m;
        end else begin
            masked_pay = pay;
        end

        hdr.hdr_ecc = noc_hdr_ecc_calc(hdr);
        acc_xor     = masked_pay[63:0]   ^ masked_pay[127:64]  ^ masked_pay[191:128] ^ masked_pay[255:192] ^
                      masked_pay[319:256] ^ masked_pay[383:320] ^ masked_pay[447:384] ^ masked_pay[511:448];

        fl.valid    = 1'b1;
        fl.hdr      = hdr;
        fl.payload  = masked_pay;
        fl.data_ecc = noc_secded8_parity(acc_xor);
        return fl;
    endfunction

    // Sequential tree state machine, payload accumulator, watchdog & output scheduler
    always_ff @(posedge clk) begin
        if (reset) begin
            for (int g = 0; g < MAX_GROUPS; ++g) begin
                grp_state_r[g]         <= GRP_IDLE;
                grp_coll_op_r[g]       <= COLL_ALLREDUCE;
                grp_red_op_r[g]        <= RED_ADD;
                grp_dtype_r[g]         <= L2_DTYPE_INT32;
                grp_exp_child_r[g]     <= '0;
                grp_arr_child_r[g]     <= '0;
                grp_member_mask_r[g]   <= '0;
                grp_parent_r[g]        <= '0;
                grp_is_root_r[g]       <= 1'b0;
                grp_scatter_slice_r[g] <= 4'd0;
                grp_tree_depth_r[g]    <= 3'd0;
                grp_has_data_r[g]      <= 1'b0;
                grp_local_done_r[g]    <= 1'b0;
                grp_err_r[g]           <= 1'b0;
                grp_timeout_r[g]       <= 1'b0;
                grp_age_r[g]           <= 16'd0;
                grp_seq_r[g]           <= '0;
                grp_acc_pay_r[g]       <= '0;
            end
            timeout_limit_r     <= 16'd512;
            grp_done_pulse_r    <= '0;
            ops_done_cnt_r      <= 32'd0;
            flits_red_cnt_r     <= 32'd0;
            barriers_done_cnt_r <= 32'd0;
            timeouts_cnt_r      <= 32'd0;
            op_hist_cnt_r       <= '0;
            nan_events_cnt_r    <= 32'd0;
            ecc_err_cnt_r       <= 32'd0;
            emit_rr_r           <= '0;
            out_valid_r         <= 1'b0;
            out_flit_r          <= '0;
        end else begin
            grp_done_pulse_r <= '0;

            if (out_valid_r && coll_out_ready) begin
                out_valid_r <= 1'b0;
            end

            // Register / arm a collective tree context
            if (cfg_valid) begin
                logic [GRP_W-1:0] cg;
                cg = cfg_group_id[GRP_W-1:0];
                grp_coll_op_r[cg]       <= coll_op_e'(cfg_coll_op);
                grp_red_op_r[cg]        <= red_op_e'(cfg_red_op);
                grp_dtype_r[cg]         <= cfg_dtype;
                grp_exp_child_r[cg]     <= cfg_child_mask;
                grp_arr_child_r[cg]     <= '0;
                grp_member_mask_r[cg]   <= cfg_member_mask;
                grp_parent_r[cg]        <= cfg_parent_coord;
                grp_is_root_r[cg]       <= cfg_is_root;
                grp_scatter_slice_r[cg] <= cfg_scatter_slice;
                grp_tree_depth_r[cg]    <= cfg_tree_depth;
                grp_has_data_r[cg]      <= 1'b0;
                grp_local_done_r[cg]    <= 1'b0;
                grp_err_r[cg]           <= 1'b0;
                grp_timeout_r[cg]       <= 1'b0;
                grp_age_r[cg]           <= 16'd0;
                grp_acc_pay_r[cg]       <= '0;

                if (cfg_timeout_cycles != 16'd0) begin
                    timeout_limit_r <= cfg_timeout_cycles;
                end

                if ((coll_op_e'(cfg_coll_op) == COLL_BROADCAST) && !cfg_is_root) begin
                    grp_state_r[cg] <= GRP_WAIT_ROOT;
                end else begin
                    grp_state_r[cg] <= GRP_GATHER;
                end
            end

            // Optional local-node contribution injection into active group
            if (local_contrib_valid) begin
                logic [GRP_W-1:0] lg;
                lg = local_contrib_group_id[GRP_W-1:0];
                if ((grp_state_r[lg] == GRP_GATHER) && !grp_local_done_r[lg]) begin
                    logic [NOC_FLIT_DATA_W-1:0] loc_pay;
                    grp_local_done_r[lg] <= 1'b1;
                    if (!grp_has_data_r[lg]) begin
                        loc_pay = local_contrib_payload;
                    end else begin
                        loc_pay = reduce_payload(
                            grp_dtype_r[lg], grp_red_op_r[lg], grp_acc_pay_r[lg], local_contrib_payload);
                    end
                    grp_acc_pay_r[lg]  <= loc_pay;
                    grp_has_data_r[lg] <= 1'b1;

                    if (grp_exp_child_r[lg] == '0) begin
                        grp_seq_r[lg] <= grp_seq_r[lg] + NOC_SEQ_W'(1);
                        grp_state_r[lg] <= grp_is_root_r[lg] ? GRP_EMIT_DOWN : GRP_EMIT_UP;
                    end
                end
            end

            // Process incoming collective flit
            if (in_accept) begin
                logic [GRP_W-1:0]           g;
                logic [NOC_MAX_NODES-1:0]   next_arr;
                logic                       all_arrived;
                logic [NOC_FLIT_DATA_W-1:0] next_pay;
                logic [63:0]                in_pay_xor;
                logic [NOC_FLIT_ECC_W-1:0]  in_ecc_syn;
                logic                       in_ecc_err;

                g = in_grp_id;
                flits_red_cnt_r <= flits_red_cnt_r + 32'd1;
                in_pay_xor = in_flit.payload[63:0]    ^ in_flit.payload[127:64]  ^
                             in_flit.payload[191:128] ^ in_flit.payload[255:192] ^
                             in_flit.payload[319:256] ^ in_flit.payload[383:320] ^
                             in_flit.payload[447:384] ^ in_flit.payload[511:448];
                in_ecc_syn = noc_secded8_syndrome(in_pay_xor, in_flit.data_ecc);
                in_ecc_err = (in_ecc_syn != '0) && ((^in_ecc_syn) == 1'b0);

                if (in_ecc_err) begin
                    ecc_err_cnt_r <= ecc_err_cnt_r + 32'd1;
                end

                if (!in_is_valid_src || in_flit.hdr.poison || in_ecc_err) begin
                    grp_err_r[g] <= 1'b1;
                end else if (in_is_bcast_dn && (grp_state_r[g] == GRP_WAIT_ROOT)) begin
                    grp_acc_pay_r[g]  <= in_flit.payload;
                    grp_has_data_r[g] <= 1'b1;
                    grp_seq_r[g]      <= grp_seq_r[g] + NOC_SEQ_W'(1);
                    if ((grp_exp_child_r[g] != '0) || (grp_member_mask_r[g] != '0)) begin
                        grp_state_r[g] <= GRP_EMIT_DOWN;
                    end else begin
                        grp_state_r[g]                  <= GRP_DONE;
                        grp_done_pulse_r[g]             <= 1'b1;
                        ops_done_cnt_r                  <= ops_done_cnt_r + 32'd1;
                        op_hist_cnt_r[grp_coll_op_r[g]] <= op_hist_cnt_r[grp_coll_op_r[g]] + 32'd1;
                        if (grp_coll_op_r[g] == COLL_BARRIER) begin
                            barriers_done_cnt_r <= barriers_done_cnt_r + 32'd1;
                        end
                    end
                end else if (grp_state_r[g] == GRP_GATHER) begin
                    next_arr = grp_arr_child_r[g] | in_src_onehot;
                    grp_arr_child_r[g] <= next_arr;
                    if (payload_has_fp_nan(grp_dtype_r[g], in_flit.payload)) begin
                        nan_events_cnt_r <= nan_events_cnt_r + 32'd1;
                    end

                    if (grp_coll_op_r[g] == COLL_BARRIER) begin
                        next_pay = grp_acc_pay_r[g] | in_flit.payload;
                    end else if (grp_coll_op_r[g] == COLL_BROADCAST) begin
                        next_pay = in_flit.payload;
                    end else if (!grp_has_data_r[g]) begin
                        next_pay = in_flit.payload;
                    end else begin
                        next_pay = reduce_payload(
                            grp_dtype_r[g], grp_red_op_r[g], grp_acc_pay_r[g], in_flit.payload);
                    end

                    grp_acc_pay_r[g]  <= next_pay;
                    grp_has_data_r[g] <= 1'b1;

                    all_arrived = ((next_arr & grp_exp_child_r[g]) == grp_exp_child_r[g]);
                    if (all_arrived) begin
                        grp_seq_r[g] <= grp_seq_r[g] + NOC_SEQ_W'(1);
                        grp_state_r[g] <= grp_is_root_r[g] ? GRP_EMIT_DOWN : GRP_EMIT_UP;
                    end
                end else if (grp_state_r[g] == GRP_IDLE) begin
                    grp_acc_pay_r[g]  <= in_flit.payload;
                    grp_has_data_r[g] <= 1'b1;
                    grp_parent_r[g]   <= in_flit.hdr.dst;
                    grp_state_r[g]    <= GRP_EMIT_UP;
                end
            end

            // Per-group active age tracking & gather timeout watchdog
            for (int g = 0; g < MAX_GROUPS; ++g) begin
                if ((grp_state_r[g] == GRP_GATHER) || (grp_state_r[g] == GRP_WAIT_ROOT)) begin
                    if (grp_age_r[g] != 16'hFFFF) begin
                        grp_age_r[g] <= grp_age_r[g] + 16'd1;
                    end
                    if ((grp_age_r[g] >= timeout_limit_r) && !grp_timeout_r[g]) begin
                        grp_timeout_r[g] <= 1'b1;
                        timeouts_cnt_r   <= timeouts_cnt_r + 32'd1;
                    end
                end
            end

            // Launch next egress collective flit if output register is free (or draining)
            if (emit_cand_valid && (!out_valid_r || coll_out_ready)) begin
                logic [GRP_W-1:0] eg;
                eg = emit_cand_grp;

                out_valid_r <= 1'b1;
                out_flit_r  <= build_coll_flit(
                    eg,
                    grp_coll_op_r[eg],
                    emit_is_down,
                    grp_parent_r[eg],
                    grp_member_mask_r[eg],
                    grp_exp_child_r[eg],
                    grp_scatter_slice_r[eg],
                    grp_tree_depth_r[eg],
                    grp_seq_r[eg],
                    grp_acc_pay_r[eg],
                    die_id
                );

                emit_rr_r <= GRP_W'((int'(eg) + 1) % MAX_GROUPS);

                if (emit_is_down) begin
                    grp_state_r[eg]                  <= GRP_DONE;
                    grp_done_pulse_r[eg]             <= 1'b1;
                    ops_done_cnt_r                   <= ops_done_cnt_r + 32'd1;
                    op_hist_cnt_r[grp_coll_op_r[eg]] <= op_hist_cnt_r[grp_coll_op_r[eg]] + 32'd1;
                    if (grp_coll_op_r[eg] == COLL_BARRIER) begin
                        barriers_done_cnt_r <= barriers_done_cnt_r + 32'd1;
                    end
                end else begin
                    if ((grp_coll_op_r[eg] == COLL_ALLREDUCE) || (grp_coll_op_r[eg] == COLL_BARRIER)) begin
                        grp_state_r[eg] <= GRP_WAIT_ROOT;
                    end else begin
                        grp_state_r[eg]                  <= GRP_DONE;
                        grp_done_pulse_r[eg]             <= 1'b1;
                        ops_done_cnt_r                   <= ops_done_cnt_r + 32'd1;
                        op_hist_cnt_r[grp_coll_op_r[eg]] <= op_hist_cnt_r[grp_coll_op_r[eg]] + 32'd1;
                    end
                end
            end

            // Auto-recycle GRP_DONE back to GRP_IDLE after completion pulse
            for (int g = 0; g < MAX_GROUPS; ++g) begin
                if (grp_state_r[g] == GRP_DONE) begin
                    grp_state_r[g]      <= GRP_IDLE;
                    grp_arr_child_r[g]  <= '0;
                    grp_has_data_r[g]   <= 1'b0;
                    grp_local_done_r[g] <= 1'b0;
                end
            end
        end
    end

    always_comb begin
        for (int g = 0; g < MAX_GROUPS; ++g) begin
            group_active_out[g] = (grp_state_r[g] != GRP_IDLE);
        end
    end

    assign coll_out_valid         = out_valid_r;
    assign coll_out_flit          = out_flit_r;
    assign group_done_pulse_out   = grp_done_pulse_r;
    assign group_err_out          = grp_err_r;
    assign group_timeout_out      = grp_timeout_r;
    assign group_age_out          = grp_age_r;
    assign coll_ops_done_out      = ops_done_cnt_r;
    assign coll_flits_reduced_out = flits_red_cnt_r;
    assign coll_barriers_done_out = barriers_done_cnt_r;
    assign coll_timeouts_out      = timeouts_cnt_r;
    assign coll_op_hist_out       = op_hist_cnt_r;
    assign coll_nan_events_out    = nan_events_cnt_r;
    assign coll_ecc_errors_out    = ecc_err_cnt_r;

    `UNUSED_VAR (cfg_group_id)
    `UNUSED_VAR (local_contrib_group_id)

`ifdef SIMULATION
    `RUNTIME_ASSERT(!out_valid_r || out_flit_r.valid,
                    ("VX_noc_coll_tree_engine: valid coll_out_flit must carry valid=1"))
`endif

endmodule
