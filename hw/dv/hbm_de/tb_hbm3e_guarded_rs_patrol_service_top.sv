// SPDX-License-Identifier: Apache-2.0
//
// Two real full-width AXI adapters use the actual mounted RS service.
// Guard, native and patrol observation ports are passive.
module tb_hbm3e_guarded_rs_patrol_service_top (
    input wire clk,
    input wire reset,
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


    output wire [1:0] axi_protocol_fault,
    input  wire         media_format_valid,
    input  wire [1:0]   media_format,
    output wire         media_format_ready,
    output wire [1:0]   storage_format,
    output wire         media_open,
    output wire         media_format_fault,

    input  wire                       patrol_run_valid,
    output wire                       patrol_run_ready,
    input  wire [7:0]        patrol_run_tag,
    input  wire [31:0]                patrol_run_start_addr,
    input  wire [31:0]                patrol_run_end_addr,
    input  wire [25:0]     patrol_run_max_attempts,
    input  wire [31:0]                patrol_run_max_cycles,
    input  wire [15:0]                patrol_run_gap_cycles,
    input  wire                       foreground_busy,

    // The sole trusted controller may pause/resume the active run or stop it.
    // A bad tag/reserved op is consumed and diagnosed, never acted upon.
    input  wire                       patrol_ctrl_valid,
    output wire                       patrol_ctrl_ready,
    input  wire [7:0]        patrol_ctrl_tag,
    input  wire [1:0]                 patrol_ctrl_op,
    output wire                       patrol_busy,
    output wire                       patrol_paused,
    output logic                      patrol_control_fault,
    output wire                       patrol_protocol_fault,

    output wire                       patrol_rsp_valid,
    input  wire                       patrol_rsp_ready,
    output wire [7:0]        patrol_rsp_tag,
    output wire [2:0]                 patrol_rsp_status,
    output wire [31:0]                patrol_rsp_next_addr,
    output wire [25:0]     patrol_rsp_attempted,
    output wire [25:0]     patrol_rsp_clean,
    output wire [25:0]     patrol_rsp_repaired,
    output wire                       patrol_rsp_failed_valid,
    output wire [31:0]                patrol_rsp_failed_addr,
    output wire [2:0]                 patrol_rsp_port_status,
    output wire [31:0]                patrol_rsp_elapsed_cycles,

    output wire [1:0]   fg_req_valid,
    output wire [1:0]   fg_req_ready,
    output wire [1:0]   fg_req_write,
    output wire [1:0]   fg_original_req_op [2],
    output wire [24:0]  fg_req_beat [2],
    output wire [7:0]   fg_req_tag [2],
    output wire [511:0] fg_req_data [2],
    output wire [63:0]  fg_req_strobe [2],
    output wire [1:0]   fg_rsp_valid,
    output wire [1:0]   fg_rsp_ready,
    output wire [1:0]   fg_rsp_write,
    output wire [7:0]   fg_rsp_tag [2],
    output wire [511:0] fg_rsp_data [2],
    output wire [1:0]   fg_rsp_corrected,
    output wire [1:0]   fg_rsp_error,

    output wire [2:0]   guard_req_valid,
    output wire [2:0]   guard_req_ready,
    output wire [1:0]   guard_req_op [3],
    output wire [24:0]  guard_req_beat [3],
    output wire [7:0]   guard_req_tag [3],
    output wire [511:0] guard_req_data [3],
    output wire [63:0]  guard_req_strobe [3],
    output wire [2:0]   guard_rsp_valid,
    output wire [2:0]   guard_rsp_ready,
    output wire [1:0]   guard_rsp_op [3],
    output wire [7:0]   guard_rsp_tag [3],
    output wire [511:0] guard_rsp_data [3],
    output wire [2:0]   guard_rsp_corrected,
    output wire [2:0]   guard_rsp_error,

    output wire         patrol_port_cmd_valid,
    output wire         patrol_port_cmd_ready,
    output wire         patrol_port_rsp_valid,
    output wire         patrol_port_rsp_ready,
    output wire [31:0]  patrol_port_rsp_addr,
    output wire [2:0]   patrol_port_rsp_status,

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
    VX_hbm3e_guarded_rs_patrol_service u_dut (
        .clk, .reset, .media_format_valid, .media_format, .media_format_ready,
        .storage_format, .media_open, .media_format_fault,
        .fg_req_valid, .fg_req_ready, .fg_req_write, .fg_req_beat, .fg_req_tag, .fg_req_data, .fg_req_strobe,
        .fg_rsp_valid, .fg_rsp_ready, .fg_rsp_write, .fg_rsp_tag, .fg_rsp_data, .fg_rsp_corrected, .fg_rsp_error,
        .foreground_busy, .patrol_run_valid, .patrol_run_ready, .patrol_run_tag,
        .patrol_run_start_addr, .patrol_run_end_addr, .patrol_run_max_attempts, .patrol_run_max_cycles,
        .patrol_run_gap_cycles, .patrol_ctrl_valid, .patrol_ctrl_ready, .patrol_ctrl_tag, .patrol_ctrl_op,
        .patrol_busy, .patrol_paused, .patrol_control_fault, .patrol_protocol_fault,
        .patrol_rsp_valid, .patrol_rsp_ready, .patrol_rsp_tag, .patrol_rsp_status, .patrol_rsp_next_addr,
        .patrol_rsp_attempted, .patrol_rsp_clean, .patrol_rsp_repaired, .patrol_rsp_failed_valid,
        .patrol_rsp_failed_addr, .patrol_rsp_port_status, .patrol_rsp_elapsed_cycles,
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write,
        .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault,
        .guard_protocol_fault
    );

    for (genvar p = 0; p < 2; ++p) begin : g_axi
        wire [1:0] req_op;
        assign fg_req_write[p] = req_op == 2'd1;
        assign fg_original_req_op[p] = req_op;
        VX_hbm3e_axi_guarded u_axi (
            .clk, .reset,
            .s_awvalid(s_awvalid[p]), .s_awready(s_awready[p]), .s_awaddr(s_awaddr[p]),
            .s_awid(s_awid[p]), .s_awlen(s_awlen[p]), .s_awsize(s_awsize[p]),
            .s_awburst(s_awburst[p]), .s_awlock(s_awlock[p]),
            .s_wvalid(s_wvalid[p]), .s_wready(s_wready[p]), .s_wdata(s_wdata[p]),
            .s_wstrb(s_wstrb[p]), .s_wlast(s_wlast[p]),
            .s_bvalid(s_bvalid[p]), .s_bready(s_bready[p]), .s_bid(s_bid[p]), .s_bresp(s_bresp[p]),
            .s_arvalid(s_arvalid[p]), .s_arready(s_arready[p]), .s_araddr(s_araddr[p]),
            .s_arid(s_arid[p]), .s_arlen(s_arlen[p]), .s_arsize(s_arsize[p]),
            .s_arburst(s_arburst[p]), .s_arlock(s_arlock[p]),
            .s_rvalid(s_rvalid[p]), .s_rready(s_rready[p]), .s_rid(s_rid[p]), .s_rdata(s_rdata[p]),
            .s_rlast(s_rlast[p]), .s_rresp(s_rresp[p]),
            .guard_req_valid(fg_req_valid[p]), .guard_req_ready(fg_req_ready[p]), .guard_req_op(req_op),
            .guard_req_beat(fg_req_beat[p]), .guard_req_tag(fg_req_tag[p]),
            .guard_req_data(fg_req_data[p]), .guard_req_strobe(fg_req_strobe[p]),
            .guard_rsp_valid(fg_rsp_valid[p]), .guard_rsp_ready(fg_rsp_ready[p]),
            .guard_rsp_op({1'b0, fg_rsp_write[p]}), .guard_rsp_tag(fg_rsp_tag[p]),
            .guard_rsp_data(fg_rsp_data[p]), .guard_rsp_error(fg_rsp_error[p]),
            .axi_protocol_fault(axi_protocol_fault[p])
        );
    end

    assign guard_req_valid = u_dut.guard_req_valid;
    assign guard_req_ready = u_dut.guard_req_ready;
    assign guard_rsp_valid = u_dut.guard_rsp_valid;
    assign guard_rsp_ready = u_dut.guard_rsp_ready;
    assign guard_rsp_corrected = u_dut.guard_rsp_corrected;
    assign guard_rsp_error = u_dut.guard_rsp_error;
    for (genvar p = 0; p < 3; ++p) begin : g_guard_monitor
        assign guard_req_op[p] = u_dut.guard_req_op[p];
        assign guard_req_beat[p] = u_dut.guard_req_beat[p];
        assign guard_req_tag[p] = u_dut.guard_req_tag[p];
        assign guard_req_data[p] = u_dut.guard_req_data[p];
        assign guard_req_strobe[p] = u_dut.guard_req_strobe[p];
        assign guard_rsp_op[p] = u_dut.guard_rsp_op[p];
        assign guard_rsp_tag[p] = u_dut.guard_rsp_tag[p];
        assign guard_rsp_data[p] = u_dut.guard_rsp_data[p];
    end
    assign patrol_port_cmd_valid = u_dut.u_patrol.port_cmd_valid;
    assign patrol_port_cmd_ready = u_dut.u_patrol.port_cmd_ready;
    assign patrol_port_rsp_valid = u_dut.u_patrol.port_rsp_valid;
    assign patrol_port_rsp_ready = u_dut.u_patrol.port_rsp_ready;
    assign patrol_port_rsp_addr = u_dut.u_patrol.port_rsp_addr;
    assign patrol_port_rsp_status = u_dut.u_patrol.port_rsp_status;

    assign native_req_valid = u_dut.u_memory.native_req_valid;
    assign native_req_ready = u_dut.u_memory.native_req_ready;
    assign native_req_write = u_dut.u_memory.native_req_write;
    assign native_req_beat = u_dut.u_memory.native_req_beat;
    assign native_req_tag = u_dut.u_memory.native_req_tag;
    assign native_req_data = u_dut.u_memory.native_req_data;
    assign native_rsp_valid = u_dut.u_memory.native_rsp_valid;
    assign native_rsp_ready = u_dut.u_memory.native_rsp_ready;
    assign native_rsp_write = u_dut.u_memory.native_rsp_write;
    assign native_rsp_tag = u_dut.u_memory.native_rsp_tag;
    assign native_rsp_data = u_dut.u_memory.native_rsp_data;
    assign native_rsp_corrected = u_dut.u_memory.native_rsp_corrected;
    assign native_rsp_error = u_dut.u_memory.native_rsp_error;
endmodule
