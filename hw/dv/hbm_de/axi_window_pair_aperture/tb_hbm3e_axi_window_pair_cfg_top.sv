// SPDX-License-Identifier: Apache-2.0
// Passive P43 scorer adapter for the actual production aperture.
// The integrated production instance is the sole AXI consumer and PHY producer.
module tb_hbm3e_axi_window_pair_cfg_top (
    input  wire            clk,
    input  wire            reset,
    input  wire [1:0]    s_awvalid,
    output wire [1:0]    s_awready,
    input  wire [47:0]   s_awaddr [2],
    input  wire [7:0]    s_awid [2],
    input  wire [7:0]    s_awlen [2],
    input  wire [2:0]    s_awsize [2],
    input  wire [1:0]    s_awburst [2],
    input  wire [1:0]    s_awlock,
    input  wire [1:0]    s_wvalid,
    output wire [1:0]    s_wready,
    input  wire [511:0]  s_wdata [2],
    input  wire [63:0]   s_wstrb [2],
    input  wire [1:0]    s_wlast,
    output wire [1:0]    s_bvalid,
    input  wire [1:0]    s_bready,
    output wire [7:0]    s_bid [2],
    output wire [1:0]    s_bresp [2],
    input  wire [1:0]    s_arvalid,
    output wire [1:0]    s_arready,
    input  wire [47:0]   s_araddr [2],
    input  wire [7:0]    s_arid [2],
    input  wire [7:0]    s_arlen [2],
    input  wire [2:0]    s_arsize [2],
    input  wire [1:0]    s_arburst [2],
    input  wire [1:0]    s_arlock,
    output wire [1:0]    s_rvalid,
    input  wire [1:0]    s_rready,
    output wire [7:0]    s_rid [2],
    output wire [511:0]  s_rdata [2],
    output wire [1:0]    s_rlast,
    output wire [1:0]    s_rresp [2],


    input  wire          cfg_valid,
    output wire          cfg_ready,
    input  wire          cfg_target,
    input  wire          cfg_enable,
    input  wire          cfg_allow_read,
    input  wire          cfg_allow_write,
    input  wire [31:0]   cfg_window_base,
    input  wire [31:0]   cfg_window_end,
    input  wire [7:0]    cfg_tag,
    output wire          cfg_rsp_valid,
    input  wire          cfg_rsp_ready,
    output wire          cfg_rsp_target,
    output wire [7:0]    cfg_rsp_tag,
    output wire [2:0]    cfg_rsp_status,
    output wire          cfg_busy,
    output wire          coordinator_fault,
    output wire [1:0]    grant_active,
    output wire [1:0]    grant_read,
    output wire [1:0]    grant_write,
    output wire [31:0]   grant_base [2],
    output wire [31:0]   grant_end [2],
    output wire [1:0]    effective_active,
    output wire [1:0]    effective_read,
    output wire [1:0]    effective_write,
    output wire [31:0]   effective_base [2],
    output wire [31:0]   effective_end [2],

    output wire [1:0]    port_cfg_valid,
    output wire [1:0]    port_cfg_ready,
    output wire [1:0]    port_cfg_enable,
    output wire [1:0]    port_cfg_allow_read,
    output wire [1:0]    port_cfg_allow_write,
    output wire [31:0]   port_cfg_base [2],
    output wire [31:0]   port_cfg_end [2],
    output wire [7:0]    port_cfg_tag [2],
    output wire [1:0]    port_rsp_valid,
    output wire [1:0]    port_rsp_ready,
    output wire [7:0]    port_rsp_tag [2],
    output wire [1:0]    port_rsp_status [2],
    output wire [1:0]    p31_cfg_valid,
    output wire [1:0]    p31_cfg_ready,
    output wire [1:0]    p31_rsp_valid,
    output wire [1:0]    p31_rsp_ready,
    output wire [1:0]    port_busy,
    output wire [1:0]    window_open,
    output wire [1:0]    axi_read_pending,
    output wire [1:0]    axi_write_pending,
    output wire [1:0]    axi_protocol_fault,
    output wire [1:0]    window_protocol_fault,
    output wire [1:0]    drain_protocol_fault,
    output wire [1:0]    window_result_valid,
    output wire [1:0]    window_result_op [2],
    output wire [7:0]    window_result_tag [2],
    output wire [2:0]    window_result_status [2],
    output wire [1:0]    window_result_corrected,
    output wire          guard_protocol_fault,

    output wire [1:0]      guard_req_valid,
    output wire [1:0]      guard_req_ready,
    output wire [1:0]      guard_req_op [2],
    output wire [24:0]     guard_req_beat [2],
    output wire [7:0]      guard_req_tag [2],
    output wire [511:0]    guard_req_data [2],
    output wire [63:0]     guard_req_strobe [2],
    output wire [1:0]      guard_rsp_valid,
    output wire [1:0]      guard_rsp_ready,
    output wire [1:0]      guard_rsp_op [2],
    output wire [7:0]      guard_rsp_tag [2],
    output wire [511:0]    guard_rsp_data [2],
    output wire [1:0]      guard_rsp_corrected,
    output wire [1:0]      guard_rsp_error,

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
    wire [1:0][31:0] grant_base_packed, grant_end_packed;
    wire [1:0][47:0] s_awaddr_packed;
    wire [1:0][7:0] s_awid_packed;
    wire [1:0][7:0] s_awlen_packed;
    wire [1:0][2:0] s_awsize_packed;
    wire [1:0][1:0] s_awburst_packed;
    wire [1:0][511:0] s_wdata_packed;
    wire [1:0][63:0] s_wstrb_packed;
    wire [1:0][7:0] s_bid_packed;
    wire [1:0][1:0] s_bresp_packed;
    wire [1:0][47:0] s_araddr_packed;
    wire [1:0][7:0] s_arid_packed;
    wire [1:0][7:0] s_arlen_packed;
    wire [1:0][2:0] s_arsize_packed;
    wire [1:0][1:0] s_arburst_packed;
    wire [1:0][7:0] s_rid_packed;
    wire [1:0][511:0] s_rdata_packed;
    wire [1:0][1:0] s_rresp_packed;
    VX_hbm3e_axi_window_pair_top u_aperture (
        .clk, .reset, .s_awvalid, .s_awready, .s_awlock,
        .s_wvalid, .s_wready, .s_wlast, .s_bvalid, .s_bready,
        .s_arvalid, .s_arready, .s_arlock, .s_rvalid, .s_rready,
        .s_rlast, .cfg_valid, .cfg_ready, .cfg_target, .cfg_enable,
        .cfg_allow_read, .cfg_allow_write, .cfg_window_base, .cfg_window_end, .cfg_tag,
        .cfg_rsp_valid, .cfg_rsp_ready, .cfg_rsp_target, .cfg_rsp_tag, .cfg_rsp_status,
        .cfg_busy, .coordinator_fault, .grant_active, .grant_read, .grant_write,
        .axi_protocol_fault, .window_protocol_fault, .drain_protocol_fault, .guard_protocol_fault, .refresh_overdue,
        .phy_protocol_fault, .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank,
        .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid,
        .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error, .s_awaddr(s_awaddr_packed),
        .s_awid(s_awid_packed), .s_awlen(s_awlen_packed), .s_awsize(s_awsize_packed), .s_awburst(s_awburst_packed), .s_wdata(s_wdata_packed),
        .s_wstrb(s_wstrb_packed), .s_bid(s_bid_packed), .s_bresp(s_bresp_packed), .s_araddr(s_araddr_packed), .s_arid(s_arid_packed),
        .s_arlen(s_arlen_packed), .s_arsize(s_arsize_packed), .s_arburst(s_arburst_packed), .s_rid(s_rid_packed), .s_rdata(s_rdata_packed),
        .s_rresp(s_rresp_packed), .grant_window_base(grant_base_packed), .grant_window_end(grant_end_packed)
    );

    for (genvar p = 0; p < 2; ++p) begin : g_observe
        assign s_awaddr_packed[p] = s_awaddr[p];
        assign s_awid_packed[p] = s_awid[p];
        assign s_awlen_packed[p] = s_awlen[p];
        assign s_awsize_packed[p] = s_awsize[p];
        assign s_awburst_packed[p] = s_awburst[p];
        assign s_wdata_packed[p] = s_wdata[p];
        assign s_wstrb_packed[p] = s_wstrb[p];
        assign s_bid[p] = s_bid_packed[p];
        assign s_bresp[p] = s_bresp_packed[p];
        assign s_araddr_packed[p] = s_araddr[p];
        assign s_arid_packed[p] = s_arid[p];
        assign s_arlen_packed[p] = s_arlen[p];
        assign s_arsize_packed[p] = s_arsize[p];
        assign s_arburst_packed[p] = s_arburst[p];
        assign s_rid[p] = s_rid_packed[p];
        assign s_rdata[p] = s_rdata_packed[p];
        assign s_rresp[p] = s_rresp_packed[p];
        assign grant_base[p] = grant_base_packed[p];
        assign grant_end[p] = grant_end_packed[p];
        assign effective_active[p] = u_aperture.g_port[p].u_drain.u_window.grant_active_q;
        assign effective_read[p] = u_aperture.g_port[p].u_drain.u_window.grant_read_q;
        assign effective_write[p] = u_aperture.g_port[p].u_drain.u_window.grant_write_q;
        assign effective_base[p] = u_aperture.g_port[p].u_drain.u_window.grant_base_q;
        assign effective_end[p] = u_aperture.g_port[p].u_drain.u_window.grant_end_q;
        assign port_cfg_base[p] = u_aperture.u_cfg.port_cfg_window_base[p];
        assign port_cfg_end[p] = u_aperture.u_cfg.port_cfg_window_end[p];
        assign port_cfg_tag[p] = u_aperture.u_cfg.port_cfg_tag[p];
        assign port_rsp_tag[p] = u_aperture.u_cfg.port_cfg_rsp_tag[p];
        assign port_rsp_status[p] = u_aperture.u_cfg.port_cfg_rsp_status[p];
        assign p31_cfg_valid[p] = u_aperture.g_port[p].u_drain.window_cfg_valid;
        assign p31_cfg_ready[p] = u_aperture.g_port[p].u_drain.window_cfg_ready;
        assign p31_rsp_valid[p] = u_aperture.g_port[p].u_drain.window_cfg_rsp_valid;
        assign p31_rsp_ready[p] = u_aperture.g_port[p].u_drain.window_cfg_rsp_ready;
        assign port_busy[p] = u_aperture.g_port[p].u_drain.cfg_busy;
        assign window_open[p] = u_aperture.g_port[p].u_drain.window_open;
        assign axi_read_pending[p] = u_aperture.g_port[p].u_drain.axi_read_pending;
        assign axi_write_pending[p] = u_aperture.g_port[p].u_drain.axi_write_pending;
        assign window_result_valid[p] = u_aperture.g_port[p].u_drain.window_result_valid;
        assign window_result_op[p] = u_aperture.g_port[p].u_drain.window_result_op;
        assign window_result_tag[p] = u_aperture.g_port[p].u_drain.window_result_tag;
        assign window_result_status[p] = u_aperture.g_port[p].u_drain.window_result_status;
        assign window_result_corrected[p] = u_aperture.g_port[p].u_drain.window_result_corrected;
        assign guard_req_valid[p] = u_aperture.u_memory.req_valid[p];
        assign guard_req_ready[p] = u_aperture.u_memory.req_ready[p];
        assign guard_req_op[p] = u_aperture.u_memory.req_op[p];
        assign guard_req_beat[p] = u_aperture.u_memory.req_beat[p];
        assign guard_req_tag[p] = u_aperture.u_memory.req_tag[p];
        assign guard_req_data[p] = u_aperture.u_memory.req_data[p];
        assign guard_req_strobe[p] = u_aperture.u_memory.req_strobe[p];
        assign guard_rsp_valid[p] = u_aperture.u_memory.rsp_valid[p];
        assign guard_rsp_ready[p] = u_aperture.u_memory.rsp_ready[p];
        assign guard_rsp_op[p] = u_aperture.u_memory.rsp_op[p];
        assign guard_rsp_tag[p] = u_aperture.u_memory.rsp_tag[p];
        assign guard_rsp_data[p] = u_aperture.u_memory.rsp_data[p];
        assign guard_rsp_corrected[p] = u_aperture.u_memory.rsp_corrected[p];
        assign guard_rsp_error[p] = u_aperture.u_memory.rsp_error[p];
    end
    assign port_cfg_valid = u_aperture.u_cfg.port_cfg_valid;
    assign port_cfg_ready = u_aperture.u_cfg.port_cfg_ready;
    assign port_cfg_enable = u_aperture.u_cfg.port_cfg_enable;
    assign port_cfg_allow_read = u_aperture.u_cfg.port_cfg_allow_read;
    assign port_cfg_allow_write = u_aperture.u_cfg.port_cfg_allow_write;
    assign port_rsp_valid = u_aperture.u_cfg.port_cfg_rsp_valid;
    assign port_rsp_ready = u_aperture.u_cfg.port_cfg_rsp_ready;
    assign native_req_valid = u_aperture.u_memory.native_req_valid;
    assign native_req_ready = u_aperture.u_memory.native_req_ready;
    assign native_req_write = u_aperture.u_memory.native_req_write;
    assign native_req_beat = u_aperture.u_memory.native_req_beat;
    assign native_req_tag = u_aperture.u_memory.native_req_tag;
    assign native_req_data = u_aperture.u_memory.native_req_data;
    assign native_rsp_valid = u_aperture.u_memory.native_rsp_valid;
    assign native_rsp_ready = u_aperture.u_memory.native_rsp_ready;
    assign native_rsp_write = u_aperture.u_memory.native_rsp_write;
    assign native_rsp_tag = u_aperture.u_memory.native_rsp_tag;
    assign native_rsp_data = u_aperture.u_memory.native_rsp_data;
    assign native_rsp_corrected = u_aperture.u_memory.native_rsp_corrected;
    assign native_rsp_error = u_aperture.u_memory.native_rsp_error;
endmodule
