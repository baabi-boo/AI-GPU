// SPDX-License-Identifier: Apache-2.0
//
// Public span, foreground and PHY signals are direct, with no forced fabric
// inputs. Observed child receipts are from the real register-to-register path.
module tb_hbm3e_banked_guarded_secded_span_service_top #(
    localparam integer FOREGROUND_CLIENTS = 2,
    localparam integer ALL_CLIENTS = FOREGROUND_CLIENTS + 4,
    localparam integer TOKEN_BITS = 6
) (
    input  wire                             clk,
    input  wire                             reset,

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
    input  wire [3:0]                       foreground_busy_hint,

    input  wire                             span_run_valid,
    output wire                             span_run_ready,
    input  wire [7:0]                       span_run_tag,
    input  wire [32:0]                      span_run_start_addr,
    input  wire [32:0]                      span_run_end_addr,
    input  wire [26:0]                      span_run_max_attempts,
    input  wire [31:0]                      span_run_max_lane_cycles,
    input  wire [15:0]                      span_run_gap_cycles,
    output wire                             span_busy,
    output logic                            span_protocol_fault,

    output wire                             span_rsp_valid,
    input  wire                             span_rsp_ready,
    output wire [7:0]                       span_rsp_tag,
    output wire [2:0]                       span_rsp_status,
    output wire [32:0]                      span_rsp_start_addr,
    output wire [32:0]                      span_rsp_end_addr,
    output wire [32:0]                      span_rsp_plan_end_addr,
    output wire [3:0]                       span_rsp_target_mask,
    output wire [3:0]                       span_rsp_launch_mask,
    output wire [3:0]                       span_rsp_receipt_mask,
    output wire [26:0]                      span_rsp_total_attempted,
    output wire [26:0]                      span_rsp_total_clean,
    output wire [26:0]                      span_rsp_total_repaired,

    // Parent bits prove which raw fields correspond to actual paid receipts.
    // All addresses in a lane receipt remain local, including a 1 GiB end.
    output wire [2:0]                       span_rsp_lane_status [4],
    output wire [31:0]                      span_rsp_lane_next_addr [4],
    output wire [24:0]                      span_rsp_lane_attempted [4],
    output wire [24:0]                      span_rsp_lane_clean [4],
    output wire [24:0]                      span_rsp_lane_repaired [4],
    output wire [3:0]                       span_rsp_lane_failed_valid,
    output wire [31:0]                      span_rsp_lane_failed_addr [4],
    output wire [2:0]                       span_rsp_lane_port_status [4],
    output wire [31:0]                      span_rsp_lane_elapsed_cycles [4],

    output wire [3:0]                       phy_cmd_valid,
    input  wire [3:0]                       phy_cmd_ready,
    output wire [2:0]                       phy_cmd_op [4],
    output wire [2:0]                       phy_cmd_bank [4],
    output wire [14:0]                      phy_cmd_row [4],
    output wire [5:0]                       phy_cmd_col [4],
    output wire [TOKEN_BITS-1:0]            phy_cmd_token [4],
    output wire [575:0]                     phy_cmd_wcode [4],
    input  wire [3:0]                       phy_cpl_valid,
    output wire [3:0]                       phy_cpl_ready,
    input  wire [TOKEN_BITS-1:0]            phy_cpl_token [4],
    input  wire [575:0]                     phy_cpl_rcode [4],
    input  wire [3:0]                       phy_cpl_error,
    output wire [3:0]                       refresh_overdue,
    output wire [3:0]                       phy_protocol_fault,
    output wire                             guard_protocol_fault,
    output wire [3:0]                       lane_guard_protocol_fault,
    output wire [ALL_CLIENTS-1:0]           router_protocol_fault,
    output wire [3:0]                       patrol_protocol_fault,

    output wire [3:0]                    child_run_valid,
    output wire [3:0]                    child_run_fire,
    output wire [7:0]                    child_run_tag [4],
    output wire [31:0]                   child_run_start [4],
    output wire [31:0]                   child_run_end [4],
    output wire [24:0]                   child_run_cap [4],
    output wire [31:0]                   child_run_cycles [4],
    output wire [15:0]                   child_run_gap [4],
    output wire [3:0]                    child_rsp_valid,
    output wire [3:0]                    child_rsp_fire,
    output wire [7:0]                    child_rsp_tag [4],
    output wire [2:0]                    child_rsp_status [4],
    output wire [31:0]                   child_rsp_next [4],
    output wire [24:0]                   child_rsp_attempted [4],
    output wire [24:0]                   child_rsp_clean [4],
    output wire [24:0]                   child_rsp_repaired [4],
    output wire [3:0]                    child_rsp_failed,
    output wire [31:0]                   child_rsp_failed_addr [4],
    output wire [2:0]                    child_rsp_port [4],
    output wire [31:0]                   child_rsp_elapsed [4],

    output wire [3:0]                    scrub_req_valid,
    output wire [3:0]                    scrub_req_ready,
    output wire [1:0]                    scrub_req_op [4],
    output wire [25:0]                   scrub_req_beat [4],
    output wire [7:0]                    scrub_req_tag [4],
    output wire [3:0]                    scrub_req_zero,

    output wire [ALL_CLIENTS-1:0]        lane_req_valid [4],
    output wire [ALL_CLIENTS-1:0]        lane_req_ready [4],
    output wire [1:0]                    lane_req_op [4][ALL_CLIENTS],
    output wire [23:0]                   lane_req_local [4][ALL_CLIENTS],
    output wire [7:0]                    lane_req_tag [4][ALL_CLIENTS],

    output wire [3:0]                    native_req_valid,
    output wire [3:0]                    native_req_ready,
    output wire [3:0]                    native_req_write,
    output wire [23:0]                   native_req_beat [4],
    output wire [7:0]                    native_req_tag [4],
    output wire [511:0]                  native_req_data [4],
    output wire [3:0]                    native_rsp_valid,
    output wire [3:0]                    native_rsp_ready,
    output wire [3:0]                    native_rsp_write,
    output wire [7:0]                    native_rsp_tag [4],
    output wire [511:0]                  native_rsp_data [4],
    output wire [3:0]                    native_rsp_corrected,
    output wire [3:0]                    native_rsp_error
);
    VX_hbm3e_banked_guarded_secded_span_service #(
        .FOREGROUND_CLIENTS(FOREGROUND_CLIENTS), .GUARD_DEPTH(8),
        .CHANNEL_SLOTS(8), .PHY_GENERATION_BITS(3)
    ) u_dut (
        .clk, .reset, .fg_req_valid, .fg_req_ready,
        .fg_req_write, .fg_req_beat, .fg_req_tag, .fg_req_data,
        .fg_req_strobe, .fg_rsp_valid, .fg_rsp_ready, .fg_rsp_write,
        .fg_rsp_tag, .fg_rsp_data, .fg_rsp_corrected, .fg_rsp_error,
        .foreground_busy_hint, .span_run_valid, .span_run_ready, .span_run_tag,
        .span_run_start_addr, .span_run_end_addr, .span_run_max_attempts, .span_run_max_lane_cycles,
        .span_run_gap_cycles, .span_busy, .span_protocol_fault, .span_rsp_valid,
        .span_rsp_ready, .span_rsp_tag, .span_rsp_status, .span_rsp_start_addr,
        .span_rsp_end_addr, .span_rsp_plan_end_addr, .span_rsp_target_mask, .span_rsp_launch_mask,
        .span_rsp_receipt_mask, .span_rsp_total_attempted, .span_rsp_total_clean, .span_rsp_total_repaired,
        .span_rsp_lane_status, .span_rsp_lane_next_addr, .span_rsp_lane_attempted, .span_rsp_lane_clean,
        .span_rsp_lane_repaired, .span_rsp_lane_failed_valid, .span_rsp_lane_failed_addr, .span_rsp_lane_port_status,
        .span_rsp_lane_elapsed_cycles, .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op,
        .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token,
        .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,
        .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault,
        .guard_protocol_fault, .lane_guard_protocol_fault, .router_protocol_fault, .patrol_protocol_fault
    );

    assign child_run_valid = u_dut.patrol_run_valid;
    assign child_run_fire = u_dut.lane_launch_fire;
    assign child_run_tag = u_dut.patrol_run_tag;
    assign child_run_start = u_dut.patrol_run_start_addr;
    assign child_run_end = u_dut.patrol_run_end_addr;
    assign child_run_cap = u_dut.patrol_run_max_attempts;
    assign child_run_cycles = u_dut.patrol_run_max_cycles;
    assign child_run_gap = u_dut.patrol_run_gap_cycles;
    assign child_rsp_valid = u_dut.patrol_rsp_valid;
    assign child_rsp_fire = u_dut.lane_rsp_fire;
    assign child_rsp_tag = u_dut.patrol_rsp_tag;
    assign child_rsp_status = u_dut.patrol_rsp_status;
    assign child_rsp_next = u_dut.patrol_rsp_next_addr;
    assign child_rsp_attempted = u_dut.patrol_rsp_attempted;
    assign child_rsp_clean = u_dut.patrol_rsp_clean;
    assign child_rsp_repaired = u_dut.patrol_rsp_repaired;
    assign child_rsp_failed = u_dut.patrol_rsp_failed_valid;
    assign child_rsp_failed_addr = u_dut.patrol_rsp_failed_addr;
    assign child_rsp_port = u_dut.patrol_rsp_port_status;
    assign child_rsp_elapsed = u_dut.patrol_rsp_elapsed_cycles;

    for (genvar l = 0; l < 4; ++l) begin : g_observe
        localparam integer C = FOREGROUND_CLIENTS + l;
        assign scrub_req_valid[l] = u_dut.u_patrol_service.guard_req_valid[C];
        assign scrub_req_ready[l] = u_dut.u_patrol_service.guard_req_ready[C];
        assign scrub_req_op[l] = u_dut.u_patrol_service.guard_req_op[C];
        assign scrub_req_beat[l] = u_dut.u_patrol_service.guard_req_beat[C];
        assign scrub_req_tag[l] = u_dut.u_patrol_service.guard_req_tag[C];
        assign scrub_req_zero[l] = u_dut.u_patrol_service.guard_req_data[C] == '0 && u_dut.u_patrol_service.guard_req_strobe[C] == '0;
        assign lane_req_valid[l] = u_dut.u_patrol_service.u_banked.lane_req_valid[l];
        assign lane_req_ready[l] = u_dut.u_patrol_service.u_banked.lane_req_ready[l];
        for (genvar c = 0; c < ALL_CLIENTS; ++c) begin : g_client
            assign lane_req_op[l][c] = u_dut.u_patrol_service.u_banked.lane_req_op[l][c];
            assign lane_req_local[l][c] = u_dut.u_patrol_service.u_banked.lane_req_beat[l][c];
            assign lane_req_tag[l][c] = u_dut.u_patrol_service.u_banked.lane_req_tag[l][c];
        end

        assign native_req_valid[l] = u_dut.u_patrol_service.u_banked.g_lane[l].u_guarded.native_req_valid;
        assign native_req_ready[l] = u_dut.u_patrol_service.u_banked.g_lane[l].u_guarded.native_req_ready;
        assign native_req_write[l] = u_dut.u_patrol_service.u_banked.g_lane[l].u_guarded.native_req_write;
        assign native_req_beat[l] = u_dut.u_patrol_service.u_banked.g_lane[l].u_guarded.native_req_beat;
        assign native_req_tag[l] = u_dut.u_patrol_service.u_banked.g_lane[l].u_guarded.native_req_tag;
        assign native_req_data[l] = u_dut.u_patrol_service.u_banked.g_lane[l].u_guarded.native_req_data;
        assign native_rsp_valid[l] = u_dut.u_patrol_service.u_banked.g_lane[l].u_guarded.native_rsp_valid;
        assign native_rsp_ready[l] = u_dut.u_patrol_service.u_banked.g_lane[l].u_guarded.native_rsp_ready;
        assign native_rsp_write[l] = u_dut.u_patrol_service.u_banked.g_lane[l].u_guarded.native_rsp_write;
        assign native_rsp_tag[l] = u_dut.u_patrol_service.u_banked.g_lane[l].u_guarded.native_rsp_tag;
        assign native_rsp_data[l] = u_dut.u_patrol_service.u_banked.g_lane[l].u_guarded.native_rsp_data;
        assign native_rsp_corrected[l] = u_dut.u_patrol_service.u_banked.g_lane[l].u_guarded.native_rsp_corrected;
        assign native_rsp_error[l] = u_dut.u_patrol_service.u_banked.g_lane[l].u_guarded.native_rsp_error;
    end
endmodule
