// SPDX-License-Identifier: Apache-2.0
//
// Compact stock prefetch plus an opt-in serial MXFP4 leaf. The only added
// identity storage in this wrapper is a paired test sidecar.
module tb_mxfp4_serial_accum (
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
    input  wire [7:0][31:0] input_c,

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
    output wire [31:0]   prefetch_c_selected,

    output wire          group_issue,
    output wire          fedp_issue,
    output wire          fedp_return,
    output wire          fedp_controls_ok,
    output wire [1:0]    issue_group,
    output wire          issue_last,
    output wire [63:0]   issue_a,
    output wire [63:0]   issue_b,
    output wire [7:0]    issue_scale_a,
    output wire [7:0]    issue_scale_b,
    output wire [31:0]   issue_c,
    output wire [31:0]   returned_d,
    output wire [4:0]    returned_flags,

    output wire          rsp_valid,
    input  wire          rsp_ready,
    output wire [7:0]    rsp_job_tag,
    output wire [7:0]    rsp_tile_tag,
    output wire [15:0]   rsp_tile_n,
    output wire [15:0]   rsp_k_block,
    output wire [2:0]    rsp_col,
    output wire [31:0]   rsp_d_fp32,
    output wire [4:0]    rsp_flags
);
    typedef struct packed {
        logic [7:0]  job_tag, tile_tag;
        logic [15:0] tile_n, k_block;
        logic [2:0]  col;
    } sidecar_t;
    sidecar_t [1:0] ids;
    logic [1:0] id_valid;
    logic write_slot;
    sidecar_t from_slot;

    wire [127:0] pf_a, unused_a_candidates;
    wire [7:0][127:0] pf_b;
    wire [7:0] pf_scale_a;
    wire [7:0][7:0] pf_scale_b;
    wire [7:0][31:0] pf_c, unused_bias;
    wire [63:0] unused_sparse_meta;

    assign prefetch_push = input_valid && input_ready;
    assign prefetch_pop = prefetch_valid && prefetch_ready;
    assign from_slot = id_valid[prefetch_slot] ? ids[prefetch_slot] : '0;
    assign prefetch_job_tag = from_slot.job_tag;
    assign prefetch_tile_tag = from_slot.tile_tag;
    assign prefetch_n = from_slot.tile_n;
    assign prefetch_k_block = from_slot.k_block;
    assign prefetch_col = from_slot.col;
    assign prefetch_c_selected = pf_c[from_slot.col];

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
        .scale_a_in(input_scale_a), .scale_b_in(input_scale_b), .c_tile_in(input_c), .bias_in('0),
        .tile_out_valid(prefetch_valid), .tile_out_ready(prefetch_ready), .buf_sel_out(prefetch_slot),
        .a_tile_out(pf_a), .b_tile_out(pf_b), .a_cand_out(unused_a_candidates), .meta_out(unused_sparse_meta),
        .scale_a_out(pf_scale_a), .scale_b_out(pf_scale_b), .c_tile_out(pf_c), .bias_out(unused_bias),
        .occupancy_out(prefetch_occupancy), .pingpong_swaps_out(prefetch_swaps), .stall_cycles_out(prefetch_stalls)
    );

    VX_tcu_v2_mxfp4_serial_accum u_serial (
        .clk, .reset, .tile_valid(prefetch_valid), .tile_ready(prefetch_ready),
        .tile_job_tag(prefetch_job_tag), .tile_tag(prefetch_tile_tag), .tile_n(prefetch_n), .tile_k_block(prefetch_k_block),
        .tile_col(prefetch_col), .tile_a_packed(pf_a), .tile_b_packed(pf_b), .tile_scale_a(pf_scale_a), .tile_scale_b(pf_scale_b),
        .tile_c_fp32(prefetch_c_selected), .rsp_valid, .rsp_ready, .rsp_job_tag, .rsp_tile_tag,
        .rsp_tile_n, .rsp_k_block, .rsp_col, .rsp_d_fp32, .rsp_flags
    );

    // Passive child-port taps: observe real acceptance and data, not the
    // parent's intended issue/return counters. These wires drive no RTL.
    assign group_issue = u_serial.u_groups.group_valid && u_serial.u_groups.group_ready;
    assign fedp_issue = u_serial.u_fedp.valid_in && u_serial.u_fedp.ready_in;
    assign fedp_return = u_serial.u_fedp.valid_out && u_serial.u_fedp.ready_out;
    assign fedp_controls_ok = u_serial.u_fedp.accum_en
                           && u_serial.u_fedp.fmt_a == VX_tcu_v2_pkg::TCU_V2_FMT_MXFP4_E2M1
                           && u_serial.u_fedp.fmt_b == VX_tcu_v2_pkg::TCU_V2_FMT_MXFP4_E2M1
                           && u_serial.u_fedp.scale_fmt == VX_tcu_v2_pkg::TCU_V2_SCALE_UE8M0
                           && u_serial.u_fedp.rm == VX_tcu_v2_pkg::TCU_V2_RM_RNE;
    assign issue_group = u_serial.u_groups.group_index;
    assign issue_last = u_serial.u_groups.group_last;
    assign issue_a = u_serial.u_fedp.a_raw;
    assign issue_b = u_serial.u_fedp.b_raw;
    assign issue_scale_a = u_serial.u_fedp.scale_a_raw;
    assign issue_scale_b = u_serial.u_fedp.scale_b_raw;
    assign issue_c = u_serial.u_fedp.c_fp32;
    assign returned_d = u_serial.u_fedp.d_fp32;
    assign returned_flags = u_serial.u_fedp.flags_out;

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset) prefetch_occupancy == 2'($countones(id_valid)));
    assert property (@(posedge clk) disable iff (reset) prefetch_valid |-> id_valid[prefetch_slot]);
    assert property (@(posedge clk) disable iff (reset) prefetch_push |-> !id_valid[write_slot]);
    assert property (@(posedge clk) disable iff (reset) group_issue == fedp_issue);
    assert property (@(posedge clk) disable iff (reset) fedp_issue |-> fedp_controls_ok);
`endif
endmodule
