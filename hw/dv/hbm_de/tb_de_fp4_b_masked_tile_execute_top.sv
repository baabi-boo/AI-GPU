// SPDX-License-Identifier: Apache-2.0
//
// One actual publisher and reader share the native guard/PHY boundary.
// Hold one actual B tile in the sole compact prefetch for the real serial
// FEDP column walk. Only native PHY lanes are modeled by this test harness.
module tb_de_fp4_b_masked_tile_execute_top (
    input  wire            clk,
    input  wire            reset,
    input  wire            pub_cmd_valid,
    output wire            pub_cmd_ready,
    input  wire [7:0]      pub_cmd_tag,
    input  wire [15:0]     pub_cmd_n,
    input  wire [15:0]     pub_cmd_k,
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
    input  wire            cmd_valid,
    output wire            cmd_ready,
    input  wire [7:0]      cmd_tile_tag,
    input  wire [15:0]     cmd_tile_n,
    input  wire [15:0]     cmd_k_block,
    input  wire [7:0]      cmd_col_mask,
    input  wire [127:0]    cmd_a_packed,
    input  wire [7:0]      cmd_scale_a,
    input  wire [7:0][31:0] cmd_c_fp32,
    output wire            rsp_valid,
    input  wire            rsp_ready,
    output wire [7:0]      rsp_job_tag,
    output wire [7:0]      rsp_tile_tag,
    output wire [15:0]     rsp_tile_n,
    output wire [15:0]     rsp_k_block,
    output wire [7:0]      rsp_col_mask,
    output wire [3:0]      rsp_status,
    output wire            rsp_reader_corrected,
    output wire [7:0][31:0] rsp_d_fp32,
    output wire [7:0][4:0] rsp_flags,
    output wire            bridge_fault,
    output wire            reader_fault,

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

    output wire [5:0]      guard_accept,
    output wire [5:0]      guard_retire,
    output wire [5:0]      guard_errors,
    output wire [1:0]      read_req_op,
    output wire [24:0]     read_req_beat,
    output wire [6:0]      read_req_tag,
    output wire [511:0]    read_req_data,
    output wire [63:0]     read_req_strobe,
    output wire [1:0]      read_rsp_op,
    output wire [6:0]      read_rsp_tag,
    output wire [511:0]    read_rsp_data,
    output wire            read_rsp_corrected,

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
    wire [5:0] req_valid, req_ready, rsp_guard_valid, rsp_guard_ready, rsp_guard_error, rsp_guard_corrected;
    wire [1:0] req_op [6], rsp_guard_op [6];
    wire [24:0] req_beat [6];
    wire [6:0] req_tag [6], rsp_guard_tag [6];
    wire [511:0] req_data [6], rsp_guard_data [6];
    wire [63:0] req_strobe [6];

    assign pub_cmd_ready = publisher_cmd_ready && reader_launch_ready;
    assign pub_ready = pub_forward && capture_ready;
    wire lease_launch_fire = pub_cmd_valid && pub_cmd_ready;
    assign release_ready = lease_release_allow && reader_release_ready;
    assign release_fire = release_valid && release_ready;

    VX_de_fp4_b_publish #(.CLIENT_TAG_BITS(7), .ENABLE_MULTI_SHAPE(1'b1)) u_publisher (
        .clk, .reset,
        .cmd_valid(pub_cmd_valid && reader_launch_ready), .cmd_ready(publisher_cmd_ready),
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
        .lease_valid, .lease_status, .release_valid(release_valid && lease_release_allow), .release_ready(reader_release_ready),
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

    VX_tcu_v2_mxfp4_masked_tile_execute u_masked (
        .clk, .reset, .lease_launch_fire, .lease_launch_tag(pub_cmd_tag), .lease_release_fire(release_fire),
        .lease_release_allow,
        .cmd_valid, .cmd_ready, .cmd_tile_tag, .cmd_tile_n, .cmd_k_block, .cmd_col_mask,
        .cmd_a_packed, .cmd_scale_a, .cmd_c_fp32,
        .rd_tile_valid, .rd_tile_ready, .rd_tile_tag, .rd_tile_n, .rd_tile_k_block,
        .rd_rsp_valid, .rd_rsp_ready, .rd_rsp_job_tag, .rd_rsp_tile_tag, .rd_rsp_tile_n, .rd_rsp_k_block,
        .rd_rsp_status, .rd_rsp_b_tile, .rd_rsp_scale_b, .rd_rsp_corrected,
        .rsp_valid, .rsp_ready, .rsp_job_tag, .rsp_tile_tag, .rsp_tile_n, .rsp_k_block, .rsp_col_mask, .rsp_status,
        .rsp_reader_corrected, .rsp_d_fp32, .rsp_flags, .protocol_fault(bridge_fault)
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

    assign pf_push = u_masked.u_prefetch.tile_in_valid && u_masked.u_prefetch.tile_in_ready;
    assign pf_pop = u_masked.u_prefetch.tile_out_valid && u_masked.u_prefetch.tile_out_ready;
    assign pf_occupancy = u_masked.u_prefetch.occupancy_out;
    assign pf_head_valid = u_masked.u_prefetch.tile_out_valid;
    assign pf_head_slot = u_masked.u_prefetch.buf_sel_out;
    assign pf_head_a = u_masked.u_prefetch.a_tile_out[0];
    assign pf_head_b = u_masked.u_prefetch.b_tile_out;
    assign pf_head_scale_a = u_masked.u_prefetch.scale_a_out[0];
    assign pf_head_scale_b = u_masked.u_prefetch.scale_b_out;
    assign serial_issue = u_masked.u_serial.tile_valid && u_masked.u_serial.tile_ready;
    assign serial_in_job = u_masked.u_serial.tile_job_tag;
    assign serial_in_tile = u_masked.u_serial.tile_tag;
    assign serial_in_n = u_masked.u_serial.tile_n;
    assign serial_in_k = u_masked.u_serial.tile_k_block;
    assign serial_in_col = u_masked.u_serial.tile_col;
    assign serial_in_c = u_masked.u_serial.tile_c_fp32;
    assign group_issue = u_masked.u_serial.u_groups.group_valid && u_masked.u_serial.u_groups.group_ready;
    assign fedp_issue = u_masked.u_serial.u_fedp.valid_in && u_masked.u_serial.u_fedp.ready_in;
    assign fedp_return = u_masked.u_serial.u_fedp.valid_out && u_masked.u_serial.u_fedp.ready_out;
    assign fedp_controls_ok = u_masked.u_serial.u_fedp.accum_en
                            && u_masked.u_serial.u_fedp.fmt_a == VX_tcu_v2_pkg::TCU_V2_FMT_MXFP4_E2M1
                            && u_masked.u_serial.u_fedp.fmt_b == VX_tcu_v2_pkg::TCU_V2_FMT_MXFP4_E2M1
                            && u_masked.u_serial.u_fedp.scale_fmt == VX_tcu_v2_pkg::TCU_V2_SCALE_UE8M0
                            && u_masked.u_serial.u_fedp.rm == VX_tcu_v2_pkg::TCU_V2_RM_RNE;
    assign issue_group = u_masked.u_serial.u_groups.group_index;
    assign issue_last = u_masked.u_serial.u_groups.group_last;
    assign issue_a = u_masked.u_serial.u_fedp.a_raw;
    assign issue_b = u_masked.u_serial.u_fedp.b_raw;
    assign issue_scale_a = u_masked.u_serial.u_fedp.scale_a_raw;
    assign issue_scale_b = u_masked.u_serial.u_fedp.scale_b_raw;
    assign issue_c = u_masked.u_serial.u_fedp.c_fp32;
    assign returned_d = u_masked.u_serial.u_fedp.d_fp32;
    assign returned_flags = u_masked.u_serial.u_fedp.flags_out;
    assign serial_result = u_masked.u_serial.rsp_valid && u_masked.u_serial.rsp_ready;
    assign serial_out_valid = u_masked.u_serial.rsp_valid;
    assign serial_out_job = u_masked.u_serial.rsp_job_tag;
    assign serial_out_tile = u_masked.u_serial.rsp_tile_tag;
    assign serial_out_n = u_masked.u_serial.rsp_tile_n;
    assign serial_out_k = u_masked.u_serial.rsp_k_block;
    assign serial_out_col = u_masked.u_serial.rsp_col;
    assign serial_d = u_masked.u_serial.rsp_d_fp32;
    assign serial_flags = u_masked.u_serial.rsp_flags;
endmodule
