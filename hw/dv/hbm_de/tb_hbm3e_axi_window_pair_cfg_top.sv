// SPDX-License-Identifier: Apache-2.0
//
// The pair coordinator controls two unchanged full AXI window drains.
// Both reach one actual shared beat guard and its native/PHY pins.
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
    wire [1:0][31:0] cfg_base_packed, cfg_end_packed, grant_base_packed, grant_end_packed;
    wire [1:0][7:0] cfg_tag_packed, rsp_tag_packed;
    wire [1:0][1:0] rsp_status_packed;

    VX_hbm3e_axi_window_pair_cfg u_cfg (
        .clk, .reset, .cfg_valid, .cfg_ready, .cfg_target, .cfg_enable, .cfg_allow_read,
        .cfg_allow_write, .cfg_window_base, .cfg_window_end, .cfg_tag,
        .cfg_rsp_valid, .cfg_rsp_ready, .cfg_rsp_target, .cfg_rsp_tag, .cfg_rsp_status,
        .port_cfg_valid, .port_cfg_ready, .port_cfg_enable, .port_cfg_allow_read, .port_cfg_allow_write,
        .port_cfg_window_base(cfg_base_packed), .port_cfg_window_end(cfg_end_packed), .port_cfg_tag(cfg_tag_packed),
        .port_cfg_rsp_valid(port_rsp_valid), .port_cfg_rsp_ready(port_rsp_ready),
        .port_cfg_rsp_tag(rsp_tag_packed), .port_cfg_rsp_status(rsp_status_packed),
        .cfg_busy, .grant_active, .grant_read, .grant_write,
        .grant_window_base(grant_base_packed), .grant_window_end(grant_end_packed),
        .protocol_fault(coordinator_fault)
    );

    for (genvar i = 0; i < 2; ++i) begin : g_port
        VX_hbm3e_axi_guarded_window_drain u_drain (
            .clk, .reset,
            .s_awvalid(s_awvalid[i]), .s_awready(s_awready[i]), .s_awaddr(s_awaddr[i]),
            .s_awid(s_awid[i]), .s_awlen(s_awlen[i]), .s_awsize(s_awsize[i]),
            .s_awburst(s_awburst[i]), .s_awlock(s_awlock[i]),
            .s_wvalid(s_wvalid[i]), .s_wready(s_wready[i]), .s_wdata(s_wdata[i]),
            .s_wstrb(s_wstrb[i]), .s_wlast(s_wlast[i]),
            .s_bvalid(s_bvalid[i]), .s_bready(s_bready[i]), .s_bid(s_bid[i]), .s_bresp(s_bresp[i]),
            .s_arvalid(s_arvalid[i]), .s_arready(s_arready[i]), .s_araddr(s_araddr[i]),
            .s_arid(s_arid[i]), .s_arlen(s_arlen[i]), .s_arsize(s_arsize[i]),
            .s_arburst(s_arburst[i]), .s_arlock(s_arlock[i]),
            .s_rvalid(s_rvalid[i]), .s_rready(s_rready[i]), .s_rid(s_rid[i]),
            .s_rdata(s_rdata[i]), .s_rlast(s_rlast[i]), .s_rresp(s_rresp[i]),
            .cfg_valid(port_cfg_valid[i]), .cfg_ready(port_cfg_ready[i]), .cfg_enable(port_cfg_enable[i]),
            .cfg_allow_read(port_cfg_allow_read[i]), .cfg_allow_write(port_cfg_allow_write[i]),
            .cfg_window_base(cfg_base_packed[i]), .cfg_window_end(cfg_end_packed[i]), .cfg_tag(cfg_tag_packed[i]),
            .cfg_rsp_valid(port_rsp_valid[i]), .cfg_rsp_ready(port_rsp_ready[i]),
            .cfg_rsp_tag(rsp_tag_packed[i]), .cfg_rsp_status(rsp_status_packed[i]),
            .window_open(window_open[i]), .cfg_busy(port_busy[i]),
            .axi_write_pending(axi_write_pending[i]), .axi_read_pending(axi_read_pending[i]),
            .axi_protocol_fault(axi_protocol_fault[i]), .window_protocol_fault(window_protocol_fault[i]),
            .drain_protocol_fault(drain_protocol_fault[i]),
            .window_result_valid(window_result_valid[i]), .window_result_op(window_result_op[i]),
            .window_result_tag(window_result_tag[i]), .window_result_status(window_result_status[i]),
            .window_result_corrected(window_result_corrected[i]),
            .guard_req_valid(guard_req_valid[i]), .guard_req_ready(guard_req_ready[i]),
            .guard_req_op(guard_req_op[i]), .guard_req_beat(guard_req_beat[i]), .guard_req_tag(guard_req_tag[i]),
            .guard_req_data(guard_req_data[i]), .guard_req_strobe(guard_req_strobe[i]),
            .guard_rsp_valid(guard_rsp_valid[i]), .guard_rsp_ready(guard_rsp_ready[i]),
            .guard_rsp_op(guard_rsp_op[i]), .guard_rsp_tag(guard_rsp_tag[i]), .guard_rsp_data(guard_rsp_data[i]),
            .guard_rsp_corrected(guard_rsp_corrected[i]), .guard_rsp_error(guard_rsp_error[i])
        );
        // Direct observation of each actual P42 grant, not a second control path.
        assign grant_base[i] = grant_base_packed[i];
        assign grant_end[i] = grant_end_packed[i];
        assign effective_active[i] = u_drain.u_window.grant_active_q;
        assign effective_read[i] = u_drain.u_window.grant_read_q;
        assign effective_write[i] = u_drain.u_window.grant_write_q;
        assign effective_base[i] = u_drain.u_window.grant_base_q;
        assign effective_end[i] = u_drain.u_window.grant_end_q;
        assign port_cfg_base[i] = cfg_base_packed[i];
        assign port_cfg_end[i] = cfg_end_packed[i];
        assign port_cfg_tag[i] = cfg_tag_packed[i];
        assign port_rsp_tag[i] = rsp_tag_packed[i];
        assign port_rsp_status[i] = rsp_status_packed[i];
        assign p31_cfg_valid[i] = u_drain.window_cfg_valid;
        assign p31_cfg_ready[i] = u_drain.window_cfg_ready;
        assign p31_rsp_valid[i] = u_drain.window_cfg_rsp_valid;
        assign p31_rsp_ready[i] = u_drain.window_cfg_rsp_ready;
    end

    VX_hbm3e_guarded_top #(.CLIENTS(2), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8)) u_memory (
        .clk, .reset,
        .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_req_op),
        .req_beat(guard_req_beat), .req_tag(guard_req_tag), .req_data(guard_req_data), .req_strobe(guard_req_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready), .rsp_op(guard_rsp_op),
        .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data),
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
