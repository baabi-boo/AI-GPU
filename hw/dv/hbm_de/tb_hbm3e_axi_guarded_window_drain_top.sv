// SPDX-License-Identifier: Apache-2.0
//
// The guarded window drain owns AXI, window and host configuration. The
// other client is a real ordinary read-only-used guarded AXI adapter.
module tb_hbm3e_axi_guarded_window_drain_top (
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

    input  wire         cfg_valid,
    output wire         cfg_ready,
    input  wire         cfg_enable,
    input  wire         cfg_allow_read,
    input  wire         cfg_allow_write,
    input  wire [31:0]  cfg_window_base,
    input  wire [31:0]  cfg_window_end,
    input  wire [7:0]   cfg_tag,
    output wire         cfg_rsp_valid,
    input  wire         cfg_rsp_ready,
    output wire [7:0]   cfg_rsp_tag,
    output wire [1:0]   cfg_rsp_status,
    output wire         window_open,
    output wire         cfg_busy,
    output wire         axi_write_pending,
    output wire         axi_read_pending,
    output wire         axi_protocol_fault,
    output wire         window_protocol_fault,
    output wire         drain_protocol_fault,
    output wire         window_result_valid,
    output wire [1:0]   window_result_op,
    output wire [7:0]   window_result_tag,
    output wire [2:0]   window_result_status,
    output wire         window_result_corrected,

    input  wire         peer_arvalid,
    output wire         peer_arready,
    input  wire [47:0]  peer_araddr,
    input  wire [7:0]   peer_arid,
    output wire         peer_rvalid,
    input  wire         peer_rready,
    output wire [7:0]   peer_rid,
    output wire [511:0] peer_rdata,
    output wire         peer_rlast,
    output wire [1:0]   peer_rresp,
    output wire         peer_protocol_fault,

    // The actual committed P31 grant and real internal AXI/config handshakes.
    output wire         grant_active,
    output wire [31:0]  grant_base,
    output wire [31:0]  grant_end,
    output wire         grant_read,
    output wire         grant_write,
    output wire         inner_awvalid,
    output wire         inner_awready,
    output wire         inner_wvalid,
    output wire         inner_wready,
    output wire         inner_arvalid,
    output wire         inner_arready,
    output wire         p31_cfg_valid,
    output wire         p31_cfg_ready,
    output wire         p31_cfg_fire,
    output wire         p31_cfg_enable,
    output wire         p31_cfg_allow_read,
    output wire         p31_cfg_allow_write,
    output wire [7:0]   p31_cfg_tag,
    output wire [31:0]  p31_cfg_base,
    output wire [31:0]  p31_cfg_end,
    output wire         p31_cfg_rsp_valid,
    output wire         p31_cfg_rsp_ready,
    output wire [7:0]   p31_cfg_rsp_tag,
    output wire [1:0]   p31_cfg_rsp_status,
    output wire         front_req_valid,
    output wire         front_req_ready,
    output wire [1:0]   front_req_op,
    output wire [24:0]  front_req_beat,
    output wire [7:0]   front_req_tag,
    output wire [511:0] front_req_data,
    output wire [63:0]  front_req_strobe,
    output wire         front_rsp_valid,
    output wire         front_rsp_ready,
    output wire [1:0]   front_rsp_op,
    output wire [7:0]   front_rsp_tag,
    output wire [511:0] front_rsp_data,
    output wire         front_rsp_corrected,
    output wire         front_rsp_error,
    output wire [2:0]   front_rsp_status,

    output wire [1:0]   guard_req_valid,
    output wire [1:0]   guard_req_ready,
    output wire [1:0]   guard_req_op [2],
    output wire [24:0]  guard_req_beat [2],
    output wire [7:0]   guard_req_tag [2],
    output wire [511:0] guard_req_data [2],
    output wire [63:0]  guard_req_strobe [2],
    output wire [1:0]   guard_rsp_valid,
    output wire [1:0]   guard_rsp_ready,
    output wire [1:0]   guard_rsp_op [2],
    output wire [7:0]   guard_rsp_tag [2],
    output wire [511:0] guard_rsp_data [2],
    output wire [1:0]   guard_rsp_corrected,
    output wire [1:0]   guard_rsp_error,
    output wire         guard_protocol_fault,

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
    VX_hbm3e_axi_guarded_window_drain u_main (
        .clk, .reset,
        .s_awvalid, .s_awready, .s_awaddr, .s_awid, .s_awlen, .s_awsize, .s_awburst, .s_awlock,
        .s_wvalid, .s_wready, .s_wdata, .s_wstrb, .s_wlast,
        .s_bvalid, .s_bready, .s_bid, .s_bresp,
        .s_arvalid, .s_arready, .s_araddr, .s_arid, .s_arlen, .s_arsize, .s_arburst, .s_arlock,
        .s_rvalid, .s_rready, .s_rid, .s_rdata, .s_rlast, .s_rresp,
        .cfg_valid, .cfg_ready, .cfg_enable, .cfg_allow_read, .cfg_allow_write,
        .cfg_window_base, .cfg_window_end, .cfg_tag, .cfg_rsp_valid, .cfg_rsp_ready,
        .cfg_rsp_tag, .cfg_rsp_status, .window_open, .cfg_busy, .axi_write_pending, .axi_read_pending,
        .axi_protocol_fault, .window_protocol_fault, .drain_protocol_fault,
        .window_result_valid, .window_result_op, .window_result_tag, .window_result_status, .window_result_corrected,
        .guard_req_valid(guard_req_valid[0]), .guard_req_ready(guard_req_ready[0]),
        .guard_req_op(guard_req_op[0]), .guard_req_beat(guard_req_beat[0]), .guard_req_tag(guard_req_tag[0]),
        .guard_req_data(guard_req_data[0]), .guard_req_strobe(guard_req_strobe[0]),
        .guard_rsp_valid(guard_rsp_valid[0]), .guard_rsp_ready(guard_rsp_ready[0]),
        .guard_rsp_op(guard_rsp_op[0]), .guard_rsp_tag(guard_rsp_tag[0]), .guard_rsp_data(guard_rsp_data[0]),
        .guard_rsp_corrected(guard_rsp_corrected[0]), .guard_rsp_error(guard_rsp_error[0])
    );

    wire peer_awready, peer_wready, peer_bvalid;
    wire [7:0] peer_bid;
    wire [1:0] peer_bresp;
    VX_hbm3e_axi_guarded u_peer (
        .clk, .reset,
        .s_awvalid(1'b0), .s_awready(peer_awready), .s_awaddr(48'b0), .s_awid(8'b0),
        .s_awlen(8'b0), .s_awsize(3'd6), .s_awburst(2'd1), .s_awlock(1'b0),
        .s_wvalid(1'b0), .s_wready(peer_wready), .s_wdata(512'b0), .s_wstrb(64'b0), .s_wlast(1'b0),
        .s_bvalid(peer_bvalid), .s_bready(1'b1), .s_bid(peer_bid), .s_bresp(peer_bresp),
        .s_arvalid(peer_arvalid), .s_arready(peer_arready), .s_araddr(peer_araddr), .s_arid(peer_arid),
        .s_arlen(8'b0), .s_arsize(3'd6), .s_arburst(2'd1), .s_arlock(1'b0),
        .s_rvalid(peer_rvalid), .s_rready(peer_rready), .s_rid(peer_rid), .s_rdata(peer_rdata),
        .s_rlast(peer_rlast), .s_rresp(peer_rresp),
        .guard_req_valid(guard_req_valid[1]), .guard_req_ready(guard_req_ready[1]),
        .guard_req_op(guard_req_op[1]), .guard_req_beat(guard_req_beat[1]), .guard_req_tag(guard_req_tag[1]),
        .guard_req_data(guard_req_data[1]), .guard_req_strobe(guard_req_strobe[1]),
        .guard_rsp_valid(guard_rsp_valid[1]), .guard_rsp_ready(guard_rsp_ready[1]),
        .guard_rsp_op(guard_rsp_op[1]), .guard_rsp_tag(guard_rsp_tag[1]), .guard_rsp_data(guard_rsp_data[1]),
        .guard_rsp_error(guard_rsp_error[1]), .axi_protocol_fault(peer_protocol_fault)
    );
    wire [12:0] _unused_peer = {peer_awready, peer_wready, peer_bvalid, peer_bid, peer_bresp};

    VX_hbm3e_guarded_top #(.CLIENTS(2), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8)) u_guard (
        .clk, .reset,
        .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_req_op),
        .req_beat(guard_req_beat), .req_tag(guard_req_tag), .req_data(guard_req_data), .req_strobe(guard_req_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready), .rsp_op(guard_rsp_op),
        .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data), .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,
        .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );

    assign grant_active = u_main.u_window.grant_active_q;
    assign grant_base = u_main.u_window.grant_base_q;
    assign grant_end = u_main.u_window.grant_end_q;
    assign grant_read = u_main.u_window.grant_read_q;
    assign grant_write = u_main.u_window.grant_write_q;
    assign inner_awvalid = u_main.u_axi.s_awvalid;
    assign inner_awready = u_main.u_axi.s_awready;
    assign inner_wvalid = u_main.u_axi.s_wvalid;
    assign inner_wready = u_main.u_axi.s_wready;
    assign inner_arvalid = u_main.u_axi.s_arvalid;
    assign inner_arready = u_main.u_axi.s_arready;
    assign p31_cfg_valid = u_main.u_window.cfg_valid;
    assign p31_cfg_ready = u_main.u_window.cfg_ready;
    assign p31_cfg_fire = p31_cfg_valid && p31_cfg_ready;
    assign p31_cfg_enable = u_main.u_window.cfg_enable;
    assign p31_cfg_allow_read = u_main.u_window.cfg_allow_read;
    assign p31_cfg_allow_write = u_main.u_window.cfg_allow_write;
    assign p31_cfg_tag = u_main.u_window.cfg_tag;
    assign p31_cfg_base = u_main.u_window.cfg_window_base;
    assign p31_cfg_end = u_main.u_window.cfg_window_end;
    assign p31_cfg_rsp_valid = u_main.u_window.cfg_rsp_valid;
    assign p31_cfg_rsp_ready = u_main.u_window.cfg_rsp_ready;
    assign p31_cfg_rsp_tag = u_main.u_window.cfg_rsp_tag;
    assign p31_cfg_rsp_status = u_main.u_window.cfg_rsp_status;
    assign front_req_valid = u_main.u_window.client_req_valid;
    assign front_req_ready = u_main.u_window.client_req_ready;
    assign front_req_op = u_main.u_window.client_req_op;
    assign front_req_beat = u_main.u_window.client_req_beat;
    assign front_req_tag = u_main.u_window.client_req_tag;
    assign front_req_data = u_main.u_window.client_req_data;
    assign front_req_strobe = u_main.u_window.client_req_strobe;
    assign front_rsp_valid = u_main.u_window.client_rsp_valid;
    assign front_rsp_ready = u_main.u_window.client_rsp_ready;
    assign front_rsp_op = u_main.u_window.client_rsp_op;
    assign front_rsp_tag = u_main.u_window.client_rsp_tag;
    assign front_rsp_data = u_main.u_window.client_rsp_data;
    assign front_rsp_corrected = u_main.u_window.client_rsp_corrected;
    assign front_rsp_error = u_main.u_window.client_rsp_error;
    assign front_rsp_status = u_main.u_window.client_rsp_status;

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
endmodule
