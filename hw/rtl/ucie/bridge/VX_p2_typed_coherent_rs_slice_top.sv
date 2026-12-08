// SPDX-License-Identifier: Apache-2.0
//
// Opt-in local two-slice coherent interface to the typed RS storage backend.
// No mesh, dual-die, snoop service, upper coherent requests, or default P2
// routing is selected here. The projected slice keeps stock directory,
// order and sharer authority; the backend keeps the actual data and media
// ownership behind its typed storage settlement channel.
module VX_p2_typed_coherent_rs_slice_top import VX_l2_moesi_pkg::*; (
    input wire clk,
    input wire reset,

    input  wire l2_coh_req_t [1:0] req_in,
    output wire [1:0] req_ready,
    output wire l2_coh_rsp_t [1:0] rsp_out,
    input  wire [1:0] rsp_out_ready,
    output wire [1:0][2:0] rsp_reason,
    output wire [1:0] rsp_storage_valid,
    output wire [1:0][3:0] rsp_storage_status,
    output wire [1:0] coherent_protocol_fault,
    output wire l2_ecc_status_t [1:0] ecc_status_out,
    output wire l2_perf_cnt_t [1:0] perf_cnt_out,
    output wire [1:0] dir_obs_upd_valid_out,
    output wire [1:0][L2_PA_W-1:0] dir_obs_upd_addr_out,
    output wire moesi_dir_state_e [1:0] dir_obs_prev_state_out,
    output wire l2_dir_entry_t [1:0] dir_obs_new_entry_out,
    output wire coh_req_op_e [1:0] dir_obs_cause_op_out,
    output wire [1:0][L2_MAX_SHARERS-1:0] dir_obs_cur_sharer_vec_out,
    output wire moesi_dir_state_e [1:0] dir_obs_cur_dir_state_out,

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

    wire [1:0] coherent_configuration_ok, coherent_busy, backend_busy, backend_parked;
    wire backend_configuration_ok;
    wire storage_admit = media_open && backend_configuration_ok && backing_windows_ok
        && !media_format_fault;
    assign configuration_ok = backend_configuration_ok && (&coherent_configuration_ok);
    assign slice_busy = coherent_busy | backend_busy;
    assign slice_parked = backend_parked | lane_protocol_fault | owner_protocol_fault | backing_protocol_fault;

    wire [1:0] storage_cmd_valid;
    wire [1:0] storage_cmd_ready;
    wire VX_l2_moesi_pkg::coh_req_op_e [1:0] storage_cmd_op;
    wire [1:0][7:0] storage_cmd_id;
    wire [1:0][4:0] storage_cmd_src_node;
    wire [1:0] storage_cmd_src_die;
    wire [1:0][47:0] storage_cmd_addr;
    wire [1:0][2:0] storage_cmd_partition;
    wire [1:0][1:0] storage_cmd_sector_mask;
    wire [1:0][511:0] storage_cmd_data;
    wire [1:0][1:0] storage_cmd_repl_way;
    wire [1:0] storage_cmd_putm_authorized;
    wire [1:0] storage_rsp_valid;
    wire [1:0] storage_rsp_ready;
    wire [1:0][3:0] storage_rsp_status;
    wire VX_l2_moesi_pkg::coh_req_op_e [1:0] storage_rsp_op;
    wire [1:0][7:0] storage_rsp_id;
    wire [1:0][4:0] storage_rsp_src_node;
    wire [1:0] storage_rsp_src_die;
    wire [1:0][47:0] storage_rsp_addr;
    wire [1:0][2:0] storage_rsp_partition;
    wire [1:0][1:0] storage_rsp_sector_mask;
    wire [1:0][1:0] storage_rsp_way;
    wire [1:0][511:0] storage_rsp_data;
    wire [1:0] storage_rsp_dirty;
    wire [1:0] storage_rsp_ecc_ce;
    wire [1:0] storage_rsp_ecc_ue;

    for (genvar s = 0; s < NUM_SLICES; ++s) begin : g_slice
        VX_l2_coh_paired_sector_typed_slice_top #(
            .SLICE_ID(s), .TRUSTED_PARTITION(TRUSTED_PARTITIONS[s]),
            .WINDOW_BASE(WINDOW_BASE[s]), .WINDOW_END(WINDOW_END[s]), .REPL_WAY(2'd2)
        ) u_slice (
            .clk, .reset, .req_in(req_in[s]), .req_ready(req_ready[s]),
            .rsp_out(rsp_out[s]), .rsp_out_ready(rsp_out_ready[s]),
            .rsp_reason(rsp_reason[s]), .rsp_storage_valid(rsp_storage_valid[s]),
            .rsp_storage_status(rsp_storage_status[s]),
            .storage_admit, .storage_parked(slice_parked[s]),
            .configuration_ok(coherent_configuration_ok[s]), .profile_busy(coherent_busy[s]),
            .profile_protocol_fault(coherent_protocol_fault[s]),
            .ecc_status_out(ecc_status_out[s]), .perf_cnt_out(perf_cnt_out[s]),
            .dir_obs_upd_valid_out(dir_obs_upd_valid_out[s]), .dir_obs_upd_addr_out(dir_obs_upd_addr_out[s]),
            .dir_obs_prev_state_out(dir_obs_prev_state_out[s]), .dir_obs_new_entry_out(dir_obs_new_entry_out[s]),
            .dir_obs_cause_op_out(dir_obs_cause_op_out[s]), .dir_obs_cur_sharer_vec_out(dir_obs_cur_sharer_vec_out[s]),
            .dir_obs_cur_dir_state_out(dir_obs_cur_dir_state_out[s]),
            .storage_cmd_valid(storage_cmd_valid[s]),
            .storage_cmd_ready(storage_cmd_ready[s]),
            .storage_cmd_op(storage_cmd_op[s]),
            .storage_cmd_id(storage_cmd_id[s]),
            .storage_cmd_src_node(storage_cmd_src_node[s]),
            .storage_cmd_src_die(storage_cmd_src_die[s]),
            .storage_cmd_addr(storage_cmd_addr[s]),
            .storage_cmd_partition(storage_cmd_partition[s]),
            .storage_cmd_sector_mask(storage_cmd_sector_mask[s]),
            .storage_cmd_data(storage_cmd_data[s]),
            .storage_cmd_repl_way(storage_cmd_repl_way[s]),
            .storage_cmd_putm_authorized(storage_cmd_putm_authorized[s]),
            .storage_rsp_valid(storage_rsp_valid[s]),
            .storage_rsp_ready(storage_rsp_ready[s]),
            .storage_rsp_status(storage_rsp_status[s]),
            .storage_rsp_op(storage_rsp_op[s]),
            .storage_rsp_id(storage_rsp_id[s]),
            .storage_rsp_src_node(storage_rsp_src_node[s]),
            .storage_rsp_src_die(storage_rsp_src_die[s]),
            .storage_rsp_addr(storage_rsp_addr[s]),
            .storage_rsp_partition(storage_rsp_partition[s]),
            .storage_rsp_sector_mask(storage_rsp_sector_mask[s]),
            .storage_rsp_way(storage_rsp_way[s]),
            .storage_rsp_data(storage_rsp_data[s]),
            .storage_rsp_dirty(storage_rsp_dirty[s]),
            .storage_rsp_ecc_ce(storage_rsp_ecc_ce[s]),
            .storage_rsp_ecc_ue(storage_rsp_ecc_ue[s])
        );
    end

    // Parameter/ownership/window policy in this backend is unchanged from
    // the mounted typed-storage profile. Directory proof supplies PUTM
    // authority, and only that per-slice wire feeds the backend command.
    VX_p2_typed_rs_storage_backend_top u_storage (
        .clk, .reset,
        .cmd_valid(storage_cmd_valid),
        .cmd_ready(storage_cmd_ready),
        .cmd_op(storage_cmd_op),
        .cmd_id(storage_cmd_id),
        .cmd_src_node(storage_cmd_src_node),
        .cmd_src_die(storage_cmd_src_die),
        .cmd_addr(storage_cmd_addr),
        .cmd_partition(storage_cmd_partition),
        .cmd_sector_mask(storage_cmd_sector_mask),
        .cmd_data(storage_cmd_data),
        .cmd_repl_way(storage_cmd_repl_way),
        .cmd_putm_authorized(storage_cmd_putm_authorized),
        .rsp_valid(storage_rsp_valid),
        .rsp_ready(storage_rsp_ready),
        .rsp_status(storage_rsp_status),
        .rsp_op(storage_rsp_op),
        .rsp_id(storage_rsp_id),
        .rsp_src_node(storage_rsp_src_node),
        .rsp_src_die(storage_rsp_src_die),
        .rsp_addr(storage_rsp_addr),
        .rsp_partition(storage_rsp_partition),
        .rsp_sector_mask(storage_rsp_sector_mask),
        .rsp_way(storage_rsp_way),
        .rsp_data(storage_rsp_data),
        .rsp_dirty(storage_rsp_dirty),
        .rsp_ecc_ce(storage_rsp_ecc_ce),
        .rsp_ecc_ue(storage_rsp_ecc_ue),
        .media_format_valid, .media_format_ready, .media_format, .storage_format,
        .media_open, .media_format_fault, .configuration_ok(backend_configuration_ok), .backing_windows_ok,
        .slice_busy(backend_busy), .slice_parked(backend_parked), .lane_protocol_fault, .owner_protocol_fault,
        .backing_protocol_fault, .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op,
        .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token,
        .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write,
        .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue,
        .phy_protocol_fault, .guard_protocol_fault, .lane_guard_protocol_fault, .router_protocol_fault,
        .span_protocol_fault, .patrol_protocol_fault
    );
endmodule
