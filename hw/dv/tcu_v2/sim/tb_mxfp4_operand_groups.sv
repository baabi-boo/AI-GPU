// SPDX-License-Identifier: Apache-2.0
//
// Local verification composition only. Stock prefetch carries operands;
// a test-only paired sidecar preserves caller identity on the same edges.
module tb_mxfp4_operand_groups (
    input  wire          clk,
    input  wire          reset,
    input  wire          input_valid,
    output wire          input_ready,
    input  wire [7:0]    input_job_tag,
    input  wire [7:0]    input_tile_tag,
    input  wire [15:0]   input_tile_n,
    input  wire [15:0]   input_k_block,
    input  wire [2:0]    input_col,
    input  wire [127:0]  input_a,
    input  wire [7:0][127:0] input_b,
    input  wire [7:0]    input_scale_a,
    input  wire [7:0][7:0] input_scale_b,

    output wire          prefetch_push,
    output wire          prefetch_pop,
    output wire          prefetch_valid,
    output wire          prefetch_ready,
    output wire          prefetch_slot,
    output wire [1:0]    prefetch_occupancy,
    output wire [31:0]   prefetch_swaps,
    output wire [31:0]   prefetch_stalls,
    output wire [7:0]    prefetch_job_tag,
    output wire [7:0]    prefetch_tile_tag,
    output wire [15:0]   prefetch_n,
    output wire [15:0]   prefetch_k_block,
    output wire [2:0]    prefetch_col,

    output wire          group_valid,
    output wire          group_ready,
    output wire [7:0]    group_job_tag,
    output wire [7:0]    group_tile_tag,
    output wire [15:0]   group_tile_n,
    output wire [15:0]   group_k_block,
    output wire [2:0]    group_col,
    output wire [1:0]    group_index,
    output wire          group_last,
    output wire [63:0]   group_a_raw,
    output wire [63:0]   group_b_raw,
    output wire [7:0]    group_scale_a,
    output wire [7:0]    group_scale_b,

    output wire          fp_valid,
    input  wire          fp_ready,
    output wire [31:0]   fp_data,
    output wire [4:0]    fp_flags
);
    typedef struct packed {
        logic [7:0]  job_tag, tile_tag;
        logic [15:0] tile_n, k_block;
        logic [2:0]  col;
    } sidecar_t;
    sidecar_t [1:0] ids;
    logic [1:0] id_valid;
    logic write_slot;
    wire [127:0] pf_a, unused_a_candidates;
    wire [63:0] unused_sparse_meta;
    wire [7:0][127:0] pf_b;
    wire [7:0] pf_scale_a;
    wire [7:0][7:0] pf_scale_b;
    wire [7:0][31:0] unused_c, unused_bias;
    sidecar_t from_slot;
    assign from_slot = id_valid[prefetch_slot] ? ids[prefetch_slot] : '0;

    assign prefetch_push = input_valid && input_ready;
    assign prefetch_pop = prefetch_valid && prefetch_ready;
    assign prefetch_job_tag = from_slot.job_tag;
    assign prefetch_tile_tag = from_slot.tile_tag;
    assign prefetch_n = from_slot.tile_n;
    assign prefetch_k_block = from_slot.k_block;
    assign prefetch_col = from_slot.col;

    always_ff @(posedge clk) begin
        if (reset) begin
            ids <= '0;
            id_valid <= '0;
            write_slot <= 1'b0;
        end else begin
            if (prefetch_pop) id_valid[prefetch_slot] <= 1'b0;
            if (prefetch_push) begin
                ids[write_slot] <= {input_job_tag, input_tile_tag, input_tile_n, input_k_block, input_col};
                id_valid[write_slot] <= 1'b1;
                write_slot <= !write_slot;
            end
        end
    end

    VX_tcu_v2_tile_prefetch_ctrl #(.ARRAY_M(1), .ARRAY_N(8), .ARRAY_K(4)) u_prefetch (
        .clk, .reset, .tile_in_valid(input_valid), .tile_in_ready(input_ready), .uop_is_sparse(1'b0),
        .a_tile_in(input_a), .b_tile_in(input_b), .a_cand_in('0), .meta_in('0),
        .scale_a_in(input_scale_a), .scale_b_in(input_scale_b), .c_tile_in('0), .bias_in('0),
        .tile_out_valid(prefetch_valid), .tile_out_ready(prefetch_ready), .buf_sel_out(prefetch_slot),
        .a_tile_out(pf_a), .b_tile_out(pf_b), .a_cand_out(unused_a_candidates), .meta_out(unused_sparse_meta),
        .scale_a_out(pf_scale_a), .scale_b_out(pf_scale_b), .c_tile_out(unused_c), .bias_out(unused_bias),
        .occupancy_out(prefetch_occupancy), .pingpong_swaps_out(prefetch_swaps), .stall_cycles_out(prefetch_stalls)
    );

    VX_tcu_v2_mxfp4_operand_groups u_groups (
        .clk, .reset, .tile_valid(prefetch_valid), .tile_ready(prefetch_ready),
        .tile_job_tag(prefetch_job_tag), .tile_tag(prefetch_tile_tag), .tile_n(prefetch_n), .tile_k_block(prefetch_k_block),
        .tile_col(prefetch_col), .tile_a_packed(pf_a), .tile_b_packed(pf_b),
        .tile_scale_a(pf_scale_a), .tile_scale_b(pf_scale_b),
        .group_valid, .group_ready, .group_job_tag, .group_tile_tag, .group_tile_n, .group_k_block,
        .group_col, .group_index, .group_last, .group_a_raw, .group_b_raw, .group_scale_a, .group_scale_b
    );

    VX_tcu_v2_fp4_fp6_fedp_unit #(.LANES(8)) u_fedp (
        .clk, .reset, .valid_in(group_valid), .ready_in(group_ready),
        .fmt_a(VX_tcu_v2_pkg::TCU_V2_FMT_MXFP4_E2M1), .fmt_b(VX_tcu_v2_pkg::TCU_V2_FMT_MXFP4_E2M1),
        .scale_fmt(VX_tcu_v2_pkg::TCU_V2_SCALE_UE8M0), .rm(VX_tcu_v2_pkg::TCU_V2_RM_RNE),
        .a_raw(group_a_raw), .b_raw(group_b_raw), .scale_a_raw(group_scale_a), .scale_b_raw(group_scale_b),
        .c_fp32(32'd0), .accum_en(1'b0), .valid_out(fp_valid), .ready_out(fp_ready), .d_fp32(fp_data), .flags_out(fp_flags)
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset) prefetch_occupancy == 2'($countones(id_valid)));
    assert property (@(posedge clk) disable iff (reset) prefetch_valid |-> id_valid[prefetch_slot]);
    assert property (@(posedge clk) disable iff (reset) prefetch_push |-> !id_valid[write_slot]);
    assert property (@(posedge clk) disable iff (reset)
        group_valid && group_ready && group_last |-> !prefetch_pop);
`endif
endmodule
