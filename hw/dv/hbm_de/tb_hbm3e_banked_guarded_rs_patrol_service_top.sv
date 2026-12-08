// SPDX-License-Identifier: Apache-2.0
//
// Public mount, foreground, controls and codeword PHY are driven. All
// child/guard/native outputs below are passive witnesses of the real RTL.
module tb_hbm3e_banked_guarded_rs_patrol_service_top #(
    localparam integer FOREGROUND_CLIENTS = 2,
    localparam integer ALL_CLIENTS = FOREGROUND_CLIENTS + 4
) (
    input  wire                             clk,
    input  wire                             reset,

    input  wire                             media_format_valid,
    output wire                             media_format_ready,
    input  wire [1:0]                       media_format,
    output wire [1:0]                       storage_format,
    output wire                             media_open,
    output wire                             media_format_fault,

    // Trusted ordinary addresses are full 26-bit normalized physical beats.
    // Ordinary clients cannot select SCRUB. Zero-mask writes remain no-ops.
    input  wire [FOREGROUND_CLIENTS-1:0]    fg_req_valid,
    output wire [FOREGROUND_CLIENTS-1:0]    fg_req_ready,
    input  wire [FOREGROUND_CLIENTS-1:0]    fg_req_write,
    input  wire [25:0]                      fg_req_beat [FOREGROUND_CLIENTS],
    input  wire [7:0]                       fg_req_tag [FOREGROUND_CLIENTS],
    input  wire [511:0]                     fg_req_data [FOREGROUND_CLIENTS],
    input  wire [63:0]                      fg_req_strobe [FOREGROUND_CLIENTS],
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_valid,
    input  wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_ready,
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_write,
    output wire [7:0]                       fg_rsp_tag [FOREGROUND_CLIENTS],
    output wire [511:0]                     fg_rsp_data [FOREGROUND_CLIENTS],
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_corrected,
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_error,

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
    // P35 reports a generic media error, not a codec/transport root cause.
    output wire [2:0]                       patrol_rsp_port_status [4],
    output wire [31:0]                      patrol_rsp_elapsed_cycles [4],

    // P81 codeword PHY ABI. Each completion echoes a lane-local 8-bit
    // token and direction. Equal tokens on different lanes share no debt.
    output wire [3:0]                       phy_cmd_valid,
    input  wire [3:0]                       phy_cmd_ready,
    output wire [2:0]                       phy_cmd_op [4],
    output wire [2:0]                       phy_cmd_bank [4],
    output wire [14:0]                      phy_cmd_row [4],
    output wire [5:0]                       phy_cmd_col [4],
    output wire [7:0]                       phy_cmd_token [4],
    output wire [575:0]                     phy_cmd_wcode [4],
    input  wire [3:0]                       phy_cpl_valid,
    output wire [3:0]                       phy_cpl_ready,
    input  wire [3:0]                       phy_cpl_write,
    input  wire [7:0]                       phy_cpl_token [4],
    input  wire [575:0]                     phy_cpl_rcode [4],
    input  wire [3:0]                       phy_cpl_error,
    output wire [3:0]                       refresh_overdue,
    output wire [3:0]                       phy_protocol_fault,
    output wire                             guard_protocol_fault,
    output wire [3:0]                       lane_guard_protocol_fault,
    output wire [ALL_CLIENTS-1:0]           router_protocol_fault,

    output wire [3:0]                       observed_foreground_busy,
    output wire [3:0]                       observed_reserve_fire,
    output wire [3:0]                       observed_run_fire,
    output wire [3:0]                       observed_ctrl_fire,
    output wire [3:0]                       scrub_req_valid,
    output wire [3:0]                       scrub_req_ready,
    output wire [1:0]                       scrub_req_op [4],
    output wire [25:0]                      scrub_req_beat [4],
    output wire [7:0]                       scrub_req_tag [4],
    output wire [3:0]                       scrub_req_zero,
    output wire [3:0]                       scrub_rsp_valid,
    output wire [3:0]                       scrub_rsp_ready,
    output wire [1:0]                       scrub_rsp_op [4],
    output wire [7:0]                       scrub_rsp_tag [4],
    output wire [3:0]                       scrub_rsp_zero,
    output wire [3:0]                       scrub_rsp_error,
    output wire [3:0]                       scrub_rsp_corrected,

    output wire [ALL_CLIENTS-1:0]           lane_req_valid [4],
    output wire [ALL_CLIENTS-1:0]           lane_req_ready [4],
    output wire [1:0]                       lane_req_op [4][ALL_CLIENTS],
    output wire [23:0]                      lane_req_local [4][ALL_CLIENTS],
    output wire [7:0]                       lane_req_tag [4][ALL_CLIENTS],

    output wire [3:0]                       native_req_valid,
    output wire [3:0]                       native_req_ready,
    output wire [3:0]                       native_req_write,
    output wire [23:0]                      native_req_beat [4],
    output wire [7:0]                       native_req_tag [4],
    output wire [511:0]                     native_req_data [4],
    output wire [3:0]                       native_rsp_valid,
    output wire [3:0]                       native_rsp_ready,
    output wire [3:0]                       native_rsp_write,
    output wire [7:0]                       native_rsp_tag [4],
    output wire [511:0]                     native_rsp_data [4],
    output wire [3:0]                       native_rsp_corrected,
    output wire [3:0]                       native_rsp_error
);
    VX_hbm3e_banked_guarded_rs_patrol_service #(
        .FOREGROUND_CLIENTS(FOREGROUND_CLIENTS), .GUARD_DEPTH(4)
    ) u_dut (
        .clk, .reset, .media_format_valid, .media_format_ready,
        .media_format, .storage_format, .media_open, .media_format_fault,
        .fg_req_valid, .fg_req_ready, .fg_req_write, .fg_req_beat,
        .fg_req_tag, .fg_req_data, .fg_req_strobe, .fg_rsp_valid,
        .fg_rsp_ready, .fg_rsp_write, .fg_rsp_tag, .fg_rsp_data,
        .fg_rsp_corrected, .fg_rsp_error, .foreground_busy_hint, .patrol_run_valid,
        .patrol_run_ready, .patrol_run_tag, .patrol_run_start_addr, .patrol_run_end_addr,
        .patrol_run_max_attempts, .patrol_run_max_cycles, .patrol_run_gap_cycles, .patrol_ctrl_valid,
        .patrol_ctrl_ready, .patrol_ctrl_tag, .patrol_ctrl_op, .patrol_busy,
        .patrol_paused, .patrol_control_fault, .patrol_protocol_fault, .patrol_rsp_valid,
        .patrol_rsp_ready, .patrol_rsp_tag, .patrol_rsp_status, .patrol_rsp_next_addr,
        .patrol_rsp_attempted, .patrol_rsp_clean, .patrol_rsp_repaired, .patrol_rsp_failed_valid,
        .patrol_rsp_failed_addr, .patrol_rsp_port_status, .patrol_rsp_elapsed_cycles, .phy_cmd_valid,
        .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row,
        .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid,
        .phy_cpl_ready, .phy_cpl_write, .phy_cpl_token, .phy_cpl_rcode,
        .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault,
        .lane_guard_protocol_fault, .router_protocol_fault
    );

    assign observed_foreground_busy = u_dut.patrol_foreground_busy;
    for (genvar l = 0; l < 4; ++l) begin : g_observe
        localparam integer C = FOREGROUND_CLIENTS + l;
        assign observed_reserve_fire[l] = u_dut.g_patrol[l].u_patrol.reserve_fire;
        assign observed_run_fire[l] = u_dut.g_patrol[l].u_patrol.run_fire;
        assign observed_ctrl_fire[l] = u_dut.g_patrol[l].u_patrol.ctrl_fire;
        assign scrub_req_valid[l] = u_dut.guard_req_valid[C];
        assign scrub_req_ready[l] = u_dut.guard_req_ready[C];
        assign scrub_req_op[l] = u_dut.guard_req_op[C];
        assign scrub_req_beat[l] = u_dut.guard_req_beat[C];
        assign scrub_req_tag[l] = u_dut.guard_req_tag[C];
        assign scrub_req_zero[l] = u_dut.guard_req_data[C] == '0 && u_dut.guard_req_strobe[C] == '0;
        assign scrub_rsp_valid[l] = u_dut.guard_rsp_valid[C];
        assign scrub_rsp_ready[l] = u_dut.guard_rsp_ready[C];
        assign scrub_rsp_op[l] = u_dut.guard_rsp_op[C];
        assign scrub_rsp_tag[l] = u_dut.guard_rsp_tag[C];
        assign scrub_rsp_zero[l] = u_dut.guard_rsp_data[C] == '0;
        assign scrub_rsp_error[l] = u_dut.guard_rsp_error[C];
        assign scrub_rsp_corrected[l] = u_dut.guard_rsp_corrected[C];

        assign lane_req_valid[l] = u_dut.u_banked.lane_req_valid[l];
        assign lane_req_ready[l] = u_dut.u_banked.lane_req_ready[l];
        for (genvar c = 0; c < ALL_CLIENTS; ++c) begin : g_client
            assign lane_req_op[l][c] = u_dut.u_banked.lane_req_op[l][c];
            assign lane_req_local[l][c] = u_dut.u_banked.lane_req_beat[l][c];
            assign lane_req_tag[l][c] = u_dut.u_banked.lane_req_tag[l][c];
        end
        assign native_req_valid[l] = u_dut.u_banked.g_lane[l].native_req_valid;
        assign native_req_ready[l] = u_dut.u_banked.g_lane[l].native_req_ready;
        assign native_req_write[l] = u_dut.u_banked.g_lane[l].native_req_write;
        assign native_req_beat[l] = u_dut.u_banked.g_lane[l].native_req_beat;
        assign native_req_tag[l] = u_dut.u_banked.g_lane[l].native_req_tag;
        assign native_req_data[l] = u_dut.u_banked.g_lane[l].native_req_data;
        assign native_rsp_valid[l] = u_dut.u_banked.g_lane[l].native_rsp_valid;
        assign native_rsp_ready[l] = u_dut.u_banked.g_lane[l].native_rsp_ready;
        assign native_rsp_write[l] = u_dut.u_banked.g_lane[l].native_rsp_write;
        assign native_rsp_tag[l] = u_dut.u_banked.g_lane[l].native_rsp_tag;
        assign native_rsp_data[l] = u_dut.u_banked.g_lane[l].native_rsp_data;
        assign native_rsp_corrected[l] = u_dut.u_banked.g_lane[l].native_rsp_corrected;
        assign native_rsp_error[l] = u_dut.u_banked.g_lane[l].native_rsp_error;
    end
endmodule
