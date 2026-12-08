// SPDX-License-Identifier: Apache-2.0
//
// Fixed-geometry simulation port. Only the modeled PHY drives
// memory completion. The guard signals below are observations, not stimulus.
module tb_hbm3e_axi_guarded_read_ahead_top (
    input  wire         clk,
    input  wire         reset,
    input  wire         s_awvalid,
    output wire         s_awready,
    input  wire [47:0]  s_awaddr,
    input  wire [7:0]   s_awid,
    input  wire [7:0]   s_awlen,
    input  wire [2:0]   s_awsize,
    input  wire [1:0]   s_awburst,
    input  wire         s_awlock,
    input  wire         s_wvalid,
    output wire         s_wready,
    input  wire [511:0] s_wdata,
    input  wire [63:0]  s_wstrb,
    input  wire         s_wlast,
    output wire         s_bvalid,
    input  wire         s_bready,
    output wire [7:0]   s_bid,
    output wire [1:0]   s_bresp,

    input  wire         s_arvalid,
    output wire         s_arready,
    input  wire [47:0]  s_araddr,
    input  wire [7:0]   s_arid,
    input  wire [7:0]   s_arlen,
    input  wire [2:0]   s_arsize,
    input  wire [1:0]   s_arburst,
    input  wire         s_arlock,
    output wire         s_rvalid,
    input  wire         s_rready,
    output wire [7:0]   s_rid,
    output wire [511:0] s_rdata,
    output wire         s_rlast,
    output wire [1:0]   s_rresp,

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
    output wire         guard_protocol_fault,
    output wire         axi_write_protocol_fault,
    output wire         axi_read_protocol_fault,
    output wire         axi_read_drained,
    output wire         axi_read_corrected_pulse,

    output wire [1:0]   audit_req_valid,
    output wire [1:0]   audit_req_ready,
    output wire [1:0]   audit_req_op [2],
    output wire [24:0]  audit_req_beat [2],
    output wire [7:0]   audit_req_tag [2],
    output wire [511:0] audit_req_data [2],
    output wire [63:0]  audit_req_strobe [2],
    output wire [1:0]   audit_rsp_valid,
    output wire [1:0]   audit_rsp_ready,
    output wire [1:0]   audit_rsp_op [2],
    output wire [7:0]   audit_rsp_tag [2],
    output wire [511:0] audit_rsp_data [2],
    output wire [1:0]   audit_rsp_corrected,
    output wire [1:0]   audit_rsp_error
);
    VX_hbm3e_axi_guarded_read_ahead_top u_dut (
        .clk, .reset,
        .s_awvalid, .s_awready, .s_awaddr, .s_awid, .s_awlen, .s_awsize, .s_awburst, .s_awlock,
        .s_wvalid, .s_wready, .s_wdata, .s_wstrb, .s_wlast,
        .s_bvalid, .s_bready, .s_bid, .s_bresp,
        .s_arvalid, .s_arready, .s_araddr, .s_arid, .s_arlen, .s_arsize, .s_arburst, .s_arlock,
        .s_rvalid, .s_rready, .s_rid, .s_rdata, .s_rlast, .s_rresp,
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,
        .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault,
        .axi_write_protocol_fault, .axi_read_protocol_fault, .axi_read_drained, .axi_read_corrected_pulse
    );

    assign audit_req_valid = u_dut.req_valid;
    assign audit_req_ready = u_dut.req_ready;
    assign audit_req_op = u_dut.req_op;
    assign audit_req_beat = u_dut.req_beat;
    assign audit_req_tag = u_dut.req_tag;
    assign audit_req_data = u_dut.req_data;
    assign audit_req_strobe = u_dut.req_strobe;
    assign audit_rsp_valid = u_dut.rsp_valid;
    assign audit_rsp_ready = u_dut.rsp_ready;
    assign audit_rsp_op = u_dut.rsp_op;
    assign audit_rsp_tag = u_dut.rsp_tag;
    assign audit_rsp_data = u_dut.rsp_data;
    assign audit_rsp_corrected = u_dut.rsp_corrected;
    assign audit_rsp_error = u_dut.rsp_error;
endmodule
