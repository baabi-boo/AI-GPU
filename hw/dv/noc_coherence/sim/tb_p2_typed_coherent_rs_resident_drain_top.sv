// SPDX-License-Identifier: Apache-2.0
// Passive observations of actual stock directory/order rows and typed
// storage/PHY. The only drives are the original public records and PHY.
`include "VX_platform.vh"
module tb_p2_typed_coherent_rs_resident_drain_top (
    input wire clk,
    input wire reset,
    input wire [658:0] req_in [2],
    output wire [1:0] req_ready,
    output wire [591:0] rsp_out [2],
    input  wire [1:0] rsp_out_ready,
    output wire [2:0] rsp_reason [2],
    output wire [1:0] rsp_storage_valid,
    output wire [3:0] rsp_storage_status [2],
    output wire [1:0] coherent_protocol_fault,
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
    output wire [3:0] patrol_protocol_fault,
    output wire [1:0] ord_issue_valid,
    output wire [1:0] ord_issue_ready,
    output wire [1:0] sf_eval_valid,
    output wire [1:0] sf_eval_ready,
    output wire [1:0] sf_eval_dir_hit,
    output wire [1:0] sf_eval_need_alloc,
    output wire [1:0] sf_eval_need_back_inv,
    output wire [1:0] dir_commit_valid,
    output wire [1:0] dir_commit_ready,
    output wire [1:0] ord_alloc_valid,
    output wire [1:0] ord_retire_valid,
    output wire [658:0] ord_issue_req [2],
    output wire [1:0] sf_eval_dir_way [2],
    output wire [1:0] sf_eval_alloc_way [2],
    output wire [72:0] sf_eval_dir_entry [2],
    output wire [47:0] dir_commit_addr [2],
    output wire [1:0] dir_commit_way [2],
    output wire [72:0] dir_commit_entry [2],
    output wire [47:0] ord_alloc_addr [2],
    output wire [7:0] ord_alloc_id [2],
    output wire [4:0] ord_alloc_state [2],
    output wire [47:0] ord_retire_addr [2],
    output wire [7:0] ord_retire_id [2],
    output wire [54:0] ord_active [2][2],
    output wire [3:0] dir_way_wr_mask [2],
    output wire [0:0] dir_site_valid [3][4],
    output wire [4:0] dir_site_state [3][4],
    output wire [0:0] dir_site_poison [3][4],
    output wire [71:0] dir_site_codeword [3][4],
    output wire [637:0] p2_req [2],
    output wire [1:0] p2_req_ready,
    output wire [637:0] backing_req [2],
    output wire [1:0] backing_req_ready,
    output wire [570:0] p2_read_rsp [2],
    output wire [1:0] p2_read_rsp_ready,
    output wire [570:0] backing_rsp [2],
    output wire [1:0] backing_rsp_ready,
    output wire [1:0] write_receipt_valid,
    output wire [1:0] write_receipt_ready,
    output wire [1:0] owner_busy,
    output wire [1:0] owner_backing_owed,
    output wire [1:0] backing_slice_parked,
    output wire [7:0] write_receipt_id [2],
    output wire [47:0] write_receipt_addr [2],
    output wire [2:0] write_receipt_partition [2],
    output wire [63:0] write_receipt_strobe [2],
    output wire [2:0] write_receipt_status [2],
    output wire [4:0] storage_cmd_op [2],
    output wire [7:0] storage_cmd_id [2],
    output wire [4:0] storage_cmd_src_node [2],
    output wire [47:0] storage_cmd_addr [2],
    output wire [2:0] storage_cmd_partition [2],
    output wire [1:0] storage_cmd_sector_mask [2],
    output wire [511:0] storage_cmd_data [2],
    output wire [1:0] storage_cmd_repl_way [2],
    output wire [3:0] storage_rsp_status [2],
    output wire [4:0] storage_rsp_op [2],
    output wire [7:0] storage_rsp_id [2],
    output wire [4:0] storage_rsp_src_node [2],
    output wire [47:0] storage_rsp_addr [2],
    output wire [2:0] storage_rsp_partition [2],
    output wire [1:0] storage_rsp_sector_mask [2],
    output wire [1:0] storage_rsp_way [2],
    output wire [511:0] storage_rsp_data [2],
    output wire [1:0] storage_cmd_valid,
    output wire [1:0] storage_cmd_ready,
    output wire [1:0] storage_cmd_src_die,
    output wire [1:0] storage_cmd_putm_authorized,
    output wire [1:0] storage_rsp_valid,
    output wire [1:0] storage_rsp_ready,
    output wire [1:0] storage_rsp_src_die,
    output wire [1:0] storage_rsp_dirty,
    output wire [1:0] storage_rsp_ecc_ce,
    output wire [1:0] storage_rsp_ecc_ue,
    output wire [1:0] endpoint_cmd_valid,
    output wire [1:0] endpoint_cmd_ready,
    output wire [1:0] endpoint_rsp_valid,
    output wire [1:0] endpoint_rsp_ready,
    output wire [1:0] endpoint_busy,
    output wire [1:0] direct_issue,
    output wire [1:0] direct_pay,
    output wire [1:0] direct_offer,
    output wire [1:0] direct_owed,
    output wire [3:0] endpoint_rsp_status [2],
    output wire [1:0] fg_req_valid,
    output wire [1:0] fg_req_ready,
    output wire [1:0] fg_req_write,
    output wire [1:0] fg_rsp_valid,
    output wire [1:0] fg_rsp_ready,
    output wire [1:0] fg_rsp_write,
    output wire [1:0] fg_rsp_error,
    output wire [1:0] fg_rsp_corrected,
    output wire [25:0] fg_req_beat [2],
    output wire [7:0] fg_req_tag [2],
    output wire [511:0] fg_req_data [2],
    output wire [63:0] fg_req_strobe [2],
    output wire [7:0] fg_rsp_tag [2],
    output wire [511:0] fg_rsp_data [2],
    output wire [1:0] bank_req_valid [2],
    output wire [1:0] bank_req_write [2],
    output wire [1:0] bank_req_is_scrub [2],
    output wire [1:0] bank_rsp_valid [2],
    output wire [1:0] bank_rsp_was_write [2],
    output wire [1:0] bank_rsp_was_scrub [2],
    output wire [1:0] bank_req_set [2][2],
    output wire [2:0] bank_req_way [2][2],
    output wire [3:0] bank_req_row [2][2],
    output wire [7:0] bank_req_word_en [2][2],
    output wire [575:0] bank_req_wdata_cw [2][2],
    output wire [1:0] bank_rsp_set [2][2],
    output wire [2:0] bank_rsp_way [2][2],
    output wire [575:0] bank_rsp_rdata_cw [2][2],
    output wire [1:0] commit_fire,
    output wire [575:0] raw_codeword [2][2],
    output wire [38:0] meta_tag [2],
    output wire [2:0] meta_partition [2],
    output wire [1:0] meta_valid [2],
    output wire [1:0] meta_dirty [2],
    output wire [1:0] meta_parity [2],
    output wire [1:0] legacy_slc_fill,
    output wire [1:0] legacy_mshr_alloc,
    output wire [1:0] legacy_mem_fill_valid,
    output wire [1:0] snp_cmd_valid,
    output wire [1:0] race_bypass_valid,
    output wire [1:0] race_rsp_valid,
    output wire [1:0] storage_cmd_resident_drain_authorized,
    output wire [1:0] resident_cleanup_fire,
    output wire [1:0] resident_drain_pinned,
    output wire [1:0] stock_leaf_cmd_valid,
    output wire [1:0] stock_leaf_cmd_ready,
    output wire [1:0] stock_leaf_cmd_op [2]
);

    wire VX_l2_moesi_pkg::l2_coh_req_t [1:0] packed_req_in;
    wire VX_l2_moesi_pkg::l2_coh_rsp_t [1:0] packed_rsp_out;
    wire [1:0][2:0] packed_rsp_reason;
    wire [1:0][3:0] packed_rsp_storage_status;

    VX_p2_typed_coherent_rs_resident_drain_top u_dut (
        .clk, .reset, .req_in(packed_req_in), .req_ready,
        .rsp_out(packed_rsp_out), .rsp_out_ready, .rsp_reason(packed_rsp_reason), .rsp_storage_valid,
        .rsp_storage_status(packed_rsp_storage_status), .coherent_protocol_fault, `UNUSED_PIN (ecc_status_out), `UNUSED_PIN (perf_cnt_out),
        `UNUSED_PIN (dir_obs_upd_valid_out), `UNUSED_PIN (dir_obs_upd_addr_out), `UNUSED_PIN (dir_obs_prev_state_out), `UNUSED_PIN (dir_obs_new_entry_out),
        `UNUSED_PIN (dir_obs_cause_op_out), `UNUSED_PIN (dir_obs_cur_sharer_vec_out), `UNUSED_PIN (dir_obs_cur_dir_state_out), .media_format_valid,
        .media_format_ready, .media_format, .storage_format, .media_open,
        .media_format_fault, .configuration_ok, .backing_windows_ok, .slice_busy,
        .slice_parked, .lane_protocol_fault, .owner_protocol_fault, .backing_protocol_fault,
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank,
        .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write, .phy_cpl_token,
        .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault,
        .guard_protocol_fault, .lane_guard_protocol_fault, .router_protocol_fault, .span_protocol_fault,
        .patrol_protocol_fault
    );

    for (genvar s = 0; s < 2; ++s) begin : g_observe
        assign storage_cmd_resident_drain_authorized[s] = u_dut.storage_cmd_resident_drain_authorized[s];
        assign resident_cleanup_fire[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.resident_cleanup_fire;
        assign resident_drain_pinned[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.resident_drain_q && u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.victim_pinned_q;
        assign stock_leaf_cmd_valid[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.cmd_valid;
        assign stock_leaf_cmd_ready[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.cmd_ready;
        assign stock_leaf_cmd_op[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.cmd_op;
        assign legacy_slc_fill[s] = u_dut.g_slice[s].u_slice.legacy_slc_fill;
        assign legacy_mshr_alloc[s] = u_dut.g_slice[s].u_slice.legacy_mshr_alloc;
        assign legacy_mem_fill_valid[s] = u_dut.g_slice[s].u_slice.fsm_fill_mem_req.valid;
        assign snp_cmd_valid[s] = u_dut.g_slice[s].u_slice.snp_cmd_valid;
        assign race_bypass_valid[s] = u_dut.g_slice[s].u_slice.race_bypass_valid;
        assign race_rsp_valid[s] = u_dut.g_slice[s].u_slice.race_rsp_out.valid;
        localparam integer OBS_SET = (s == 0) ? 0 : 3;
        localparam integer OBS_BANK = (s == 0) ? 0 : 1;
        localparam integer OBS_ROW = (s == 0) ? 4 : 12;
        assign packed_req_in[s] = VX_l2_moesi_pkg::l2_coh_req_t'(req_in[s]);
        assign rsp_out[s] = packed_rsp_out[s];
        assign rsp_reason[s] = packed_rsp_reason[s];
        assign rsp_storage_status[s] = packed_rsp_storage_status[s];

        assign ord_issue_valid[s] = u_dut.g_slice[s].u_slice.ord_issue_valid;
        assign ord_issue_ready[s] = u_dut.g_slice[s].u_slice.ord_issue_ready;
        assign sf_eval_valid[s] = u_dut.g_slice[s].u_slice.sf_eval_valid;
        assign sf_eval_ready[s] = u_dut.g_slice[s].u_slice.sf_eval_ready;
        assign sf_eval_dir_hit[s] = u_dut.g_slice[s].u_slice.sf_eval_dir_hit;
        assign sf_eval_need_alloc[s] = u_dut.g_slice[s].u_slice.sf_eval_need_alloc;
        assign sf_eval_need_back_inv[s] = u_dut.g_slice[s].u_slice.sf_eval_need_back_inv;
        assign dir_commit_valid[s] = u_dut.g_slice[s].u_slice.dir_commit_valid;
        assign dir_commit_ready[s] = u_dut.g_slice[s].u_slice.dir_commit_ready;
        assign ord_alloc_valid[s] = u_dut.g_slice[s].u_slice.ord_alloc_valid;
        assign ord_retire_valid[s] = u_dut.g_slice[s].u_slice.ord_retire_valid;
        assign ord_issue_req[s] = u_dut.g_slice[s].u_slice.ord_issue_req;
        assign sf_eval_dir_way[s] = u_dut.g_slice[s].u_slice.sf_eval_dir_way;
        assign sf_eval_alloc_way[s] = u_dut.g_slice[s].u_slice.sf_eval_alloc_way;
        assign sf_eval_dir_entry[s] = u_dut.g_slice[s].u_slice.sf_eval_dir_entry;
        assign dir_commit_addr[s] = u_dut.g_slice[s].u_slice.dir_commit_addr;
        assign dir_commit_way[s] = u_dut.g_slice[s].u_slice.dir_commit_way;
        assign dir_commit_entry[s] = u_dut.g_slice[s].u_slice.dir_commit_entry;
        assign ord_alloc_addr[s] = u_dut.g_slice[s].u_slice.ord_alloc_addr;
        assign ord_alloc_id[s] = u_dut.g_slice[s].u_slice.ord_alloc_txn_id;
        assign ord_alloc_state[s] = u_dut.g_slice[s].u_slice.ord_alloc_state;
        assign ord_retire_addr[s] = u_dut.g_slice[s].u_slice.ord_retire_addr;
        assign ord_retire_id[s] = u_dut.g_slice[s].u_slice.ord_retire_txn_id;
        assign p2_req[s] = u_dut.u_storage.p2_req[s];
        assign p2_req_ready[s] = u_dut.u_storage.p2_req_ready[s];
        assign backing_req[s] = u_dut.u_storage.backing_req[s];
        assign backing_req_ready[s] = u_dut.u_storage.backing_req_ready[s];
        assign p2_read_rsp[s] = u_dut.u_storage.p2_read_rsp[s];
        assign p2_read_rsp_ready[s] = u_dut.u_storage.p2_read_rsp_ready[s];
        assign backing_rsp[s] = u_dut.u_storage.backing_rsp[s];
        assign backing_rsp_ready[s] = u_dut.u_storage.backing_rsp_ready[s];
        assign write_receipt_valid[s] = u_dut.u_storage.write_receipt_valid[s];
        assign write_receipt_ready[s] = u_dut.u_storage.write_receipt_ready[s];
        assign owner_busy[s] = u_dut.u_storage.owner_busy[s];
        assign owner_backing_owed[s] = u_dut.u_storage.owner_backing_owed[s];
        assign backing_slice_parked[s] = u_dut.u_storage.backing_slice_parked[s];
        assign write_receipt_id[s] = u_dut.u_storage.write_receipt_id[s];
        assign write_receipt_addr[s] = u_dut.u_storage.write_receipt_addr[s];
        assign write_receipt_partition[s] = u_dut.u_storage.write_receipt_partition[s];
        assign write_receipt_strobe[s] = u_dut.u_storage.write_receipt_strobe[s];
        assign write_receipt_status[s] = u_dut.u_storage.write_receipt_status[s];
        assign storage_cmd_op[s] = u_dut.storage_cmd_op[s];
        assign storage_cmd_id[s] = u_dut.storage_cmd_id[s];
        assign storage_cmd_src_node[s] = u_dut.storage_cmd_src_node[s];
        assign storage_cmd_addr[s] = u_dut.storage_cmd_addr[s];
        assign storage_cmd_partition[s] = u_dut.storage_cmd_partition[s];
        assign storage_cmd_sector_mask[s] = u_dut.storage_cmd_sector_mask[s];
        assign storage_cmd_data[s] = u_dut.storage_cmd_data[s];
        assign storage_cmd_repl_way[s] = u_dut.storage_cmd_repl_way[s];
        assign storage_rsp_status[s] = u_dut.storage_rsp_status[s];
        assign storage_rsp_op[s] = u_dut.storage_rsp_op[s];
        assign storage_rsp_id[s] = u_dut.storage_rsp_id[s];
        assign storage_rsp_src_node[s] = u_dut.storage_rsp_src_node[s];
        assign storage_rsp_addr[s] = u_dut.storage_rsp_addr[s];
        assign storage_rsp_partition[s] = u_dut.storage_rsp_partition[s];
        assign storage_rsp_sector_mask[s] = u_dut.storage_rsp_sector_mask[s];
        assign storage_rsp_way[s] = u_dut.storage_rsp_way[s];
        assign storage_rsp_data[s] = u_dut.storage_rsp_data[s];
        assign storage_cmd_valid[s] = u_dut.storage_cmd_valid[s];
        assign storage_cmd_ready[s] = u_dut.storage_cmd_ready[s];
        assign storage_cmd_src_die[s] = u_dut.storage_cmd_src_die[s];
        assign storage_cmd_putm_authorized[s] = u_dut.storage_cmd_putm_authorized[s];
        assign storage_rsp_valid[s] = u_dut.storage_rsp_valid[s];
        assign storage_rsp_ready[s] = u_dut.storage_rsp_ready[s];
        assign storage_rsp_src_die[s] = u_dut.storage_rsp_src_die[s];
        assign storage_rsp_dirty[s] = u_dut.storage_rsp_dirty[s];
        assign storage_rsp_ecc_ce[s] = u_dut.storage_rsp_ecc_ce[s];
        assign storage_rsp_ecc_ue[s] = u_dut.storage_rsp_ecc_ue[s];
        assign endpoint_cmd_valid[s] = u_dut.u_storage.g_slice[s].u_lane.endpoint_cmd_valid;
        assign endpoint_cmd_ready[s] = u_dut.u_storage.g_slice[s].u_lane.endpoint_cmd_ready;
        assign endpoint_rsp_valid[s] = u_dut.u_storage.g_slice[s].u_lane.endpoint_rsp_valid;
        assign endpoint_rsp_ready[s] = u_dut.u_storage.g_slice[s].u_lane.endpoint_rsp_ready;
        assign endpoint_busy[s] = u_dut.u_storage.g_slice[s].u_lane.endpoint_busy;
        assign direct_issue[s] = u_dut.u_storage.g_slice[s].u_lane.direct_issue;
        assign direct_pay[s] = u_dut.u_storage.g_slice[s].u_lane.direct_pay;
        assign direct_offer[s] = u_dut.u_storage.g_slice[s].u_lane.direct_offer;
        assign direct_owed[s] = u_dut.u_storage.g_slice[s].u_lane.direct_owed_q;
        assign endpoint_rsp_status[s] = u_dut.u_storage.g_slice[s].u_lane.endpoint_rsp_status;
        assign fg_req_valid[s] = u_dut.u_storage.u_backing.fg_req_valid[s];
        assign fg_req_ready[s] = u_dut.u_storage.u_backing.fg_req_ready[s];
        assign fg_req_write[s] = u_dut.u_storage.u_backing.fg_req_write[s];
        assign fg_rsp_valid[s] = u_dut.u_storage.u_backing.fg_rsp_valid[s];
        assign fg_rsp_ready[s] = u_dut.u_storage.u_backing.fg_rsp_ready[s];
        assign fg_rsp_write[s] = u_dut.u_storage.u_backing.fg_rsp_write[s];
        assign fg_rsp_error[s] = u_dut.u_storage.u_backing.fg_rsp_error[s];
        assign fg_rsp_corrected[s] = u_dut.u_storage.u_backing.fg_rsp_corrected[s];
        assign fg_req_beat[s] = u_dut.u_storage.u_backing.fg_req_beat[s];
        assign fg_req_tag[s] = u_dut.u_storage.u_backing.fg_req_tag[s];
        assign fg_req_data[s] = u_dut.u_storage.u_backing.fg_req_data[s];
        assign fg_req_strobe[s] = u_dut.u_storage.u_backing.fg_req_strobe[s];
        assign fg_rsp_tag[s] = u_dut.u_storage.u_backing.fg_rsp_tag[s];
        assign fg_rsp_data[s] = u_dut.u_storage.u_backing.fg_rsp_data[s];
        assign bank_req_valid[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.u_data_bank.bank_req_valid;
        assign bank_req_write[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.u_data_bank.bank_req_write;
        assign bank_req_is_scrub[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.u_data_bank.bank_req_is_scrub;
        assign bank_rsp_valid[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.u_data_bank.bank_rsp_valid;
        assign bank_rsp_was_write[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.u_data_bank.bank_rsp_was_write;
        assign bank_rsp_was_scrub[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.u_data_bank.bank_rsp_was_scrub;
        assign commit_fire[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.commit_fire;
        assign meta_tag[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.meta_q[OBS_SET][2].tag;
        assign meta_partition[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.meta_q[OBS_SET][2].partition;
        assign meta_valid[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.meta_q[OBS_SET][2].valid_mask;
        assign meta_dirty[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.meta_q[OBS_SET][2].dirty_mask;
        assign meta_parity[s] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.meta_q[OBS_SET][2].parity;

        for (genvar a = 0; a < 2; ++a) begin : g_ord
            assign ord_active[s][a] = u_dut.g_slice[s].u_slice.u_coh_order_q.active_r[a];
        end
        for (genvar way = 0; way < 4; ++way) begin : g_way
            assign dir_way_wr_mask[s][way] = u_dut.g_slice[s].u_slice.u_snoop_filter.u_dir_sram.g_way_ram[way].way_wr_en;
        end
        for (genvar bank = 0; bank < 2; ++bank) begin : g_bank
            assign bank_req_set[s][bank] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.u_data_bank.bank_req_set[bank];
            assign bank_req_way[s][bank] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.u_data_bank.bank_req_way[bank];
            assign bank_req_row[s][bank] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.u_data_bank.g_banks[bank].bank_addr;
            assign bank_req_word_en[s][bank] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.u_data_bank.bank_req_word_en[bank];
            assign bank_req_wdata_cw[s][bank] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.u_data_bank.bank_req_wdata_cw[bank];
            assign bank_rsp_set[s][bank] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.u_data_bank.bank_rsp_set[bank];
            assign bank_rsp_way[s][bank] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.u_data_bank.bank_rsp_way[bank];
            assign bank_rsp_rdata_cw[s][bank] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.u_data_bank.bank_rsp_rdata_cw[bank];
        end
        for (genvar sec = 0; sec < 2; ++sec) begin : g_raw
            assign raw_codeword[s][sec] = u_dut.u_storage.g_slice[s].u_lane.u_endpoint.u_residency.u_data_bank.g_banks[OBS_BANK].u_bank_sram.ram[OBS_ROW + sec];
        end
    end

    // Real stock metadata and encoded SRAM at A(set0), B(set4), F(set1).
    for (genvar site = 0; site < 3; ++site) begin : g_site
        localparam integer SET = site == 0 ? 0 : (site == 1 ? 4 : 1);
        for (genvar way = 0; way < 4; ++way) begin : g_way
            assign dir_site_valid[site][way] = u_dut.g_slice[0].u_slice.u_snoop_filter.u_dir_sram.way_valid_r[SET][way];
            assign dir_site_state[site][way] = u_dut.g_slice[0].u_slice.u_snoop_filter.u_dir_sram.way_state_r[SET][way];
            assign dir_site_poison[site][way] = u_dut.g_slice[0].u_slice.u_snoop_filter.u_dir_sram.way_poison_r[SET][way];
            assign dir_site_codeword[site][way] = u_dut.g_slice[0].u_slice.u_snoop_filter.u_dir_sram
                .g_way_ram[way].u_dir_way_ram.ram[SET];
        end
    end
endmodule
