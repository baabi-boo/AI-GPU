// SPDX-License-Identifier: Apache-2.0
//
// The real bounded patrol/P34, an ordinary whole-beat AXI peer, and
// one actual shared guard/native SECDED path. Only the PHY is modeled.
module tb_hbm3e_guarded_scrub_patrol_top (
    input wire clk,
    input wire reset,
    input wire run_valid,
    output wire run_ready,
    input wire [7:0] run_tag,
    input wire [31:0] run_start_addr,
    input wire [31:0] run_end_addr,
    input wire [25:0] run_max_attempts,
    input wire [31:0] run_max_cycles,
    input wire [15:0] run_gap_cycles,
    input wire foreground_busy,
    input wire ctrl_valid,
    output wire ctrl_ready,
    input wire [7:0] ctrl_tag,
    input wire [1:0] ctrl_op,
    output wire busy,
    output wire paused,
    output wire control_fault,
    output wire protocol_fault,
    output wire rsp_valid,
    input wire rsp_ready,
    output wire [7:0] rsp_tag,
    output wire [2:0] rsp_status,
    output wire [31:0] rsp_next_addr,
    output wire [25:0] rsp_attempted,
    output wire [25:0] rsp_clean,
    output wire [25:0] rsp_repaired,
    output wire rsp_failed_valid,
    output wire [31:0] rsp_failed_addr,
    output wire [2:0] rsp_port_status,
    output wire [31:0] rsp_elapsed_cycles,

    output wire reserve_fire,
    output wire port_permit_valid,
    output wire port_permit_ready,
    output wire port_permit_enable,
    output wire [24:0] port_permit_beat,
    output wire permit_live,
    output wire permit_fire,
    output wire revoke_fire,
    output wire port_cmd_valid,
    output wire port_cmd_ready,
    output wire [31:0] port_cmd_addr,
    output wire cmd_fire,
    output wire port_rsp_valid,
    output wire port_rsp_ready,
    output wire [2:0] port_rsp_status,
    output wire [31:0] port_rsp_addr,
    output wire port_rsp_fire,
    output wire [15:0] gap_left,
    output wire [31:0] elapsed_cycles,

    input wire arvalid,
    output wire arready,
    input wire [47:0] araddr,
    input wire [7:0] arid,
    output wire rvalid,
    input wire rready,
    output wire [7:0] rid,
    output wire [511:0] rdata,
    output wire rlast,
    output wire [1:0] rresp,
    output wire axi_protocol_fault,
    output wire bvalid,

    output wire guard_protocol_fault,
    output wire [1:0] guard_req_valid,
    output wire [1:0] guard_req_ready,
    output wire [1:0] guard_req_op [2],
    output wire [24:0] guard_req_beat [2],
    output wire [7:0] guard_req_tag [2],
    output wire [511:0] guard_req_data [2],
    output wire [63:0] guard_req_strobe [2],
    output wire [1:0] guard_rsp_valid,
    output wire [1:0] guard_rsp_ready,
    output wire [1:0] guard_rsp_op [2],
    output wire [7:0] guard_rsp_tag [2],
    output wire [511:0] guard_rsp_data [2],
    output wire [1:0] guard_rsp_corrected,
    output wire [1:0] guard_rsp_error,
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
    VX_hbm3e_guarded_scrub_patrol u_patrol (
        .clk, .reset, .run_valid, .run_ready, .run_tag, .run_start_addr, .run_end_addr,
        .run_max_attempts, .run_max_cycles, .run_gap_cycles, .foreground_busy,
        .ctrl_valid, .ctrl_ready, .ctrl_tag, .ctrl_op, .busy, .paused, .control_fault, .protocol_fault,
        .rsp_valid, .rsp_ready, .rsp_tag, .rsp_status, .rsp_next_addr, .rsp_attempted,
        .rsp_clean, .rsp_repaired, .rsp_failed_valid, .rsp_failed_addr, .rsp_port_status, .rsp_elapsed_cycles,
        .guard_req_valid(guard_req_valid[0]), .guard_req_ready(guard_req_ready[0]),
        .guard_req_op(guard_req_op[0]), .guard_req_beat(guard_req_beat[0]), .guard_req_tag(guard_req_tag[0]),
        .guard_req_data(guard_req_data[0]), .guard_req_strobe(guard_req_strobe[0]),
        .guard_rsp_valid(guard_rsp_valid[0]), .guard_rsp_ready(guard_rsp_ready[0]),
        .guard_rsp_op(guard_rsp_op[0]), .guard_rsp_tag(guard_rsp_tag[0]), .guard_rsp_data(guard_rsp_data[0]),
        .guard_rsp_corrected(guard_rsp_corrected[0]), .guard_rsp_error(guard_rsp_error[0])
    );

    // Observe actual child-port events independently of patrol telemetry.
    assign reserve_fire = u_patrol.reserve_fire;
    assign port_permit_valid = u_patrol.port_permit_valid;
    assign port_permit_ready = u_patrol.port_permit_ready;
    assign port_permit_enable = u_patrol.port_permit_enable;
    assign port_permit_beat = u_patrol.u_scrub_port.permit_beat;
    assign permit_live = u_patrol.u_scrub_port.permit_live_q;
    assign permit_fire = u_patrol.permit_fire;
    assign revoke_fire = u_patrol.revoke_fire;
    assign port_cmd_valid = u_patrol.port_cmd_valid;
    assign port_cmd_ready = u_patrol.port_cmd_ready;
    assign port_cmd_addr = u_patrol.u_scrub_port.cmd_addr;
    assign cmd_fire = u_patrol.cmd_fire;
    assign port_rsp_valid = u_patrol.port_rsp_valid;
    assign port_rsp_ready = u_patrol.port_rsp_ready;
    assign port_rsp_status = u_patrol.port_rsp_status;
    assign port_rsp_addr = u_patrol.u_scrub_port.rsp_addr;
    assign port_rsp_fire = u_patrol.port_rsp_fire;
    assign gap_left = u_patrol.gap_left_q;
    assign elapsed_cycles = u_patrol.elapsed_cycles_q;

    wire unused_awready, unused_wready;
    wire [7:0] unused_bid;
    wire [1:0] unused_bresp;
    VX_hbm3e_axi_guarded u_axi (
        .clk, .reset,
        .s_awvalid(1'b0), .s_awready(unused_awready), .s_awaddr(48'd0), .s_awid(8'd0),
        .s_awlen(8'd0), .s_awsize(3'd6), .s_awburst(2'b01), .s_awlock(1'b0),
        .s_wvalid(1'b0), .s_wready(unused_wready), .s_wdata(512'd0), .s_wstrb(64'd0), .s_wlast(1'b0),
        .s_bvalid(bvalid), .s_bready(1'b1), .s_bid(unused_bid), .s_bresp(unused_bresp),
        .s_arvalid(arvalid), .s_arready(arready), .s_araddr(araddr), .s_arid(arid),
        .s_arlen(8'd0), .s_arsize(3'd6), .s_arburst(2'b01), .s_arlock(1'b0),
        .s_rvalid(rvalid), .s_rready(rready), .s_rid(rid), .s_rdata(rdata),
        .s_rlast(rlast), .s_rresp(rresp), .axi_protocol_fault,
        .guard_req_valid(guard_req_valid[1]), .guard_req_ready(guard_req_ready[1]),
        .guard_req_op(guard_req_op[1]), .guard_req_beat(guard_req_beat[1]), .guard_req_tag(guard_req_tag[1]),
        .guard_req_data(guard_req_data[1]), .guard_req_strobe(guard_req_strobe[1]),
        .guard_rsp_valid(guard_rsp_valid[1]), .guard_rsp_ready(guard_rsp_ready[1]),
        .guard_rsp_op(guard_rsp_op[1]), .guard_rsp_tag(guard_rsp_tag[1]), .guard_rsp_data(guard_rsp_data[1]),
        .guard_rsp_error(guard_rsp_error[1])
    );

    VX_hbm3e_guarded_top #(.CLIENTS(2), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8)) u_memory (
        .clk, .reset,
        .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_req_op),
        .req_beat(guard_req_beat), .req_tag(guard_req_tag), .req_data(guard_req_data), .req_strobe(guard_req_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready), .rsp_op(guard_rsp_op),
        .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data), .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error),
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
