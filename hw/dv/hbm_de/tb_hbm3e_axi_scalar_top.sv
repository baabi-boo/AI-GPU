// SPDX-License-Identifier: Apache-2.0
//
// Transparent test composition for size-3 AXI on the original 512-bit
// lane layout. One real typed guard client, with direct dual-lane SECDED
// PHY pins and passive native/guard observation. No test response gates.
module tb_hbm3e_axi_scalar_top (
    input  wire         clk,
    input  wire         reset,

    input  wire                     s_awvalid,
    output wire                     s_awready,
    input  wire [47:0]  s_awaddr,
    input  wire [7:0]    s_awid,
    input  wire [7:0]               s_awlen,
    input  wire [2:0]               s_awsize,
    input  wire [1:0]               s_awburst,
    input  wire                     s_awlock,

    input  wire                     s_wvalid,
    output wire                     s_wready,
    input  wire [511:0]      s_wdata,
    input  wire [63:0]     s_wstrb,
    input  wire                     s_wlast,

    output wire                     s_bvalid,
    input  wire                     s_bready,
    output wire [7:0]    s_bid,
    output wire [1:0]               s_bresp,

    input  wire                     s_arvalid,
    output wire                     s_arready,
    input  wire [47:0]  s_araddr,
    input  wire [7:0]    s_arid,
    input  wire [7:0]               s_arlen,
    input  wire [2:0]               s_arsize,
    input  wire [1:0]               s_arburst,
    input  wire                     s_arlock,

    output wire                     s_rvalid,
    input  wire                     s_rready,
    output wire [7:0]    s_rid,
    output wire [511:0]      s_rdata,
    output wire                     s_rlast,
    output wire [1:0]               s_rresp,

    output wire         axi_protocol_fault,
    output wire         guard_protocol_fault,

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

    output wire         guard_req_valid,
    output wire         guard_req_ready,
    output wire [1:0]   guard_req_op,
    output wire [24:0]  guard_req_beat,
    output wire [7:0]   guard_req_tag,
    output wire [511:0] guard_req_data,
    output wire [63:0]  guard_req_strobe,
    output wire         guard_rsp_valid,
    output wire         guard_rsp_ready,
    output wire [1:0]   guard_rsp_op,
    output wire [7:0]   guard_rsp_tag,
    output wire [511:0] guard_rsp_data,
    output wire         guard_rsp_corrected,
    output wire         guard_rsp_error,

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
    output wire         native_rsp_error
);
    wire [1:0] req_op [1], rsp_op [1];
    wire [24:0] req_beat [1];
    wire [7:0] req_tag [1], rsp_tag [1];
    wire [511:0] req_data [1], rsp_data [1];
    wire [63:0] req_strobe [1];

    assign req_op[0] = guard_req_op;
    assign req_beat[0] = guard_req_beat;
    assign req_tag[0] = guard_req_tag;
    assign req_data[0] = guard_req_data;
    assign req_strobe[0] = guard_req_strobe;
    assign guard_rsp_op = rsp_op[0];
    assign guard_rsp_tag = rsp_tag[0];
    assign guard_rsp_data = rsp_data[0];

    VX_hbm3e_axi_u64_guarded u_axi (
        .clk, .reset,
        .s_awvalid, .s_awready, .s_awaddr, .s_awid, .s_awlen,
        .s_awsize, .s_awburst, .s_awlock, .s_wvalid, .s_wready,
        .s_wdata, .s_wstrb, .s_wlast, .s_bvalid, .s_bready,
        .s_bid, .s_bresp, .s_arvalid, .s_arready, .s_araddr,
        .s_arid, .s_arlen, .s_arsize, .s_arburst, .s_arlock,
        .s_rvalid, .s_rready, .s_rid, .s_rdata, .s_rlast,
        .s_rresp,
        .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat,
        .guard_req_tag, .guard_req_data, .guard_req_strobe,
        .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op, .guard_rsp_tag,
        .guard_rsp_data, .guard_rsp_error, .axi_protocol_fault
    );
    VX_hbm3e_guarded_top #(.CLIENTS(1)) u_memory (
        .clk, .reset,
        .req_valid(guard_req_valid), .req_ready(guard_req_ready),
        .req_op, .req_beat, .req_tag, .req_data, .req_strobe,
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready),
        .rsp_op, .rsp_tag, .rsp_data,
        .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row,
        .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );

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
