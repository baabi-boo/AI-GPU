// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_atomic_int_alu (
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
    // Synthesizable Integer Atomic & Collective Reduction ALU
    // -------------------------------------------------------------------------
    // Supports INT32 (16 lanes/sector) and INT64 (8 lanes/sector):
    //   - Scalar RMW: ADD, MIN (signed), MAX (signed), AND, OR, XOR, SWAP, CAS
    //   - Collective Reduction (L2_AMO_RED): parallel tree sum + max across all
    //     active lanes, with saturating/wrap diagnostics and per-word byte mask.
    // -------------------------------------------------------------------------
    function automatic logic [31:0] exec_int32_op(
        input l2_amo_op_e  op,
        input logic [31:0] old_v,
        input logic [31:0] arg_v,
        input logic [31:0] cmp_v
    );
        logic signed [31:0] s_old;
        logic signed [31:0] s_arg;
        s_old = $signed(old_v);
        s_arg = $signed(arg_v);
        case (op)
            L2_AMO_ADD:  return old_v + arg_v;
            L2_AMO_MIN:  return (s_old < s_arg) ? old_v : arg_v;
            L2_AMO_MAX:  return (s_old > s_arg) ? old_v : arg_v;
            L2_AMO_AND:  return old_v & arg_v;
            L2_AMO_OR:   return old_v | arg_v;
            L2_AMO_XOR:  return old_v ^ arg_v;
            L2_AMO_SWAP: return arg_v;
            L2_AMO_CAS:  return (old_v == cmp_v) ? arg_v : old_v;
            default:     return old_v;
        endcase
    endfunction

    function automatic logic [63:0] exec_int64_op(
        input l2_amo_op_e  op,
        input logic [63:0] old_v,
        input logic [63:0] arg_v,
        input logic [63:0] cmp_v
    );
        logic signed [63:0] s_old;
        logic signed [63:0] s_arg;
        s_old = $signed(old_v);
        s_arg = $signed(arg_v);
        case (op)
            L2_AMO_ADD:  return old_v + arg_v;
            L2_AMO_MIN:  return (s_old < s_arg) ? old_v : arg_v;
            L2_AMO_MAX:  return (s_old > s_arg) ? old_v : arg_v;
            L2_AMO_AND:  return old_v & arg_v;
            L2_AMO_OR:   return old_v | arg_v;
            L2_AMO_XOR:  return old_v ^ arg_v;
            L2_AMO_SWAP: return arg_v;
            L2_AMO_CAS:  return (old_v == cmp_v) ? arg_v : old_v;
            default:     return old_v;
        endcase
    endfunction

    logic [3:0] target_lane32;
    logic [2:0] target_lane64;
    assign target_lane32 = byte_offset[5:2];
    assign target_lane64 = byte_offset[5:3];

    // Parallel per-lane arithmetic units (16 x INT32, 8 x INT64)
    logic [15:0][31:0] lane32_sum;
    logic [15:0][31:0] lane32_smin;
    logic [15:0][31:0] lane32_smax;
    logic [15:0][31:0] lane32_umin;
    logic [15:0][31:0] lane32_umax;
    logic [15:0]       lane32_ovf;

    logic [7:0][63:0]  lane64_sum;
    logic [7:0][63:0]  lane64_smin;
    logic [7:0][63:0]  lane64_smax;
    logic [7:0][63:0]  lane64_umin;
    logic [7:0][63:0]  lane64_umax;
    logic [7:0]        lane64_ovf;

    for (genvar i = 0; i < 16; ++i) begin : g_int32_lanes
        logic [31:0]        a32, b32;
        logic signed [31:0] sa32, sb32;
        assign a32  = mem_sector_in[i*32 +: 32];
        assign b32  = operand_sector_in[i*32 +: 32];
        assign sa32 = $signed(a32);
        assign sb32 = $signed(b32);

        assign lane32_sum[i]  = a32 + b32;
        assign lane32_smin[i] = (sa32 < sb32) ? a32 : b32;
        assign lane32_smax[i] = (sa32 > sb32) ? a32 : b32;
        assign lane32_umin[i] = (a32 < b32) ? a32 : b32;
        assign lane32_umax[i] = (a32 > b32) ? a32 : b32;
        assign lane32_ovf[i]  = (a32[31] == b32[31]) && (lane32_sum[i][31] != a32[31]);
    end

    for (genvar i = 0; i < 8; ++i) begin : g_int64_lanes
        logic [63:0]        a64, b64;
        logic signed [63:0] sa64, sb64;
        assign a64  = mem_sector_in[i*64 +: 64];
        assign b64  = operand_sector_in[i*64 +: 64];
        assign sa64 = $signed(a64);
        assign sb64 = $signed(b64);

        assign lane64_sum[i]  = a64 + b64;
        assign lane64_smin[i] = (sa64 < sb64) ? a64 : b64;
        assign lane64_smax[i] = (sa64 > sb64) ? a64 : b64;
        assign lane64_umin[i] = (a64 < b64) ? a64 : b64;
        assign lane64_umax[i] = (a64 > b64) ? a64 : b64;
        assign lane64_ovf[i]  = (a64[63] == b64[63]) && (lane64_sum[i][63] != a64[63]);
    end

    // Tree reductions across 16x32b and 8x64b lanes (sum + signed max/min)
    logic [31:0] red32_sum;
    logic [31:0] red32_max;
    logic [63:0] red64_sum;
    logic [63:0] red64_max;

    always_comb begin
        logic [7:0][31:0] l1_32, m1_32;
        logic [3:0][31:0] l2_32, m2_32;
        logic [1:0][31:0] l3_32, m3_32;
        logic [3:0][63:0] l1_64, m1_64;
        logic [1:0][63:0] l2_64, m2_64;

        for (int i = 0; i < 8; ++i) begin
            l1_32[i] = lane32_sum[2*i] + lane32_sum[2*i+1];
            m1_32[i] = ($signed(lane32_smax[2*i]) > $signed(lane32_smax[2*i+1]))
                       ? lane32_smax[2*i] : lane32_smax[2*i+1];
        end
        for (int i = 0; i < 4; ++i) begin
            l2_32[i] = l1_32[2*i] + l1_32[2*i+1];
            m2_32[i] = ($signed(m1_32[2*i]) > $signed(m1_32[2*i+1])) ? m1_32[2*i] : m1_32[2*i+1];
        end
        for (int i = 0; i < 2; ++i) begin
            l3_32[i] = l2_32[2*i] + l2_32[2*i+1];
            m3_32[i] = ($signed(m2_32[2*i]) > $signed(m2_32[2*i+1])) ? m2_32[2*i] : m2_32[2*i+1];
        end
        red32_sum = l3_32[0] + l3_32[1];
        red32_max = ($signed(m3_32[0]) > $signed(m3_32[1])) ? m3_32[0] : m3_32[1];

        for (int i = 0; i < 4; ++i) begin
            l1_64[i] = lane64_sum[2*i] + lane64_sum[2*i+1];
            m1_64[i] = ($signed(lane64_smax[2*i]) > $signed(lane64_smax[2*i+1]))
                       ? lane64_smax[2*i] : lane64_smax[2*i+1];
        end
        for (int i = 0; i < 2; ++i) begin
            l2_64[i] = l1_64[2*i] + l1_64[2*i+1];
            m2_64[i] = ($signed(m1_64[2*i]) > $signed(m1_64[2*i+1])) ? m1_64[2*i] : m1_64[2*i+1];
        end
        red64_sum = l2_64[0] + l2_64[1];
        red64_max = ($signed(m2_64[0]) > $signed(m2_64[1])) ? m2_64[0] : m2_64[1];
    end

    logic [L2_SECTOR_BITS-1:0] comb_new_sector;
    logic [L2_SECTOR_BITS-1:0] comb_old_sector;
    logic [63:0]               comb_scalar_old;
    logic [7:0]                comb_word_we;
    logic [63:0]               old_w64;
    logic [63:0]               arg_w64;
    logic [63:0]               res_w64;
    logic [31:0]               old_w32;
    logic [31:0]               arg_w32;
    logic [31:0]               res_w32;
    logic                      comb_cas_hit;

    always_comb begin
        comb_new_sector = mem_sector_in;
        comb_old_sector = mem_sector_in;
        comb_scalar_old = 64'd0;
        comb_word_we    = 8'h00;

        old_w64 = mem_sector_in[target_lane64*64 +: 64];
        arg_w64 = operand_sector_in[target_lane64*64 +: 64];
        res_w64 = exec_int64_op(amo_op, old_w64, arg_w64, cmp_data_in);

        old_w32 = mem_sector_in[target_lane32*32 +: 32];
        arg_w32 = operand_sector_in[target_lane32*32 +: 32];
        res_w32 = exec_int32_op(amo_op, old_w32, arg_w32, cmp_data_in[31:0]);

        if (dtype == L2_DTYPE_INT64) begin
            comb_cas_hit = (amo_op == L2_AMO_CAS) && (old_w64 == cmp_data_in);
            if (amo_op == L2_AMO_RED) begin
                for (int i = 0; i < 8; ++i) begin
                    comb_new_sector[i*64 +: 64] = lane64_sum[i];
                end
                comb_new_sector[target_lane64*64 +: 64] = red64_sum;
                comb_scalar_old = old_w64;
                comb_word_we    = 8'hFF;
            end else begin
                comb_new_sector[target_lane64*64 +: 64] = res_w64;
                comb_scalar_old                         = old_w64;
                comb_word_we                            = (8'd1 << target_lane64);
            end
        end else begin
            comb_cas_hit = (amo_op == L2_AMO_CAS) && (old_w32 == cmp_data_in[31:0]);
            if (amo_op == L2_AMO_RED) begin
                for (int i = 0; i < 16; ++i) begin
                    comb_new_sector[i*32 +: 32] = lane32_sum[i];
                end
                comb_new_sector[target_lane32*32 +: 32] = red32_sum;
                comb_scalar_old = {32'd0, old_w32};
                comb_word_we    = 8'hFF;
            end else begin
                comb_new_sector[target_lane32*32 +: 32] = res_w32;
                comb_scalar_old                         = {32'd0, old_w32};
                comb_word_we                            = (8'd1 << target_lane32[3:1]);
            end
        end
    end

    // -------------------------------------------------------------------------
    // 1-Cycle Registered Output Stage & Integer Atomic Diagnostics
    // -------------------------------------------------------------------------
    logic                      valid_r;
    logic [L2_SECTOR_BITS-1:0] new_sector_r;
    logic [L2_SECTOR_BITS-1:0] old_sector_r;
    logic [63:0]               scalar_old_r;
    logic [7:0]                word_we_r;
    logic [31:0]               int_ops_cnt_r;
    logic [31:0]               int_cas_hit_cnt_r;
    logic [31:0]               int_cas_miss_cnt_r;
    logic [31:0]               int_ovf_cnt_r;
    logic [31:0]               int_red_cnt_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            valid_r            <= 1'b0;
            new_sector_r       <= '0;
            old_sector_r       <= '0;
            scalar_old_r       <= 64'd0;
            word_we_r          <= 8'h00;
            int_ops_cnt_r      <= 32'd0;
            int_cas_hit_cnt_r  <= 32'd0;
            int_cas_miss_cnt_r <= 32'd0;
            int_ovf_cnt_r      <= 32'd0;
            int_red_cnt_r      <= 32'd0;
        end else begin
            valid_r <= valid_in;
            if (valid_in) begin
                new_sector_r  <= comb_new_sector;
                old_sector_r  <= comb_old_sector;
                scalar_old_r  <= comb_scalar_old;
                word_we_r     <= comb_word_we;
                int_ops_cnt_r <= int_ops_cnt_r + 32'd1;
                if (amo_op == L2_AMO_RED) begin
                    int_red_cnt_r <= int_red_cnt_r + 32'd1;
                end
                if (amo_op == L2_AMO_CAS) begin
                    if (comb_cas_hit) begin
                        int_cas_hit_cnt_r <= int_cas_hit_cnt_r + 32'd1;
                    end else begin
                        int_cas_miss_cnt_r <= int_cas_miss_cnt_r + 32'd1;
                    end
                end
                if ((dtype == L2_DTYPE_INT64 && (|lane64_ovf)) ||
                    (dtype != L2_DTYPE_INT64 && (|lane32_ovf))) begin
                    int_ovf_cnt_r <= int_ovf_cnt_r + 32'd1;
                end
            end
        end
    end

    assign valid_out        = valid_r;
    assign new_sector_out   = new_sector_r;
    assign old_sector_out   = old_sector_r;
    assign scalar_old_out   = scalar_old_r;
    assign word_we_mask_out = word_we_r;

    `UNUSED_VAR (byte_offset[1:0])
    `UNUSED_VAR (lane32_smin)
    `UNUSED_VAR (lane32_umin)
    `UNUSED_VAR (lane32_umax)
    `UNUSED_VAR (lane64_smin)
    `UNUSED_VAR (lane64_umin)
    `UNUSED_VAR (lane64_umax)
    `UNUSED_VAR (red32_max)
    `UNUSED_VAR (red64_max)
    `UNUSED_VAR (int_ops_cnt_r)
    `UNUSED_VAR (int_cas_hit_cnt_r)
    `UNUSED_VAR (int_cas_miss_cnt_r)
    `UNUSED_VAR (int_ovf_cnt_r)
    `UNUSED_VAR (int_red_cnt_r)

endmodule
