// SPDX-License-Identifier: Apache-2.0
//
// Optional two-slice typed storage backend for a trusted directory client.
// The client supplies PUTM authority; this top does not create or retain
// directory ownership, issue coherence grants, or replace the stock path.
// One real per-slice owner arbitrates each lane's endpoint and direct WRITE
// across separate READ and WRITE terminals. Reset is coordinated.
`include "VX_platform.vh"

module VX_p2_typed_rs_storage_backend_top import VX_p2_coh_bridge_pkg::*; (
    input wire clk,
    input wire reset,

    input  wire [1:0] cmd_valid,
    output wire [1:0] cmd_ready,
    input  wire VX_l2_moesi_pkg::coh_req_op_e [1:0] cmd_op,
    input  wire [1:0][7:0] cmd_id,
    input  wire [1:0][4:0] cmd_src_node,
    input  wire [1:0] cmd_src_die,
    input  wire [1:0][47:0] cmd_addr,
    input  wire [1:0][2:0] cmd_partition,
    input  wire [1:0][1:0] cmd_sector_mask,
    input  wire [1:0][511:0] cmd_data,
    input  wire [1:0][1:0] cmd_repl_way,
    input  wire [1:0] cmd_putm_authorized,

    output wire [1:0] rsp_valid,
    input  wire [1:0] rsp_ready,
    output wire [1:0][3:0] rsp_status,
    output wire VX_l2_moesi_pkg::coh_req_op_e [1:0] rsp_op,
    output wire [1:0][7:0] rsp_id,
    output wire [1:0][4:0] rsp_src_node,
    output wire [1:0] rsp_src_die,
    output wire [1:0][47:0] rsp_addr,
    output wire [1:0][2:0] rsp_partition,
    output wire [1:0][1:0] rsp_sector_mask,
    output wire [1:0][1:0] rsp_way,
    output wire [1:0][511:0] rsp_data,
    output wire [1:0] rsp_dirty,
    output wire [1:0] rsp_ecc_ce,
    output wire [1:0] rsp_ecc_ue,

    input  wire media_format_valid,
    output wire media_format_ready,
    input  wire [1:0] media_format,
    output wire [1:0] storage_format,
    output wire media_open,
    output wire media_format_fault,
    output wire configuration_ok,
    output wire backing_windows_ok,
    output wire [1:0] slice_busy,
    output wire [1:0] slice_parked,
    output wire [1:0] lane_protocol_fault,
    output wire [1:0] owner_protocol_fault,
    output wire [1:0] backing_protocol_fault,

    output wire [3:0] phy_cmd_valid,
    input  wire [3:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op [4],
    output wire [2:0] phy_cmd_bank [4],
    output wire [14:0] phy_cmd_row [4],
    output wire [5:0] phy_cmd_col [4],
    output wire [7:0] phy_cmd_token [4],
    output wire [575:0] phy_cmd_wcode [4],
    input  wire [3:0] phy_cpl_valid,
    output wire [3:0] phy_cpl_ready,
    input  wire [3:0] phy_cpl_write,
    input  wire [7:0] phy_cpl_token [4],
    input  wire [575:0] phy_cpl_rcode [4],
    input  wire [3:0] phy_cpl_error,
    output wire [3:0] refresh_overdue,
    output wire [3:0] phy_protocol_fault,
    output wire guard_protocol_fault,
    output wire [3:0] lane_guard_protocol_fault,
    output wire [5:0] router_protocol_fault,
    output wire span_protocol_fault,
    output wire [3:0] patrol_protocol_fault
);
    localparam integer NUM_SLICES = 2;
    localparam logic [NUM_SLICES-1:0][2:0] TRUSTED_PARTITIONS = {3'd6, 3'd1};
    localparam logic [NUM_SLICES-1:0][47:0] WINDOW_BASE =
        {48'h0000_ffff_ff00, 48'h0000_0000_2000};
    localparam logic [NUM_SLICES-1:0][47:0] WINDOW_END =
        {48'h0001_0000_0000, 48'h0000_0000_2840};

    wire p2_backing_mem_req_t [NUM_SLICES-1:0] p2_req, backing_req;
    wire p2_backing_mem_rsp_t [NUM_SLICES-1:0] p2_read_rsp, backing_rsp;
    wire [NUM_SLICES-1:0] p2_req_ready, p2_read_rsp_ready, backing_req_ready, backing_rsp_ready;
    wire [NUM_SLICES-1:0] lane_config_ok, lane_busy, lane_parked;
    wire [NUM_SLICES-1:0] owner_busy, owner_backing_owed, owner_parked, backing_slice_parked;
    wire owner_configuration_ok;
    wire [NUM_SLICES-1:0] write_receipt_valid, write_receipt_ready;
    wire [NUM_SLICES-1:0][7:0] write_receipt_id;
    wire [NUM_SLICES-1:0][47:0] write_receipt_addr;
    wire [NUM_SLICES-1:0][2:0] write_receipt_partition, write_receipt_status;
    wire [NUM_SLICES-1:0][63:0] write_receipt_strobe;

    assign configuration_ok = (&lane_config_ok) && owner_configuration_ok && backing_windows_ok;
    assign slice_busy = lane_busy | owner_busy | owner_backing_owed;
    assign slice_parked = lane_parked | owner_parked | backing_slice_parked;

    for (genvar s = 0; s < NUM_SLICES; ++s) begin : g_slice
        wire lane_ready;
        // Park only fresh commands on the affected slice. Existing debt and
        // its held terminal keep the real ready/valid paths below.
        wire admit = !reset && media_open && configuration_ok && !slice_parked[s]
            && !lane_protocol_fault[s] && !owner_protocol_fault[s] && !backing_protocol_fault[s];
        assign cmd_ready[s] = admit && lane_ready;
        VX_l2_coherent_typed_storage_lane #(
            .SLICE_INDEX(s), .TRUSTED_PARTITION(TRUSTED_PARTITIONS[s]),
            .WINDOW_BASE(WINDOW_BASE[s]), .WINDOW_END(WINDOW_END[s])
        ) u_lane (
            .clk, .reset, .configuration_ok(lane_config_ok[s]),
            .busy(lane_busy[s]), .parked(lane_parked[s]), .protocol_fault(lane_protocol_fault[s]),
            .cmd_valid(admit && cmd_valid[s]), .cmd_ready(lane_ready), .cmd_op(cmd_op[s]),
            .cmd_id(cmd_id[s]), .cmd_src_node(cmd_src_node[s]), .cmd_src_die(cmd_src_die[s]),
            .cmd_addr(cmd_addr[s]), .cmd_partition(cmd_partition[s]), .cmd_sector_mask(cmd_sector_mask[s]),
            .cmd_data(cmd_data[s]), .cmd_repl_way(cmd_repl_way[s]), .cmd_putm_authorized(cmd_putm_authorized[s]),
            .rsp_valid(rsp_valid[s]), .rsp_ready(rsp_ready[s]), .rsp_status(rsp_status[s]), .rsp_op(rsp_op[s]),
            .rsp_id(rsp_id[s]), .rsp_src_node(rsp_src_node[s]), .rsp_src_die(rsp_src_die[s]),
            .rsp_addr(rsp_addr[s]), .rsp_partition(rsp_partition[s]), .rsp_sector_mask(rsp_sector_mask[s]),
            .rsp_way(rsp_way[s]), .rsp_data(rsp_data[s]), .rsp_dirty(rsp_dirty[s]),
            .rsp_ecc_ce(rsp_ecc_ce[s]), .rsp_ecc_ue(rsp_ecc_ue[s]),
            .p2_req_out(p2_req[s]), .p2_req_ready(p2_req_ready[s]), .p2_owner_busy(owner_busy[s]),
            .p2_read_rsp_in(p2_read_rsp[s]), .p2_read_rsp_ready(p2_read_rsp_ready[s]),
            .write_receipt_valid(write_receipt_valid[s]), .write_receipt_ready(write_receipt_ready[s]),
            .write_receipt_id(write_receipt_id[s]), .write_receipt_addr(write_receipt_addr[s]),
            .write_receipt_partition(write_receipt_partition[s]), .write_receipt_strobe(write_receipt_strobe[s]),
            .write_receipt_status(write_receipt_status[s])
        );
    end

    VX_hbm3e_p2_paired_sector_response_owner #(
        .NUM_SLICES(NUM_SLICES), .TRUSTED_PARTITIONS(TRUSTED_PARTITIONS),
        .WINDOW_BASE(WINDOW_BASE), .WINDOW_END(WINDOW_END)
    ) u_response_owner (
        .clk, .reset, .media_open, .backing_windows_ok, .backing_slice_parked,
        .configuration_ok(owner_configuration_ok),
        .p2_req_in(p2_req), .p2_req_ready, .p2_read_rsp_out(p2_read_rsp), .p2_read_rsp_ready,
        .mem_req_out(backing_req), .mem_req_ready(backing_req_ready),
        .mem_rsp_in(backing_rsp), .mem_rsp_ready(backing_rsp_ready),
        .write_receipt_valid, .write_receipt_ready, .write_receipt_id, .write_receipt_addr,
        .write_receipt_partition, .write_receipt_strobe, .write_receipt_status,
        .slice_busy(owner_busy), .slice_backing_owed(owner_backing_owed),
        .slice_parked(owner_parked), .slice_protocol_fault(owner_protocol_fault)
    );

    // The unchanged PHY lanes still refresh on their own. There is no
    // external maintenance RUN or cache scrub in this profile.
    VX_hbm3e_banked_guarded_rs_p2_backing_top #(
        .NUM_SLICES(NUM_SLICES), .GUARD_DEPTH(4), .TRUSTED_PARTITIONS(TRUSTED_PARTITIONS),
        .WINDOW_BASE(WINDOW_BASE), .WINDOW_END(WINDOW_END)
    ) u_backing (
        .clk, .reset,
        .mem_req_in(backing_req), .mem_req_ready(backing_req_ready),
        .mem_rsp_out(backing_rsp), .mem_rsp_ready(backing_rsp_ready),
        .windows_ok(backing_windows_ok), .slice_protocol_fault(backing_protocol_fault),
        .slice_parked(backing_slice_parked),
        .media_format_valid, .media_format_ready, .media_format, .storage_format, .media_open, .media_format_fault,
        .foreground_busy_hint('0), .span_run_valid(1'b0), `UNUSED_PIN (span_run_ready),
        .span_run_tag('0), .span_run_start_addr('0), .span_run_end_addr('0),
        .span_run_max_attempts('0), .span_run_max_lane_cycles('0), .span_run_gap_cycles('0),
        `UNUSED_PIN (span_busy), .span_protocol_fault, `UNUSED_PIN (span_rsp_valid), .span_rsp_ready(1'b0),
        `UNUSED_PIN (span_rsp_tag), `UNUSED_PIN (span_rsp_status),
        `UNUSED_PIN (span_rsp_start_addr), `UNUSED_PIN (span_rsp_end_addr), `UNUSED_PIN (span_rsp_plan_end_addr),
        `UNUSED_PIN (span_rsp_target_mask), `UNUSED_PIN (span_rsp_launch_mask), `UNUSED_PIN (span_rsp_receipt_mask),
        `UNUSED_PIN (span_rsp_total_attempted), `UNUSED_PIN (span_rsp_total_clean), `UNUSED_PIN (span_rsp_total_repaired),
        `UNUSED_PIN (span_rsp_lane_status), `UNUSED_PIN (span_rsp_lane_next_addr),
        `UNUSED_PIN (span_rsp_lane_attempted), `UNUSED_PIN (span_rsp_lane_clean), `UNUSED_PIN (span_rsp_lane_repaired),
        `UNUSED_PIN (span_rsp_lane_failed_valid), `UNUSED_PIN (span_rsp_lane_failed_addr),
        `UNUSED_PIN (span_rsp_lane_port_status), `UNUSED_PIN (span_rsp_lane_elapsed_cycles),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write, .phy_cpl_token,
        .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault,
        .lane_guard_protocol_fault, .router_protocol_fault, .patrol_protocol_fault
    );
endmodule
