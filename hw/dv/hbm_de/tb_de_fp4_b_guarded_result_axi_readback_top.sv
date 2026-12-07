// SPDX-License-Identifier: Apache-2.0
//
// One actual publisher and reader share the native guard/PHY boundary.
// Actual vector/store path and a separate read-only AXI host on one shared
// guard. Only the PHY is modeled; no host read data is invented in this top.
module tb_de_fp4_b_guarded_result_axi_readback_top (
    input  wire            clk,
    input  wire            reset,
    input  wire            pub_cmd_valid,
    output wire            pub_cmd_ready,
    input  wire [7:0]      pub_cmd_tag,
    input  wire [15:0]     pub_cmd_n,
    input  wire [15:0]     pub_cmd_k,
    input  wire [30:0]     pub_cmd_a_base,
    input  wire [30:0]     pub_cmd_dst_window_base,
    input  wire [31:0]     pub_cmd_dst_window_bytes,
    input  wire [30:0]     pub_cmd_source,
    input  wire [31:0]     pub_cmd_input_bytes,
    input  wire [30:0]     pub_cmd_b_base,
    input  wire [31:0]     pub_cmd_b_capacity,
    input  wire [30:0]     pub_cmd_raw_base,
    input  wire [31:0]     pub_cmd_raw_capacity,
    input  wire [30:0]     pub_cmd_mx_base,
    input  wire [31:0]     pub_cmd_mx_capacity,
    input  wire            pub_forward,
    output wire            pub_valid,
    output wire            pub_ready,
    output wire [7:0]      pub_tag,
    output wire [3:0]      pub_error,
    output wire            pub_publish,
    output wire [7:0]      pub_version,
    output wire [30:0]     pub_b_base,
    output wire [31:0]     pub_b_bytes,
    output wire [30:0]     pub_mx_base,
    output wire [31:0]     pub_mx_bytes,
    output wire            pub_corrected,

    output wire            lease_valid,
    output wire [2:0]      lease_status,
    input  wire            release_valid,
    output wire            release_ready,
    output wire            release_fire,
    input  wire            reduce_valid,
    output wire            reduce_ready,
    input  wire [7:0]      reduce_tag,
    input  wire [15:0]     reduce_tile_n,
    input  wire [7:0]      reduce_col_mask,
    input  wire [15:0]     reduce_first_k_block,
    input  wire [15:0]     reduce_k_block_count,
    input  wire [7:0][31:0] reduce_c_fp32,
    input  wire [30:0]     reduce_dst_base,

    output wire            a_req_valid,
    output wire            a_req_ready,
    output wire [7:0]      a_req_job_tag,
    output wire [7:0]      a_req_reduce_tag,
    output wire [15:0]     a_req_k_block,
    output wire            a_rsp_valid,
    output wire            a_rsp_ready,
    output wire [7:0]      a_rsp_job_tag,
    output wire [7:0]      a_rsp_reduce_tag,
    output wire [15:0]     a_rsp_k_block,
    output wire [127:0]    a_rsp_packed,
    output wire [7:0]      a_rsp_scale,
    output wire            a_rsp_error,
    output wire [2:0]      a_rsp_status,
    output wire            a_rsp_corrected,
    output wire            a_source_fault,

    input  wire            vec_rsp_forward,
    output wire            vec_rsp_valid,
    output wire            vec_rsp_ready,
    output wire [7:0]      vec_rsp_job_tag,
    output wire [7:0]      vec_rsp_reduce_tag,
    output wire [15:0]     vec_rsp_tile_n,
    output wire [7:0]      vec_rsp_col_mask,
    output wire [15:0]     vec_rsp_first_k_block,
    output wire [15:0]     vec_rsp_k_block_count,
    output wire [15:0]     vec_rsp_failed_k_block,
    output wire [15:0]     vec_rsp_completed_count,
    output wire [3:0]      vec_rsp_status,
    output wire [2:0]      vec_rsp_a_status,
    output wire            vec_rsp_a_corrected,
    output wire            vec_rsp_b_corrected,
    output wire [7:0][31:0] vec_rsp_d_fp32,
    output wire [7:0][4:0] vec_rsp_flags,

    output wire            rsp_valid,
    input  wire            rsp_ready,
    output wire [7:0]      rsp_job_tag,
    output wire [7:0]      rsp_reduce_tag,
    output wire [15:0]     rsp_tile_n,
    output wire [7:0]      rsp_col_mask,
    output wire [15:0]     rsp_first_k_block,
    output wire [15:0]     rsp_k_block_count,
    output wire [30:0]     rsp_dst_base,
    output wire [2:0]      rsp_status,
    output wire [3:0]      rsp_vec_status,
    output wire [2:0]      rsp_vec_a_status,
    output wire [15:0]     rsp_vec_failed_k_block,
    output wire [15:0]     rsp_vec_completed_count,
    output wire            rsp_vec_a_corrected,
    output wire            rsp_vec_b_corrected,
    output wire            store_fault,
    output wire            reduce_fault,
    output wire            reader_fault,
    output wire            exec_fault,

    output wire            exec_cmd_valid,
    output wire            exec_cmd_fire,
    output wire [127:0]    exec_cmd_a,
    output wire [7:0]      exec_cmd_scale,
    output wire [7:0]      exec_cmd_mask,
    output wire [7:0][31:0] exec_cmd_c,
    output wire            exec_rsp_valid,
    output wire            exec_rsp_fire,
    output wire [7:0]      exec_rsp_job,
    output wire [7:0]      exec_rsp_tile,
    output wire [15:0]     exec_rsp_n,
    output wire [15:0]     exec_rsp_k,
    output wire [7:0]      exec_rsp_mask,
    output wire [3:0]      exec_rsp_status,
    output wire            exec_rsp_corrected,
    output wire [7:0][31:0] exec_rsp_d,
    output wire [7:0][4:0] exec_rsp_flags,

    output wire            rd_tile_valid,
    output wire            rd_tile_ready,
    output wire [7:0]      rd_tile_tag,
    output wire [15:0]     rd_tile_n,
    output wire [15:0]     rd_tile_k_block,
    output wire            rd_rsp_valid,
    output wire            rd_rsp_ready,
    output wire [7:0]      rd_rsp_job_tag,
    output wire [7:0]      rd_rsp_tile_tag,
    output wire [15:0]     rd_rsp_tile_n,
    output wire [15:0]     rd_rsp_k_block,
    output wire [2:0]      rd_rsp_status,
    output wire [7:0][127:0] rd_rsp_b_tile,
    output wire [7:0][7:0] rd_rsp_scale_b,
    output wire            rd_rsp_corrected,

    output wire            pf_push,
    output wire            pf_pop,
    output wire [1:0]      pf_occupancy,
    output wire            pf_head_valid,
    output wire            pf_head_slot,
    output wire [127:0]    pf_head_a,
    output wire [7:0][127:0] pf_head_b,
    output wire [7:0]      pf_head_scale_a,
    output wire [7:0][7:0] pf_head_scale_b,
    output wire            serial_issue,
    output wire [7:0]      serial_in_job,
    output wire [7:0]      serial_in_tile,
    output wire [15:0]     serial_in_n,
    output wire [15:0]     serial_in_k,
    output wire [2:0]      serial_in_col,
    output wire [31:0]     serial_in_c,
    output wire            group_issue,
    output wire            fedp_issue,
    output wire            fedp_return,
    output wire            fedp_controls_ok,
    output wire [1:0]      issue_group,
    output wire            issue_last,
    output wire [63:0]     issue_a,
    output wire [63:0]     issue_b,
    output wire [7:0]      issue_scale_a,
    output wire [7:0]      issue_scale_b,
    output wire [31:0]     issue_c,
    output wire [31:0]     returned_d,
    output wire [4:0]      returned_flags,
    output wire            serial_result,
    output wire            serial_out_valid,
    output wire [7:0]      serial_out_job,
    output wire [7:0]      serial_out_tile,
    output wire [15:0]     serial_out_n,
    output wire [15:0]     serial_out_k,
    output wire [2:0]      serial_out_col,
    output wire [31:0]     serial_d,
    output wire [4:0]      serial_flags,

    output wire [8:0]      guard_accept,
    output wire [8:0]      guard_retire,
    output wire [8:0]      guard_errors,
    output wire [1:0]      read_req_op,
    output wire [24:0]     read_req_beat,
    output wire [6:0]      read_req_tag,
    output wire [511:0]    read_req_data,
    output wire [63:0]     read_req_strobe,
    output wire [1:0]      read_rsp_op,
    output wire [6:0]      read_rsp_tag,
    output wire [511:0]    read_rsp_data,
    output wire            read_rsp_corrected,
    output wire [1:0]      a_read_req_op,
    output wire [24:0]     a_read_req_beat,
    output wire [6:0]      a_read_req_tag,
    output wire [511:0]    a_read_req_data,
    output wire [63:0]     a_read_req_strobe,
    output wire [1:0]      a_read_rsp_op,
    output wire [6:0]      a_read_rsp_tag,
    output wire [511:0]    a_read_rsp_data,
    output wire            a_read_rsp_corrected,
    output wire            p7_req_valid,
    output wire [1:0]      p7_req_op,
    output wire [24:0]     p7_req_beat,
    output wire [6:0]      p7_req_tag,
    output wire [511:0]    p7_req_data,
    output wire [63:0]     p7_req_strobe,
    output wire [1:0]      p7_rsp_op,
    output wire [6:0]      p7_rsp_tag,
    output wire            p7_rsp_corrected,

    // Ordinary AXI AR/R only: the test drives the exact old host interface.
    input  wire            axi_arvalid,
    output wire            axi_arready,
    input  wire [47:0]     axi_araddr,
    input  wire [7:0]      axi_arid,
    input  wire [7:0]      axi_arlen,
    input  wire [2:0]      axi_arsize,
    input  wire [1:0]      axi_arburst,
    input  wire            axi_arlock,
    output wire            axi_rvalid,
    input  wire            axi_rready,
    output wire [7:0]      axi_rid,
    output wire [511:0]    axi_rdata,
    output wire            axi_rlast,
    output wire [1:0]      axi_rresp,
    output wire            axi_protocol_fault,

    // Passive observation of client eight before the old AXI response path.
    output wire            p8_req_valid,
    output wire            p8_req_ready,
    output wire [1:0]      p8_req_op,
    output wire [24:0]     p8_req_beat,
    output wire [6:0]      p8_req_tag,
    output wire [511:0]    p8_req_data,
    output wire [63:0]     p8_req_strobe,
    output wire            p8_rsp_valid,
    output wire            p8_rsp_ready,
    output wire [1:0]      p8_rsp_op,
    output wire [6:0]      p8_rsp_tag,
    output wire [511:0]    p8_rsp_data,
    output wire            p8_rsp_error,
    output wire            p8_rsp_corrected,
    output wire            p8_rsp_retire,

    // Actual native boundary; downstream PHY timing may independently
    // delay a CAS, so check guard order before scheduler admission.
    output wire            guard_native_req_valid,
    output wire            guard_native_req_ready,
    output wire            guard_native_req_write,
    output wire [24:0]     guard_native_req_beat,
    output wire [7:0]      guard_native_req_tag,

    output wire [1:0]      phy_cmd_valid,
    input  wire [1:0]      phy_cmd_ready,
    output wire [2:0]      phy_cmd_op [2],
    output wire [2:0]      phy_cmd_bank [2],
    output wire [14:0]     phy_cmd_row [2],
    output wire [5:0]      phy_cmd_col [2],
    output wire [5:0]      phy_cmd_token [2],
    output wire [575:0]    phy_cmd_wcode [2],
    input  wire [1:0]      phy_cpl_valid,
    output wire [1:0]      phy_cpl_ready,
    input  wire [5:0]      phy_cpl_token [2],
    input  wire [575:0]    phy_cpl_rcode [2],
    input  wire [1:0]      phy_cpl_error,
    output wire [1:0]      refresh_overdue,
    output wire [1:0]      phy_protocol_fault,
    output wire            guard_protocol_fault
);
    wire publisher_cmd_ready, reader_launch_ready, capture_ready, reader_release_ready, lease_release_allow;
    wire reduce_launch_ready, store_lease_ready, store_release_allow, store_launch_ready;
    wire vec_reduce_ready, store_vec_ready;
    wire [8:0] req_valid, req_ready, rsp_guard_valid, rsp_guard_ready, rsp_guard_error, rsp_guard_corrected;
    wire [1:0] req_op [9], rsp_guard_op [9];
    wire [24:0] req_beat [9];
    wire [6:0] req_tag [9], rsp_guard_tag [9];
    wire [511:0] req_data [9], rsp_guard_data [9];
    wire [63:0] req_strobe [9];

    assign pub_cmd_ready = publisher_cmd_ready && reader_launch_ready && reduce_launch_ready && store_lease_ready;
    assign pub_ready = pub_forward && capture_ready;
    wire lease_launch_fire = pub_cmd_valid && pub_cmd_ready;
    assign release_ready = lease_release_allow && reader_release_ready && store_release_allow;
    assign release_fire = release_valid && release_ready;
    assign reduce_ready = vec_reduce_ready && store_launch_ready;
    wire reduce_fire = reduce_valid && reduce_ready;
    assign vec_rsp_ready = store_vec_ready && vec_rsp_forward;

    VX_de_fp4_b_publish #(.CLIENT_TAG_BITS(7), .ENABLE_MULTI_SHAPE(1'b1)) u_publisher (
        .clk, .reset,
        .cmd_valid(pub_cmd_valid && reader_launch_ready && reduce_launch_ready && store_lease_ready), .cmd_ready(publisher_cmd_ready),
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
        .clk, .reset, .launch_ready(reader_launch_ready), .launch_fire(lease_launch_fire),
        .launch_tag(pub_cmd_tag), .launch_n_columns(pub_cmd_n), .launch_logical_k(pub_cmd_k),
        .pub_valid(pub_valid && pub_forward), .pub_ready(capture_ready), .pub_tag, .pub_publish, .pub_error,
        .pub_layout_version(pub_version), .pub_b_base, .pub_b_bytes, .pub_mx_b_base(pub_mx_base), .pub_mx_b_bytes(pub_mx_bytes),
        .lease_valid, .lease_status, .release_valid(release_valid && lease_release_allow && store_release_allow), .release_ready(reader_release_ready),
        .tile_valid(rd_tile_valid), .tile_ready(rd_tile_ready), .tile_tag(rd_tile_tag),
        .tile_n(rd_tile_n), .tile_k_block(rd_tile_k_block),
        .rsp_valid(rd_rsp_valid), .rsp_ready(rd_rsp_ready), .rsp_job_tag(rd_rsp_job_tag), .rsp_tile_tag(rd_rsp_tile_tag),
        .rsp_tile_n(rd_rsp_tile_n), .rsp_k_block(rd_rsp_k_block), .rsp_status(rd_rsp_status), .rsp_b_tile(rd_rsp_b_tile),
        .rsp_scale_b(rd_rsp_scale_b), .rsp_corrected(rd_rsp_corrected), .protocol_fault(reader_fault),
        .guard_req_valid(req_valid[5]), .guard_req_ready(req_ready[5]), .guard_req_op(req_op[5]),
        .guard_req_beat(req_beat[5]), .guard_req_tag(req_tag[5]), .guard_req_data(req_data[5]),
        .guard_req_strobe(req_strobe[5]), .guard_rsp_valid(rsp_guard_valid[5]), .guard_rsp_ready(rsp_guard_ready[5]),
        .guard_rsp_op(rsp_guard_op[5]), .guard_rsp_tag(rsp_guard_tag[5]), .guard_rsp_data(rsp_guard_data[5]),
        .guard_rsp_corrected(rsp_guard_corrected[5]), .guard_rsp_error(rsp_guard_error[5])
    );

    VX_tcu_v2_mxfp4_guarded_mask_k_reduce u_vec (
        .clk, .reset, .lease_launch_ready(reduce_launch_ready), .lease_launch_fire,
        .lease_launch_tag(pub_cmd_tag), .lease_launch_n_columns(pub_cmd_n), .lease_launch_logical_k(pub_cmd_k),
        .lease_launch_a_base(pub_cmd_a_base), .lease_b_usable(lease_valid && lease_status == 3'd0),
        .lease_release_fire(release_fire), .lease_release_allow,
        .reduce_valid(reduce_valid && store_launch_ready), .reduce_ready(vec_reduce_ready),
        .reduce_tag, .reduce_tile_n, .reduce_col_mask,
        .reduce_first_k_block, .reduce_k_block_count, .reduce_c_fp32,
        .rd_tile_valid, .rd_tile_ready, .rd_tile_tag, .rd_tile_n, .rd_tile_k_block,
        .rd_rsp_valid, .rd_rsp_ready, .rd_rsp_job_tag, .rd_rsp_tile_tag, .rd_rsp_tile_n, .rd_rsp_k_block,
        .rd_rsp_status, .rd_rsp_b_tile, .rd_rsp_scale_b, .rd_rsp_corrected,
        .a_guard_req_valid(req_valid[6]), .a_guard_req_ready(req_ready[6]), .a_guard_req_op(req_op[6]),
        .a_guard_req_beat(req_beat[6]), .a_guard_req_tag(req_tag[6]), .a_guard_req_data(req_data[6]),
        .a_guard_req_strobe(req_strobe[6]), .a_guard_rsp_valid(rsp_guard_valid[6]),
        .a_guard_rsp_ready(rsp_guard_ready[6]), .a_guard_rsp_op(rsp_guard_op[6]),
        .a_guard_rsp_tag(rsp_guard_tag[6]), .a_guard_rsp_data(rsp_guard_data[6]),
        .a_guard_rsp_corrected(rsp_guard_corrected[6]), .a_guard_rsp_error(rsp_guard_error[6]),
        .rsp_valid(vec_rsp_valid), .rsp_ready(vec_rsp_ready), .rsp_job_tag(vec_rsp_job_tag), .rsp_reduce_tag(vec_rsp_reduce_tag), .rsp_tile_n(vec_rsp_tile_n), .rsp_col_mask(vec_rsp_col_mask),
        .rsp_first_k_block(vec_rsp_first_k_block), .rsp_k_block_count(vec_rsp_k_block_count), .rsp_failed_k_block(vec_rsp_failed_k_block), .rsp_completed_count(vec_rsp_completed_count), .rsp_status(vec_rsp_status),
        .rsp_a_status(vec_rsp_a_status), .rsp_a_corrected(vec_rsp_a_corrected), .rsp_b_corrected(vec_rsp_b_corrected), .rsp_d_fp32(vec_rsp_d_fp32), .rsp_flags(vec_rsp_flags), .protocol_fault(reduce_fault)
    );

    // No test-generated vector response. Lower both sides of this joint
    // channel to hold its authentic response without giving the store credit.
    VX_tcu_v2_mxfp4_guarded_result_store u_store (
        .clk, .reset, .lease_launch_ready(store_lease_ready), .lease_launch_fire, .lease_launch_tag(pub_cmd_tag),
        .lease_launch_dst_window_base(pub_cmd_dst_window_base), .lease_launch_dst_window_bytes(pub_cmd_dst_window_bytes),
        .lease_release_allow(store_release_allow), .lease_release_fire(release_fire),
        .reduce_launch_ready(store_launch_ready), .reduce_launch_fire(reduce_fire), .reduce_launch_tag(reduce_tag),
        .reduce_launch_tile_n(reduce_tile_n), .reduce_launch_col_mask(reduce_col_mask),
        .reduce_launch_first_k_block(reduce_first_k_block), .reduce_launch_k_block_count(reduce_k_block_count),
        .reduce_launch_dst_base(reduce_dst_base),
        .vec_rsp_valid(vec_rsp_valid && vec_rsp_forward), .vec_rsp_ready(store_vec_ready),
        .vec_rsp_job_tag, .vec_rsp_reduce_tag, .vec_rsp_tile_n, .vec_rsp_col_mask,
        .vec_rsp_first_k_block, .vec_rsp_k_block_count, .vec_rsp_failed_k_block, .vec_rsp_completed_count,
        .vec_rsp_status, .vec_rsp_a_status, .vec_rsp_a_corrected, .vec_rsp_b_corrected, .vec_rsp_d_fp32,
        .guard_req_valid(req_valid[7]), .guard_req_ready(req_ready[7]), .guard_req_op(req_op[7]),
        .guard_req_beat(req_beat[7]), .guard_req_tag(req_tag[7]), .guard_req_data(req_data[7]),
        .guard_req_strobe(req_strobe[7]), .guard_rsp_valid(rsp_guard_valid[7]),
        .guard_rsp_ready(rsp_guard_ready[7]), .guard_rsp_op(rsp_guard_op[7]), .guard_rsp_tag(rsp_guard_tag[7]),
        .guard_rsp_error(rsp_guard_error[7]),
        .rsp_valid, .rsp_ready, .rsp_job_tag, .rsp_reduce_tag, .rsp_tile_n, .rsp_col_mask,
        .rsp_first_k_block, .rsp_k_block_count, .rsp_dst_base, .rsp_status, .rsp_vec_status, .rsp_vec_a_status,
        .rsp_vec_failed_k_block, .rsp_vec_completed_count, .rsp_vec_a_corrected, .rsp_vec_b_corrected,
        .protocol_fault(store_fault)
    );

    assign a_req_valid = u_vec.u_a_source.a_req_valid;
    assign a_req_ready = u_vec.u_a_source.a_req_ready;
    assign a_req_job_tag = u_vec.u_a_source.a_req_job_tag;
    assign a_req_reduce_tag = u_vec.u_a_source.a_req_reduce_tag;
    assign a_req_k_block = u_vec.u_a_source.a_req_k_block;
    assign a_rsp_valid = u_vec.u_a_source.a_rsp_valid;
    assign a_rsp_ready = u_vec.u_a_source.a_rsp_ready;
    assign a_rsp_job_tag = u_vec.u_a_source.a_rsp_job_tag;
    assign a_rsp_reduce_tag = u_vec.u_a_source.a_rsp_reduce_tag;
    assign a_rsp_k_block = u_vec.u_a_source.a_rsp_k_block;
    assign a_rsp_packed = u_vec.u_a_source.a_rsp_packed;
    assign a_rsp_scale = u_vec.u_a_source.a_rsp_scale;
    assign a_rsp_error = u_vec.u_a_source.a_rsp_error;
    assign a_rsp_status = u_vec.u_a_source.a_rsp_status;
    assign a_rsp_corrected = u_vec.u_a_source.a_rsp_corrected;
    assign a_source_fault = u_vec.u_a_source.protocol_fault;

    // Observe actual child port handshakes (never affect their readiness).
    assign exec_fault = u_vec.u_masked.protocol_fault;
    assign exec_cmd_valid = u_vec.u_masked.cmd_valid;
    assign exec_cmd_fire = u_vec.u_masked.cmd_valid && u_vec.u_masked.cmd_ready;
    assign exec_cmd_a = u_vec.u_masked.cmd_a_packed;
    assign exec_cmd_scale = u_vec.u_masked.cmd_scale_a;
    assign exec_cmd_c = u_vec.u_masked.cmd_c_fp32;
    assign exec_cmd_mask = u_vec.u_masked.cmd_col_mask;
    assign exec_rsp_valid = u_vec.u_masked.rsp_valid;
    assign exec_rsp_fire = u_vec.u_masked.rsp_valid && u_vec.u_masked.rsp_ready;
    assign exec_rsp_job = u_vec.u_masked.rsp_job_tag;
    assign exec_rsp_tile = u_vec.u_masked.rsp_tile_tag;
    assign exec_rsp_n = u_vec.u_masked.rsp_tile_n;
    assign exec_rsp_k = u_vec.u_masked.rsp_k_block;
    assign exec_rsp_mask = u_vec.u_masked.rsp_col_mask;
    assign exec_rsp_status = u_vec.u_masked.rsp_status;
    assign exec_rsp_corrected = u_vec.u_masked.rsp_reader_corrected;
    assign exec_rsp_d = u_vec.u_masked.rsp_d_fp32;
    assign exec_rsp_flags = u_vec.u_masked.rsp_flags;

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
    assign a_read_req_op = req_op[6];
    assign a_read_req_beat = req_beat[6];
    assign a_read_req_tag = req_tag[6];
    assign a_read_req_data = req_data[6];
    assign a_read_req_strobe = req_strobe[6];
    assign a_read_rsp_op = rsp_guard_op[6];
    assign a_read_rsp_tag = rsp_guard_tag[6];
    assign a_read_rsp_data = rsp_guard_data[6];
    assign a_read_rsp_corrected = rsp_guard_corrected[6];
    assign p7_req_valid = req_valid[7];
    assign p7_req_op = req_op[7];
    assign p7_req_beat = req_beat[7];
    assign p7_req_tag = req_tag[7];
    assign p7_req_data = req_data[7];
    assign p7_req_strobe = req_strobe[7];
    assign p7_rsp_op = rsp_guard_op[7];
    assign p7_rsp_tag = rsp_guard_tag[7];
    assign p7_rsp_corrected = rsp_guard_corrected[7];

    wire unused_axi_awready, unused_axi_wready, unused_axi_bvalid;
    wire [7:0] unused_axi_bid;
    wire [1:0] unused_axi_bresp;
    wire p8_axi_rsp_valid, p8_axi_rsp_error;
    wire [1:0] p8_axi_rsp_op;
    wire [6:0] p8_axi_rsp_tag;
    wire [511:0] p8_axi_rsp_data;

    // One transparent baseline response bundle. Keep passive monitors on
    // its real guard side; these signals are not derived from AXI R.
    assign {p8_axi_rsp_valid, p8_axi_rsp_op, p8_axi_rsp_tag, p8_axi_rsp_data, p8_axi_rsp_error} = {rsp_guard_valid[8], rsp_guard_op[8], rsp_guard_tag[8], rsp_guard_data[8], rsp_guard_error[8]};

    VX_hbm3e_axi_guarded #(
        .AXI_ADDR_BITS(48), .AXI_ID_BITS(8), .GUARD_ADDR_BITS(25), .GUARD_TAG_BITS(7), .DATA_BITS(512)
    ) u_axi_readback (
        .clk, .reset,
        .s_awvalid(1'b0), .s_awready(unused_axi_awready), .s_awaddr('0), .s_awid('0),
        .s_awlen('0), .s_awsize('0), .s_awburst('0), .s_awlock(1'b0),
        .s_wvalid(1'b0), .s_wready(unused_axi_wready), .s_wdata('0), .s_wstrb('0), .s_wlast(1'b0),
        .s_bvalid(unused_axi_bvalid), .s_bready(1'b1), .s_bid(unused_axi_bid), .s_bresp(unused_axi_bresp),
        .s_arvalid(axi_arvalid), .s_arready(axi_arready), .s_araddr(axi_araddr), .s_arid(axi_arid),
        .s_arlen(axi_arlen), .s_arsize(axi_arsize), .s_arburst(axi_arburst), .s_arlock(axi_arlock),
        .s_rvalid(axi_rvalid), .s_rready(axi_rready), .s_rid(axi_rid), .s_rdata(axi_rdata),
        .s_rlast(axi_rlast), .s_rresp(axi_rresp),
        .guard_req_valid(req_valid[8]), .guard_req_ready(req_ready[8]), .guard_req_op(req_op[8]),
        .guard_req_beat(req_beat[8]), .guard_req_tag(req_tag[8]), .guard_req_data(req_data[8]),
        .guard_req_strobe(req_strobe[8]),
        .guard_rsp_valid(p8_axi_rsp_valid), .guard_rsp_ready(rsp_guard_ready[8]), .guard_rsp_op(p8_axi_rsp_op),
        .guard_rsp_tag(p8_axi_rsp_tag), .guard_rsp_data(p8_axi_rsp_data), .guard_rsp_error(p8_axi_rsp_error),
        .axi_protocol_fault
    );

    assign p8_req_valid = req_valid[8];
    assign p8_req_ready = req_ready[8];
    assign p8_req_op = req_op[8];
    assign p8_req_beat = req_beat[8];
    assign p8_req_tag = req_tag[8];
    assign p8_req_data = req_data[8];
    assign p8_req_strobe = req_strobe[8];
    assign p8_rsp_valid = rsp_guard_valid[8];
    assign p8_rsp_ready = rsp_guard_ready[8];
    assign p8_rsp_op = rsp_guard_op[8];
    assign p8_rsp_tag = rsp_guard_tag[8];
    assign p8_rsp_data = rsp_guard_data[8];
    assign p8_rsp_error = rsp_guard_error[8];
    assign p8_rsp_corrected = rsp_guard_corrected[8];
    assign p8_rsp_retire = guard_retire[8];

    assign guard_native_req_valid = u_guarded.native_req_valid;
    assign guard_native_req_ready = u_guarded.native_req_ready;
    assign guard_native_req_write = u_guarded.native_req_write;
    assign guard_native_req_beat = u_guarded.native_req_beat;
    assign guard_native_req_tag = u_guarded.native_req_tag;

    VX_hbm3e_guarded_top #(.CLIENTS(9), .CLIENT_TAG_BITS(7), .NATIVE_TAG_BITS(8)) u_guarded (
        .clk, .reset, .req_valid, .req_ready, .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
        .rsp_valid(rsp_guard_valid), .rsp_ready(rsp_guard_ready), .rsp_op(rsp_guard_op), .rsp_tag(rsp_guard_tag),
        .rsp_data(rsp_guard_data), .rsp_corrected(rsp_guard_corrected), .rsp_error(rsp_guard_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );

    assign pf_push = u_vec.u_masked.u_prefetch.tile_in_valid && u_vec.u_masked.u_prefetch.tile_in_ready;
    assign pf_pop = u_vec.u_masked.u_prefetch.tile_out_valid && u_vec.u_masked.u_prefetch.tile_out_ready;
    assign pf_occupancy = u_vec.u_masked.u_prefetch.occupancy_out;
    assign pf_head_valid = u_vec.u_masked.u_prefetch.tile_out_valid;
    assign pf_head_slot = u_vec.u_masked.u_prefetch.buf_sel_out;
    assign pf_head_a = u_vec.u_masked.u_prefetch.a_tile_out[0];
    assign pf_head_b = u_vec.u_masked.u_prefetch.b_tile_out;
    assign pf_head_scale_a = u_vec.u_masked.u_prefetch.scale_a_out[0];
    assign pf_head_scale_b = u_vec.u_masked.u_prefetch.scale_b_out;
    assign serial_issue = u_vec.u_masked.u_serial.tile_valid && u_vec.u_masked.u_serial.tile_ready;
    assign serial_in_job = u_vec.u_masked.u_serial.tile_job_tag;
    assign serial_in_tile = u_vec.u_masked.u_serial.tile_tag;
    assign serial_in_n = u_vec.u_masked.u_serial.tile_n;
    assign serial_in_k = u_vec.u_masked.u_serial.tile_k_block;
    assign serial_in_col = u_vec.u_masked.u_serial.tile_col;
    assign serial_in_c = u_vec.u_masked.u_serial.tile_c_fp32;
    assign group_issue = u_vec.u_masked.u_serial.u_groups.group_valid && u_vec.u_masked.u_serial.u_groups.group_ready;
    assign fedp_issue = u_vec.u_masked.u_serial.u_fedp.valid_in && u_vec.u_masked.u_serial.u_fedp.ready_in;
    assign fedp_return = u_vec.u_masked.u_serial.u_fedp.valid_out && u_vec.u_masked.u_serial.u_fedp.ready_out;
    assign fedp_controls_ok = u_vec.u_masked.u_serial.u_fedp.accum_en
                            && u_vec.u_masked.u_serial.u_fedp.fmt_a == VX_tcu_v2_pkg::TCU_V2_FMT_MXFP4_E2M1
                            && u_vec.u_masked.u_serial.u_fedp.fmt_b == VX_tcu_v2_pkg::TCU_V2_FMT_MXFP4_E2M1
                            && u_vec.u_masked.u_serial.u_fedp.scale_fmt == VX_tcu_v2_pkg::TCU_V2_SCALE_UE8M0
                            && u_vec.u_masked.u_serial.u_fedp.rm == VX_tcu_v2_pkg::TCU_V2_RM_RNE;
    assign issue_group = u_vec.u_masked.u_serial.u_groups.group_index;
    assign issue_last = u_vec.u_masked.u_serial.u_groups.group_last;
    assign issue_a = u_vec.u_masked.u_serial.u_fedp.a_raw;
    assign issue_b = u_vec.u_masked.u_serial.u_fedp.b_raw;
    assign issue_scale_a = u_vec.u_masked.u_serial.u_fedp.scale_a_raw;
    assign issue_scale_b = u_vec.u_masked.u_serial.u_fedp.scale_b_raw;
    assign issue_c = u_vec.u_masked.u_serial.u_fedp.c_fp32;
    assign returned_d = u_vec.u_masked.u_serial.u_fedp.d_fp32;
    assign returned_flags = u_vec.u_masked.u_serial.u_fedp.flags_out;
    assign serial_result = u_vec.u_masked.u_serial.rsp_valid && u_vec.u_masked.u_serial.rsp_ready;
    assign serial_out_valid = u_vec.u_masked.u_serial.rsp_valid;
    assign serial_out_job = u_vec.u_masked.u_serial.rsp_job_tag;
    assign serial_out_tile = u_vec.u_masked.u_serial.rsp_tile_tag;
    assign serial_out_n = u_vec.u_masked.u_serial.rsp_tile_n;
    assign serial_out_k = u_vec.u_masked.u_serial.rsp_k_block;
    assign serial_out_col = u_vec.u_masked.u_serial.rsp_col;
    assign serial_d = u_vec.u_masked.u_serial.rsp_d_fp32;
    assign serial_flags = u_vec.u_masked.u_serial.rsp_flags;
endmodule
