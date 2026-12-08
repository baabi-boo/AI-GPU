// SPDX-License-Identifier: Apache-2.0
//
// Optional same-clock mounted RS composition. Slot 0 is owned only by the
// posted-write endpoint; slot 1 is owned only by the frozen-slice GETS
// endpoint. The slot assignments and both windows are static. The reader's
// image must not be changed by any outside writer after mount; the trusted
// maintenance port retains only its existing modeled RS repair semantics.
// This is not a mixed legacy writeback/fill route or a coherence grant.
module VX_hbm3e_banked_guarded_rs_p2_clean_read_posted_write_top
    import VX_p2_coh_bridge_pkg::*;
#(
    parameter integer GUARD_DEPTH = 4,
    parameter integer READ_NUM_SETS = 8,
    parameter logic [4:0] READ_SRC_NODE = 5'd0,
    parameter logic [2:0] WRITE_PARTITION = '0,
    parameter logic [2:0] READ_PARTITION = '0,
    parameter logic [47:0] WRITE_WINDOW_BASE = '0,
    parameter logic [47:0] WRITE_WINDOW_END = '0,
    parameter logic [47:0] READ_WINDOW_BASE = '0,
    parameter logic [47:0] READ_WINDOW_END = '0
) (
    input  wire clk,
    input  wire reset,

    input       p2_backing_mem_req_t posted_req_in,
    output wire                       posted_req_ready,
    output wire                       audit_valid,
    input  wire                       audit_ready,
    output wire [7:0]                 audit_txn_id,
    output wire [47:0]                audit_addr,
    output wire [2:0]                 audit_partition,
    output wire [63:0]                audit_strobe,
    output wire [2:0]                 audit_status,
    output wire                       write_profile_ok,
    output wire                       write_owner_busy,
    output wire                       write_parked,
    output wire                       write_protocol_fault,

    input  wire         get_valid,
    output wire         get_ready,
    input  wire [7:0]   get_txn_id,
    input  wire [47:0]  get_addr,
    output wire VX_l2_moesi_pkg::l2_coh_rsp_t   rsp_out,
    input  wire                               rsp_ready,
    output wire                               rsp_local_reject,
    output wire VX_l2_moesi_pkg::l2_perf_cnt_t  perf_cnt_out,
    output wire                               read_profile_ok,
    output wire                               read_protocol_fault,

    output wire       configuration_ok,
    output wire       windows_ok,
    output wire [1:0] slice_protocol_fault,
    output wire [1:0] slice_parked,

    input  wire       media_format_valid,
    output wire       media_format_ready,
    input  wire [1:0] media_format,
    output wire [1:0] storage_format,
    output wire       media_open,
    output wire       media_format_fault,

    input  wire [3:0]  foreground_busy_hint,
    input  wire        span_run_valid,
    output wire        span_run_ready,
    input  wire [7:0]  span_run_tag,
    input  wire [32:0] span_run_start_addr,
    input  wire [32:0] span_run_end_addr,
    input  wire [26:0] span_run_max_attempts,
    input  wire [31:0] span_run_max_lane_cycles,
    input  wire [15:0] span_run_gap_cycles,
    output wire        span_busy,
    output wire        span_protocol_fault,

    output wire        span_rsp_valid,
    input  wire        span_rsp_ready,
    output wire [7:0]  span_rsp_tag,
    output wire [2:0]  span_rsp_status,
    output wire [32:0] span_rsp_start_addr,
    output wire [32:0] span_rsp_end_addr,
    output wire [32:0] span_rsp_plan_end_addr,
    output wire [3:0]  span_rsp_target_mask,
    output wire [3:0]  span_rsp_launch_mask,
    output wire [3:0]  span_rsp_receipt_mask,
    output wire [26:0] span_rsp_total_attempted,
    output wire [26:0] span_rsp_total_clean,
    output wire [26:0] span_rsp_total_repaired,
    output wire [2:0]  span_rsp_lane_status [4],
    output wire [31:0] span_rsp_lane_next_addr [4],
    output wire [24:0] span_rsp_lane_attempted [4],
    output wire [24:0] span_rsp_lane_clean [4],
    output wire [24:0] span_rsp_lane_repaired [4],
    output wire [3:0]  span_rsp_lane_failed_valid,
    output wire [31:0] span_rsp_lane_failed_addr [4],
    output wire [2:0]  span_rsp_lane_port_status [4],
    output wire [31:0] span_rsp_lane_elapsed_cycles [4],

    output wire [3:0]   phy_cmd_valid,
    input  wire [3:0]   phy_cmd_ready,
    output wire [2:0]   phy_cmd_op [4],
    output wire [2:0]   phy_cmd_bank [4],
    output wire [14:0]  phy_cmd_row [4],
    output wire [5:0]   phy_cmd_col [4],
    output wire [7:0]   phy_cmd_token [4],
    output wire [575:0] phy_cmd_wcode [4],
    input  wire [3:0]   phy_cpl_valid,
    output wire [3:0]   phy_cpl_ready,
    input  wire [3:0]   phy_cpl_write,
    input  wire [7:0]   phy_cpl_token [4],
    input  wire [575:0] phy_cpl_rcode [4],
    input  wire [3:0]   phy_cpl_error,
    output wire [3:0]   refresh_overdue,
    output wire [3:0]   phy_protocol_fault,
    output wire         guard_protocol_fault,
    output wire [3:0]   lane_guard_protocol_fault,
    output wire [5:0]   router_protocol_fault,
    output wire [3:0]   patrol_protocol_fault
);
    localparam integer WRITE_SLOT = 0;
    localparam integer READ_SLOT = 1;

    wire p2_backing_mem_req_t [1:0] backing_req;
    wire p2_backing_mem_rsp_t [1:0] backing_rsp;
    wire [1:0] backing_req_ready, backing_rsp_ready;

    // Each child owns its profile validation and P97 checks the complete
    // disjoint physical window map. These three elaboration-time facts are
    // the only joint admission check besides the actual one-shot mount.
    // Do not use a slot's runtime busy, audit, or park to gate its peer.
    assign configuration_ok = windows_ok && write_profile_ok && read_profile_ok;

    VX_l2_p2_guarded_posted_write_owner #(
        .TRUSTED_PARTITION(WRITE_PARTITION),
        .WINDOW_BASE(WRITE_WINDOW_BASE), .WINDOW_END(WRITE_WINDOW_END)
    ) u_posted (
        .clk, .reset, .media_open, .windows_ok(configuration_ok), .slot_parked(slice_parked[WRITE_SLOT]),
        .profile_ok(write_profile_ok), .owner_busy(write_owner_busy), .parked(write_parked),
        .protocol_fault(write_protocol_fault),
        .posted_req_in, .posted_req_ready,
        .mem_req_out(backing_req[WRITE_SLOT]), .mem_req_ready(backing_req_ready[WRITE_SLOT]),
        .mem_rsp_in(backing_rsp[WRITE_SLOT]), .mem_rsp_ready(backing_rsp_ready[WRITE_SLOT]),
        .audit_valid, .audit_ready, .audit_txn_id, .audit_addr, .audit_partition, .audit_strobe, .audit_status
    );

    VX_l2_p2_guarded_clean_fill_endpoint #(
        .NUM_SETS(READ_NUM_SETS), .LOCAL_SRC_NODE(READ_SRC_NODE), .TRUSTED_PARTITION(READ_PARTITION),
        .WINDOW_BASE(READ_WINDOW_BASE), .WINDOW_END(READ_WINDOW_END)
    ) u_clean (
        .clk, .reset, .media_open, .windows_ok(configuration_ok), .slot_parked(slice_parked[READ_SLOT]),
        .profile_ok(read_profile_ok), .protocol_fault(read_protocol_fault),
        .get_valid, .get_ready, .get_txn_id, .get_addr, .rsp_out, .rsp_ready, .rsp_local_reject, .perf_cnt_out,
        .mem_req_out(backing_req[READ_SLOT]), .mem_req_ready(backing_req_ready[READ_SLOT]),
        .mem_rsp_in(backing_rsp[READ_SLOT]), .mem_rsp_ready(backing_rsp_ready[READ_SLOT])
    );

    VX_hbm3e_banked_guarded_rs_p2_backing_top #(
        .NUM_SLICES(2), .GUARD_DEPTH(GUARD_DEPTH),
        .TRUSTED_PARTITIONS({READ_PARTITION, WRITE_PARTITION}),
        .WINDOW_BASE({READ_WINDOW_BASE, WRITE_WINDOW_BASE}), .WINDOW_END({READ_WINDOW_END, WRITE_WINDOW_END})
    ) u_memory (
        .clk, .reset,
        .mem_req_in(backing_req), .mem_req_ready(backing_req_ready),
        .mem_rsp_out(backing_rsp), .mem_rsp_ready(backing_rsp_ready),
        .windows_ok, .slice_protocol_fault, .slice_parked,
        .media_format_valid, .media_format_ready, .media_format, .storage_format, .media_open, .media_format_fault,
        .foreground_busy_hint, .span_run_valid, .span_run_ready, .span_run_tag,
        .span_run_start_addr, .span_run_end_addr, .span_run_max_attempts, .span_run_max_lane_cycles,
        .span_run_gap_cycles, .span_busy, .span_protocol_fault,
        .span_rsp_valid, .span_rsp_ready, .span_rsp_tag, .span_rsp_status, .span_rsp_start_addr, .span_rsp_end_addr,
        .span_rsp_plan_end_addr, .span_rsp_target_mask, .span_rsp_launch_mask, .span_rsp_receipt_mask,
        .span_rsp_total_attempted, .span_rsp_total_clean, .span_rsp_total_repaired, .span_rsp_lane_status,
        .span_rsp_lane_next_addr, .span_rsp_lane_attempted, .span_rsp_lane_clean, .span_rsp_lane_repaired,
        .span_rsp_lane_failed_valid, .span_rsp_lane_failed_addr, .span_rsp_lane_port_status, .span_rsp_lane_elapsed_cycles,
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token,
        .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault, .lane_guard_protocol_fault,
        .router_protocol_fault, .patrol_protocol_fault
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        (!configuration_ok || !media_open) |-> !posted_req_ready && !get_ready);
    assert property (@(posedge clk) disable iff (reset)
        backing_req[WRITE_SLOT].valid |-> backing_req[WRITE_SLOT].is_write
            && backing_req[WRITE_SLOT].mig_part_id == WRITE_PARTITION
            && backing_req[WRITE_SLOT].addr >= WRITE_WINDOW_BASE
            && ({1'b0, backing_req[WRITE_SLOT].addr} + 49'd64) <= {1'b0, WRITE_WINDOW_END});
    assert property (@(posedge clk) disable iff (reset)
        backing_req[READ_SLOT].valid |-> !backing_req[READ_SLOT].is_write
            && backing_req[READ_SLOT].mig_part_id == READ_PARTITION
            && backing_req[READ_SLOT].addr[6:0] == 0 && backing_req[READ_SLOT].addr >= READ_WINDOW_BASE
            && ({1'b0, backing_req[READ_SLOT].addr} + 49'd64) <= {1'b0, READ_WINDOW_END});
`endif
endmodule
