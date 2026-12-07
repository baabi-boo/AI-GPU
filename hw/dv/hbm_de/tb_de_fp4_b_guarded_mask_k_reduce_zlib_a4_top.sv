// SPDX-License-Identifier: Apache-2.0
//
// Transparent A4 DV: one real fixed-size zlib record materializer, the
// existing AF4S reader/publisher and vector reducer, and a single shared
// nine-client SECDED guard. No transport adapters substitute an ACK or
// bypass stored media. The fixture owns its disjoint B plane addresses.
module tb_de_fp4_b_guarded_mask_k_reduce_zlib_a4_top (
    input  wire            clk,
    input  wire            reset,
    input  wire            cmd_valid,
    output wire            cmd_ready,
    input  wire [7:0]      cmd_tag,
    input  wire [31:0]     cmd_source_base,
    input  wire [31:0]     cmd_source_window_base,
    input  wire [31:0]     cmd_source_window_end,
    input  wire [31:0]     cmd_input_bytes,
    input  wire [31:0]     cmd_dst_addr,
    input  wire [31:0]     cmd_dst_window_base,
    input  wire [31:0]     cmd_dst_window_end,
    output wire            cmd_fire,
    output wire            prep_rsp_valid,
    input  wire            prep_rsp_ready,
    output wire            prep_rsp_fire,
    output wire [7:0]      prep_rsp_tag,
    output wire [2:0]      prep_rsp_status,
    output wire            prep_rsp_source_valid,
    output wire [2:0]      prep_rsp_source_status,
    output wire [2:0]      prep_rsp_zlib_status,
    output wire [2:0]      prep_rsp_raw_error,
    output wire [31:0]     prep_rsp_source_transferred_bytes,
    output wire            prep_rsp_source_corrected,
    output wire [7:0]      prep_rsp_committed_bytes,
    output wire            prep_rsp_publish,
    output wire [30:0]     prep_rsp_a_base,
    output wire [15:0]     prep_rsp_logical_k,
    output wire            record_source_fault,
    output wire            record_store_fault,
    output wire            record_cmd_fire,
    output wire            record_out_fire,
    output wire [7:0]      record_out_data,
    output wire            record_out_last,
    output wire [7:0]      record_staged_bytes,
    output wire            record_source_retire_fire,
    output wire [2:0]      record_source_retire_status,
    output wire            launch_valid,
    output wire            launch_fire,
    output wire [7:0]      launch_tag,
    output wire [30:0]     launch_a_base,
    output wire [15:0]     launch_n_columns,
    output wire [15:0]     launch_logical_k,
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
    input  wire [7:0]      release_tag,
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

    output wire            rsp_valid,
    input  wire            rsp_ready,
    output wire [7:0]      rsp_job_tag,
    output wire [7:0]      rsp_reduce_tag,
    output wire [15:0]     rsp_tile_n,
    output wire [7:0]      rsp_col_mask,
    output wire [15:0]     rsp_first_k_block,
    output wire [15:0]     rsp_k_block_count,
    output wire [15:0]     rsp_failed_k_block,
    output wire [15:0]     rsp_completed_count,
    output wire [3:0]      rsp_status,
    output wire [2:0]      rsp_a_status,
    output wire            rsp_a_corrected,
    output wire            rsp_b_corrected,
    output wire [7:0][31:0] rsp_d_fp32,
    output wire [7:0][4:0] rsp_flags,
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


    output wire [8:0]      guard_offer,
    output wire [8:0]      guard_accept,
    output wire [8:0]      guard_retire,
    output wire [8:0]      guard_errors,
    output wire [8:0]      guard_corrected,
    output wire [1:0]      req_op [9],
    output wire [24:0]     req_beat [9],
    output wire [6:0]      req_tag [9],
    output wire [511:0]    req_data [9],
    output wire [63:0]     req_strobe [9],
    output wire [1:0]      rsp_guard_op [9],
    output wire [6:0]      rsp_guard_tag [9],
    output wire [511:0]    rsp_guard_data [9],
    output wire            native_req_valid,
    output wire            native_req_ready,
    output wire            native_req_write,
    output wire [24:0]     native_req_beat,
    output wire [7:0]      native_req_tag,
    output wire [511:0]    native_req_data,
    output wire            native_rsp_valid,
    output wire            native_rsp_ready,
    output wire            native_rsp_write,
    output wire [7:0]      native_rsp_tag,
    output wire [511:0]    native_rsp_data,
    output wire            native_rsp_corrected,
    output wire            native_rsp_error,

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
    localparam logic [30:0] B_SOURCE = 31'h043e;
    localparam logic [30:0] B_WEIGHTS = 31'h0900;
    localparam logic [30:0] B_RAW = 31'h0d00;
    localparam logic [30:0] B_MX = 31'h0d40;
    localparam logic [31:0] B_INPUT_BYTES = 32'd729;
    localparam logic [31:0] B_WEIGHT_BYTES = 32'd1024;
    localparam logic [31:0] B_RAW_BYTES = 32'd64;
    localparam logic [31:0] B_MX_BYTES = 32'd256;
    wire publisher_cmd_ready, reader_launch_ready, capture_ready, reader_release_ready;
    wire reduce_launch_ready, vector_release_allow, joined_ready;
    wire record_cmd_ready, record_rsp_ready, owned_release;
    reg live_join;
    reg [7:0] live_tag;
    wire [8:0] req_valid, req_ready, rsp_guard_valid, rsp_guard_ready, rsp_guard_error, rsp_guard_corrected;

    // The materializer itself has no downstream lease; this fixture retains
    // one immutable pair of backing beats through the actual reader/vector release.
    assign cmd_ready = record_cmd_ready && !live_join;
    assign cmd_fire = cmd_valid && cmd_ready;
    assign joined_ready = publisher_cmd_ready && reader_launch_ready && reduce_launch_ready;
    assign launch_valid = prep_rsp_valid && prep_rsp_publish && prep_rsp_ready;
    assign launch_fire = launch_valid && joined_ready;
    assign launch_tag = prep_rsp_tag;
    assign launch_a_base = prep_rsp_a_base;
    assign launch_n_columns = 16'd16;
    assign launch_logical_k = prep_rsp_logical_k;
    assign record_rsp_ready = prep_rsp_ready && (!prep_rsp_publish || joined_ready);
    assign prep_rsp_fire = prep_rsp_valid && record_rsp_ready;
    assign pub_ready = pub_forward && capture_ready;
    assign owned_release = live_join && release_tag == live_tag && vector_release_allow;
    assign release_ready = owned_release && reader_release_ready;
    assign release_fire = release_valid && release_ready;

    always @(posedge clk) begin
        if (reset) begin
            live_join <= 1'b0;
            live_tag <= '0;
        end else if (launch_fire) begin
            live_join <= 1'b1;
            live_tag <= launch_tag;
        end else if (release_fire) begin
            live_join <= 1'b0;
        end
    end

    VX_de_zlib_mxfp4_a4_commit #(.CLIENT_TAG_BITS(7), .READ_TAG(7'h50)) u_record (
        .clk, .reset, .cmd_valid(cmd_valid && !live_join), .cmd_ready(record_cmd_ready), .cmd_tag,
        .cmd_source_base, .cmd_source_window_base, .cmd_source_window_end, .cmd_input_bytes,
        .cmd_dst_addr, .cmd_dst_window_base, .cmd_dst_window_end,
        .rsp_valid(prep_rsp_valid), .rsp_ready(record_rsp_ready), .rsp_tag(prep_rsp_tag),
        .rsp_status(prep_rsp_status), .rsp_publish(prep_rsp_publish), .rsp_a_base(prep_rsp_a_base),
        .rsp_logical_k(prep_rsp_logical_k), .rsp_source_valid(prep_rsp_source_valid),
        .rsp_source_status(prep_rsp_source_status), .rsp_zlib_status(prep_rsp_zlib_status),
        .rsp_raw_error(prep_rsp_raw_error), .rsp_source_transferred_bytes(prep_rsp_source_transferred_bytes),
        .rsp_source_corrected(prep_rsp_source_corrected), .rsp_committed_bytes(prep_rsp_committed_bytes),
        .source_protocol_fault(record_source_fault), .store_protocol_fault(record_store_fault),
        .rd_req_valid(req_valid[7]), .rd_req_ready(req_ready[7]), .rd_req_op(req_op[7]),
        .rd_req_beat(req_beat[7]), .rd_req_tag(req_tag[7]), .rd_req_data(req_data[7]),
        .rd_req_strobe(req_strobe[7]), .rd_rsp_valid(rsp_guard_valid[7]),
        .rd_rsp_ready(rsp_guard_ready[7]), .rd_rsp_op(rsp_guard_op[7]), .rd_rsp_tag(rsp_guard_tag[7]),
        .rd_rsp_data(rsp_guard_data[7]), .rd_rsp_corrected(rsp_guard_corrected[7]), .rd_rsp_error(rsp_guard_error[7]),
        .wr_req_valid(req_valid[8]), .wr_req_ready(req_ready[8]), .wr_req_op(req_op[8]),
        .wr_req_beat(req_beat[8]), .wr_req_tag(req_tag[8]), .wr_req_data(req_data[8]),
        .wr_req_strobe(req_strobe[8]), .wr_rsp_valid(rsp_guard_valid[8]),
        .wr_rsp_ready(rsp_guard_ready[8]), .wr_rsp_op(rsp_guard_op[8]), .wr_rsp_tag(rsp_guard_tag[8]),
        .wr_rsp_data(rsp_guard_data[8]), .wr_rsp_corrected(rsp_guard_corrected[8]), .wr_rsp_error(rsp_guard_error[8])
    );
    assign record_cmd_fire = u_record.source_cmd_fire;
    assign record_out_fire = u_record.source_out_fire;
    assign record_out_data = u_record.source_out_data;
    assign record_out_last = u_record.source_out_last;
    assign record_staged_bytes = u_record.staged_bytes_q;
    assign record_source_retire_fire = u_record.source_rsp_fire;
    assign record_source_retire_status = u_record.source_rsp_status;

    VX_de_fp4_b_publish #(.CLIENT_TAG_BITS(7), .ENABLE_MULTI_SHAPE(1'b1)) u_publisher (
        .clk, .reset,
        .cmd_valid(launch_valid && reader_launch_ready && reduce_launch_ready), .cmd_ready(publisher_cmd_ready),
        .cmd_tag(launch_tag), .cmd_n_columns(launch_n_columns), .cmd_logical_k(launch_logical_k),
        .cmd_source_base(B_SOURCE), .cmd_input_bytes(B_INPUT_BYTES),
        .cmd_b_base(B_WEIGHTS), .cmd_b_capacity(B_WEIGHT_BYTES),
        .cmd_raw_scale_base(B_RAW), .cmd_raw_scale_capacity(B_RAW_BYTES),
        .cmd_mx_b_base(B_MX), .cmd_mx_b_capacity(B_MX_BYTES),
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
        .clk, .reset, .launch_ready(reader_launch_ready), .launch_fire(launch_fire),
        .launch_tag(launch_tag), .launch_n_columns(launch_n_columns), .launch_logical_k(launch_logical_k),
        .pub_valid(pub_valid && pub_forward), .pub_ready(capture_ready), .pub_tag, .pub_publish, .pub_error,
        .pub_layout_version(pub_version), .pub_b_base, .pub_b_bytes, .pub_mx_b_base(pub_mx_base), .pub_mx_b_bytes(pub_mx_bytes),
        .lease_valid, .lease_status, .release_valid(release_valid && owned_release), .release_ready(reader_release_ready),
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
        .clk, .reset, .lease_launch_ready(reduce_launch_ready), .lease_launch_fire(launch_fire),
        .lease_launch_tag(launch_tag), .lease_launch_n_columns(launch_n_columns), .lease_launch_logical_k(launch_logical_k),
        .lease_launch_a_base(launch_a_base), .lease_b_usable(lease_valid && lease_status == 3'd0),
        .lease_release_fire(release_fire), .lease_release_allow(vector_release_allow),
        .reduce_valid, .reduce_ready, .reduce_tag, .reduce_tile_n, .reduce_col_mask,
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
        .rsp_valid, .rsp_ready, .rsp_job_tag, .rsp_reduce_tag, .rsp_tile_n, .rsp_col_mask,
        .rsp_first_k_block, .rsp_k_block_count, .rsp_failed_k_block, .rsp_completed_count, .rsp_status,
        .rsp_a_status, .rsp_a_corrected, .rsp_b_corrected, .rsp_d_fp32, .rsp_flags, .protocol_fault(reduce_fault)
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

    assign guard_offer = req_valid;
    assign guard_accept = req_valid & req_ready;
    assign guard_retire = rsp_guard_valid & rsp_guard_ready;
    assign guard_errors = rsp_guard_error & guard_retire;
    assign guard_corrected = rsp_guard_corrected & guard_retire;
    assign native_req_valid = u_guarded.native_req_valid;
    assign native_req_ready = u_guarded.native_req_ready;
    assign native_req_write = u_guarded.native_req_write;
    assign native_req_beat = u_guarded.native_req_beat;
    assign native_req_tag = u_guarded.native_req_tag;
    assign native_req_data = u_guarded.native_req_data;
    assign native_rsp_valid = u_guarded.native_rsp_valid;
    assign native_rsp_ready = u_guarded.native_rsp_ready;
    assign native_rsp_write = u_guarded.native_rsp_write;
    assign native_rsp_tag = u_guarded.native_rsp_tag;
    assign native_rsp_data = u_guarded.native_rsp_data;
    assign native_rsp_corrected = u_guarded.native_rsp_corrected;
    assign native_rsp_error = u_guarded.native_rsp_error;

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
