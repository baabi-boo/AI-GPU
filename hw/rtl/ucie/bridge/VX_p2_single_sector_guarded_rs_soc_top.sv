// SPDX-License-Identifier: Apache-2.0
//
// Optional lower-sector admission in front of the unchanged P114 composition.
// This profile does not add upper-sector storage or change the default route.
module VX_p2_single_sector_guarded_rs_soc_top (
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
    output wire [1:0] core_admission_busy,
    output wire [1:0] core_admission_protocol_fault,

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

    wire VX_l2_moesi_pkg::l2_coh_req_t [1:0] admitted_req;
    wire VX_l2_moesi_pkg::l2_coh_rsp_t [1:0] original_rsp;
    wire [1:0] admitted_req_ready, original_rsp_ready;
    wire guard_configuration_ok, mounted_configuration_ok;

    assign configuration_ok = guard_configuration_ok && mounted_configuration_ok;

    VX_p2_single_sector_core_guard #(
        .TRUSTED_PARTITIONS({3'd6, 3'd1}),
        .WINDOW_BASE({48'h0000_ffff_ff00, 48'h0000_0000_2000}),
        .WINDOW_END({48'h0001_0000_0000, 48'h0000_0000_2840})
    ) u_core_guard (
        .clk, .reset, .configuration_ok(guard_configuration_ok),
        .core_req_in, .core_req_ready,
        .soc_req_out(admitted_req), .soc_req_ready(admitted_req_ready),
        .soc_rsp_in(original_rsp), .soc_rsp_ready(original_rsp_ready),
        .core_rsp_out, .core_rsp_ready,
        .core_busy(core_admission_busy), .core_protocol_fault(core_admission_protocol_fault)
    );

    // Only the core request and reply are intercepted. Snoop, backing-write
    // receipt, storage-format and PHY interfaces retain the frozen P114 roles.
    VX_p2_guarded_rs_single_die_top u_frozen (
        .core_req_in(admitted_req), .core_req_ready(admitted_req_ready),
        .core_rsp_out(original_rsp), .core_rsp_ready(original_rsp_ready),
        .configuration_ok(mounted_configuration_ok),
        .*
    );
endmodule
