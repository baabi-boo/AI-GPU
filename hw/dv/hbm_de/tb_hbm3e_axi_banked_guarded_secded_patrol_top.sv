// SPDX-License-Identifier: Apache-2.0
// Passive exact-source harness for the integrated AXI and patrol path.
module tb_hbm3e_axi_banked_guarded_secded_patrol_top (
    input wire clk,
    input wire reset,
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

    // Lane-local byte interval, with independent run, control and receipt.
    // Identical run tags on different lanes are separate owners.
    input  wire [3:0]                       foreground_busy_hint,
    input  wire [3:0]                       patrol_run_valid,
    output wire [3:0]                       patrol_run_ready,
    input  wire [7:0]                       patrol_run_tag [4],
    input  wire [31:0]                      patrol_run_start_addr [4],
    input  wire [31:0]                      patrol_run_end_addr [4],
    input  wire [24:0]                      patrol_run_max_attempts [4],
    input  wire [31:0]                      patrol_run_max_cycles [4],
    input  wire [15:0]                      patrol_run_gap_cycles [4],
    input  wire [3:0]                       patrol_ctrl_valid,
    output wire [3:0]                       patrol_ctrl_ready,
    input  wire [7:0]                       patrol_ctrl_tag [4],
    input  wire [1:0]                       patrol_ctrl_op [4],
    output wire [3:0]                       patrol_busy,
    output wire [3:0]                       patrol_paused,
    output wire [3:0]                       patrol_control_fault,
    output wire [3:0]                       patrol_protocol_fault,
    output wire [3:0]                       patrol_rsp_valid,
    input  wire [3:0]                       patrol_rsp_ready,
    output wire [7:0]                       patrol_rsp_tag [4],
    output wire [2:0]                       patrol_rsp_status [4],
    output wire [31:0]                      patrol_rsp_next_addr [4],
    output wire [24:0]                      patrol_rsp_attempted [4],
    output wire [24:0]                      patrol_rsp_clean [4],
    output wire [24:0]                      patrol_rsp_repaired [4],
    output wire [3:0]                       patrol_rsp_failed_valid,
    output wire [31:0]                      patrol_rsp_failed_addr [4],
    output wire [2:0]                       patrol_rsp_port_status [4],
    output wire [31:0]                      patrol_rsp_elapsed_cycles [4],

    // Unchanged native PHY ABI. Tokens and timing are independent per lane.
    output wire [3:0]                       phy_cmd_valid,
    input  wire [3:0]                       phy_cmd_ready,
    output wire [2:0]                       phy_cmd_op [4],
    output wire [2:0]                       phy_cmd_bank [4],
    output wire [14:0]                      phy_cmd_row [4],
    output wire [5:0]                       phy_cmd_col [4],
    output wire [3:0]            phy_cmd_token [4],
    output wire [575:0]                     phy_cmd_wcode [4],
    input  wire [3:0]                       phy_cpl_valid,
    output wire [3:0]                       phy_cpl_ready,
    input  wire [3:0]            phy_cpl_token [4],
    input  wire [575:0]                     phy_cpl_rcode [4],
    input  wire [3:0]                       phy_cpl_error,
    output wire [3:0]                       refresh_overdue,
    output wire [3:0]                       phy_protocol_fault,
    output wire                             guard_protocol_fault,
    output wire [3:0]                       lane_guard_protocol_fault,
    output wire [5:0]           router_protocol_fault,
    output wire axi_write_protocol_fault,
    output wire axi_read_protocol_fault,
    output wire axi_read_drained,
    output wire axi_read_corrected_pulse,
    // Passive projections: observe actual adapters, router-to-guard
    // admission, and guard-to-controller interfaces. Never drive them.
    output wire [1:0] bridge_req_valid, bridge_req_fire, bridge_rsp_fire,
    output wire [1:0] bridge_req_op [2], bridge_rsp_op [2],
    output wire [25:0] bridge_req_beat [2],
    output wire [7:0] bridge_req_tag [2], bridge_rsp_tag [2],
    output wire [511:0] bridge_req_data [2], bridge_rsp_data [2],
    output wire [63:0] bridge_req_strobe [2],
    output wire [1:0] bridge_rsp_error, bridge_rsp_corrected,

    output wire [5:0] lane_guard_fire [4],
    output wire [1:0] lane_guard_op [4][6],
    output wire [23:0] lane_guard_beat [4][6],
    output wire [7:0] lane_guard_tag [4][6],
    output wire [3:0] lane_native_req_valid, lane_native_req_ready, lane_native_req_write,
    output wire [23:0] lane_native_req_beat [4],
    output wire [7:0] lane_native_req_tag [4], lane_native_rsp_tag [4],
    output wire [511:0] lane_native_req_data [4], lane_native_rsp_data [4],
    output wire [3:0] lane_native_rsp_valid, lane_native_rsp_ready, lane_native_rsp_write,
    output wire [3:0] lane_native_rsp_corrected, lane_native_rsp_error,
    output wire patrol_guard_return,
    output wire [1:0] patrol_guard_op,
    output wire [7:0] patrol_guard_tag,
    output wire patrol_guard_zero, patrol_guard_corrected, patrol_guard_error
);
    VX_hbm3e_axi_banked_guarded_secded_patrol_top #(.CHANNEL_SLOTS(1), .PHY_GENERATION_BITS(3)) u_dut (
        .clk, .reset, .s_awvalid, .s_awready,
        .s_awaddr, .s_awid, .s_awlen, .s_awsize,
        .s_awburst, .s_awlock, .s_wvalid, .s_wready,
        .s_wdata, .s_wstrb, .s_wlast, .s_bvalid,
        .s_bready, .s_bid, .s_bresp, .s_arvalid,
        .s_arready, .s_araddr, .s_arid, .s_arlen,
        .s_arsize, .s_arburst, .s_arlock, .s_rvalid,
        .s_rready, .s_rid, .s_rdata, .s_rlast,
        .s_rresp, .foreground_busy_hint, .patrol_run_valid, .patrol_run_ready,
        .patrol_run_tag, .patrol_run_start_addr, .patrol_run_end_addr, .patrol_run_max_attempts,
        .patrol_run_max_cycles, .patrol_run_gap_cycles, .patrol_ctrl_valid, .patrol_ctrl_ready,
        .patrol_ctrl_tag, .patrol_ctrl_op, .patrol_busy, .patrol_paused,
        .patrol_control_fault, .patrol_protocol_fault, .patrol_rsp_valid, .patrol_rsp_ready,
        .patrol_rsp_tag, .patrol_rsp_status, .patrol_rsp_next_addr, .patrol_rsp_attempted,
        .patrol_rsp_clean, .patrol_rsp_repaired, .patrol_rsp_failed_valid, .patrol_rsp_failed_addr,
        .patrol_rsp_port_status, .patrol_rsp_elapsed_cycles, .phy_cmd_valid, .phy_cmd_ready,
        .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready,
        .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue,
        .phy_protocol_fault, .guard_protocol_fault, .lane_guard_protocol_fault, .router_protocol_fault,
        .axi_write_protocol_fault, .axi_read_protocol_fault, .axi_read_drained, .axi_read_corrected_pulse
    );

    assign bridge_req_valid = u_dut.req_valid;
    assign bridge_req_fire = u_dut.req_valid & u_dut.req_ready;
    assign bridge_rsp_fire = u_dut.rsp_valid & u_dut.rsp_ready;
    assign bridge_rsp_error = u_dut.rsp_error;
    assign bridge_rsp_corrected = u_dut.rsp_corrected;
    for (genvar c = 0; c < 2; ++c) begin : g_bridge
        assign bridge_req_op[c] = u_dut.req_op[c];
        assign bridge_req_beat[c] = u_dut.req_beat[c];
        assign bridge_req_tag[c] = u_dut.req_tag[c];
        assign bridge_req_data[c] = u_dut.req_data[c];
        assign bridge_req_strobe[c] = u_dut.req_strobe[c];
        assign bridge_rsp_op[c] = u_dut.rsp_op[c];
        assign bridge_rsp_tag[c] = u_dut.rsp_tag[c];
        assign bridge_rsp_data[c] = u_dut.rsp_data[c];
    end

    assign patrol_guard_return = u_dut.u_memory.guard_rsp_valid[2] && u_dut.u_memory.guard_rsp_ready[2];
    assign patrol_guard_op = u_dut.u_memory.guard_rsp_op[2];
    assign patrol_guard_tag = u_dut.u_memory.guard_rsp_tag[2];
    assign patrol_guard_zero = u_dut.u_memory.guard_rsp_data[2] == '0;
    assign patrol_guard_corrected = u_dut.u_memory.guard_rsp_corrected[2];
    assign patrol_guard_error = u_dut.u_memory.guard_rsp_error[2];

    for (genvar l = 0; l < 4; ++l) begin : g_lane
        assign lane_guard_fire[l] = u_dut.u_memory.u_banked.lane_req_valid[l]
                                   & u_dut.u_memory.u_banked.lane_req_ready[l];
        for (genvar c = 0; c < 6; ++c) begin : g_guard
            assign lane_guard_op[l][c] = u_dut.u_memory.u_banked.lane_req_op[l][c];
            assign lane_guard_beat[l][c] = u_dut.u_memory.u_banked.lane_req_beat[l][c];
            assign lane_guard_tag[l][c] = u_dut.u_memory.u_banked.lane_req_tag[l][c];
        end
        assign lane_native_req_valid[l] = u_dut.u_memory.u_banked.g_lane[l].u_guarded.native_req_valid;
        assign lane_native_req_ready[l] = u_dut.u_memory.u_banked.g_lane[l].u_guarded.native_req_ready;
        assign lane_native_req_write[l] = u_dut.u_memory.u_banked.g_lane[l].u_guarded.native_req_write;
        assign lane_native_req_beat[l] = u_dut.u_memory.u_banked.g_lane[l].u_guarded.native_req_beat;
        assign lane_native_req_tag[l] = u_dut.u_memory.u_banked.g_lane[l].u_guarded.native_req_tag;
        assign lane_native_req_data[l] = u_dut.u_memory.u_banked.g_lane[l].u_guarded.native_req_data;
        assign lane_native_rsp_valid[l] = u_dut.u_memory.u_banked.g_lane[l].u_guarded.native_rsp_valid;
        assign lane_native_rsp_ready[l] = u_dut.u_memory.u_banked.g_lane[l].u_guarded.native_rsp_ready;
        assign lane_native_rsp_write[l] = u_dut.u_memory.u_banked.g_lane[l].u_guarded.native_rsp_write;
        assign lane_native_rsp_tag[l] = u_dut.u_memory.u_banked.g_lane[l].u_guarded.native_rsp_tag;
        assign lane_native_rsp_data[l] = u_dut.u_memory.u_banked.g_lane[l].u_guarded.native_rsp_data;
        assign lane_native_rsp_corrected[l] = u_dut.u_memory.u_banked.g_lane[l].u_guarded.native_rsp_corrected;
        assign lane_native_rsp_error[l] = u_dut.u_memory.u_banked.g_lane[l].u_guarded.native_rsp_error;
    end
endmodule
