// SPDX-License-Identifier: Apache-2.0
//
// P49 with both actual P48 source lanes, a real store client and an
// independent foreground guard reader; extra DUT monitors are passive.
module tb_de_gzip_readahead_store_top (
    input  wire         clk,
    input  wire         reset,
    input  wire         cmd_valid,
    output wire         cmd_ready,
    input  wire [7:0]   cmd_tag,
    input  wire [47:0]  cmd_base,
    input  wire [31:0]  cmd_bytes,
    input  wire [31:0]  cmd_window_base,
    input  wire [31:0]  cmd_window_end,
    input  wire [47:0]  cmd_dst_addr,
    input  wire [31:0]  cmd_dst_window_base,
    input  wire [31:0]  cmd_dst_window_end,
    input  wire         peer_req_valid,
    input  wire [24:0]  peer_req_beat,
    input  wire [7:0]   peer_req_tag,
    input  wire         peer_rsp_ready,

    output wire         rsp_valid,
    input  wire         rsp_ready,
    output wire [7:0]   rsp_tag,
    output wire [2:0]   rsp_status,
    output wire         rsp_verify_valid,
    output wire [1:0]   rsp_verify_status,
    output wire         rsp_source_valid,
    output wire [1:0]   rsp_source_status,
    output wire [31:0]  rsp_source_bytes,
    output wire         rsp_source_prefix_corrected,
    output wire         rsp_gzip_valid,
    output wire [2:0]   rsp_gzip_status,
    output wire [2:0]   rsp_raw_error,
    output wire [6:0]   rsp_staged_bytes,
    output wire [6:0]   rsp_committed_bytes,
    output wire [1:0]   rd_guard_protocol_fault,
    output wire         source_protocol_fault,
    output wire         verify_protocol_fault,
    output wire         store_protocol_fault,
    output wire         backend_guard_protocol_fault,

    output wire         verify_cmd_valid,
    output wire         verify_cmd_ready,
    output wire [7:0]   verify_cmd_tag,
    output wire [47:0]  verify_cmd_base,
    output wire [31:0]  verify_cmd_bytes,
    output wire [31:0]  verify_cmd_window_base,
    output wire [31:0]  verify_cmd_window_end,
    output wire         verify_rsp_valid,
    output wire         verify_rsp_ready,
    output wire [7:0]   verify_rsp_tag,
    output wire [1:0]   verify_rsp_status,
    output wire [511:0] verify_rsp_record,
    output wire         verify_rsp_source_valid,
    output wire [1:0]   verify_rsp_source_status,
    output wire [31:0]  verify_rsp_source_bytes,
    output wire         verify_rsp_source_prefix_corrected,
    output wire         verify_rsp_gzip_valid,
    output wire [2:0]   verify_rsp_gzip_status,
    output wire [2:0]   verify_rsp_raw_error,
    output wire [6:0]   verify_rsp_staged_bytes,

    output wire         feed_out_valid,
    output wire         feed_out_ready,
    output wire [7:0]   feed_out_data,
    output wire         feed_out_last,
    output wire         feed_rsp_valid,
    output wire         feed_rsp_ready,
    output wire [1:0]   feed_rsp_status,
    output wire         gzip_in_valid,
    output wire         gzip_in_ready,
    output wire [7:0]   gzip_in_data,
    output wire         gzip_out_valid,
    output wire         gzip_out_ready,
    output wire [7:0]   gzip_out_data,
    output wire         gzip_out_last,
    output wire         gzip_rsp_valid,
    output wire         gzip_rsp_ready,
    output wire [2:0]   gzip_rsp_status,
    output wire [6:0]   staged_bytes,
    output wire         staged_last,

    output wire         read_req_valid,
    output wire         read_req_ready,
    output wire [47:0]  read_req_addr,
    output wire [1:0]   read_req_size,
    output wire         read_req_tag,
    output wire         read_rsp_valid,
    output wire         read_rsp_ready,
    output wire         read_rsp_tag,
    output wire [63:0]  read_rsp_data,
    output wire         read_rsp_corrected,
    output wire         read_rsp_error,
    output wire [1:0]   reader_slot_busy,

    output wire [1:0]   child_req_valid,
    output wire [1:0]   child_req_ready,
    output wire [47:0]  child_req_addr [2],
    output wire [1:0]   child_req_size [2],
    output wire [1:0]   child_rsp_valid,
    output wire [1:0]   child_rsp_ready,
    output wire [63:0]  child_rsp_data [2],
    output wire [1:0]   child_rsp_corrected,
    output wire [1:0]   child_rsp_error,

    output wire [3:0]   guard_req_valid,
    output wire [3:0]   guard_req_ready,
    output wire [1:0]   guard_req_op [4],
    output wire [24:0]  guard_req_beat [4],
    output wire [7:0]   guard_req_tag [4],
    output wire [511:0] guard_req_data [4],
    output wire [63:0]  guard_req_strobe [4],
    output wire [3:0]   guard_rsp_valid,
    output wire [3:0]   guard_rsp_ready,
    output wire [1:0]   guard_rsp_op [4],
    output wire [7:0]   guard_rsp_tag [4],
    output wire [511:0] guard_rsp_data [4],
    output wire [3:0]   guard_rsp_corrected,
    output wire [3:0]   guard_rsp_error,

    output wire         native_req_valid,
    output wire         native_req_ready,
    output wire         native_req_write,
    output wire [24:0]  native_req_beat,
    output wire [7:0]   native_req_tag,
    output wire [511:0] native_req_data,
    output wire         native_rsp_valid,
    output wire         native_rsp_ready,
    output wire         native_rsp_write,
    output wire [7:0]   native_rsp_tag,
    output wire [511:0] native_rsp_data,
    output wire         native_rsp_corrected,
    output wire         native_rsp_error,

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
    output wire [1:0]   phy_protocol_fault
);
    wire [1:0][1:0] req_ops, rsp_ops;
    wire [1:0][24:0] req_beats;
    wire [1:0][7:0] req_tags, rsp_tags;
    wire [1:0][511:0] req_data, rsp_data_full;
    wire [1:0][63:0] req_strobes;

    VX_de_gzip_readahead_store #(
        .ADDR_WIDTH(48), .HBM_ADDR_WIDTH(25), .JOB_TAG_BITS(8),
        .GUARD_TAG_BITS(8), .READ_TAG(8'hd0)
    ) u_dut (
        .clk, .reset, .cmd_valid, .cmd_ready, .cmd_tag, .cmd_base, .cmd_bytes,
        .cmd_window_base, .cmd_window_end, .cmd_dst_addr, .cmd_dst_window_base, .cmd_dst_window_end,
        .rsp_valid, .rsp_ready, .rsp_tag, .rsp_status, .rsp_verify_valid, .rsp_verify_status,
        .rsp_source_valid, .rsp_source_status, .rsp_source_bytes, .rsp_source_prefix_corrected,
        .rsp_gzip_valid, .rsp_gzip_status, .rsp_raw_error, .rsp_staged_bytes, .rsp_committed_bytes,
        .rd_req_valid(guard_req_valid[1:0]), .rd_req_ready(guard_req_ready[1:0]),
        .rd_req_op(req_ops), .rd_req_beat(req_beats), .rd_req_tag(req_tags),
        .rd_req_data(req_data), .rd_req_strobe(req_strobes),
        .rd_rsp_valid(guard_rsp_valid[1:0]), .rd_rsp_ready(guard_rsp_ready[1:0]),
        .rd_rsp_op(rsp_ops), .rd_rsp_tag(rsp_tags), .rd_rsp_data(rsp_data_full),
        .rd_rsp_corrected(guard_rsp_corrected[1:0]), .rd_rsp_error(guard_rsp_error[1:0]),
        .wr_req_valid(guard_req_valid[2]), .wr_req_ready(guard_req_ready[2]),
        .wr_req_op(guard_req_op[2]), .wr_req_beat(guard_req_beat[2]), .wr_req_tag(guard_req_tag[2]),
        .wr_req_data(guard_req_data[2]), .wr_req_strobe(guard_req_strobe[2]),
        .wr_rsp_valid(guard_rsp_valid[2]), .wr_rsp_ready(guard_rsp_ready[2]),
        .wr_rsp_op(guard_rsp_op[2]), .wr_rsp_tag(guard_rsp_tag[2]), .wr_rsp_data(guard_rsp_data[2]),
        .wr_rsp_corrected(guard_rsp_corrected[2]), .wr_rsp_error(guard_rsp_error[2]),
        .rd_guard_protocol_fault, .source_protocol_fault, .verify_protocol_fault, .store_protocol_fault
    );

    assign guard_req_valid[3] = peer_req_valid;
    assign guard_req_op[3] = 2'd0;
    assign guard_req_beat[3] = peer_req_beat;
    assign guard_req_tag[3] = peer_req_tag;
    assign guard_req_data[3] = '0;
    assign guard_req_strobe[3] = '0;
    assign guard_rsp_ready[3] = peer_rsp_ready;

    for (genvar p = 0; p < 2; ++p) begin : g_monitor
        assign guard_req_op[p] = req_ops[p];
        assign guard_req_beat[p] = req_beats[p];
        assign guard_req_tag[p] = req_tags[p];
        assign guard_req_data[p] = req_data[p];
        assign guard_req_strobe[p] = req_strobes[p];
        assign rsp_ops[p] = guard_rsp_op[p];
        assign rsp_tags[p] = guard_rsp_tag[p];
        assign rsp_data_full[p] = guard_rsp_data[p];

        assign child_req_valid[p] = u_dut.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_req_valid;
        assign child_req_ready[p] = u_dut.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_req_ready;
        assign child_req_addr[p] = u_dut.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_req_addr;
        assign child_req_size[p] = u_dut.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_req_size;
        assign child_rsp_valid[p] = u_dut.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_rsp_valid;
        assign child_rsp_ready[p] = u_dut.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_rsp_ready;
        assign child_rsp_data[p] = u_dut.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_rsp_data;
        assign child_rsp_corrected[p] = u_dut.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_rsp_corrected;
        assign child_rsp_error[p] = u_dut.u_verify.u_feed.u_reads.g_slot[p].u_read.dxa_rsp_error;
    end

    VX_hbm3e_guarded_top #(.CLIENTS(4), .CLIENT_TAG_BITS(8)) u_memory (
        .clk, .reset, .req_valid(guard_req_valid), .req_ready(guard_req_ready),
        .req_op(guard_req_op), .req_beat(guard_req_beat), .req_tag(guard_req_tag),
        .req_data(guard_req_data), .req_strobe(guard_req_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready),
        .rsp_op(guard_rsp_op), .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data),
        .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row,
        .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready,
        .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue,
        .phy_protocol_fault, .guard_protocol_fault(backend_guard_protocol_fault)
    );

    assign verify_cmd_valid = u_dut.u_verify.cmd_valid;
    assign verify_cmd_ready = u_dut.u_verify.cmd_ready;
    assign verify_cmd_tag = u_dut.u_verify.cmd_tag;
    assign verify_cmd_base = u_dut.u_verify.cmd_base;
    assign verify_cmd_bytes = u_dut.u_verify.cmd_bytes;
    assign verify_cmd_window_base = u_dut.u_verify.cmd_window_base;
    assign verify_cmd_window_end = u_dut.u_verify.cmd_window_end;
    assign verify_rsp_valid = u_dut.u_verify.rsp_valid;
    assign verify_rsp_ready = u_dut.u_verify.rsp_ready;
    assign verify_rsp_tag = u_dut.u_verify.rsp_tag;
    assign verify_rsp_status = u_dut.u_verify.rsp_status;
    assign verify_rsp_record = u_dut.u_verify.rsp_record;
    assign verify_rsp_source_valid = u_dut.u_verify.rsp_source_valid;
    assign verify_rsp_source_status = u_dut.u_verify.rsp_source_status;
    assign verify_rsp_source_bytes = u_dut.u_verify.rsp_source_bytes;
    assign verify_rsp_source_prefix_corrected = u_dut.u_verify.rsp_source_prefix_corrected;
    assign verify_rsp_gzip_valid = u_dut.u_verify.rsp_gzip_valid;
    assign verify_rsp_gzip_status = u_dut.u_verify.rsp_gzip_status;
    assign verify_rsp_raw_error = u_dut.u_verify.rsp_raw_error;
    assign verify_rsp_staged_bytes = u_dut.u_verify.rsp_staged_bytes;

    assign feed_out_valid = u_dut.u_verify.u_feed.out_valid;
    assign feed_out_ready = u_dut.u_verify.u_feed.out_ready;
    assign feed_out_data = u_dut.u_verify.u_feed.out_data;
    assign feed_out_last = u_dut.u_verify.u_feed.out_last;
    assign feed_rsp_valid = u_dut.u_verify.u_feed.rsp_valid;
    assign feed_rsp_ready = u_dut.u_verify.u_feed.rsp_ready;
    assign feed_rsp_status = u_dut.u_verify.u_feed.rsp_status;
    assign gzip_in_valid = u_dut.u_verify.u_gzip.in_valid;
    assign gzip_in_ready = u_dut.u_verify.u_gzip.in_ready;
    assign gzip_in_data = u_dut.u_verify.u_gzip.in_data;
    assign gzip_out_valid = u_dut.u_verify.u_gzip.out_valid;
    assign gzip_out_ready = u_dut.u_verify.u_gzip.out_ready;
    assign gzip_out_data = u_dut.u_verify.u_gzip.out_data;
    assign gzip_out_last = u_dut.u_verify.u_gzip.out_last;
    assign gzip_rsp_valid = u_dut.u_verify.u_gzip.rsp_valid;
    assign gzip_rsp_ready = u_dut.u_verify.u_gzip.rsp_ready;
    assign gzip_rsp_status = u_dut.u_verify.u_gzip.rsp_status;
    assign staged_bytes = u_dut.u_verify.staged_bytes_q;
    assign staged_last = u_dut.u_verify.staged_last_q;

    assign read_req_valid = u_dut.u_verify.u_feed.u_reads.req_valid;
    assign read_req_ready = u_dut.u_verify.u_feed.u_reads.req_ready;
    assign read_req_addr = u_dut.u_verify.u_feed.u_reads.req_addr;
    assign read_req_size = u_dut.u_verify.u_feed.u_reads.req_size;
    assign read_req_tag = u_dut.u_verify.u_feed.u_reads.req_tag;
    assign read_rsp_valid = u_dut.u_verify.u_feed.u_reads.rsp_valid;
    assign read_rsp_ready = u_dut.u_verify.u_feed.u_reads.rsp_ready;
    assign read_rsp_tag = u_dut.u_verify.u_feed.u_reads.rsp_tag;
    assign read_rsp_data = u_dut.u_verify.u_feed.u_reads.rsp_data;
    assign read_rsp_corrected = u_dut.u_verify.u_feed.u_reads.rsp_corrected;
    assign read_rsp_error = u_dut.u_verify.u_feed.u_reads.rsp_error;
    assign reader_slot_busy = u_dut.u_verify.u_feed.u_reads.slot_busy;







    assign native_req_valid = u_memory.native_req_valid;
    assign native_req_ready = u_memory.native_req_ready;
    assign native_req_write = u_memory.native_req_write;
    assign native_req_beat = u_memory.native_req_beat;
    assign native_req_tag = u_memory.native_req_tag;
    assign native_req_data = u_memory.native_req_data;
    assign native_rsp_valid = u_memory.native_rsp_valid;
    assign native_rsp_ready = u_memory.native_rsp_ready;
    assign native_rsp_write = u_memory.native_rsp_write;
    assign native_rsp_tag = u_memory.native_rsp_tag;
    assign native_rsp_data = u_memory.native_rsp_data;
    assign native_rsp_corrected = u_memory.native_rsp_corrected;
    assign native_rsp_error = u_memory.native_rsp_error;
endmodule
