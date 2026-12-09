// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Four-lane modeled metadata backing. A native whole-beat writer and a
// different read-only stock AXI window share this banked guard. No raw
// storage, AXI terminal, or paid configuration is generated here.
module VX_hbm3e_host_descriptor_metadata_bank #(
    parameter integer AXI_ID_WIDTH = 6,
    parameter integer CFG_TAG_WIDTH = 8,
    parameter integer CLIENT_TAG_WIDTH = 8
) (
    input wire clk,
    input wire reset,

    input wire wr_cfg_valid,
    output wire wr_cfg_ready,
    input wire wr_cfg_enable,
    input wire [31:0] wr_cfg_base,
    input wire [31:0] wr_cfg_end,
    input wire [CFG_TAG_WIDTH-1:0] wr_cfg_tag,
    output wire wr_cfg_rsp_valid,
    input wire wr_cfg_rsp_ready,
    output wire [CFG_TAG_WIDTH-1:0] wr_cfg_rsp_tag,
    output wire [1:0] wr_cfg_rsp_status,
    input wire wr_req_valid,
    output wire wr_req_ready,
    input wire [24:0] wr_req_beat,
    input wire [CLIENT_TAG_WIDTH-1:0] wr_req_tag,
    input wire [511:0] wr_req_data,
    output wire wr_rsp_valid,
    input wire wr_rsp_ready,
    output wire [1:0] wr_rsp_op,
    output wire [CLIENT_TAG_WIDTH-1:0] wr_rsp_tag,
    output wire [511:0] wr_rsp_data,
    output wire wr_rsp_corrected,
    output wire wr_rsp_error,
    output wire [2:0] wr_rsp_status,

    input wire rd_cfg_valid,
    output wire rd_cfg_ready,
    input wire rd_cfg_enable,
    input wire [31:0] rd_cfg_base,
    input wire [31:0] rd_cfg_end,
    input wire [CFG_TAG_WIDTH-1:0] rd_cfg_tag,
    output wire rd_cfg_rsp_valid,
    input wire rd_cfg_rsp_ready,
    output wire [CFG_TAG_WIDTH-1:0] rd_cfg_rsp_tag,
    output wire [1:0] rd_cfg_rsp_status,
    output wire read_window_open,

    input wire arvalid,
    output wire arready,
    input wire [63:0] araddr,
    input wire [AXI_ID_WIDTH-1:0] arid,
    input wire [7:0] arlen,
    input wire [2:0] arsize,
    input wire [1:0] arburst,
    output wire rvalid,
    input wire rready,
    output wire [AXI_ID_WIDTH-1:0] rid,
    output wire [511:0] rdata,
    output wire rlast,
    output wire [1:0] rresp,

    output wire [3:0] phy_cmd_valid,
    input wire [3:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op [4],
    output wire [2:0] phy_cmd_bank [4],
    output wire [14:0] phy_cmd_row [4],
    output wire [5:0] phy_cmd_col [4],
    output wire [5:0] phy_cmd_token [4],
    output wire [575:0] phy_cmd_wcode [4],
    input wire [3:0] phy_cpl_valid,
    output wire [3:0] phy_cpl_ready,
    input wire [5:0] phy_cpl_token [4],
    input wire [575:0] phy_cpl_rcode [4],
    input wire [3:0] phy_cpl_error,
    output wire [3:0] refresh_overdue,
    output wire metadata_protocol_fault
);
    localparam integer WRITER = 0, READER = 1;
    wire [1:0] req_valid, req_ready, rsp_valid, rsp_ready, rsp_corrected, rsp_error;
    wire [1:0] req_op [2], rsp_op [2];
    wire [25:0] req_beat [2];
    wire [24:0] port_beat [2];
    // The stock whole-beat authorization port only owns the low 2 GiB.
    // Extend into the four-lane banked address; never truncate a guard beat.
    assign req_beat[WRITER] = {1'b0,port_beat[WRITER]};
    assign req_beat[READER] = {1'b0,port_beat[READER]};
    wire [CLIENT_TAG_WIDTH-1:0] req_tag [2], rsp_tag [2];
    wire [511:0] req_data [2], rsp_data [2];
    wire [63:0] req_strb [2];
    wire writer_protocol_fault, axi_protocol_fault, window_protocol_fault, drain_protocol_fault;
    wire bank_protocol_fault;
    wire [3:0] phy_protocol_fault, lane_guard_protocol_fault;
    wire [1:0] router_protocol_fault;
    assign metadata_protocol_fault = writer_protocol_fault || axi_protocol_fault
        || window_protocol_fault || drain_protocol_fault || bank_protocol_fault
        || (|phy_protocol_fault) || (|lane_guard_protocol_fault) || (|router_protocol_fault);

    VX_hbm3e_guarded_window_port #(
        .ADDR_BITS(25), .CLIENT_TAG_BITS(CLIENT_TAG_WIDTH), .CFG_TAG_BITS(CFG_TAG_WIDTH)
    ) writer (
        .clk, .reset,
        .cfg_valid(wr_cfg_valid), .cfg_ready(wr_cfg_ready), .cfg_enable(wr_cfg_enable),
        .cfg_allow_read(1'b0), .cfg_allow_write(1'b1),
        .cfg_window_base(wr_cfg_base), .cfg_window_end(wr_cfg_end), .cfg_tag(wr_cfg_tag),
        .cfg_rsp_valid(wr_cfg_rsp_valid), .cfg_rsp_ready(wr_cfg_rsp_ready),
        .cfg_rsp_tag(wr_cfg_rsp_tag), .cfg_rsp_status(wr_cfg_rsp_status),
        .client_req_valid(wr_req_valid), .client_req_ready(wr_req_ready),
        .client_req_op(2'd1), .client_req_beat(wr_req_beat), .client_req_tag(wr_req_tag),
        .client_req_data(wr_req_data), .client_req_strobe(64'hffff_ffff_ffff_ffff),
        .client_rsp_valid(wr_rsp_valid), .client_rsp_ready(wr_rsp_ready),
        .client_rsp_op(wr_rsp_op), .client_rsp_tag(wr_rsp_tag), .client_rsp_data(wr_rsp_data),
        .client_rsp_corrected(wr_rsp_corrected), .client_rsp_error(wr_rsp_error),
        .client_rsp_status(wr_rsp_status),
        .guard_req_valid(req_valid[WRITER]), .guard_req_ready(req_ready[WRITER]),
        .guard_req_op(req_op[WRITER]), .guard_req_beat(port_beat[WRITER]), .guard_req_tag(req_tag[WRITER]),
        .guard_req_data(req_data[WRITER]), .guard_req_strobe(req_strb[WRITER]),
        .guard_rsp_valid(rsp_valid[WRITER]), .guard_rsp_ready(rsp_ready[WRITER]),
        .guard_rsp_op(rsp_op[WRITER]), .guard_rsp_tag(rsp_tag[WRITER]), .guard_rsp_data(rsp_data[WRITER]),
        .guard_rsp_corrected(rsp_corrected[WRITER]), .guard_rsp_error(rsp_error[WRITER]),
        .protocol_fault(writer_protocol_fault)
    );

    wire unused_awready, unused_wready, unused_bvalid;
    wire [AXI_ID_WIDTH-1:0] unused_bid;
    wire [1:0] unused_bresp;
    wire unused_cfg_busy, unused_wr_pending, unused_rd_pending;
    wire unused_window_valid, unused_window_corrected;
    wire [1:0] unused_window_op;
    wire [CLIENT_TAG_WIDTH-1:0] unused_window_tag;
    wire [2:0] unused_window_status;
    `UNUSED_VAR ({unused_awready,unused_wready,unused_bvalid,unused_bid,unused_bresp,
                  unused_cfg_busy,unused_wr_pending,unused_rd_pending,unused_window_valid,
                  unused_window_corrected,unused_window_op,unused_window_tag,unused_window_status})

    VX_hbm3e_axi_guarded_window_drain #(
        .AXI_ADDR_BITS(64), .AXI_ID_BITS(AXI_ID_WIDTH), .GUARD_ADDR_BITS(25),
        .GUARD_TAG_BITS(CLIENT_TAG_WIDTH), .CFG_TAG_BITS(CFG_TAG_WIDTH)
    ) reader (
        .clk, .reset,
        .s_awvalid(1'b0), .s_awready(unused_awready), .s_awaddr(64'd0), .s_awid('0),
        .s_awlen(8'd0), .s_awsize(3'd0), .s_awburst(2'd0), .s_awlock(1'b0),
        .s_wvalid(1'b0), .s_wready(unused_wready), .s_wdata(512'd0), .s_wstrb(64'd0),
        .s_wlast(1'b0), .s_bvalid(unused_bvalid), .s_bready(1'b0), .s_bid(unused_bid), .s_bresp(unused_bresp),
        .s_arvalid(arvalid), .s_arready(arready), .s_araddr(araddr), .s_arid(arid),
        .s_arlen(arlen), .s_arsize(arsize), .s_arburst(arburst), .s_arlock(1'b0),
        .s_rvalid(rvalid), .s_rready(rready), .s_rid(rid), .s_rdata(rdata), .s_rlast(rlast), .s_rresp(rresp),
        .cfg_valid(rd_cfg_valid), .cfg_ready(rd_cfg_ready), .cfg_enable(rd_cfg_enable),
        .cfg_allow_read(1'b1), .cfg_allow_write(1'b0),
        .cfg_window_base(rd_cfg_base), .cfg_window_end(rd_cfg_end), .cfg_tag(rd_cfg_tag),
        .cfg_rsp_valid(rd_cfg_rsp_valid), .cfg_rsp_ready(rd_cfg_rsp_ready),
        .cfg_rsp_tag(rd_cfg_rsp_tag), .cfg_rsp_status(rd_cfg_rsp_status),
        .guard_req_valid(req_valid[READER]), .guard_req_ready(req_ready[READER]),
        .guard_req_op(req_op[READER]), .guard_req_beat(port_beat[READER]), .guard_req_tag(req_tag[READER]),
        .guard_req_data(req_data[READER]), .guard_req_strobe(req_strb[READER]),
        .guard_rsp_valid(rsp_valid[READER]), .guard_rsp_ready(rsp_ready[READER]),
        .guard_rsp_op(rsp_op[READER]), .guard_rsp_tag(rsp_tag[READER]), .guard_rsp_data(rsp_data[READER]),
        .guard_rsp_corrected(rsp_corrected[READER]), .guard_rsp_error(rsp_error[READER]),
        .window_open(read_window_open), .cfg_busy(unused_cfg_busy),
        .axi_write_pending(unused_wr_pending), .axi_read_pending(unused_rd_pending),
        .axi_protocol_fault, .window_protocol_fault, .drain_protocol_fault,
        .window_result_valid(unused_window_valid), .window_result_op(unused_window_op),
        .window_result_tag(unused_window_tag), .window_result_status(unused_window_status),
        .window_result_corrected(unused_window_corrected)
    );

    VX_hbm3e_banked_guarded_top #(
        .CLIENTS(2), .CHANNELS(4), .BANKS(8), .GROUPS(4), .ROW_BITS(15), .COL_BITS(6),
        .CLIENT_TAG_BITS(CLIENT_TAG_WIDTH), .NATIVE_TAG_BITS(8), .PHY_GENERATION_BITS(3),
        .GUARD_DEPTH(8), .CHANNEL_SLOTS(8)
    ) backing (
        .clk, .reset, .req_valid, .req_ready, .req_op, .req_beat, .req_tag, .req_data, .req_strobe(req_strb),
        .rsp_valid, .rsp_ready, .rsp_op, .rsp_tag, .rsp_data, .rsp_corrected, .rsp_error,
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode,
        .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault(bank_protocol_fault),
        .lane_guard_protocol_fault, .router_protocol_fault
    );
endmodule
