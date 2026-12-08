// SPDX-License-Identifier: Apache-2.0
//
// Opt-in duplex member of the existing aligned, unlocked, full-width INCR
// AXI subset. AW/W/B use the unmodified single-write-beat guarded adapter.
// AR/R use a separate two-read-slot owner. Neither adapter bypasses the
// shared physical beat guard. This boundary does not order AW/AR acceptance
// across channels; await the actual B handshake before dependent reads.
module VX_hbm3e_axi_guarded_read_ahead_top #(
    parameter integer AXI_ADDR_BITS = 48,
    parameter integer AXI_ID_BITS = 8,
    parameter integer CHANNELS = 2,
    parameter integer BANKS = 8,
    parameter integer GROUPS = 4,
    parameter integer ROW_BITS = 15,
    parameter integer COL_BITS = 6,
    parameter integer DATA_BITS = 512,
    parameter integer GUARD_TAG_BITS = 8,
    parameter integer NATIVE_TAG_BITS = 8,
    parameter integer GUARD_DEPTH = 8,
    parameter integer CHANNEL_SLOTS = 8,
    parameter integer PHY_GENERATION_BITS = 3,
    parameter integer T_RCD = 8,
    parameter integer T_RP = 8,
    parameter integer T_RAS = 20,
    parameter integer T_FAW = 24,
    parameter integer T_REFI = 384,
    parameter integer T_RFC_PB = 36,
    parameter integer T_RRD_S = 4,
    parameter integer T_RRD_L = 6,
    parameter integer T_CCD_S = 2,
    parameter integer T_CCD_L = 4,
    parameter integer T_RTP = 6,
    parameter integer T_WR = 10,
    parameter integer T_WTR = 8,
    parameter integer T_RTW = 6,
    parameter integer AGE_LIMIT = 64,
    localparam integer ADDR_BITS = $clog2(CHANNELS) + $clog2(BANKS) + ROW_BITS + COL_BITS,
    localparam integer BANK_BITS = (BANKS > 1 ? $clog2(BANKS) : 1),
    localparam integer BEAT_BYTES = DATA_BITS / 8,
    localparam integer CODE_BITS = DATA_BITS / 64 * 72,
    localparam integer PHY_SLOT_BITS = (CHANNEL_SLOTS > 1 ? $clog2(CHANNEL_SLOTS) : 1),
    localparam integer TOKEN_BITS = PHY_SLOT_BITS + PHY_GENERATION_BITS
) (
    input wire clk,
    input wire reset,
    input  wire                     s_awvalid,
    output wire                     s_awready,
    input  wire [AXI_ADDR_BITS-1:0]  s_awaddr,
    input  wire [AXI_ID_BITS-1:0]    s_awid,
    input  wire [7:0]               s_awlen,
    input  wire [2:0]               s_awsize,
    input  wire [1:0]               s_awburst,
    input  wire                     s_awlock,

    input  wire                     s_wvalid,
    output wire                     s_wready,
    input  wire [DATA_BITS-1:0]      s_wdata,
    input  wire [BEAT_BYTES-1:0]     s_wstrb,
    input  wire                     s_wlast,

    output wire                     s_bvalid,
    input  wire                     s_bready,
    output wire [AXI_ID_BITS-1:0]    s_bid,
    output wire [1:0]               s_bresp,

    input  wire                     s_arvalid,
    output wire                     s_arready,
    input  wire [AXI_ADDR_BITS-1:0]  s_araddr,
    input  wire [AXI_ID_BITS-1:0]    s_arid,
    input  wire [7:0]               s_arlen,
    input  wire [2:0]               s_arsize,
    input  wire [1:0]               s_arburst,
    input  wire                     s_arlock,

    output wire                     s_rvalid,
    input  wire                     s_rready,
    output wire [AXI_ID_BITS-1:0]    s_rid,
    output wire [DATA_BITS-1:0]      s_rdata,
    output wire                     s_rlast,
    output wire [1:0]               s_rresp,

    // Commands and explicit READ/WRITE returns cross the modeled PHY boundary.
    // These are the same scheduler ports used by the standalone guard.
    output wire [CHANNELS-1:0]  phy_cmd_valid,
    input  wire [CHANNELS-1:0]  phy_cmd_ready,
    output wire [2:0]            phy_cmd_op [CHANNELS],
    output wire [BANK_BITS-1:0]  phy_cmd_bank [CHANNELS],
    output wire [ROW_BITS-1:0]   phy_cmd_row [CHANNELS],
    output wire [COL_BITS-1:0]   phy_cmd_col [CHANNELS],
    output wire [TOKEN_BITS-1:0] phy_cmd_token [CHANNELS],
    output wire [CODE_BITS-1:0]  phy_cmd_wcode [CHANNELS],
    input  wire [CHANNELS-1:0]  phy_cpl_valid,
    output wire [CHANNELS-1:0]  phy_cpl_ready,
    input  wire [TOKEN_BITS-1:0] phy_cpl_token [CHANNELS],
    input  wire [CODE_BITS-1:0]  phy_cpl_rcode [CHANNELS],
    input  wire [CHANNELS-1:0]  phy_cpl_error,
    output wire [CHANNELS-1:0]  refresh_overdue,
    output wire [CHANNELS-1:0]  phy_protocol_fault,
    output wire                 guard_protocol_fault,
    output wire axi_write_protocol_fault,
    output wire axi_read_protocol_fault,
    output wire axi_read_drained,
    output wire axi_read_corrected_pulse
);
    localparam integer WRITE_CLIENT = 0, READ_CLIENT = 1;
    wire [1:0] req_valid, req_ready, rsp_valid, rsp_ready, rsp_corrected, rsp_error;
    wire [1:0] req_op [2], rsp_op [2];
    wire [ADDR_BITS-1:0] req_beat [2];
    wire [GUARD_TAG_BITS-1:0] req_tag [2], rsp_tag [2];
    wire [DATA_BITS-1:0] req_data [2], rsp_data [2];
    wire [BEAT_BYTES-1:0] req_strobe [2];
    wire writer_inactive_arready, writer_inactive_rvalid, writer_inactive_rlast;
    wire [AXI_ID_BITS-1:0] writer_inactive_rid;
    wire [DATA_BITS-1:0] writer_inactive_rdata;
    wire [1:0] writer_inactive_rresp;

    // Do not expose another partial AXI port: this adapter owns AW/W/B only.
    VX_hbm3e_axi_guarded #(
        .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS),
        .GUARD_ADDR_BITS(ADDR_BITS), .GUARD_TAG_BITS(GUARD_TAG_BITS), .DATA_BITS(DATA_BITS)
    ) u_write (
        .clk, .reset,
        .s_awvalid, .s_awready, .s_awaddr, .s_awid, .s_awlen, .s_awsize, .s_awburst, .s_awlock,
        .s_wvalid, .s_wready, .s_wdata, .s_wstrb, .s_wlast,
        .s_bvalid, .s_bready, .s_bid, .s_bresp,
        .s_arvalid(1'b0), .s_arready(writer_inactive_arready), .s_araddr('0), .s_arid('0),
        .s_arlen('0), .s_arsize('0), .s_arburst('0), .s_arlock(1'b0),
        .s_rvalid(writer_inactive_rvalid), .s_rready(1'b0), .s_rid(writer_inactive_rid),
        .s_rdata(writer_inactive_rdata), .s_rlast(writer_inactive_rlast), .s_rresp(writer_inactive_rresp),
        .guard_req_valid(req_valid[WRITE_CLIENT]), .guard_req_ready(req_ready[WRITE_CLIENT]),
        .guard_req_op(req_op[WRITE_CLIENT]), .guard_req_beat(req_beat[WRITE_CLIENT]),
        .guard_req_tag(req_tag[WRITE_CLIENT]), .guard_req_data(req_data[WRITE_CLIENT]),
        .guard_req_strobe(req_strobe[WRITE_CLIENT]),
        .guard_rsp_valid(rsp_valid[WRITE_CLIENT]), .guard_rsp_ready(rsp_ready[WRITE_CLIENT]),
        .guard_rsp_op(rsp_op[WRITE_CLIENT]), .guard_rsp_tag(rsp_tag[WRITE_CLIENT]),
        .guard_rsp_data(rsp_data[WRITE_CLIENT]), .guard_rsp_error(rsp_error[WRITE_CLIENT]),
        .axi_protocol_fault(axi_write_protocol_fault)
    );

    // Only this reader owns the public AR/R channel.
    VX_hbm3e_axi_guarded_read_ahead #(
        .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS),
        .GUARD_ADDR_BITS(ADDR_BITS), .GUARD_TAG_BITS(GUARD_TAG_BITS), .DATA_BITS(DATA_BITS)
    ) u_read (
        .clk, .reset,
        .s_arvalid, .s_arready, .s_araddr, .s_arid, .s_arlen, .s_arsize, .s_arburst, .s_arlock,
        .s_rvalid, .s_rready, .s_rid, .s_rdata, .s_rlast, .s_rresp,
        .guard_req_valid(req_valid[READ_CLIENT]), .guard_req_ready(req_ready[READ_CLIENT]),
        .guard_req_op(req_op[READ_CLIENT]), .guard_req_beat(req_beat[READ_CLIENT]),
        .guard_req_tag(req_tag[READ_CLIENT]), .guard_req_data(req_data[READ_CLIENT]),
        .guard_req_strobe(req_strobe[READ_CLIENT]),
        .guard_rsp_valid(rsp_valid[READ_CLIENT]), .guard_rsp_ready(rsp_ready[READ_CLIENT]),
        .guard_rsp_op(rsp_op[READ_CLIENT]), .guard_rsp_tag(rsp_tag[READ_CLIENT]),
        .guard_rsp_data(rsp_data[READ_CLIENT]), .guard_rsp_error(rsp_error[READ_CLIENT]),
        .guard_rsp_corrected(rsp_corrected[READ_CLIENT]),
        .axi_protocol_fault(axi_read_protocol_fault), .read_drained(axi_read_drained),
        .read_corrected_pulse(axi_read_corrected_pulse)
    );

    VX_hbm3e_guarded_top #(
        .CLIENTS(2), .CHANNELS(CHANNELS), .BANKS(BANKS), .GROUPS(GROUPS),
        .ROW_BITS(ROW_BITS), .COL_BITS(COL_BITS), .DATA_BITS(DATA_BITS),
        .CLIENT_TAG_BITS(GUARD_TAG_BITS), .NATIVE_TAG_BITS(NATIVE_TAG_BITS),
        .GUARD_DEPTH(GUARD_DEPTH), .CHANNEL_SLOTS(CHANNEL_SLOTS),
        .PHY_GENERATION_BITS(PHY_GENERATION_BITS),
        .T_RCD(T_RCD), .T_RP(T_RP), .T_RAS(T_RAS), .T_FAW(T_FAW), .T_REFI(T_REFI),
        .T_RFC_PB(T_RFC_PB), .T_RRD_S(T_RRD_S), .T_RRD_L(T_RRD_L),
        .T_CCD_S(T_CCD_S), .T_CCD_L(T_CCD_L), .T_RTP(T_RTP), .T_WR(T_WR),
        .T_WTR(T_WTR), .T_RTW(T_RTW), .AGE_LIMIT(AGE_LIMIT)
    ) u_memory (
        .clk, .reset, .req_valid, .req_ready, .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
        .rsp_valid, .rsp_ready, .rsp_op, .rsp_tag, .rsp_data, .rsp_error, .rsp_corrected,
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,
        .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );

    // Unused outputs correspond only to the inaccessible writer AR/R
    // handshake and correction telemetry; data correctness uses guard data.
    wire unused_status = &{1'b0, writer_inactive_arready, writer_inactive_rvalid, writer_inactive_rid,
        writer_inactive_rdata, writer_inactive_rlast, writer_inactive_rresp, rsp_corrected[WRITE_CLIENT]};

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset) !writer_inactive_rvalid);
    assert property (@(posedge clk) disable iff (reset)
        req_valid[WRITE_CLIENT] |-> req_op[WRITE_CLIENT] == 2'd1);
    assert property (@(posedge clk) disable iff (reset)
        req_valid[READ_CLIENT] |-> req_op[READ_CLIENT] == 2'd0
            && req_data[READ_CLIENT] == '0 && req_strobe[READ_CLIENT] == '0);
`endif
endmodule
