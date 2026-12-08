// SPDX-License-Identifier: Apache-2.0
//
// Optional two-node, single-die P2 composition with a mounted guarded RS array.
// Core request and response channels are the original coherent SoC ports.
// The new owner, not an old FIFO pop, distinguishes a read fill from a
// posted write's separately accepted receipt. Qualified storage traffic is
// limited to configured home slices, partitions and lower 64-byte sectors.
// This is not the default P2 route or a physical memory qualification.
`include "VX_platform.vh"

module VX_p2_guarded_rs_single_die_top (
    input  wire clk,
    input  wire reset,
    input  VX_noc_pkg::noc_qos_cfg_t qos_cfg,

    input  VX_l2_moesi_pkg::l2_coh_req_t [1:0] core_req_in,
    output wire [1:0] core_req_ready,
    output wire VX_l2_moesi_pkg::l2_coh_snp_t [1:0] core_snp_out,
    input  wire [1:0] core_snp_ready,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t [1:0] core_snp_rsp_in,
    output wire [1:0] core_snp_rsp_ready,
    output wire VX_l2_moesi_pkg::l2_coh_rsp_t [1:0] core_rsp_out,
    input  wire [1:0] core_rsp_ready,

    input  wire media_format_valid,
    output wire media_format_ready,
    input  wire [1:0] media_format,
    output wire [1:0] storage_format,
    output wire media_open,
    output wire media_format_fault,
    output wire configuration_ok,
    output wire backing_windows_ok,

    // This consumer is separate from both the old WB dequeue and the
    // coherence protocol's WB_ACK. Do not tie it to a core fill handshake.
    output wire [1:0] write_receipt_valid,
    input  wire [1:0] write_receipt_ready,
    output wire [1:0][7:0] write_receipt_id,
    output wire [1:0][47:0] write_receipt_addr,
    output wire [1:0][2:0] write_receipt_partition,
    output wire [1:0][63:0] write_receipt_strobe,
    output wire [1:0][2:0] write_receipt_status,
    output wire [1:0] owner_busy,
    output wire [1:0] owner_backing_owed,
    output wire [1:0] owner_parked,
    output wire [1:0] owner_protocol_fault,
    output wire [1:0] backing_slice_parked,
    output wire [1:0] backing_slice_protocol_fault,

    output wire noc_deadlock_alert,
    output wire noc_ecc_ue_alert,
    output wire VX_l2_moesi_pkg::l2_ecc_status_t l2_ecc_status_out,
    output wire VX_p2_coh_bridge_pkg::p2_system_telemetry_t telemetry_out,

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
    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    localparam int NUM_SLICES = 2;
    localparam logic [NUM_SLICES-1:0][2:0] TRUSTED_PARTITIONS = {3'd6, 3'd1};
    // Index 0 owns [0x2000,0x2840), index 1 [0xffffff00,4 GiB).
    // The response owner additionally checks the stock single-die home hash;
    // not every address within either contiguous grant hashes to that index.
    localparam logic [NUM_SLICES-1:0][47:0] WINDOW_BASE =
        {48'h0000_ffff_ff00, 48'h0000_0000_2000};
    localparam logic [NUM_SLICES-1:0][47:0] WINDOW_END =
        {48'h0001_0000_0000, 48'h0000_0000_2840};

    wire p2_backing_mem_req_t [NUM_SLICES-1:0] p2_req;
    wire [NUM_SLICES-1:0] p2_req_ready;
    wire p2_backing_mem_rsp_t [NUM_SLICES-1:0] p2_read_rsp;
    wire [NUM_SLICES-1:0] p2_read_rsp_ready;
    wire p2_backing_mem_req_t [NUM_SLICES-1:0] backing_req;
    wire [NUM_SLICES-1:0] backing_req_ready;
    wire p2_backing_mem_rsp_t [NUM_SLICES-1:0] backing_rsp;
    wire [NUM_SLICES-1:0] backing_rsp_ready;
    wire owner_configuration_ok;
    assign configuration_ok = owner_configuration_ok && backing_windows_ok;

    VX_p2_coherent_soc_top #(
        .MESH_X(2), .MESH_Y(1), .NUM_SLICES(NUM_SLICES),
        .NUM_SETS(4), .NUM_WAYS(4), .NUM_BANKS(2), .MSHR_DEPTH(2), .WB_DEPTH(2),
        .SF_SETS(8), .SF_WAYS(4)
    ) u_soc (
        .clk, .reset, .die_id(1'b0), .dual_die_en(1'b0),
        .ucie_enable(1'b0), .ucie_retrain_req(1'b0),
        .qos_cfg, .repl_policy(L2_REPL_PLRU), .scrub_en(1'b0),
        .core_req_in, .core_req_ready, .core_snp_out, .core_snp_ready,
        .core_snp_rsp_in, .core_snp_rsp_ready, .core_rsp_out, .core_rsp_ready,
        .mem_req_out(p2_req), .mem_req_ready(p2_req_ready),
        .mem_rsp_in(p2_read_rsp), .mem_rsp_ready(p2_read_rsp_ready),
        `UNUSED_PIN (ucie_rdi_tx_out), .ucie_rdi_tx_ready(1'b0),
        .ucie_rdi_rx_in('0), `UNUSED_PIN (ucie_rdi_rx_ready),
        `UNUSED_PIN (ucie_sb_tx_out), .ucie_sb_rx_in('0),
        .noc_ecc_inj_en(1'b0), .noc_ecc_inj_mask('0),
        .l2_ecc_inj_en(1'b0), .l2_ecc_inj_mask('0), .ucie_crc_inj_en(1'b0),
        .noc_deadlock_alert, .noc_ecc_ue_alert, .l2_ecc_status_out,
        `UNUSED_PIN (ucie_status_out), .telemetry_out
    );

    VX_hbm3e_p2_response_owner #(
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

    // Deliberately no external maintenance RUN or L2 scrub in this profile.
    // The unchanged P97 lane controllers still perform their autonomous REF.
    VX_hbm3e_banked_guarded_rs_p2_backing_top #(
        .NUM_SLICES(NUM_SLICES), .GUARD_DEPTH(4), .TRUSTED_PARTITIONS(TRUSTED_PARTITIONS),
        .WINDOW_BASE(WINDOW_BASE), .WINDOW_END(WINDOW_END)
    ) u_backing (
        .clk, .reset,
        .mem_req_in(backing_req), .mem_req_ready(backing_req_ready),
        .mem_rsp_out(backing_rsp), .mem_rsp_ready(backing_rsp_ready),
        .windows_ok(backing_windows_ok), .slice_protocol_fault(backing_slice_protocol_fault),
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
