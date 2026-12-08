// SPDX-License-Identifier: Apache-2.0
//
// Optional real upper GETS from either physical core ingress, through
// the single-die 2x1 mesh and actual paired SRAM, into modeled banked RS.
module VX_p2_upper_clean_guarded_rs_soc_top import VX_l2_moesi_pkg::*, VX_noc_pkg::*; (
    input wire clk,
    input wire reset,
    input wire noc_qos_cfg_t qos_cfg,
    input wire l2_coh_req_t [1:0] core_req,
    output wire [1:0] core_req_ready,
    output wire l2_coh_rsp_t [1:0] core_rsp,
    input wire [1:0] core_rsp_ready,
    output wire [1:0] core_busy,
    output wire [1:0] core_protocol_fault,

    input wire media_format_valid,
    output wire media_format_ready,
    input wire [1:0] media_format,
    output wire [1:0] storage_format,
    output wire media_open,
    output wire media_format_fault,
    output wire configuration_ok,
    output wire backing_windows_ok,
    output wire [1:0] slice_busy,
    output wire [1:0] slice_parked,
    output wire [1:0] coherent_protocol_fault,
    output wire [1:0] lane_protocol_fault,
    output wire [1:0] owner_protocol_fault,
    output wire [1:0] backing_protocol_fault,

    output wire [1:0][2:0] rsp_reason,
    output wire [1:0] rsp_storage_valid,
    output wire [1:0][3:0] rsp_storage_status,
    output wire l2_ecc_status_t [1:0] ecc_status_out,
    output wire l2_perf_cnt_t [1:0] perf_cnt_out,
    output wire [1:0] dir_obs_upd_valid_out,
    output wire [1:0][L2_PA_W-1:0] dir_obs_upd_addr_out,
    output wire moesi_dir_state_e [1:0] dir_obs_prev_state_out,
    output wire l2_dir_entry_t [1:0] dir_obs_new_entry_out,
    output wire coh_req_op_e [1:0] dir_obs_cause_op_out,
    output wire [1:0][L2_MAX_SHARERS-1:0] dir_obs_cur_sharer_vec_out,
    output wire moesi_dir_state_e [1:0] dir_obs_cur_dir_state_out,

    output wire [3:0] phy_cmd_valid,
    input wire [3:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op [4],
    output wire [2:0] phy_cmd_bank [4],
    output wire [14:0] phy_cmd_row [4],
    output wire [5:0] phy_cmd_col [4],
    output wire [7:0] phy_cmd_token [4],
    output wire [575:0] phy_cmd_wcode [4],
    input wire [3:0] phy_cpl_valid,
    output wire [3:0] phy_cpl_ready,
    input wire [3:0] phy_cpl_write,
    input wire [7:0] phy_cpl_token [4],
    input wire [575:0] phy_cpl_rcode [4],
    input wire [3:0] phy_cpl_error,
    output wire [3:0] refresh_overdue,
    output wire [3:0] phy_protocol_fault,
    output wire guard_protocol_fault,
    output wire [3:0] lane_guard_protocol_fault,
    output wire [5:0] router_protocol_fault,
    output wire span_protocol_fault,
    output wire [3:0] patrol_protocol_fault,

    output wire mesh_deadlock,
    output wire mesh_ecc_ue,
    output wire noc_perf_cnt_t mesh_perf,
    output wire [31:0] accepted_local_hits,
    output wire [31:0] forwarded_remote,
    output wire unsupported_traffic
);
    wire l2_coh_req_t [1:0] slice_req;
    wire l2_coh_rsp_t [1:0] slice_rsp;
    wire [1:0] slice_req_ready, slice_rsp_ready;
    wire guard_configuration_ok, typed_configuration_ok;

    assign configuration_ok = guard_configuration_ok && typed_configuration_ok;
    // Fresh legal captures require the actual backing mount. These gates
    // never cancel a registered offer or acknowledge a pending terminal.
    wire fresh_open = configuration_ok && backing_windows_ok && media_open && !media_format_fault;
    VX_p2_upper_clean_mesh_channel u_transport (
        .clk, .reset, .media_open(fresh_open), .slice_parked, .qos_cfg,
        .core_req, .core_req_ready, .core_rsp, .core_rsp_ready,
        .slice_req, .slice_req_ready, .slice_rsp, .slice_rsp_ready,
        .core_busy, .core_protocol_fault, .configuration_ok(guard_configuration_ok),
        .mesh_deadlock, .mesh_ecc_ue, .mesh_perf,
        .accepted_local_hits, .forwarded_remote, .unsupported_traffic
    );

    VX_p2_upper_clean_rs_slices_top u_coherent_slices (
        .clk, .reset, .req_in(slice_req), .req_ready(slice_req_ready),
        .rsp_out(slice_rsp), .rsp_out_ready(slice_rsp_ready),
        .rsp_reason, .rsp_storage_valid, .rsp_storage_status, .coherent_protocol_fault,
        .ecc_status_out, .perf_cnt_out,
        .dir_obs_upd_valid_out, .dir_obs_upd_addr_out, .dir_obs_prev_state_out,
        .dir_obs_new_entry_out, .dir_obs_cause_op_out,
        .dir_obs_cur_sharer_vec_out, .dir_obs_cur_dir_state_out,
        .media_format_valid, .media_format_ready, .media_format, .storage_format,
        .media_open, .media_format_fault, .configuration_ok(typed_configuration_ok), .backing_windows_ok,
        .slice_busy, .slice_parked, .lane_protocol_fault, .owner_protocol_fault, .backing_protocol_fault,
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank,
        .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault, .lane_guard_protocol_fault,
        .router_protocol_fault, .span_protocol_fault, .patrol_protocol_fault
    );
endmodule
