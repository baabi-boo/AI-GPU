// SPDX-License-Identifier: Apache-2.0
//
// Test composition only. The three externally visible boundaries are the
// reduced AXI4 slave, independent command/return interfaces for two PHY
// domains, and fault/quality observations used by the independent scoreboard.
module tb_hbm3e_axi_controller_top (
    input  wire clk,
    input  wire reset,
    input  wire s_awvalid,
    output wire s_awready,
    input  wire [47:0] s_awaddr,
    input  wire [7:0] s_awid,
    input  wire [7:0] s_awlen,
    input  wire [2:0] s_awsize,
    input  wire [1:0] s_awburst,
    input  wire s_awlock,
    input  wire s_wvalid,
    output wire s_wready,
    input  wire [511:0] s_wdata,
    input  wire [63:0] s_wstrb,
    input  wire s_wlast,
    output wire s_bvalid,
    input  wire s_bready,
    output wire [7:0] s_bid,
    output wire [1:0] s_bresp,
    input  wire s_arvalid,
    output wire s_arready,
    input  wire [47:0] s_araddr,
    input  wire [7:0] s_arid,
    input  wire [7:0] s_arlen,
    input  wire [2:0] s_arsize,
    input  wire [1:0] s_arburst,
    input  wire s_arlock,
    output wire s_rvalid,
    input  wire s_rready,
    output wire [7:0] s_rid,
    output wire [511:0] s_rdata,
    output wire s_rlast,
    output wire [1:0] s_rresp,
    output wire [1:0] phy_cmd_valid,
    input  wire [1:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op [2],
    output wire [2:0] phy_cmd_bank [2],
    output wire [14:0] phy_cmd_row [2],
    output wire [5:0] phy_cmd_col [2],
    output wire [5:0] phy_cmd_token [2],
    output wire [575:0] phy_cmd_wcode [2],
    input  wire [1:0] phy_cpl_valid,
    output wire [1:0] phy_cpl_ready,
    input  wire [5:0] phy_cpl_token [2],
    input  wire [575:0] phy_cpl_rcode [2],
    input  wire [1:0] phy_cpl_error,
    output wire [1:0] refresh_overdue,
    output wire [1:0] phy_protocol_fault,
    output wire native_protocol_fault,
    output wire native_corrected
);
    wire native_req_valid, native_req_ready, native_req_write;
    wire [24:0] native_req_addr;
    wire [7:0] native_req_tag;
    wire [511:0] native_req_wdata;
    wire native_rsp_valid, native_rsp_ready, native_rsp_write, native_rsp_error, native_rsp_corrected;
    wire [7:0] native_rsp_tag;
    wire [511:0] native_rsp_rdata;
    assign native_corrected = native_rsp_valid && native_rsp_ready && native_rsp_corrected;

    VX_hbm3e_axi u_axi (
        .clk, .reset,
        .s_awvalid, .s_awready, .s_awaddr, .s_awid, .s_awlen, .s_awsize, .s_awburst, .s_awlock,
        .s_wvalid, .s_wready, .s_wdata, .s_wstrb, .s_wlast, .s_bvalid, .s_bready, .s_bid, .s_bresp,
        .s_arvalid, .s_arready, .s_araddr, .s_arid, .s_arlen, .s_arsize, .s_arburst, .s_arlock,
        .s_rvalid, .s_rready, .s_rid, .s_rdata, .s_rlast, .s_rresp,
        .native_req_valid, .native_req_ready, .native_req_write, .native_req_addr, .native_req_tag, .native_req_wdata,
        .native_rsp_valid, .native_rsp_ready, .native_rsp_write, .native_rsp_tag, .native_rsp_rdata, .native_rsp_error,
        .native_protocol_fault
    );

    VX_hbm3e_controller u_controller (
        .clk, .reset,
        .req_valid(native_req_valid), .req_ready(native_req_ready), .req_write(native_req_write),
        .req_addr(native_req_addr), .req_tag(native_req_tag), .req_wdata(native_req_wdata),
        .rsp_valid(native_rsp_valid), .rsp_ready(native_rsp_ready), .rsp_write(native_rsp_write),
        .rsp_tag(native_rsp_tag), .rsp_rdata(native_rsp_rdata), .rsp_corrected(native_rsp_corrected),
        .rsp_error(native_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token,
        .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault
    );
endmodule
