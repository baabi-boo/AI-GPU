// SPDX-License-Identifier: Apache-2.0
//
// Real single-use permit endpoints, real full-width AXI peers, one shared
// guard/native/legacy SECDED PHY. Only the external PHY is modeled.
module tb_hbm3e_guarded_scrub_port_top (
    input  wire            clk,
    input  wire            reset,
    input  wire [1:0]      permit_valid,
    output wire [1:0]      permit_ready,
    input  wire [1:0]      permit_enable,
    input  wire [7:0]      permit_ticket [2],
    input  wire [24:0]     permit_beat [2],
    output wire [1:0]      permit_live,
    input  wire [1:0]      cmd_valid,
    output wire [1:0]      cmd_ready,
    input  wire [7:0]      cmd_ticket [2],
    input  wire [7:0]      cmd_tag [2],
    input  wire [31:0]     cmd_addr [2],
    output wire [1:0]      rsp_valid,
    input  wire [1:0]      rsp_ready,
    output wire [7:0]      rsp_ticket [2],
    output wire [7:0]      rsp_tag [2],
    output wire [31:0]     rsp_addr [2],
    output wire [2:0]      rsp_status [2],
    output wire [1:0]      scrub_protocol_fault,

    input  wire [1:0]      arvalid,
    output wire [1:0]      arready,
    input  wire [47:0]     araddr [2],
    input  wire [7:0]      arid [2],
    output wire [1:0]      rvalid,
    input  wire [1:0]      rready,
    output wire [7:0]      rid [2],
    output wire [511:0]    rdata [2],
    output wire [1:0]      rlast,
    output wire [1:0]      rresp [2],
    output wire [1:0]      axi_protocol_fault,
    output wire [1:0]      bvalid,

    output wire            guard_protocol_fault,
    output wire [3:0]      guard_req_valid,
    output wire [3:0]      guard_req_ready,
    output wire [1:0]      guard_req_op [4],
    output wire [24:0]     guard_req_beat [4],
    output wire [7:0]      guard_req_tag [4],
    output wire [511:0]    guard_req_data [4],
    output wire [63:0]     guard_req_strobe [4],
    output wire [3:0]      guard_rsp_valid,
    output wire [3:0]      guard_rsp_ready,
    output wire [1:0]      guard_rsp_op [4],
    output wire [7:0]      guard_rsp_tag [4],
    output wire [511:0]    guard_rsp_data [4],
    output wire [3:0]      guard_rsp_corrected,
    output wire [3:0]      guard_rsp_error,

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
    for (genvar i = 0; i < 2; ++i) begin : g_scrub
        VX_hbm3e_guarded_scrub_port u_scrub (
            .clk, .reset, .permit_valid(permit_valid[i]), .permit_ready(permit_ready[i]),
            .permit_enable(permit_enable[i]), .permit_ticket(permit_ticket[i]), .permit_beat(permit_beat[i]),
            .cmd_valid(cmd_valid[i]), .cmd_ready(cmd_ready[i]), .cmd_ticket(cmd_ticket[i]),
            .cmd_tag(cmd_tag[i]), .cmd_addr(cmd_addr[i]),
            .rsp_valid(rsp_valid[i]), .rsp_ready(rsp_ready[i]), .rsp_ticket(rsp_ticket[i]),
            .rsp_tag(rsp_tag[i]), .rsp_addr(rsp_addr[i]), .rsp_status(rsp_status[i]),
            .protocol_fault(scrub_protocol_fault[i]),
            .guard_req_valid(guard_req_valid[i]), .guard_req_ready(guard_req_ready[i]),
            .guard_req_op(guard_req_op[i]), .guard_req_beat(guard_req_beat[i]), .guard_req_tag(guard_req_tag[i]),
            .guard_req_data(guard_req_data[i]), .guard_req_strobe(guard_req_strobe[i]),
            .guard_rsp_valid(guard_rsp_valid[i]), .guard_rsp_ready(guard_rsp_ready[i]),
            .guard_rsp_op(guard_rsp_op[i]), .guard_rsp_tag(guard_rsp_tag[i]), .guard_rsp_data(guard_rsp_data[i]),
            .guard_rsp_corrected(guard_rsp_corrected[i]), .guard_rsp_error(guard_rsp_error[i])
        );
        assign permit_live[i] = u_scrub.permit_live_q;
    end

    for (genvar i = 0; i < 2; ++i) begin : g_peer
        localparam integer PORT = i + 2;
        wire unused_awready, unused_wready;
        wire [7:0] unused_bid;
        wire [1:0] unused_bresp;
        // Ordinary, aligned, unlocked, one-beat 512-bit AXI reads only.
        VX_hbm3e_axi_guarded u_axi (
            .clk, .reset,
            .s_awvalid(1'b0), .s_awready(unused_awready), .s_awaddr(48'd0), .s_awid(8'd0),
            .s_awlen(8'd0), .s_awsize(3'd6), .s_awburst(2'b01), .s_awlock(1'b0),
            .s_wvalid(1'b0), .s_wready(unused_wready), .s_wdata(512'd0), .s_wstrb(64'd0), .s_wlast(1'b0),
            .s_bvalid(bvalid[i]), .s_bready(1'b1), .s_bid(unused_bid), .s_bresp(unused_bresp),
            .s_arvalid(arvalid[i]), .s_arready(arready[i]), .s_araddr(araddr[i]), .s_arid(arid[i]),
            .s_arlen(8'd0), .s_arsize(3'd6), .s_arburst(2'b01), .s_arlock(1'b0),
            .s_rvalid(rvalid[i]), .s_rready(rready[i]), .s_rid(rid[i]), .s_rdata(rdata[i]),
            .s_rlast(rlast[i]), .s_rresp(rresp[i]), .axi_protocol_fault(axi_protocol_fault[i]),
            .guard_req_valid(guard_req_valid[PORT]), .guard_req_ready(guard_req_ready[PORT]),
            .guard_req_op(guard_req_op[PORT]), .guard_req_beat(guard_req_beat[PORT]), .guard_req_tag(guard_req_tag[PORT]),
            .guard_req_data(guard_req_data[PORT]), .guard_req_strobe(guard_req_strobe[PORT]),
            .guard_rsp_valid(guard_rsp_valid[PORT]), .guard_rsp_ready(guard_rsp_ready[PORT]),
            .guard_rsp_op(guard_rsp_op[PORT]), .guard_rsp_tag(guard_rsp_tag[PORT]), .guard_rsp_data(guard_rsp_data[PORT]),
            .guard_rsp_error(guard_rsp_error[PORT])
        );
    end

    VX_hbm3e_guarded_top #(.CLIENTS(4), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8)) u_memory (
        .clk, .reset,
        .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_req_op),
        .req_beat(guard_req_beat), .req_tag(guard_req_tag), .req_data(guard_req_data), .req_strobe(guard_req_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready), .rsp_op(guard_rsp_op), .rsp_tag(guard_rsp_tag),
        .rsp_data(guard_rsp_data), .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token,
        .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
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
