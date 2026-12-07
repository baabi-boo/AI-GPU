// SPDX-License-Identifier: Apache-2.0

// Three real clients of one guarded native controller: the source read at
// client 0, the record write at client 1 and independent readback at client 2.
// The C++ drives only ordinary external commands and physical completions.
module tb_de_gzip_guarded_record_commit_top (
    input wire clk,
    input wire reset,
    input wire cmd_valid,
    input wire [7:0] cmd_tag,
    input wire [31:0] cmd_source_base,
    input wire [31:0] cmd_source_window_base,
    input wire [31:0] cmd_source_window_end,
    input wire [31:0] cmd_input_bytes,
    input wire [31:0] cmd_dst_addr,
    input wire [31:0] cmd_dst_window_base,
    input wire [31:0] cmd_dst_window_end,
    input wire rsp_ready,
    input wire p2_req_valid,
    input wire [24:0] p2_req_beat,
    input wire [7:0] p2_req_tag,
    input wire p2_rsp_ready,

    // Read-only observation of the real shared guard request/response bus.
    output wire cmd_ready,
    output wire rsp_valid,
    output wire [7:0] rsp_tag,
    output wire [2:0] rsp_status,
    output wire rsp_gzip_valid,
    output wire [2:0] rsp_gzip_status,
    output wire [2:0] rsp_raw_error,
    output wire [6:0] rsp_staged_bytes,
    output wire rsp_source_corrected,
    output wire [6:0] rsp_committed_bytes,
    output wire source_protocol_fault,
    output wire store_protocol_fault,
    output wire guard_protocol_fault,
    output wire [2:0] guard_req_valid,
    output wire [2:0] guard_req_ready,
    output wire [1:0] guard_req_op [3],
    output wire [24:0] guard_req_beat [3],
    output wire [7:0] guard_req_tag [3],
    output wire [511:0] guard_req_data [3],
    output wire [63:0] guard_req_strobe [3],
    output wire [2:0] guard_rsp_valid,
    output wire [2:0] guard_rsp_ready,
    output wire [1:0] guard_rsp_op [3],
    output wire [7:0] guard_rsp_tag [3],
    output wire [511:0] guard_rsp_data [3],
    output wire [2:0] guard_rsp_corrected,
    output wire [2:0] guard_rsp_error,

    input wire [1:0] phy_cmd_ready,
    input wire [1:0] phy_cpl_valid,
    input wire [5:0] phy_cpl_token [2],
    input wire [575:0] phy_cpl_rcode [2],
    input wire [1:0] phy_cpl_error,
    output wire [1:0] phy_cmd_valid,
    output wire [2:0] phy_cmd_op [2],
    output wire [2:0] phy_cmd_bank [2],
    output wire [14:0] phy_cmd_row [2],
    output wire [5:0] phy_cmd_col [2],
    output wire [5:0] phy_cmd_token [2],
    output wire [575:0] phy_cmd_wcode [2],
    output wire [1:0] phy_cpl_ready,
    output wire [1:0] refresh_overdue,
    output wire [1:0] phy_protocol_fault,

    // Direct hierarchy observations only; none of these pins gates or replaces work.
    output wire native_req_valid,
    output wire native_req_ready,
    output wire native_req_write,
    output wire [24:0] native_req_beat,
    output wire [7:0] native_req_tag,
    output wire [511:0] native_req_data,
    output wire native_rsp_valid,
    output wire native_rsp_ready,
    output wire native_rsp_write,
    output wire [7:0] native_rsp_tag,
    output wire [511:0] native_rsp_data,
    output wire native_rsp_corrected,
    output wire native_rsp_error,
    output wire gzip_req_fire,
    output wire gzip_in_fire,
    output wire [7:0] gzip_in_data,
    output wire source_out_fire,
    output wire [7:0] source_out_data,
    output wire source_out_last,
    output wire gzip_rsp_valid,
    output wire gzip_rsp_ready,
    output wire gzip_rsp_fire,
    output wire [2:0] gzip_rsp_status,
    output wire [2:0] gzip_raw_error,
    output wire [6:0] staged_bytes,
    output wire staged_last,
    output wire write_authorized,
    output wire byte_req_valid,
    output wire byte_req_ready,
    output wire [31:0] byte_req_addr,
    output wire [1:0] byte_req_size,
    output wire byte_rsp_valid,
    output wire byte_rsp_ready,
    output wire [63:0] byte_rsp_data,
    output wire byte_rsp_error,
    output wire byte_rsp_corrected,
    output wire read_req_fire,
    output wire read_terminal_fire,
    output wire read_pending,
    output wire write_req_fire,
    output wire write_owned_terminal,
    output wire source_failure,
    output wire source_idle,
    output wire feed_error,
    output wire private_reset
);
    VX_de_gzip_guarded_record_commit #(.CLIENT_TAG_BITS(8), .READ_TAG(8'hd0)) u_record (
        .clk, .reset, .cmd_valid, .cmd_ready, .cmd_tag, .cmd_source_base, .cmd_source_window_base,
        .cmd_source_window_end, .cmd_input_bytes, .cmd_dst_addr, .cmd_dst_window_base, .cmd_dst_window_end,
        .rsp_valid, .rsp_ready, .rsp_tag, .rsp_status, .rsp_gzip_valid, .rsp_gzip_status,
        .rsp_raw_error, .rsp_staged_bytes, .rsp_source_corrected, .rsp_committed_bytes,
        .source_protocol_fault, .store_protocol_fault, .rd_req_valid(guard_req_valid[0]),
        .rd_req_ready(guard_req_ready[0]), .rd_req_op(guard_req_op[0]), .rd_req_beat(guard_req_beat[0]),
        .rd_req_tag(guard_req_tag[0]), .rd_req_data(guard_req_data[0]), .rd_req_strobe(guard_req_strobe[0]),
        .rd_rsp_valid(guard_rsp_valid[0]), .rd_rsp_ready(guard_rsp_ready[0]), .rd_rsp_op(guard_rsp_op[0]),
        .rd_rsp_tag(guard_rsp_tag[0]), .rd_rsp_data(guard_rsp_data[0]),
        .rd_rsp_corrected(guard_rsp_corrected[0]), .rd_rsp_error(guard_rsp_error[0]),
        .wr_req_valid(guard_req_valid[1]), .wr_req_ready(guard_req_ready[1]), .wr_req_op(guard_req_op[1]),
        .wr_req_beat(guard_req_beat[1]), .wr_req_tag(guard_req_tag[1]), .wr_req_data(guard_req_data[1]),
        .wr_req_strobe(guard_req_strobe[1]), .wr_rsp_valid(guard_rsp_valid[1]),
        .wr_rsp_ready(guard_rsp_ready[1]), .wr_rsp_op(guard_rsp_op[1]), .wr_rsp_tag(guard_rsp_tag[1]),
        .wr_rsp_data(guard_rsp_data[1]), .wr_rsp_corrected(guard_rsp_corrected[1]),
        .wr_rsp_error(guard_rsp_error[1])
    );

    assign guard_req_valid[2] = p2_req_valid;
    assign guard_req_op[2] = 2'd0;
    assign guard_req_beat[2] = p2_req_beat;
    assign guard_req_tag[2] = p2_req_tag;
    assign guard_req_data[2] = '0;
    assign guard_req_strobe[2] = '0;
    assign guard_rsp_ready[2] = p2_rsp_ready;

    VX_hbm3e_guarded_top #(.CLIENTS(3), .CLIENT_TAG_BITS(8)) u_guard (
        .clk, .reset, .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_req_op),
        .req_beat(guard_req_beat), .req_tag(guard_req_tag), .req_data(guard_req_data),
        .req_strobe(guard_req_strobe), .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready),
        .rsp_op(guard_rsp_op), .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data),
        .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error), .phy_cmd_ready, .phy_cpl_valid,
        .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error, .phy_cmd_valid, .phy_cmd_op, .phy_cmd_bank,
        .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_ready, .refresh_overdue,
        .phy_protocol_fault, .guard_protocol_fault
    );

    assign native_req_valid = u_guard.native_req_valid;
    assign native_req_ready = u_guard.native_req_ready;
    assign native_req_write = u_guard.native_req_write;
    assign native_req_beat = u_guard.native_req_beat;
    assign native_req_tag = u_guard.native_req_tag;
    assign native_req_data = u_guard.native_req_data;
    assign native_rsp_valid = u_guard.native_rsp_valid;
    assign native_rsp_ready = u_guard.native_rsp_ready;
    assign native_rsp_write = u_guard.native_rsp_write;
    assign native_rsp_tag = u_guard.native_rsp_tag;
    assign native_rsp_data = u_guard.native_rsp_data;
    assign native_rsp_corrected = u_guard.native_rsp_corrected;
    assign native_rsp_error = u_guard.native_rsp_error;
    assign gzip_req_fire = u_record.gzip_req_fire;
    assign gzip_in_fire = u_record.gzip_in_fire;
    assign gzip_in_data = u_record.u_gzip.in_data;
    assign source_out_fire = u_record.source_out_fire;
    assign source_out_data = u_record.gzip_out_data;
    assign source_out_last = u_record.gzip_out_last;
    assign gzip_rsp_valid = u_record.gzip_rsp_valid;
    assign gzip_rsp_ready = u_record.gzip_rsp_ready;
    assign gzip_rsp_fire = u_record.gzip_rsp_fire;
    assign gzip_rsp_status = u_record.gzip_rsp_status;
    assign gzip_raw_error = u_record.gzip_raw_error;
    assign staged_bytes = u_record.staged_bytes_q;
    assign staged_last = u_record.staged_last_q;
    assign write_authorized = u_record.write_authorized;
    assign byte_req_valid = u_record.byte_req_valid;
    assign byte_req_ready = u_record.byte_req_ready;
    assign byte_req_addr = u_record.byte_req_addr;
    assign byte_req_size = u_record.byte_req_size;
    assign byte_rsp_valid = u_record.byte_rsp_valid;
    assign byte_rsp_ready = u_record.byte_rsp_ready;
    assign byte_rsp_data = u_record.byte_rsp_data;
    assign byte_rsp_error = u_record.byte_rsp_error;
    assign byte_rsp_corrected = u_record.byte_rsp_corrected;
    assign read_req_fire = u_record.read_req_fire;
    assign read_terminal_fire = u_record.read_terminal_fire;
    assign read_pending = u_record.read_pending_q;
    assign write_req_fire = u_record.write_req_fire;
    assign write_owned_terminal = u_record.write_owned_terminal;
    assign source_failure = u_record.source_failure;
    assign source_idle = u_record.source_idle;
    assign feed_error = u_record.feed_error;
    assign private_reset = u_record.private_reset;
endmodule
