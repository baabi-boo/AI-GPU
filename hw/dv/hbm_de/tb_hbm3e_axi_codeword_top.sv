// SPDX-License-Identifier: Apache-2.0
//
// Transparent, instrumented DV view of the opt-in AXI codeword port.
// The external two-lane media model must supply real typed completions.
module tb_hbm3e_axi_codeword_top #(
    parameter integer ECC_FORMAT = 0
) (
    input  wire         clk,
    input  wire         reset,

    input  wire         media_format_valid,
    output wire         media_format_ready,
    input  wire [1:0]   media_format,
    output wire [1:0]   storage_format,
    output wire         media_open,
    output wire         media_format_fault,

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
    output wire         axi_read_corrected_pulse,
    output wire         axi_rmw_corrected_pulse,

    output wire [1:0]               phy_cmd_valid,
    input  wire [1:0]               phy_cmd_ready,
    output wire [2:0]               phy_cmd_op [2],
    output wire [2:0]               phy_cmd_bank [2],
    output wire [14:0]              phy_cmd_row [2],
    output wire [5:0]               phy_cmd_col [2],
    output wire [7:0]               phy_cmd_token [2],
    output wire [575:0]             phy_cmd_wcode [2],
    input  wire [1:0]               phy_cpl_valid,
    output wire [1:0]               phy_cpl_ready,
    input  wire [1:0]               phy_cpl_write,
    input  wire [7:0]               phy_cpl_token [2],
    input  wire [575:0]             phy_cpl_rcode [2],
    input  wire [1:0]               phy_cpl_error,
    output wire [1:0]               refresh_overdue,
    output wire [1:0]               phy_protocol_fault,
    output wire                     guard_protocol_fault,

    // Unchanged AXI child boundary: observe actual gated valid/ready.
    output wire            inner_awvalid,
    output wire            inner_awready,
    output wire            inner_wvalid,
    output wire            inner_wready,
    output wire            inner_arvalid,
    output wire            inner_arready,

    // Shared guard client 0, including both sides of each handshake.
    output wire            guard_req_valid,
    output wire            guard_req_ready,
    output wire [1:0]      guard_req_op,
    output wire [24:0]     guard_req_beat,
    output wire [7:0]      guard_req_tag,
    output wire [511:0]    guard_req_data,
    output wire [63:0]     guard_req_strobe,
    output wire            guard_rsp_valid,
    output wire            guard_rsp_ready,
    output wire [1:0]      guard_rsp_op,
    output wire [7:0]      guard_rsp_tag,
    output wire [511:0]    guard_rsp_data,
    output wire            guard_rsp_corrected,
    output wire            guard_rsp_error,

    // Native offer boundary, before lane timing could hide an early read.
    output wire            native_req_valid,
    output wire            native_req_ready,
    output wire            native_req_write,
    output wire [24:0]     native_req_beat,
    output wire [7:0]      native_req_tag
);
    VX_hbm3e_axi_codeword_top #(
        .ECC_FORMAT(ECC_FORMAT), .AXI_ADDR_BITS(48), .AXI_ID_BITS(8)
    ) u_dut (
        .clk, .reset, .media_format_valid, .media_format_ready, .media_format,
        .storage_format, .media_open, .media_format_fault,
        .s_awvalid, .s_awready, .s_awaddr, .s_awid, .s_awlen, .s_awsize, .s_awburst, .s_awlock,
        .s_wvalid, .s_wready, .s_wdata, .s_wstrb, .s_wlast,
        .s_bvalid, .s_bready, .s_bid, .s_bresp,
        .s_arvalid, .s_arready, .s_araddr, .s_arid, .s_arlen, .s_arsize, .s_arburst, .s_arlock,
        .s_rvalid, .s_rready, .s_rid, .s_rdata, .s_rlast, .s_rresp,
        .axi_protocol_fault, .axi_read_corrected_pulse, .axi_rmw_corrected_pulse,
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row,
        .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write, .phy_cpl_token, .phy_cpl_rcode,
        .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );

    assign inner_awvalid = u_dut.u_axi.s_awvalid;
    assign inner_awready = u_dut.u_axi.s_awready;
    assign inner_wvalid = u_dut.u_axi.s_wvalid;
    assign inner_wready = u_dut.u_axi.s_wready;
    assign inner_arvalid = u_dut.u_axi.s_arvalid;
    assign inner_arready = u_dut.u_axi.s_arready;

    assign guard_req_valid = u_dut.guard_req_valid[0];
    assign guard_req_ready = u_dut.guard_req_ready[0];
    assign guard_req_op = u_dut.guard_req_op[0];
    assign guard_req_beat = u_dut.guard_req_beat[0];
    assign guard_req_tag = u_dut.guard_req_tag[0];
    assign guard_req_data = u_dut.guard_req_data[0];
    assign guard_req_strobe = u_dut.guard_req_strobe[0];
    assign guard_rsp_valid = u_dut.guard_rsp_valid[0];
    assign guard_rsp_ready = u_dut.guard_rsp_ready[0];
    assign guard_rsp_op = u_dut.guard_rsp_op[0];
    assign guard_rsp_tag = u_dut.guard_rsp_tag[0];
    assign guard_rsp_data = u_dut.guard_rsp_data[0];
    assign guard_rsp_corrected = u_dut.guard_rsp_corrected[0];
    assign guard_rsp_error = u_dut.guard_rsp_error[0];

    assign native_req_valid = u_dut.u_codeword_guarded.native_req_valid;
    assign native_req_ready = u_dut.u_codeword_guarded.native_req_ready;
    assign native_req_write = u_dut.u_codeword_guarded.native_req_write;
    assign native_req_beat = u_dut.u_codeword_guarded.native_req_beat;
    assign native_req_tag = u_dut.u_codeword_guarded.native_req_tag;
endmodule
