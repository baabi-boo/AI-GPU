// SPDX-License-Identifier: Apache-2.0

// Three real clients of one guarded native controller: the source read at
// client 0, the record write at client 1 and independent readback at client 2.
// The C++ drives only ordinary external commands and physical completions.
module tb_de_zlib_guarded_record_commit_top (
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
    output wire rsp_source_valid,
    output wire [2:0] rsp_source_status,
    output wire [2:0] rsp_zlib_status,
    output wire [2:0] rsp_raw_error,
    output wire [31:0] rsp_source_transferred_bytes,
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

    // Passive source/commit events only: no result is injected into either path.
    output wire source_cmd_fire,
    output wire source_out_fire,
    output wire [7:0] source_out_data,
    output wire source_out_last,
    output wire source_rsp_fire,
    output wire [2:0] source_rsp_status,
    output wire [2:0] source_rsp_zlib_status,
    output wire [2:0] source_rsp_raw_error,
    output wire [31:0] source_rsp_transferred_bytes,
    output wire source_rsp_source_corrected,
    output wire write_req_fire,
    output wire write_rsp_fire,
    output wire [6:0] staged_bytes
);
    VX_de_zlib_guarded_record_commit #(.CLIENT_TAG_BITS(8), .READ_TAG(8'hd0)) u_record (
        .clk, .reset, .cmd_valid, .cmd_ready, .cmd_tag, .cmd_source_base, .cmd_source_window_base,
        .cmd_source_window_end, .cmd_input_bytes, .cmd_dst_addr, .cmd_dst_window_base, .cmd_dst_window_end,
        .rsp_valid, .rsp_ready, .rsp_tag, .rsp_status, .rsp_source_valid, .rsp_source_status, .rsp_zlib_status,
        .rsp_raw_error, .rsp_source_transferred_bytes, .rsp_source_corrected, .rsp_committed_bytes,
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

    assign source_cmd_fire = u_record.source_cmd_fire;
    assign source_out_fire = u_record.source_out_fire;
    assign source_out_data = u_record.source_out_data;
    assign source_out_last = u_record.source_out_last;
    assign source_rsp_fire = u_record.source_rsp_fire;
    assign source_rsp_status = u_record.source_rsp_status;
    assign source_rsp_zlib_status = u_record.source_rsp_zlib_status;
    assign source_rsp_raw_error = u_record.source_rsp_raw_error;
    assign source_rsp_transferred_bytes = u_record.source_rsp_transferred_bytes;
    assign source_rsp_source_corrected = u_record.source_rsp_source_corrected;
    assign write_req_fire = u_record.write_req_fire;
    assign write_rsp_fire = u_record.write_rsp_fire;
    assign staged_bytes = u_record.staged_bytes_q;
endmodule
