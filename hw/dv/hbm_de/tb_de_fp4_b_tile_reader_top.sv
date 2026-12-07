// SPDX-License-Identifier: Apache-2.0
//
// Opt-in modeled composition only: unchanged AF4S publisher, shared guard
// and controller, the sixth read-only client, and the unchanged TCU prefetch.
module tb_de_fp4_b_tile_reader_top (
    input  wire         clk,
    input  wire         reset,

    input  wire         pub_cmd_valid,
    output wire         pub_cmd_ready,
    input  wire [7:0]   pub_cmd_tag,
    input  wire [15:0]  pub_cmd_n,
    input  wire [15:0]  pub_cmd_k,
    input  wire [30:0]  pub_cmd_source,
    input  wire [31:0]  pub_cmd_input_bytes,
    input  wire [30:0]  pub_cmd_b_base,
    input  wire [31:0]  pub_cmd_b_capacity,
    input  wire [30:0]  pub_cmd_raw_base,
    input  wire [31:0]  pub_cmd_raw_capacity,
    input  wire [30:0]  pub_cmd_mx_base,
    input  wire [31:0]  pub_cmd_mx_capacity,
    input  wire         pub_forward,
    output wire         pub_valid,
    output wire         pub_ready,
    output wire [7:0]   pub_tag,
    output wire [3:0]   pub_error,
    output wire         pub_publish,
    output wire [7:0]   pub_version,
    output wire [30:0]  pub_b_base,
    output wire [31:0]  pub_b_bytes,
    output wire [30:0]  pub_mx_base,
    output wire [31:0]  pub_mx_bytes,
    output wire         pub_corrected,

    // Artificial publication tuples are permitted only when testing rejected
    // leases. They never replace the real publisher in the positive path.
    input  wire         inject_enable,
    input  wire         inject_launch_valid,
    output wire         inject_launch_ready,
    input  wire [7:0]   inject_launch_tag,
    input  wire [15:0]  inject_launch_n,
    input  wire [15:0]  inject_launch_k,
    input  wire         inject_result_valid,
    output wire         inject_result_ready,
    input  wire [7:0]   inject_result_tag,
    input  wire         inject_result_publish,
    input  wire [3:0]   inject_result_error,
    input  wire [7:0]   inject_result_version,
    input  wire [30:0]  inject_result_b_base,
    input  wire [31:0]  inject_result_b_bytes,
    input  wire [30:0]  inject_result_mx_base,
    input  wire [31:0]  inject_result_mx_bytes,

    output wire         lease_valid,
    output wire [2:0]   lease_status,
    input  wire         release_valid,
    output wire         release_ready,
    input  wire         tile_valid,
    output wire         tile_ready,
    input  wire [7:0]   tile_tag,
    input  wire [15:0]  tile_n,
    input  wire [15:0]  tile_k,
    output wire         rsp_valid,
    input  wire         rsp_permit,
    output wire         rsp_ready,
    output wire [7:0]   rsp_job_tag,
    output wire [7:0]   rsp_tile_tag,
    output wire [15:0]  rsp_tile_n,
    output wire [15:0]  rsp_tile_k,
    output wire [2:0]   rsp_status,
    output wire [7:0][127:0] rsp_b_tile,
    output wire [7:0][7:0]   rsp_scale_b,
    output wire         rsp_corrected,
    output wire         reader_fault,

    input  wire [7:0]   context_id,
    output wire         prefetch_push,
    output wire         prefetch_valid,
    input  wire         prefetch_ready,
    output wire         prefetch_slot,
    output wire [127:0] prefetch_a,
    output wire [7:0][127:0] prefetch_b,
    output wire [127:0] prefetch_a_candidates,
    output wire [63:0]  prefetch_metadata,
    output wire [7:0]   prefetch_scale_a,
    output wire [7:0][7:0] prefetch_scale_b,
    output wire [7:0][31:0] prefetch_c,
    output wire [7:0][31:0] prefetch_bias,
    output wire [1:0]   prefetch_occupancy,
    output wire [31:0]  prefetch_swaps,
    output wire [31:0]  prefetch_stalls,

    output wire [5:0]   guard_accept,
    output wire [5:0]   guard_retire,
    output wire [5:0]   guard_errors,
    output wire [1:0]   read_req_op,
    output wire [24:0]  read_req_beat,
    output wire [6:0]   read_req_tag,
    output wire [511:0] read_req_data,
    output wire [63:0]  read_req_strobe,
    output wire [1:0]   read_rsp_op,
    output wire [6:0]   read_rsp_tag,
    output wire [511:0] read_rsp_data,
    output wire         read_rsp_corrected,

    output wire [1:0]   phy_cmd_valid,
    input  wire [1:0]   phy_cmd_ready,
    output wire [2:0]   phy_cmd_op [2],
    output wire [2:0]   phy_cmd_bank [2],
    output wire [14:0]  phy_cmd_row [2],
    output wire [5:0]   phy_cmd_col [2],
    output wire [5:0]   phy_cmd_token [2],
    output wire [575:0] phy_cmd_wcode [2],
    input  wire [1:0]   phy_cpl_valid,
    output wire [1:0]   phy_cpl_ready,
    input  wire [5:0]   phy_cpl_token [2],
    input  wire [575:0] phy_cpl_rcode [2],
    input  wire [1:0]   phy_cpl_error,
    output wire [1:0]   refresh_overdue,
    output wire [1:0]   phy_protocol_fault,
    output wire         guard_protocol_fault
);
    wire publisher_cmd_ready, launch_ready, capture_ready;
    wire [5:0] req_valid, req_ready, rsp_guard_valid, rsp_guard_ready, rsp_guard_error, rsp_guard_corrected;
    wire [1:0] req_op [6], rsp_guard_op [6];
    wire [24:0] req_beat [6];
    wire [6:0] req_tag [6], rsp_guard_tag [6];
    wire [511:0] req_data [6], rsp_guard_data [6];
    wire [63:0] req_strobe [6];

    assign pub_cmd_ready = !inject_enable && publisher_cmd_ready && launch_ready;
    assign pub_ready = !inject_enable && pub_forward && capture_ready;
    assign inject_launch_ready = inject_enable && launch_ready;
    assign inject_result_ready = inject_enable && capture_ready;
    wire launch_fire = (pub_cmd_valid && pub_cmd_ready) || (inject_launch_valid && inject_launch_ready);

    VX_de_fp4_b_publish #(.CLIENT_TAG_BITS(7), .ENABLE_MULTI_SHAPE(1'b1)) u_publisher (
        .clk, .reset,
        .cmd_valid(pub_cmd_valid && !inject_enable && launch_ready), .cmd_ready(publisher_cmd_ready),
        .cmd_tag(pub_cmd_tag), .cmd_n_columns(pub_cmd_n), .cmd_logical_k(pub_cmd_k),
        .cmd_source_base(pub_cmd_source), .cmd_input_bytes(pub_cmd_input_bytes),
        .cmd_b_base(pub_cmd_b_base), .cmd_b_capacity(pub_cmd_b_capacity),
        .cmd_raw_scale_base(pub_cmd_raw_base), .cmd_raw_scale_capacity(pub_cmd_raw_capacity),
        .cmd_mx_b_base(pub_cmd_mx_base), .cmd_mx_b_capacity(pub_cmd_mx_capacity),
        .rsp_valid(pub_valid), .rsp_ready(pub_ready), .rsp_tag(pub_tag), .rsp_error(pub_error),
        .rsp_publish(pub_publish), .rsp_layout_version(pub_version), .rsp_b_base(pub_b_base),
        .rsp_b_bytes(pub_b_bytes), .rsp_mx_b_base(pub_mx_base), .rsp_mx_b_bytes(pub_mx_bytes),
        .rsp_read_corrected(pub_corrected),
        .guard_req_valid(req_valid[4:0]), .guard_req_ready(req_ready[4:0]), .guard_req_op(req_op[0:4]),
        .guard_req_beat(req_beat[0:4]), .guard_req_tag(req_tag[0:4]), .guard_req_data(req_data[0:4]),
        .guard_req_strobe(req_strobe[0:4]), .guard_rsp_valid(rsp_guard_valid[4:0]),
        .guard_rsp_ready(rsp_guard_ready[4:0]), .guard_rsp_op(rsp_guard_op[0:4]), .guard_rsp_tag(rsp_guard_tag[0:4]),
        .guard_rsp_data(rsp_guard_data[0:4]), .guard_rsp_corrected(rsp_guard_corrected[4:0]),
        .guard_rsp_error(rsp_guard_error[4:0])
    );

    VX_de_fp4_b_tile_reader #(.CLIENT_TAG_BITS(7)) u_reader (
        .clk, .reset, .launch_ready, .launch_fire,
        .launch_tag(inject_enable ? inject_launch_tag : pub_cmd_tag),
        .launch_n_columns(inject_enable ? inject_launch_n : pub_cmd_n),
        .launch_logical_k(inject_enable ? inject_launch_k : pub_cmd_k),
        .pub_valid(inject_enable ? inject_result_valid : pub_valid && pub_forward), .pub_ready(capture_ready),
        .pub_tag(inject_enable ? inject_result_tag : pub_tag),
        .pub_publish(inject_enable ? inject_result_publish : pub_publish),
        .pub_error(inject_enable ? inject_result_error : pub_error),
        .pub_layout_version(inject_enable ? inject_result_version : pub_version),
        .pub_b_base(inject_enable ? inject_result_b_base : pub_b_base),
        .pub_b_bytes(inject_enable ? inject_result_b_bytes : pub_b_bytes),
        .pub_mx_b_base(inject_enable ? inject_result_mx_base : pub_mx_base),
        .pub_mx_b_bytes(inject_enable ? inject_result_mx_bytes : pub_mx_bytes),
        .lease_valid, .lease_status, .release_valid, .release_ready, .tile_valid, .tile_ready,
        .tile_tag, .tile_n, .tile_k_block(tile_k), .rsp_valid, .rsp_ready, .rsp_job_tag, .rsp_tile_tag, .rsp_tile_n,
        .rsp_k_block(rsp_tile_k), .rsp_status, .rsp_b_tile, .rsp_scale_b, .rsp_corrected, .protocol_fault(reader_fault),
        .guard_req_valid(req_valid[5]), .guard_req_ready(req_ready[5]), .guard_req_op(req_op[5]),
        .guard_req_beat(req_beat[5]), .guard_req_tag(req_tag[5]), .guard_req_data(req_data[5]),
        .guard_req_strobe(req_strobe[5]), .guard_rsp_valid(rsp_guard_valid[5]), .guard_rsp_ready(rsp_guard_ready[5]),
        .guard_rsp_op(rsp_guard_op[5]), .guard_rsp_tag(rsp_guard_tag[5]), .guard_rsp_data(rsp_guard_data[5]),
        .guard_rsp_corrected(rsp_guard_corrected[5]), .guard_rsp_error(rsp_guard_error[5])
    );

    assign guard_accept = req_valid & req_ready;
    assign guard_retire = rsp_guard_valid & rsp_guard_ready;
    assign guard_errors = rsp_guard_error & guard_retire;
    assign read_req_op = req_op[5];
    assign read_req_beat = req_beat[5];
    assign read_req_tag = req_tag[5];
    assign read_req_data = req_data[5];
    assign read_req_strobe = req_strobe[5];
    assign read_rsp_op = rsp_guard_op[5];
    assign read_rsp_tag = rsp_guard_tag[5];
    assign read_rsp_data = rsp_guard_data[5];
    assign read_rsp_corrected = rsp_guard_corrected[5];

    VX_hbm3e_guarded_top #(.CLIENTS(6), .CLIENT_TAG_BITS(7), .NATIVE_TAG_BITS(8)) u_guarded (
        .clk, .reset, .req_valid, .req_ready, .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
        .rsp_valid(rsp_guard_valid), .rsp_ready(rsp_guard_ready), .rsp_op(rsp_guard_op), .rsp_tag(rsp_guard_tag),
        .rsp_data(rsp_guard_data), .rsp_corrected(rsp_guard_corrected), .rsp_error(rsp_guard_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );

    wire tcu_in_valid = rsp_valid && rsp_permit && rsp_status == 0;
    wire tcu_in_ready;
    assign rsp_ready = rsp_permit && (rsp_status != 0 || tcu_in_ready);
    assign prefetch_push = tcu_in_valid && tcu_in_ready;
    wire [31:0] context_a = {8'h4a, context_id, 16'h7c11};
    wire [7:0][31:0] context_c, context_bias;
    for (genvar col = 0; col < 8; ++col) begin : g_context
        assign context_c[col] = {8'hc3, context_id, 8'(col), 8'hd4};
        assign context_bias[col] = {8'hb5, context_id, 8'(col), 8'h6e};
    end
    VX_tcu_v2_tile_prefetch_ctrl #(.ARRAY_M(1), .ARRAY_N(8), .ARRAY_K(4)) u_prefetch (
        .clk, .reset, .tile_in_valid(tcu_in_valid), .tile_in_ready(tcu_in_ready), .uop_is_sparse(1'b0),
        .a_tile_in({4{context_a}}), .b_tile_in(rsp_b_tile),
        .a_cand_in('0), .meta_in('0), .scale_a_in(context_id ^ 8'h59), .scale_b_in(rsp_scale_b),
        .c_tile_in(context_c), .bias_in(context_bias),
        .tile_out_valid(prefetch_valid), .tile_out_ready(prefetch_ready), .buf_sel_out(prefetch_slot),
        .a_tile_out(prefetch_a), .b_tile_out(prefetch_b), .a_cand_out(prefetch_a_candidates), .meta_out(prefetch_metadata),
        .scale_a_out(prefetch_scale_a), .scale_b_out(prefetch_scale_b), .c_tile_out(prefetch_c), .bias_out(prefetch_bias),
        .occupancy_out(prefetch_occupancy), .pingpong_swaps_out(prefetch_swaps), .stall_cycles_out(prefetch_stalls)
    );
endmodule
