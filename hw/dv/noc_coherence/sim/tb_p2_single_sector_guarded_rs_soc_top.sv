// SPDX-License-Identifier: Apache-2.0
//
// Passive verifier for the opt-in single-die P2-to-RS composition.
// Only public interfaces drive the device. All hierarchical references below
// read existing wires; no grants, counters, transport or memory are replaced.
module tb_p2_single_sector_guarded_rs_soc_top (
    // Clock and normal local NoC scheduling configuration.
    input  wire clk,
    input  wire reset,
    input  VX_noc_pkg::noc_qos_cfg_t qos_cfg,

    // Original core ports; fieldwise representation of the single-die typed transaction.
    input  wire [1:0] core_req_valid,
    output wire [1:0] core_req_ready,
    input  wire [7:0] core_req_id [2],
    input  wire [4:0] core_req_op [2],
    input  wire [47:0] core_req_addr [2],
    input  wire [1:0] core_req_sector [2],
    input  wire [511:0] core_req_data [2],
    input  wire [2:0] core_req_partition [2],
    input  wire [1:0] core_req_qos [2],
    output wire [1:0] core_rsp_valid,
    input  wire [1:0] core_rsp_ready,
    output wire [7:0] core_rsp_id [2],
    output wire [4:0] core_rsp_src [2],
    output wire [4:0] core_rsp_dst [2],
    output wire [3:0] core_rsp_op [2],
    output wire [2:0] core_rsp_state [2],
    output wire [47:0] core_rsp_addr [2],
    output wire [511:0] core_rsp_data [2],
    output wire [1:0] core_rsp_sector [2],
    output wire [1:0] core_rsp_dirty,
    output wire [1:0] core_rsp_ecc_ce,
    output wire [1:0] core_rsp_ecc_ue,
    output wire [1:0] core_rsp_poison,
    output wire [1:0] core_snp_valid,
    input  wire [1:0] core_snp_ready,
    output wire [7:0] core_snp_id [2],
    output wire [4:0] core_snp_target [2],
    output wire [15:0] core_snp_mask [2],
    output wire [3:0] core_snp_op [2],
    output wire [47:0] core_snp_addr [2],
    output wire [1:0] core_snp_need_data,
    input  wire [1:0] core_snp_rsp_valid,
    output wire [1:0] core_snp_rsp_ready,
    input  wire [7:0] core_snp_rsp_id [2],
    input  wire [4:0] core_snp_rsp_dst [2],
    input  wire [3:0] core_snp_rsp_op [2],
    input  wire [2:0] core_snp_rsp_state [2],
    input  wire [47:0] core_snp_rsp_addr [2],
    input  wire [511:0] core_snp_rsp_data [2],
    input  wire [1:0] core_snp_rsp_sector [2],
    input  wire [1:0] core_snp_rsp_dirty,

    // Actual product mount and separately held typed write receipt (not a core reply).
    input  wire media_format_valid,
    output wire media_format_ready,
    input  wire [1:0] media_format,
    output wire [1:0] storage_format,
    output wire media_open,
    output wire media_format_fault,
    output wire configuration_ok,
    output wire backing_windows_ok,
    output wire [1:0] write_receipt_valid,
    input  wire [1:0] write_receipt_ready,
    output wire [7:0] write_receipt_id [2],
    output wire [47:0] write_receipt_addr [2],
    output wire [2:0] write_receipt_partition [2],
    output wire [63:0] write_receipt_strobe [2],
    output wire [2:0] write_receipt_status [2],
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

    // External modeled physical interface. No driver for an internal backing port.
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
    output wire [3:0] patrol_protocol_fault,

    // Read-only observations: horizontal directional link (0 eastbound, 1 westbound), NIU ejection, and post-hash slice.
    output wire [1:0] noc_hop_valid,
    output wire [2:0] noc_hop_vn [2],
    output wire [1:0] noc_hop_type [2],
    output wire [7:0] noc_hop_id [2],
    output wire [4:0] noc_hop_op [2],
    output wire [3:0] noc_hop_src_x [2],
    output wire [3:0] noc_hop_dst_x [2],
    output wire [47:0] noc_hop_head_addr [2],
    output wire [1:0] mesh_req_valid,
    output wire [1:0] mesh_req_ready,
    output wire [7:0] mesh_req_id [2],
    output wire [4:0] mesh_req_op [2],
    output wire [47:0] mesh_req_addr [2],
    output wire [4:0] mesh_req_src [2],
    output wire [1:0] slice_req_valid,
    output wire [1:0] slice_req_ready,
    output wire [7:0] slice_req_id [2],
    output wire [4:0] slice_req_op [2],
    output wire [47:0] slice_req_addr [2],
    output wire [4:0] slice_req_src [2],
    output wire [1:0] slice_req_sector [2],
    output wire [2:0] slice_req_partition [2],
    output wire [511:0] slice_req_data [2],
    output wire [1:0] slice_rsp_valid,
    output wire [1:0] slice_rsp_ready,
    output wire [7:0] slice_rsp_id [2],
    output wire [3:0] slice_rsp_op [2],
    output wire [47:0] slice_rsp_addr [2],
    output wire [4:0] slice_rsp_dst [2],
    output wire [1:0] slice_rsp_poison,

    // Read-only observations: actual MOESI fill/SLC operations and original dirty WB FIFO.
    output wire [1:0] fill_req_valid,
    output wire [1:0] fill_req_ready,
    output wire [7:0] fill_req_id [2],
    output wire [47:0] fill_req_addr [2],
    output wire [2:0] fill_req_partition [2],
    output wire [1:0] slc_cmd_valid,
    output wire [1:0] slc_cmd_ready,
    output wire [1:0] slc_cmd_fill,
    output wire [1:0] slc_cmd_write,
    output wire [1:0] slc_cmd_evict,
    output wire [7:0] slc_cmd_id [2],
    output wire [47:0] slc_cmd_addr [2],
    output wire [1:0] slc_cmd_sector [2],
    output wire [511:0] slc_cmd_data [2],
    output wire [1:0] slc_rsp_valid,
    output wire [1:0] slc_rsp_ready,
    output wire [1:0] slc_rsp_hit,
    output wire [1:0] slc_rsp_dirty,
    output wire [1:0] slc_rsp_ecc_ue,
    output wire [7:0] slc_rsp_id [2],
    output wire [511:0] slc_rsp_data [2],
    output wire [1:0] wb_enq_fire,
    output wire [7:0] wb_enq_id [2],
    output wire [47:0] wb_enq_addr [2],
    output wire [511:0] wb_enq_data [2],
    output wire [2:0] wb_enq_partition [2],
    output wire [1:0] wb_enq_poison,
    output wire [1:0] wb_offer_valid,
    output wire [1:0] wb_offer_ready,
    output wire [1:0] wb_drain_fire,
    output wire [1:0] wb_occupancy [2],
    output wire [1:0] wb_cam_hit,
    output wire [1:0] array_write_fire,
    output wire [1:0] array_victim_read_fire,

    // Read-only observations: old slice, new exclusive owner, and actual P97 typed edges.
    output wire [1:0] owner_in_valid,
    output wire [1:0] owner_in_ready,
    output wire [1:0] owner_in_write,
    output wire [1:0] owner_in_poison,
    output wire [7:0] owner_in_id [2],
    output wire [47:0] owner_in_addr [2],
    output wire [511:0] owner_in_data [2],
    output wire [63:0] owner_in_strobe [2],
    output wire [2:0] owner_in_partition [2],
    output wire [1:0] owner_read_valid,
    output wire [1:0] owner_read_ready,
    output wire [1:0] owner_read_error,
    output wire [1:0] owner_read_poison,
    output wire [7:0] owner_read_id [2],
    output wire [47:0] owner_read_addr [2],
    output wire [511:0] owner_read_data [2],
    output wire [1:0] backing_req_valid,
    output wire [1:0] backing_req_ready,
    output wire [1:0] backing_req_write,
    output wire [1:0] backing_req_poison,
    output wire [7:0] backing_req_id [2],
    output wire [47:0] backing_req_addr [2],
    output wire [511:0] backing_req_data [2],
    output wire [63:0] backing_req_strobe [2],
    output wire [2:0] backing_req_partition [2],
    output wire [1:0] backing_rsp_valid,
    output wire [1:0] backing_rsp_ready,
    output wire [1:0] backing_rsp_error,
    output wire [1:0] backing_rsp_poison,
    output wire [7:0] backing_rsp_id [2],
    output wire [47:0] backing_rsp_addr [2],
    output wire [511:0] backing_rsp_data [2],

    // Read-only observations: P97 client identity, owned stripe (two foreground clients), and native guard/controller.
    output wire [1:0] fg_req_valid,
    output wire [1:0] fg_req_ready,
    output wire [1:0] fg_req_write,
    output wire [25:0] fg_req_beat [2],
    output wire [7:0] fg_req_tag [2],
    output wire [511:0] fg_req_data [2],
    output wire [63:0] fg_req_strobe [2],
    output wire [1:0] fg_rsp_valid,
    output wire [1:0] fg_rsp_ready,
    output wire [1:0] fg_rsp_write,
    output wire [1:0] fg_rsp_corrected,
    output wire [1:0] fg_rsp_error,
    output wire [7:0] fg_rsp_tag [2],
    output wire [511:0] fg_rsp_data [2],
    output wire [1:0] lane_req_valid [4],
    output wire [1:0] lane_req_ready [4],
    output wire [1:0] lane_req_op [4] [2],
    output wire [23:0] lane_req_beat [4] [2],
    output wire [7:0] lane_req_tag [4] [2],
    output wire [1:0] lane_rsp_valid [4],
    output wire [1:0] lane_rsp_ready [4],
    output wire [1:0] lane_rsp_op [4] [2],
    output wire [7:0] lane_rsp_tag [4] [2],
    output wire [1:0] lane_rsp_corrected [4],
    output wire [1:0] lane_rsp_error [4],
    output wire [3:0] native_req_valid,
    output wire [3:0] native_req_ready,
    output wire [3:0] native_req_write,
    output wire [23:0] native_req_beat [4],
    output wire [7:0] native_req_tag [4],
    output wire [511:0] native_req_data [4],
    output wire [3:0] native_rsp_valid,
    output wire [3:0] native_rsp_ready,
    output wire [3:0] native_rsp_write,
    output wire [7:0] native_rsp_tag [4],
    output wire [3:0] native_rsp_corrected,
    output wire [3:0] native_rsp_error,
    output wire [511:0] native_rsp_data [4],

    output wire [1:0] core_admission_busy,
    output wire [1:0] core_admission_protocol_fault,
    output wire [1:0] guard_pass_valid,
    output wire [1:0] guard_pass_ready,
    output wire [7:0] guard_pass_id [2],
    output wire [47:0] guard_pass_addr [2],
    output wire [1:0] guard_stock_rsp_valid,
    output wire [1:0] guard_stock_rsp_ready,
    output wire [7:0] guard_stock_rsp_id [2],
    output wire [47:0] guard_stock_rsp_addr [2]
);
    import VX_l2_moesi_pkg::*;
    import VX_noc_pkg::*;

    wire l2_coh_req_t [1:0] core_req;
    wire l2_coh_snp_t [1:0] core_snp;
    wire l2_coh_rsp_t [1:0] core_rsp, core_snp_rsp;
    wire [1:0][7:0] write_receipt_id_w;
    wire [1:0][47:0] write_receipt_addr_w;
    wire [1:0][2:0] write_receipt_partition_w, write_receipt_status_w;
    wire [1:0][63:0] write_receipt_strobe_w;

    VX_p2_single_sector_guarded_rs_soc_top u_dut (
        .clk, .reset, .qos_cfg,
        .core_req_in(core_req), .core_req_ready, .core_snp_out(core_snp),
        .core_snp_ready, .core_snp_rsp_in(core_snp_rsp), .core_snp_rsp_ready,
        .core_rsp_out(core_rsp), .core_rsp_ready, .media_format_valid,
        .media_format_ready, .media_format, .storage_format,
        .media_open, .media_format_fault, .configuration_ok,
        .backing_windows_ok, .write_receipt_valid, .write_receipt_ready,
        .write_receipt_id(write_receipt_id_w), .write_receipt_addr(write_receipt_addr_w), .write_receipt_partition(write_receipt_partition_w),
        .write_receipt_strobe(write_receipt_strobe_w), .write_receipt_status(write_receipt_status_w), .owner_busy,
        .owner_backing_owed, .owner_parked, .owner_protocol_fault,
        .backing_slice_parked, .backing_slice_protocol_fault, .noc_deadlock_alert,
        .noc_ecc_ue_alert, .l2_ecc_status_out, .telemetry_out,
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op,
        .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid,
        .phy_cpl_ready, .phy_cpl_write, .phy_cpl_token,
        .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue,
        .core_admission_busy, .core_admission_protocol_fault,
        .phy_protocol_fault, .guard_protocol_fault, .lane_guard_protocol_fault,
        .router_protocol_fault, .span_protocol_fault, .patrol_protocol_fault
    );

    for (genvar s = 0; s < 2; ++s) begin : g_endpoint
        // Observe only; the guard and frozen SoC own these handshakes.
        assign guard_pass_valid[s] = u_dut.admitted_req[s].valid;
        assign guard_pass_ready[s] = u_dut.admitted_req_ready[s];
        assign guard_pass_id[s] = u_dut.admitted_req[s].txn_id;
        assign guard_pass_addr[s] = u_dut.admitted_req[s].addr;
        assign guard_stock_rsp_valid[s] = u_dut.original_rsp[s].valid;
        assign guard_stock_rsp_ready[s] = u_dut.original_rsp_ready[s];
        assign guard_stock_rsp_id[s] = u_dut.original_rsp[s].txn_id;
        assign guard_stock_rsp_addr[s] = u_dut.original_rsp[s].addr;
        // This is the normal same-die core profile, not a packet generator.
        // AMOs, external poison, and ECC insertion aren't driven by this fixture.
        assign core_req[s] = '{
            valid: core_req_valid[s], txn_id: core_req_id[s],
            src_node: L2_NODE_ID_W'(s), src_die: 1'b0,
            op: coh_req_op_e'(core_req_op[s]), amo_op: L2_AMO_NONE, dtype: L2_DTYPE_INT32,
            addr: core_req_addr[s], sector_mask: core_req_sector[s], wdata: core_req_data[s],
            cmp_data: 64'b0, mig_part_id: core_req_partition[s], qos: core_req_qos[s], poison: 1'b0
        };
        assign core_snp_rsp[s] = '{
            valid: core_snp_rsp_valid[s], txn_id: core_snp_rsp_id[s],
            src_node: L2_NODE_ID_W'(s), dst_node: core_snp_rsp_dst[s],
            rsp_op: coh_rsp_op_e'(core_snp_rsp_op[s]), grant_state: moesi_stable_e'(core_snp_rsp_state[s]),
            addr: core_snp_rsp_addr[s], data: core_snp_rsp_data[s], sector_mask: core_snp_rsp_sector[s],
            dirty: core_snp_rsp_dirty[s], ecc_ce: 1'b0, ecc_ue: 1'b0, poison: 1'b0
        };

        assign core_rsp_valid[s] = core_rsp[s].valid;
        assign core_rsp_id[s] = core_rsp[s].txn_id;
        assign core_rsp_src[s] = core_rsp[s].src_node;
        assign core_rsp_dst[s] = core_rsp[s].dst_node;
        assign core_rsp_op[s] = core_rsp[s].rsp_op;
        assign core_rsp_state[s] = core_rsp[s].grant_state;
        assign core_rsp_addr[s] = core_rsp[s].addr;
        assign core_rsp_data[s] = core_rsp[s].data;
        assign core_rsp_sector[s] = core_rsp[s].sector_mask;
        assign core_rsp_dirty[s] = core_rsp[s].dirty;
        assign core_rsp_ecc_ce[s] = core_rsp[s].ecc_ce;
        assign core_rsp_ecc_ue[s] = core_rsp[s].ecc_ue;
        assign core_rsp_poison[s] = core_rsp[s].poison;
        assign core_snp_valid[s] = core_snp[s].valid;
        assign core_snp_id[s] = core_snp[s].txn_id;
        assign core_snp_target[s] = core_snp[s].tgt_node;
        assign core_snp_mask[s] = core_snp[s].tgt_mask;
        assign core_snp_op[s] = core_snp[s].snp_op;
        assign core_snp_addr[s] = core_snp[s].addr;
        assign core_snp_need_data[s] = core_snp[s].need_data;

        assign write_receipt_id[s] = write_receipt_id_w[s];
        assign write_receipt_addr[s] = write_receipt_addr_w[s];
        assign write_receipt_partition[s] = write_receipt_partition_w[s];
        assign write_receipt_strobe[s] = write_receipt_strobe_w[s];
        assign write_receipt_status[s] = write_receipt_status_w[s];

        assign mesh_req_valid[s] = u_dut.u_frozen.u_soc.niu_req_out_w[s].valid;
        assign mesh_req_ready[s] = u_dut.u_frozen.u_soc.niu_req_out_ready_w[s];
        assign mesh_req_id[s] = u_dut.u_frozen.u_soc.niu_req_out_w[s].txn_id;
        assign mesh_req_op[s] = u_dut.u_frozen.u_soc.niu_req_out_w[s].op;
        assign mesh_req_addr[s] = u_dut.u_frozen.u_soc.niu_req_out_w[s].addr;
        assign mesh_req_src[s] = u_dut.u_frozen.u_soc.niu_req_out_w[s].src_node;
        assign slice_req_valid[s] = u_dut.u_frozen.u_soc.u_l2_cluster.slice_req_in_w[s].valid;
        assign slice_req_ready[s] = u_dut.u_frozen.u_soc.u_l2_cluster.slice_req_ready_w[s];
        assign slice_req_id[s] = u_dut.u_frozen.u_soc.u_l2_cluster.slice_req_in_w[s].txn_id;
        assign slice_req_op[s] = u_dut.u_frozen.u_soc.u_l2_cluster.slice_req_in_w[s].op;
        assign slice_req_addr[s] = u_dut.u_frozen.u_soc.u_l2_cluster.slice_req_in_w[s].addr;
        assign slice_req_src[s] = u_dut.u_frozen.u_soc.u_l2_cluster.slice_req_in_w[s].src_node;
        assign slice_req_sector[s] = u_dut.u_frozen.u_soc.u_l2_cluster.slice_req_in_w[s].sector_mask;
        assign slice_req_partition[s] = u_dut.u_frozen.u_soc.u_l2_cluster.slice_req_in_w[s].mig_part_id;
        assign slice_req_data[s] = u_dut.u_frozen.u_soc.u_l2_cluster.slice_req_in_w[s].wdata;
        assign slice_rsp_valid[s] = u_dut.u_frozen.u_soc.l2_rsp_out_w[s].valid;
        assign slice_rsp_ready[s] = u_dut.u_frozen.u_soc.l2_rsp_out_ready_w[s];
        assign slice_rsp_id[s] = u_dut.u_frozen.u_soc.l2_rsp_out_w[s].txn_id;
        assign slice_rsp_op[s] = u_dut.u_frozen.u_soc.l2_rsp_out_w[s].rsp_op;
        assign slice_rsp_addr[s] = u_dut.u_frozen.u_soc.l2_rsp_out_w[s].addr;
        assign slice_rsp_dst[s] = u_dut.u_frozen.u_soc.l2_rsp_out_w[s].dst_node;
        assign slice_rsp_poison[s] = u_dut.u_frozen.u_soc.l2_rsp_out_w[s].poison;

        assign fill_req_valid[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.fsm_fill_mem_req.valid;
        assign fill_req_ready[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.fsm_fill_mem_req_ready;
        assign fill_req_id[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.fsm_fill_mem_req.txn_id;
        assign fill_req_addr[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.fsm_fill_mem_req.addr;
        assign fill_req_partition[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.fsm_fill_mem_req.mig_part_id;
        assign slc_cmd_valid[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_cmd_valid;
        assign slc_cmd_ready[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_cmd_ready;
        assign slc_cmd_fill[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_cmd_is_fill;
        assign slc_cmd_write[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_cmd_is_write;
        assign slc_cmd_evict[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_cmd_is_evict;
        assign slc_cmd_id[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_cmd_txn_id;
        assign slc_cmd_addr[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_cmd_addr;
        assign slc_cmd_sector[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_cmd_sector_mask;
        assign slc_cmd_data[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_cmd_wdata;
        assign slc_rsp_valid[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_rsp_valid;
        assign slc_rsp_ready[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_rsp_ready;
        assign slc_rsp_hit[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_rsp_hit;
        assign slc_rsp_dirty[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_rsp_dirty;
        assign slc_rsp_ecc_ue[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_rsp_ecc_ue;
        assign slc_rsp_id[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_rsp_txn_id;
        assign slc_rsp_data[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_rsp_rdata;

        assign wb_enq_fire[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.u_slc_datapath.u_wb_buffer.do_enq;
        assign wb_enq_id[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.u_slc_datapath.u_wb_buffer.enq_txn_id;
        assign wb_enq_addr[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.u_slc_datapath.u_wb_buffer.enq_addr;
        assign wb_enq_data[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.u_slc_datapath.u_wb_buffer.enq_data;
        assign wb_enq_partition[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.u_slc_datapath.u_wb_buffer.enq_mig_part_id;
        assign wb_enq_poison[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.u_slc_datapath.u_wb_buffer.enq_poison;
        assign wb_offer_valid[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_wb_mem_req.valid;
        assign wb_offer_ready[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.slc_wb_mem_req_ready;
        assign wb_drain_fire[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.u_slc_datapath.u_wb_buffer.do_drain;
        assign wb_occupancy[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.u_slc_datapath.u_wb_buffer.wb_occ_count;
        assign wb_cam_hit[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.u_slc_datapath.u_wb_buffer.snoop_hit;
        assign array_write_fire[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.u_slc_datapath.arb_demand_valid && u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.u_slc_datapath.arb_demand_ready
            && u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.u_slc_datapath.arb_demand_write;
        assign array_victim_read_fire[s] = u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.u_slc_datapath.arb_wb_rd_valid && u_dut.u_frozen.u_soc.u_l2_cluster.g_coh_slices[s].u_coh_slice.u_slc_datapath.arb_wb_rd_ready;

        assign owner_in_valid[s] = u_dut.u_frozen.p2_req[s].valid;
        assign owner_in_ready[s] = u_dut.u_frozen.p2_req_ready[s];
        assign owner_in_write[s] = u_dut.u_frozen.p2_req[s].is_write;
        assign owner_in_poison[s] = u_dut.u_frozen.p2_req[s].poison;
        assign owner_in_id[s] = u_dut.u_frozen.p2_req[s].txn_id;
        assign owner_in_addr[s] = u_dut.u_frozen.p2_req[s].addr;
        assign owner_in_data[s] = u_dut.u_frozen.p2_req[s].wdata;
        assign owner_in_strobe[s] = u_dut.u_frozen.p2_req[s].wstrb;
        assign owner_in_partition[s] = u_dut.u_frozen.p2_req[s].mig_part_id;
        assign owner_read_valid[s] = u_dut.u_frozen.p2_read_rsp[s].valid;
        assign owner_read_ready[s] = u_dut.u_frozen.p2_read_rsp_ready[s];
        assign owner_read_error[s] = u_dut.u_frozen.p2_read_rsp[s].err;
        assign owner_read_poison[s] = u_dut.u_frozen.p2_read_rsp[s].poison;
        assign owner_read_id[s] = u_dut.u_frozen.p2_read_rsp[s].txn_id;
        assign owner_read_addr[s] = u_dut.u_frozen.p2_read_rsp[s].addr;
        assign owner_read_data[s] = u_dut.u_frozen.p2_read_rsp[s].rdata;
        assign backing_req_valid[s] = u_dut.u_frozen.backing_req[s].valid;
        assign backing_req_ready[s] = u_dut.u_frozen.backing_req_ready[s];
        assign backing_req_write[s] = u_dut.u_frozen.backing_req[s].is_write;
        assign backing_req_poison[s] = u_dut.u_frozen.backing_req[s].poison;
        assign backing_req_id[s] = u_dut.u_frozen.backing_req[s].txn_id;
        assign backing_req_addr[s] = u_dut.u_frozen.backing_req[s].addr;
        assign backing_req_data[s] = u_dut.u_frozen.backing_req[s].wdata;
        assign backing_req_strobe[s] = u_dut.u_frozen.backing_req[s].wstrb;
        assign backing_req_partition[s] = u_dut.u_frozen.backing_req[s].mig_part_id;
        assign backing_rsp_valid[s] = u_dut.u_frozen.backing_rsp[s].valid;
        assign backing_rsp_ready[s] = u_dut.u_frozen.backing_rsp_ready[s];
        assign backing_rsp_error[s] = u_dut.u_frozen.backing_rsp[s].err;
        assign backing_rsp_poison[s] = u_dut.u_frozen.backing_rsp[s].poison;
        assign backing_rsp_id[s] = u_dut.u_frozen.backing_rsp[s].txn_id;
        assign backing_rsp_addr[s] = u_dut.u_frozen.backing_rsp[s].addr;
        assign backing_rsp_data[s] = u_dut.u_frozen.backing_rsp[s].rdata;

        assign fg_req_valid[s] = u_dut.u_frozen.u_backing.fg_req_valid[s];
        assign fg_req_ready[s] = u_dut.u_frozen.u_backing.fg_req_ready[s];
        assign fg_req_write[s] = u_dut.u_frozen.u_backing.fg_req_write[s];
        assign fg_req_beat[s] = u_dut.u_frozen.u_backing.fg_req_beat[s];
        assign fg_req_tag[s] = u_dut.u_frozen.u_backing.fg_req_tag[s];
        assign fg_req_data[s] = u_dut.u_frozen.u_backing.fg_req_data[s];
        assign fg_req_strobe[s] = u_dut.u_frozen.u_backing.fg_req_strobe[s];
        assign fg_rsp_valid[s] = u_dut.u_frozen.u_backing.fg_rsp_valid[s];
        assign fg_rsp_ready[s] = u_dut.u_frozen.u_backing.fg_rsp_ready[s];
        assign fg_rsp_write[s] = u_dut.u_frozen.u_backing.fg_rsp_write[s];
        assign fg_rsp_corrected[s] = u_dut.u_frozen.u_backing.fg_rsp_corrected[s];
        assign fg_rsp_error[s] = u_dut.u_frozen.u_backing.fg_rsp_error[s];
        assign fg_rsp_tag[s] = u_dut.u_frozen.u_backing.fg_rsp_tag[s];
        assign fg_rsp_data[s] = u_dut.u_frozen.u_backing.fg_rsp_data[s];
    end

    // These are actual valid flits entering the far end of the registered link.
    // Sample head_addr for HEAD/HEAD_TAIL (tail payload is data, not an address).
    assign noc_hop_valid[0] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[1][PORT_WEST].valid;
    assign noc_hop_vn[0] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[1][PORT_WEST].hdr.vn;
    assign noc_hop_type[0] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[1][PORT_WEST].hdr.flit_type;
    assign noc_hop_id[0] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[1][PORT_WEST].hdr.pkt_id;
    assign noc_hop_op[0] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[1][PORT_WEST].hdr.coh_op;
    assign noc_hop_src_x[0] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[1][PORT_WEST].hdr.src.x;
    assign noc_hop_dst_x[0] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[1][PORT_WEST].hdr.dst.x;
    assign noc_hop_head_addr[0] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[1][PORT_WEST].payload[47:0];
    assign noc_hop_valid[1] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[0][PORT_EAST].valid;
    assign noc_hop_vn[1] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[0][PORT_EAST].hdr.vn;
    assign noc_hop_type[1] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[0][PORT_EAST].hdr.flit_type;
    assign noc_hop_id[1] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[0][PORT_EAST].hdr.pkt_id;
    assign noc_hop_op[1] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[0][PORT_EAST].hdr.coh_op;
    assign noc_hop_src_x[1] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[0][PORT_EAST].hdr.src.x;
    assign noc_hop_dst_x[1] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[0][PORT_EAST].hdr.dst.x;
    assign noc_hop_head_addr[1] = u_dut.u_frozen.u_soc.u_noc_mesh.rtr_in_flit[0][PORT_EAST].payload[47:0];

    for (genvar l = 0; l < 4; ++l) begin : g_stripe
        assign lane_req_valid[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.lane_req_valid[l][1:0];
        assign lane_req_ready[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.lane_req_ready[l][1:0];
        assign lane_rsp_valid[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.lane_rsp_valid[l][1:0];
        assign lane_rsp_ready[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.lane_rsp_ready[l][1:0];
        assign lane_rsp_corrected[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.lane_rsp_corrected[l][1:0];
        assign lane_rsp_error[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.lane_rsp_error[l][1:0];
        for (genvar s = 0; s < 2; ++s) begin : g_foreground
            assign lane_req_op[l][s] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.lane_req_op[l][s];
            assign lane_req_beat[l][s] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.lane_req_beat[l][s];
            assign lane_req_tag[l][s] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.lane_req_tag[l][s];
            assign lane_rsp_op[l][s] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.lane_rsp_op[l][s];
            assign lane_rsp_tag[l][s] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.lane_rsp_tag[l][s];
        end
        assign native_req_valid[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.g_lane[l].native_req_valid;
        assign native_req_ready[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.g_lane[l].native_req_ready;
        assign native_req_write[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.g_lane[l].native_req_write;
        assign native_req_beat[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.g_lane[l].native_req_beat;
        assign native_req_tag[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.g_lane[l].native_req_tag;
        assign native_req_data[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.g_lane[l].native_req_data;
        assign native_rsp_valid[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.g_lane[l].native_rsp_valid;
        assign native_rsp_ready[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.g_lane[l].native_rsp_ready;
        assign native_rsp_write[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.g_lane[l].native_rsp_write;
        assign native_rsp_tag[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.g_lane[l].native_rsp_tag;
        assign native_rsp_corrected[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.g_lane[l].native_rsp_corrected;
        assign native_rsp_error[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.g_lane[l].native_rsp_error;
        assign native_rsp_data[l] = u_dut.u_frozen.u_backing.u_span.u_patrol_service.u_banked.g_lane[l].native_rsp_data;
    end
endmodule
