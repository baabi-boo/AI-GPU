// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_coh_slice_top #(
    parameter int SLICE_ID   = 0,
    parameter int NUM_SETS   = VX_l2_moesi_pkg::L2_SIM_SETS,
    parameter int NUM_WAYS   = VX_l2_moesi_pkg::L2_SIM_WAYS,
    parameter int NUM_BANKS  = VX_l2_moesi_pkg::L2_SIM_BANKS,
    parameter int MSHR_DEPTH = VX_l2_moesi_pkg::L2_SIM_MSHR_DEPTH,
    parameter int WB_DEPTH   = VX_l2_moesi_pkg::L2_SIM_WB_DEPTH,
    parameter int SF_SETS    = VX_l2_moesi_pkg::L2_SIM_SF_SETS,
    parameter int SF_WAYS    = VX_l2_moesi_pkg::L2_SIM_SF_WAYS
) (
    input  logic                                   clk,
    input  logic                                   reset,
    input  logic                                   local_die_id,
    input  VX_l2_moesi_pkg::l2_repl_policy_e       repl_policy,
    input  logic                                   scrub_en,
    // Incoming coherence requests & snoop responses
    input  VX_l2_moesi_pkg::l2_coh_req_t           req_in,
    output logic                                   req_ready,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t           snp_rsp_in,
    output logic                                   snp_rsp_ready,
    // Outgoing snoops & coherence responses
    output VX_l2_moesi_pkg::l2_coh_snp_t           snp_out,
    input  logic                                   snp_out_ready,
    output VX_l2_moesi_pkg::l2_coh_rsp_t           rsp_out,
    input  logic                                   rsp_out_ready,
    // Backing memory fill & writeback port
    output VX_p2_coh_bridge_pkg::p2_backing_mem_req_t mem_req_out,
    input  logic                                   mem_req_ready,
    input  VX_p2_coh_bridge_pkg::p2_backing_mem_rsp_t mem_rsp_in,
    output logic                                   mem_rsp_ready,
    // Fault injection & slice telemetry
    input  logic                                   ecc_inj_en,
    input  logic [71:0]                            ecc_inj_mask,
    output VX_l2_moesi_pkg::l2_ecc_status_t        ecc_status_out,
    output VX_l2_moesi_pkg::l2_perf_cnt_t          perf_cnt_out,
    // Directory update & coherence response context observation
    output logic                                   dir_obs_upd_valid_out,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    dir_obs_upd_addr_out,
    output VX_l2_moesi_pkg::moesi_dir_state_e      dir_obs_prev_state_out,
    output VX_l2_moesi_pkg::l2_dir_entry_t         dir_obs_new_entry_out,
    output VX_l2_moesi_pkg::coh_req_op_e           dir_obs_cause_op_out,
    output logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] dir_obs_cur_sharer_vec_out,
    output VX_l2_moesi_pkg::moesi_dir_state_e      dir_obs_cur_dir_state_out
);

    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    localparam int SF_WAY_W = (SF_WAYS > 1) ? $clog2(SF_WAYS) : 1;

    // Ordering queue <-> Snoop filter & Race resolver
    logic                  ord_issue_valid;
    logic                  ord_issue_ready;
    l2_coh_req_t           ord_issue_req;
    logic                  ord_issue_requeued;

    logic                  ord_alloc_valid;
    logic [L2_PA_W-1:0]    ord_alloc_addr;
    logic [L2_TXN_ID_W-1:0] ord_alloc_txn_id;
    moesi_dir_state_e      ord_alloc_state;
    logic                  ord_retire_valid;
    logic [L2_PA_W-1:0]    ord_retire_addr;
    logic [L2_TXN_ID_W-1:0] ord_retire_txn_id;

    logic                  race_bypass_valid;
    logic                  race_bypass_ready;
    l2_coh_req_t           race_bypass_req;

    logic                  ord_q_empty;
    logic                  ord_q_full;
    logic [4:0]            ord_q_occ_count;
    logic [31:0]           ord_conflict_stalls;
    logic [31:0]           ord_ooo_bypasses;
    logic [31:0]           ord_retired_txns;

    logic                  sf_lookup_pending_valid;
    logic [L2_PA_W-1:0]    sf_lookup_pending_addr;
    logic                  sf_eval_valid;
    l2_coh_req_t           sf_eval_req;
    logic                  race_fsm_busy;
    l2_coh_req_t           race_fsm_active_req;

    VX_l2_coh_order_q #(
        .Q_DEPTH      (16),
        .ACTIVE_DEPTH (MSHR_DEPTH),
        .SF_SETS      (SF_SETS)
    ) u_coh_order_q (
        .clk                 (clk),
        .reset               (reset),
        .req_in              (req_in),
        .req_ready           (req_ready),
        .issue_valid         (ord_issue_valid),
        .issue_ready         (ord_issue_ready),
        .issue_req           (ord_issue_req),
        .issue_was_requeued  (ord_issue_requeued),
        .lookup_pending_valid    (sf_lookup_pending_valid),
        .lookup_pending_addr     (sf_lookup_pending_addr),
        .evaluation_pending_valid(sf_eval_valid),
        .evaluation_pending_addr (sf_eval_req.addr),
        .fsm_request_valid       (race_fsm_busy),
        .fsm_request_addr        (race_fsm_active_req.addr),
        .active_alloc_valid  (ord_alloc_valid),
        .active_alloc_addr   (ord_alloc_addr),
        .active_alloc_txn_id (ord_alloc_txn_id),
        .active_alloc_state  (ord_alloc_state),
        .active_retire_valid (ord_retire_valid),
        .active_retire_addr  (ord_retire_addr),
        .active_retire_txn_id(ord_retire_txn_id),
        .race_bypass_valid   (race_bypass_valid),
        .race_bypass_ready   (race_bypass_ready),
        .race_bypass_req     (race_bypass_req),
        .q_empty             (ord_q_empty),
        .q_full              (ord_q_full),
        .q_occ_count         (ord_q_occ_count),
        .conflict_stalls_out (ord_conflict_stalls),
        .ooo_bypasses_out    (ord_ooo_bypasses),
        .retired_txns_out    (ord_retired_txns)
    );

    // Snoop filter <-> MOESI FSM
    logic                  sf_eval_ready;
    logic                  sf_eval_dir_hit;
    logic [SF_WAY_W-1:0]   sf_eval_dir_way;
    l2_dir_entry_t         sf_eval_dir_entry;
    logic                  sf_eval_need_alloc;
    logic [SF_WAY_W-1:0]   sf_eval_alloc_way;
    logic                  sf_eval_need_back_inv;
    l2_dir_entry_t         sf_eval_victim_entry;
    logic [L2_PA_W-1:0]    sf_eval_victim_addr;
    logic                  sf_eval_cap_stall;
    logic                  sf_eval_snoop_filtered;
    logic                  sf_eval_rem_sharer;
    logic                  sf_eval_ecc_ce;
    logic                  sf_eval_ecc_ue;

    logic                  dir_commit_valid;
    logic                  dir_commit_ready;
    logic [L2_PA_W-1:0]    dir_commit_addr;
    logic [SF_WAY_W-1:0]   dir_commit_way;
    l2_dir_entry_t         dir_commit_entry;

    logic                  dir_ecc_ce_pulse;
    logic                  dir_ecc_ue_pulse;
    logic [7:0]            dir_ecc_last_syn;
    logic [15:0]           dir_ecc_last_set;
    logic [3:0]            dir_ecc_last_way;
    logic [31:0]           sf_hits_cnt;
    logic [31:0]           sf_misses_cnt;
    logic [31:0]           sf_filtered_cnt;
    logic [31:0]           sf_evictions_cnt;
    logic [31:0]           sf_remote_tracked_cnt;
    logic [31:0]           sf_valid_entries_cnt;

    VX_l2_snoop_filter #(
        .SF_SETS (SF_SETS),
        .SF_WAYS (SF_WAYS)
    ) u_snoop_filter (
        .clk                        (clk),
        .reset                      (reset),
        .local_die_id               (local_die_id),
        .qry_valid                  (ord_issue_valid),
        .qry_ready                  (ord_issue_ready),
        .qry_req                    (ord_issue_req),
        .lookup_pending_valid       (sf_lookup_pending_valid),
        .lookup_pending_addr        (sf_lookup_pending_addr),
        .eval_valid                 (sf_eval_valid),
        .eval_ready                 (sf_eval_ready),
        .eval_req                   (sf_eval_req),
        .eval_dir_hit               (sf_eval_dir_hit),
        .eval_dir_way               (sf_eval_dir_way),
        .eval_dir_entry             (sf_eval_dir_entry),
        .eval_need_alloc            (sf_eval_need_alloc),
        .eval_alloc_way             (sf_eval_alloc_way),
        .eval_need_back_inv         (sf_eval_need_back_inv),
        .eval_victim_entry          (sf_eval_victim_entry),
        .eval_victim_addr           (sf_eval_victim_addr),
        .eval_capacity_stall        (sf_eval_cap_stall),
        .eval_snoop_filtered        (sf_eval_snoop_filtered),
        .eval_remote_sharer_present (sf_eval_rem_sharer),
        .eval_ecc_ce                (sf_eval_ecc_ce),
        .eval_ecc_ue                (sf_eval_ecc_ue),
        .commit_valid               (dir_commit_valid),
        .commit_ready               (dir_commit_ready),
        .commit_addr                (dir_commit_addr),
        .commit_way                 (dir_commit_way),
        .commit_entry               (dir_commit_entry),
        .ecc_inj_en                 (ecc_inj_en),
        .ecc_inj_mask               (ecc_inj_mask),
        .ecc_ce_pulse               (dir_ecc_ce_pulse),
        .ecc_ue_pulse               (dir_ecc_ue_pulse),
        .ecc_last_syndrome          (dir_ecc_last_syn),
        .ecc_last_set               (dir_ecc_last_set),
        .ecc_last_way               (dir_ecc_last_way),
        .sf_hits_out                (sf_hits_cnt),
        .sf_misses_out              (sf_misses_cnt),
        .sf_filtered_out            (sf_filtered_cnt),
        .sf_evictions_out           (sf_evictions_cnt),
        .sf_remote_tracked_out      (sf_remote_tracked_cnt),
        .sf_valid_entries_out       (sf_valid_entries_cnt)
    );

    // Sharer tracker <-> MOESI FSM
    moesi_dir_state_e          trk_cur_state;
    logic [L2_MAX_SHARERS-1:0] trk_cur_sharer_vec;
    logic [L2_NODE_ID_W-1:0]   trk_cur_owner_node;
    logic                      trk_cur_dirty_in_llc;
    coh_req_op_e               trk_req_op;
    logic [L2_NODE_ID_W-1:0]   trk_req_src_node;
    logic                      trk_req_src_die;
    logic [L2_MAX_SHARERS-1:0] trk_snoop_tgt_mask;
    logic [4:0]                trk_snoop_ack_cnt;
    coh_snp_op_e               trk_snoop_op;
    logic                      trk_snoop_needed;
    logic                      trk_snp_owner_only;
    logic                      trk_snp_remote_die;
    logic                      trk_req_already_sharer;
    logic                      trk_req_is_owner;
    logic                      trk_has_other_sharers;
    logic [L2_MAX_SHARERS-1:0] trk_other_sharers_mask;
    logic [L2_MAX_SHARERS-1:0] trk_next_sharer_vec;
    logic [L2_NODE_ID_W-1:0]   trk_next_owner_node;
    logic                      trk_next_dirty_in_llc;
    logic                      trk_allow_excl_grant;
    logic                      trk_check_valid;
    l2_dir_entry_t             trk_check_entry;
    logic                      trk_invariant_ok;
    logic                      trk_invariant_err_sticky;
    logic [31:0]               trk_owner_xfer_cnt;
    logic [31:0]               trk_dirty_share_cnt;
    logic [31:0]               trk_remote_sharer_hits;

    VX_l2_sharer_tracker u_sharer_tracker (
        .clk                      (clk),
        .reset                    (reset),
        .cur_state                (trk_cur_state),
        .cur_sharer_vec           (trk_cur_sharer_vec),
        .cur_owner_node           (trk_cur_owner_node),
        .cur_dirty_in_llc         (trk_cur_dirty_in_llc),
        .req_op                   (trk_req_op),
        .req_src_node             (trk_req_src_node),
        .req_src_die              (trk_req_src_die),
        .local_die_id             (local_die_id),
        .snoop_tgt_mask           (trk_snoop_tgt_mask),
        .snoop_ack_cnt            (trk_snoop_ack_cnt),
        .snoop_op_out             (trk_snoop_op),
        .snoop_needed             (trk_snoop_needed),
        .snoop_targets_owner_only (trk_snp_owner_only),
        .snoop_targets_remote_die (trk_snp_remote_die),
        .req_is_already_sharer    (trk_req_already_sharer),
        .req_is_owner             (trk_req_is_owner),
        .has_other_sharers        (trk_has_other_sharers),
        .other_sharers_mask       (trk_other_sharers_mask),
        .next_sharer_vec          (trk_next_sharer_vec),
        .next_owner_node          (trk_next_owner_node),
        .next_dirty_in_llc        (trk_next_dirty_in_llc),
        .allow_exclusive_grant    (trk_allow_excl_grant),
        .check_valid              (trk_check_valid),
        .check_entry              (trk_check_entry),
        .invariant_ok             (trk_invariant_ok),
        .invariant_err_sticky     (trk_invariant_err_sticky),
        .owner_xfer_cnt_out       (trk_owner_xfer_cnt),
        .dirty_share_cnt_out      (trk_dirty_share_cnt),
        .remote_sharer_hits_out   (trk_remote_sharer_hits)
    );

    // Snoop generator <-> MOESI FSM
    logic                      snp_cmd_valid;
    logic                      snp_cmd_ready;
    logic [L2_TXN_ID_W-1:0]    snp_cmd_txn_id;
    logic [L2_MAX_SHARERS-1:0] snp_cmd_tgt_mask;
    coh_snp_op_e               snp_cmd_op;
    logic [L2_PA_W-1:0]        snp_cmd_addr;
    logic                      snp_cmd_need_data;
    logic                      snp_gen_busy;
    logic [31:0]               snp_gen_emitted_cnt;
    logic [31:0]               snp_gen_mcast_cnt;

    VX_l2_snp_gen #(
        .UNICAST_MODE (1)
    ) u_snp_gen (
        .clk                (clk),
        .reset              (reset),
        .cmd_valid          (snp_cmd_valid),
        .cmd_ready          (snp_cmd_ready),
        .cmd_txn_id         (snp_cmd_txn_id),
        .cmd_tgt_mask       (snp_cmd_tgt_mask),
        .cmd_snp_op         (snp_cmd_op),
        .cmd_addr           (snp_cmd_addr),
        .cmd_need_data      (snp_cmd_need_data),
        .snp_out            (snp_out),
        .snp_out_ready      (snp_out_ready),
        .busy_out           (snp_gen_busy),
        .snoops_emitted_out (snp_gen_emitted_cnt),
        .mcast_cmds_out     (snp_gen_mcast_cnt)
    );

    // Ack collector <-> MOESI FSM & Race resolver
    logic                      ack_arm_valid;
    logic                      ack_arm_ready;
    logic [L2_TXN_ID_W-1:0]    ack_arm_txn_id;
    logic [L2_PA_W-1:0]        ack_arm_addr;
    logic [L2_MAX_SHARERS-1:0] ack_arm_expected_mask;
    logic                      ack_arm_expect_data;

    logic                      race_synth_ack_valid;
    logic [L2_TXN_ID_W-1:0]    race_synth_ack_txn_id;
    logic [L2_NODE_ID_W-1:0]   race_synth_ack_src_node;
    logic                      race_synth_ack_has_data;
    logic                      race_synth_ack_dirty;
    logic [L2_SECTOR_BITS-1:0] race_synth_ack_data;
    logic                      race_synth_ack_poison;

    logic                      ack_done_valid;
    logic                      ack_done_ready;
    logic [L2_TXN_ID_W-1:0]    ack_done_txn_id;
    logic [L2_PA_W-1:0]        ack_done_addr;
    logic [L2_MAX_SHARERS-1:0] ack_done_received_mask;
    logic                      ack_done_dirty_data_valid;
    logic                      ack_done_clean_data_valid;
    logic [L2_SECTOR_BITS-1:0] ack_done_data_buf;
    logic [1:0]                ack_done_sector_mask;
    logic                      ack_done_nack_seen;
    logic                      ack_done_poison_seen;
    logic                      ack_done_ecc_ce_seen;
    logic                      ack_done_ecc_ue_seen;
    logic                      ack_unmatched_pulse;
    logic [31:0]               acks_collected_cnt;
    logic [31:0]               dirty_fwds_merged_cnt;

    VX_l2_ack_collector #(
        .TABLE_DEPTH (MSHR_DEPTH)
    ) u_ack_collector (
        .clk                   (clk),
        .reset                 (reset),
        .arm_valid             (ack_arm_valid),
        .arm_ready             (ack_arm_ready),
        .arm_txn_id            (ack_arm_txn_id),
        .arm_addr              (ack_arm_addr),
        .arm_expected_mask     (ack_arm_expected_mask),
        .arm_expect_data       (ack_arm_expect_data),
        .snp_rsp_in            (snp_rsp_in),
        .snp_rsp_ready         (snp_rsp_ready),
        .race_ack_valid        (race_synth_ack_valid),
        .race_ack_txn_id       (race_synth_ack_txn_id),
        .race_ack_src_node     (race_synth_ack_src_node),
        .race_ack_has_data     (race_synth_ack_has_data),
        .race_ack_dirty        (race_synth_ack_dirty),
        .race_ack_data         (race_synth_ack_data),
        .race_ack_poison       (race_synth_ack_poison),
        .done_valid            (ack_done_valid),
        .done_ready            (ack_done_ready),
        .done_txn_id           (ack_done_txn_id),
        .done_addr             (ack_done_addr),
        .done_received_mask    (ack_done_received_mask),
        .done_dirty_data_valid (ack_done_dirty_data_valid),
        .done_clean_data_valid (ack_done_clean_data_valid),
        .done_data_buf         (ack_done_data_buf),
        .done_sector_mask      (ack_done_sector_mask),
        .done_nack_seen        (ack_done_nack_seen),
        .done_poison_seen      (ack_done_poison_seen),
        .done_ecc_ce_seen      (ack_done_ecc_ce_seen),
        .done_ecc_ue_seen      (ack_done_ecc_ue_seen),
        .unmatched_rsp_pulse   (ack_unmatched_pulse),
        .acks_collected_out    (acks_collected_cnt),
        .dirty_fwds_merged_out (dirty_fwds_merged_cnt)
    );

    // Race resolver <-> MOESI FSM & Ordering Queue
    logic [L2_TXN_ID_W-1:0]    race_fsm_txn_id;
    moesi_dir_state_e          race_fsm_dir_state;
    logic [L2_NODE_ID_W-1:0]   race_fsm_owner_node;
    logic [L2_MAX_SHARERS-1:0] race_fsm_snoop_pend_mask;
    logic                      race_fsm_ecc_ue_seen;

    l2_coh_rsp_t               race_rsp_out;
    logic                      race_rsp_ready;
    logic                      race_force_poison;
    logic                      race_absorb_wb_data;
    logic [L2_SECTOR_BITS-1:0] race_wb_data_buf;
    logic                      race_upgrade_loser_nack;
    logic [31:0]               wb_snoop_races_cnt;
    logic [31:0]               upgrade_races_cnt;
    logic [31:0]               evict_snoop_races_cnt;
    logic [31:0]               poison_events_cnt;

    VX_l2_race_resolver u_race_resolver (
        .clk                     (clk),
        .reset                   (reset),
        .race_req_valid          (race_bypass_valid),
        .race_req_ready          (race_bypass_ready),
        .race_req                (race_bypass_req),
        .fsm_busy                (race_fsm_busy),
        .fsm_txn_id              (race_fsm_txn_id),
        .fsm_active_req          (race_fsm_active_req),
        .fsm_dir_state           (race_fsm_dir_state),
        .fsm_owner_node          (race_fsm_owner_node),
        .fsm_snoop_pend_mask     (race_fsm_snoop_pend_mask),
        .fsm_ecc_ue_seen         (race_fsm_ecc_ue_seen),
        .synth_ack_valid         (race_synth_ack_valid),
        .synth_ack_txn_id        (race_synth_ack_txn_id),
        .synth_ack_src_node      (race_synth_ack_src_node),
        .synth_ack_has_data      (race_synth_ack_has_data),
        .synth_ack_dirty         (race_synth_ack_dirty),
        .synth_ack_data          (race_synth_ack_data),
        .synth_ack_poison        (race_synth_ack_poison),
        .race_rsp_out            (race_rsp_out),
        .race_rsp_ready          (race_rsp_ready),
        .fsm_force_poison        (race_force_poison),
        .fsm_absorb_wb_data      (race_absorb_wb_data),
        .fsm_wb_data_buf         (race_wb_data_buf),
        .fsm_upgrade_loser_nack  (race_upgrade_loser_nack),
        .wb_snoop_races_out      (wb_snoop_races_cnt),
        .upgrade_races_out       (upgrade_races_cnt),
        .evict_snoop_races_out   (evict_snoop_races_cnt),
        .poison_events_out       (poison_events_cnt)
    );

    // L2 SLC Datapath <-> MOESI FSM
    logic                      slc_cmd_valid;
    logic                      slc_cmd_ready;
    logic                      slc_cmd_is_write;
    logic                      slc_cmd_is_fill;
    logic                      slc_cmd_is_evict;
    logic                      slc_cmd_is_amo;
    l2_amo_op_e                slc_cmd_amo_op;
    l2_dtype_e                 slc_cmd_dtype;
    l2_repl_policy_e           slc_repl_policy;
    logic [L2_TXN_ID_W-1:0]    slc_cmd_txn_id;
    logic [L2_PA_W-1:0]        slc_cmd_addr;
    logic [1:0]                slc_cmd_sector_mask;
    logic [L2_SECTOR_BITS-1:0] slc_cmd_wdata;
    logic [63:0]               slc_cmd_cmp_data;
    logic [2:0]                slc_cmd_mig_part_id;
    logic [3:0]                slc_cmd_way_override;
    logic                      slc_cmd_way_override_en;

    logic                      slc_rsp_valid;
    logic                      slc_rsp_ready;
    logic [L2_TXN_ID_W-1:0]    slc_rsp_txn_id;
    logic                      slc_rsp_hit;
    logic                      slc_rsp_dirty;
    logic [3:0]                slc_rsp_way;
    logic [L2_SECTOR_BITS-1:0] slc_rsp_rdata;
    logic [L2_PA_W-1:0]        slc_rsp_victim_addr;
    logic                      slc_rsp_victim_valid;
    logic                      slc_rsp_victim_dirty;
    logic [L2_SECTOR_BITS-1:0] slc_rsp_victim_data;
    logic                      slc_rsp_ecc_ce;
    logic                      slc_rsp_ecc_ue;

    logic                      slc_mshr_alloc_valid;
    logic                      slc_mshr_alloc_ready;
    l2_mshr_entry_t            slc_mshr_alloc_entry;
    logic                      slc_mshr_retire_valid;
    logic [L2_TXN_ID_W-1:0]    slc_mshr_retire_txn_id;
    logic                      slc_mshr_full;
    logic [$clog2(MSHR_DEPTH):0] slc_mshr_occ_count;

    p2_backing_mem_req_t       slc_wb_mem_req;
    logic                      slc_wb_mem_req_ready;
    l2_ecc_status_t            slc_ecc_status;
    logic [31:0]               slc_atomic_ops;
    logic [31:0]               slc_wb_count;

    VX_l2_slc_datapath_top #(
        .SLICE_ID   (SLICE_ID),
        .NUM_SETS   (NUM_SETS),
        .NUM_WAYS   (NUM_WAYS),
        .NUM_BANKS  (NUM_BANKS),
        .MSHR_DEPTH (MSHR_DEPTH),
        .WB_DEPTH   (WB_DEPTH)
    ) u_slc_datapath (
        .clk                 (clk),
        .reset               (reset),
        .cmd_valid           (slc_cmd_valid),
        .cmd_ready           (slc_cmd_ready),
        .cmd_is_write        (slc_cmd_is_write),
        .cmd_is_fill         (slc_cmd_is_fill),
        .cmd_is_evict        (slc_cmd_is_evict),
        .cmd_is_amo          (slc_cmd_is_amo),
        .cmd_amo_op          (slc_cmd_amo_op),
        .cmd_dtype           (slc_cmd_dtype),
        .repl_policy         (slc_repl_policy),
        .cmd_txn_id          (slc_cmd_txn_id),
        .cmd_addr            (slc_cmd_addr),
        .cmd_sector_mask     (slc_cmd_sector_mask),
        .cmd_wdata           (slc_cmd_wdata),
        .cmd_cmp_data        (slc_cmd_cmp_data),
        .cmd_mig_part_id     (slc_cmd_mig_part_id),
        .cmd_way_override    (slc_cmd_way_override),
        .cmd_way_override_en (slc_cmd_way_override_en),
        .rsp_valid           (slc_rsp_valid),
        .rsp_ready           (slc_rsp_ready),
        .rsp_txn_id          (slc_rsp_txn_id),
        .rsp_hit             (slc_rsp_hit),
        .rsp_dirty           (slc_rsp_dirty),
        .rsp_way             (slc_rsp_way),
        .rsp_rdata           (slc_rsp_rdata),
        .rsp_victim_addr     (slc_rsp_victim_addr),
        .rsp_victim_valid    (slc_rsp_victim_valid),
        .rsp_victim_dirty    (slc_rsp_victim_dirty),
        .rsp_victim_data     (slc_rsp_victim_data),
        .rsp_ecc_ce          (slc_rsp_ecc_ce),
        .rsp_ecc_ue          (slc_rsp_ecc_ue),
        .mshr_alloc_valid    (slc_mshr_alloc_valid),
        .mshr_alloc_ready    (slc_mshr_alloc_ready),
        .mshr_alloc_entry    (slc_mshr_alloc_entry),
        .mshr_retire_valid   (slc_mshr_retire_valid),
        .mshr_retire_txn_id  (slc_mshr_retire_txn_id),
        .mshr_full           (slc_mshr_full),
        .mshr_occ_count      (slc_mshr_occ_count),
        .wb_mem_req          (slc_wb_mem_req),
        .wb_mem_req_ready    (slc_wb_mem_req_ready),
        .scrub_en            (scrub_en),
        .ecc_inj_en          (ecc_inj_en),
        .ecc_inj_mask        (ecc_inj_mask),
        .ecc_status_out      (slc_ecc_status),
        .atomic_ops_out      (slc_atomic_ops),
        .wb_count_out        (slc_wb_count)
    );

    // MOESI FSM
    p2_backing_mem_req_t fsm_fill_mem_req;
    logic                fsm_fill_mem_req_ready;
    l2_coh_rsp_t         fsm_coh_rsp_out;
    logic                fsm_coh_rsp_out_ready;

    logic                perf_req_valid;
    coh_req_op_e         perf_req_op;
    logic                perf_l2_hit;
    logic                perf_l2_miss;
    logic                perf_snoop_sent;
    logic                perf_snoop_hit;
    logic                perf_wb_commit;
    logic                perf_mshr_stall;
    logic                perf_ecc_ce;
    logic                perf_ecc_ue;
    logic                perf_poison_seen;

    VX_l2_moesi_fsm #(
        .SF_WAYS (SF_WAYS)
    ) u_moesi_fsm (
        .clk                       (clk),
        .reset                     (reset),
        .local_die_id              (local_die_id),
        .repl_policy               (repl_policy),
        .eval_valid                (sf_eval_valid),
        .eval_ready                (sf_eval_ready),
        .eval_req                  (sf_eval_req),
        .eval_dir_hit              (sf_eval_dir_hit),
        .eval_dir_way              (sf_eval_dir_way),
        .eval_dir_entry            (sf_eval_dir_entry),
        .eval_need_alloc           (sf_eval_need_alloc),
        .eval_alloc_way            (sf_eval_alloc_way),
        .eval_need_back_inv        (sf_eval_need_back_inv),
        .eval_victim_entry         (sf_eval_victim_entry),
        .eval_victim_addr          (sf_eval_victim_addr),
        .eval_capacity_stall       (sf_eval_cap_stall),
        .eval_ecc_ce               (sf_eval_ecc_ce),
        .eval_ecc_ue               (sf_eval_ecc_ue),
        .trk_cur_state             (trk_cur_state),
        .trk_cur_sharer_vec        (trk_cur_sharer_vec),
        .trk_cur_owner_node        (trk_cur_owner_node),
        .trk_cur_dirty_in_llc      (trk_cur_dirty_in_llc),
        .trk_req_op                (trk_req_op),
        .trk_req_src_node          (trk_req_src_node),
        .trk_req_src_die           (trk_req_src_die),
        .trk_snoop_tgt_mask        (trk_snoop_tgt_mask),
        .trk_snoop_op              (trk_snoop_op),
        .trk_snoop_needed          (trk_snoop_needed),
        .trk_next_sharer_vec       (trk_next_sharer_vec),
        .trk_next_owner_node       (trk_next_owner_node),
        .trk_next_dirty_in_llc     (trk_next_dirty_in_llc),
        .trk_allow_exclusive_grant (trk_allow_excl_grant),
        .trk_check_valid           (trk_check_valid),
        .trk_check_entry           (trk_check_entry),
        .ord_alloc_valid           (ord_alloc_valid),
        .ord_alloc_addr            (ord_alloc_addr),
        .ord_alloc_txn_id          (ord_alloc_txn_id),
        .ord_alloc_state           (ord_alloc_state),
        .ord_retire_valid          (ord_retire_valid),
        .ord_retire_addr           (ord_retire_addr),
        .ord_retire_txn_id         (ord_retire_txn_id),
        .dir_upd_valid             (dir_commit_valid),
        .dir_upd_ready             (dir_commit_ready),
        .dir_upd_addr              (dir_commit_addr),
        .dir_upd_way               (dir_commit_way),
        .dir_upd_entry             (dir_commit_entry),
        .snp_cmd_valid             (snp_cmd_valid),
        .snp_cmd_ready             (snp_cmd_ready),
        .snp_cmd_txn_id            (snp_cmd_txn_id),
        .snp_cmd_tgt_mask          (snp_cmd_tgt_mask),
        .snp_cmd_op                (snp_cmd_op),
        .snp_cmd_addr              (snp_cmd_addr),
        .snp_cmd_need_data         (snp_cmd_need_data),
        .ack_arm_valid             (ack_arm_valid),
        .ack_arm_ready             (ack_arm_ready),
        .ack_arm_txn_id            (ack_arm_txn_id),
        .ack_arm_addr              (ack_arm_addr),
        .ack_arm_expected_mask     (ack_arm_expected_mask),
        .ack_arm_expect_data       (ack_arm_expect_data),
        .ack_done_valid            (ack_done_valid),
        .ack_done_ready            (ack_done_ready),
        .ack_done_txn_id           (ack_done_txn_id),
        .ack_done_dirty_data_valid (ack_done_dirty_data_valid),
        .ack_done_clean_data_valid (ack_done_clean_data_valid),
        .ack_done_data_buf         (ack_done_data_buf),
        .ack_done_sector_mask      (ack_done_sector_mask),
        .ack_done_nack_seen        (ack_done_nack_seen),
        .ack_done_poison_seen      (ack_done_poison_seen),
        .ack_done_ecc_ce_seen      (ack_done_ecc_ce_seen),
        .ack_done_ecc_ue_seen      (ack_done_ecc_ue_seen),
        .slc_cmd_valid             (slc_cmd_valid),
        .slc_cmd_ready             (slc_cmd_ready),
        .slc_cmd_is_write          (slc_cmd_is_write),
        .slc_cmd_is_fill           (slc_cmd_is_fill),
        .slc_cmd_is_evict          (slc_cmd_is_evict),
        .slc_cmd_is_amo            (slc_cmd_is_amo),
        .slc_cmd_amo_op            (slc_cmd_amo_op),
        .slc_cmd_dtype             (slc_cmd_dtype),
        .slc_repl_policy           (slc_repl_policy),
        .slc_cmd_txn_id            (slc_cmd_txn_id),
        .slc_cmd_addr              (slc_cmd_addr),
        .slc_cmd_sector_mask       (slc_cmd_sector_mask),
        .slc_cmd_wdata             (slc_cmd_wdata),
        .slc_cmd_cmp_data          (slc_cmd_cmp_data),
        .slc_cmd_mig_part_id       (slc_cmd_mig_part_id),
        .slc_cmd_way_override      (slc_cmd_way_override),
        .slc_cmd_way_override_en   (slc_cmd_way_override_en),
        .slc_rsp_valid             (slc_rsp_valid),
        .slc_rsp_ready             (slc_rsp_ready),
        .slc_rsp_txn_id            (slc_rsp_txn_id),
        .slc_rsp_hit               (slc_rsp_hit),
        .slc_rsp_dirty             (slc_rsp_dirty),
        .slc_rsp_way               (slc_rsp_way),
        .slc_rsp_rdata             (slc_rsp_rdata),
        .slc_rsp_victim_addr       (slc_rsp_victim_addr),
        .slc_rsp_victim_valid      (slc_rsp_victim_valid),
        .slc_rsp_victim_dirty      (slc_rsp_victim_dirty),
        .slc_rsp_victim_data       (slc_rsp_victim_data),
        .slc_rsp_ecc_ce            (slc_rsp_ecc_ce),
        .slc_rsp_ecc_ue            (slc_rsp_ecc_ue),
        .slc_mshr_alloc_valid      (slc_mshr_alloc_valid),
        .slc_mshr_alloc_ready      (slc_mshr_alloc_ready),
        .slc_mshr_alloc_entry      (slc_mshr_alloc_entry),
        .slc_mshr_retire_valid     (slc_mshr_retire_valid),
        .slc_mshr_retire_txn_id    (slc_mshr_retire_txn_id),
        .slc_mshr_full             (slc_mshr_full),
        .mem_fill_req              (fsm_fill_mem_req),
        .mem_fill_req_ready        (fsm_fill_mem_req_ready),
        .mem_fill_rsp              (mem_rsp_in),
        .mem_fill_rsp_ready        (mem_rsp_ready),
        .coh_rsp_out               (fsm_coh_rsp_out),
        .coh_rsp_out_ready         (fsm_coh_rsp_out_ready),
        .race_fsm_busy             (race_fsm_busy),
        .race_fsm_txn_id           (race_fsm_txn_id),
        .race_fsm_active_req       (race_fsm_active_req),
        .race_fsm_dir_state        (race_fsm_dir_state),
        .race_fsm_owner_node       (race_fsm_owner_node),
        .race_fsm_snoop_pend_mask  (race_fsm_snoop_pend_mask),
        .race_fsm_ecc_ue_seen      (race_fsm_ecc_ue_seen),
        .race_force_poison         (race_force_poison),
        .race_absorb_wb_data       (race_absorb_wb_data),
        .race_wb_data_buf          (race_wb_data_buf),
        .race_upgrade_loser_nack   (race_upgrade_loser_nack),
        .perf_req_valid            (perf_req_valid),
        .perf_req_op               (perf_req_op),
        .perf_l2_hit               (perf_l2_hit),
        .perf_l2_miss              (perf_l2_miss),
        .perf_snoop_sent           (perf_snoop_sent),
        .perf_snoop_hit            (perf_snoop_hit),
        .perf_wb_commit            (perf_wb_commit),
        .perf_mshr_stall           (perf_mshr_stall),
        .perf_ecc_ce               (perf_ecc_ce),
        .perf_ecc_ue               (perf_ecc_ue),
        .perf_poison_seen          (perf_poison_seen)
    );

    // 2:1 arbitration on backing memory request port (WB drain vs FSM fill)
    logic mem_rr_prio_wb_r;
    always_ff @(posedge clk) begin
        if (reset) begin
            mem_rr_prio_wb_r <= 1'b1;
        end else if (mem_req_out.valid && mem_req_ready) begin
            mem_rr_prio_wb_r <= !mem_rr_prio_wb_r;
        end
    end

    always_comb begin
        slc_wb_mem_req_ready   = 1'b0;
        fsm_fill_mem_req_ready = 1'b0;
        mem_req_out            = '0;

        if (slc_wb_mem_req.valid && fsm_fill_mem_req.valid) begin
            if (mem_rr_prio_wb_r) begin
                mem_req_out          = slc_wb_mem_req;
                slc_wb_mem_req_ready = mem_req_ready;
            end else begin
                mem_req_out            = fsm_fill_mem_req;
                fsm_fill_mem_req_ready = mem_req_ready;
            end
        end else if (slc_wb_mem_req.valid) begin
            mem_req_out          = slc_wb_mem_req;
            slc_wb_mem_req_ready = mem_req_ready;
        end else if (fsm_fill_mem_req.valid) begin
            mem_req_out            = fsm_fill_mem_req;
            fsm_fill_mem_req_ready = mem_req_ready;
        end
    end

    // 2:1 arbitration on outgoing coherence response port (Race resolver vs FSM)
    logic rsp_rr_prio_race_r;
    always_ff @(posedge clk) begin
        if (reset) begin
            rsp_rr_prio_race_r <= 1'b1;
        end else if (rsp_out.valid && rsp_out_ready) begin
            rsp_rr_prio_race_r <= !rsp_rr_prio_race_r;
        end
    end

    always_comb begin
        race_rsp_ready        = 1'b0;
        fsm_coh_rsp_out_ready = 1'b0;
        rsp_out               = '0;

        if (race_rsp_out.valid && fsm_coh_rsp_out.valid) begin
            if (rsp_rr_prio_race_r) begin
                rsp_out        = race_rsp_out;
                race_rsp_ready = rsp_out_ready;
            end else begin
                rsp_out               = fsm_coh_rsp_out;
                fsm_coh_rsp_out_ready = rsp_out_ready;
            end
        end else if (race_rsp_out.valid) begin
            rsp_out        = race_rsp_out;
            race_rsp_ready = rsp_out_ready;
        end else if (fsm_coh_rsp_out.valid) begin
            rsp_out               = fsm_coh_rsp_out;
            fsm_coh_rsp_out_ready = rsp_out_ready;
        end
    end

    // Directory performance monitor
    logic        race_resolved_pulse_w;
    logic        sf_hit_pulse_w;
    logic        sf_filt_pulse_w;
    logic        sf_evict_pulse_w;
    logic [31:0] mon_sf_hits;
    logic [31:0] mon_sf_filtered;
    logic [31:0] mon_sf_evictions;
    logic [31:0] mon_race_resolved;
    logic [31:0] mon_poison_cnt;

    assign race_resolved_pulse_w = race_synth_ack_valid || race_upgrade_loser_nack;
    assign sf_hit_pulse_w        = sf_eval_valid && sf_eval_ready && sf_eval_dir_hit;
    assign sf_filt_pulse_w       = sf_eval_valid && sf_eval_ready && sf_eval_snoop_filtered;
    assign sf_evict_pulse_w      = sf_eval_valid && sf_eval_ready && sf_eval_need_alloc && sf_eval_need_back_inv;

    VX_l2_dir_perf_mon #(
        .SLICE_ID (SLICE_ID)
    ) u_dir_perf_mon (
        .clk                   (clk),
        .reset                 (reset),
        .evt_req_valid         (perf_req_valid),
        .evt_req_op            (perf_req_op),
        .evt_l2_hit            (perf_l2_hit),
        .evt_l2_miss           (perf_l2_miss),
        .evt_snoop_sent        (perf_snoop_sent),
        .evt_snoop_hit         (perf_snoop_hit),
        .evt_wb_commit         (perf_wb_commit),
        .evt_mshr_stall        (perf_mshr_stall),
        .evt_ecc_ce            (perf_ecc_ce || dir_ecc_ce_pulse),
        .evt_ecc_ue            (perf_ecc_ue || dir_ecc_ue_pulse),
        .evt_sf_hit            (sf_hit_pulse_w),
        .evt_sf_filtered       (sf_filt_pulse_w),
        .evt_sf_eviction       (sf_evict_pulse_w),
        .evt_race_resolved     (race_resolved_pulse_w),
        .evt_poison_seen       (perf_poison_seen),
        .slc_atomic_ops_in     (slc_atomic_ops),
        .slc_wb_count_in       (slc_wb_count),
        .slc_ecc_status_in     (slc_ecc_status),
        .perf_cnt_out          (perf_cnt_out),
        .sf_hit_cnt_out        (mon_sf_hits),
        .sf_filtered_cnt_out   (mon_sf_filtered),
        .sf_eviction_cnt_out   (mon_sf_evictions),
        .race_resolved_cnt_out (mon_race_resolved),
        .poison_cnt_out        (mon_poison_cnt)
    );

    // Aggregate directory ECC status with L2 SLC datapath ECC status
    always_comb begin
        ecc_status_out              = slc_ecc_status;
        ecc_status_out.ce_detected  = slc_ecc_status.ce_detected || dir_ecc_ce_pulse;
        ecc_status_out.ue_detected  = slc_ecc_status.ue_detected || dir_ecc_ue_pulse;
        if (dir_ecc_ue_pulse || dir_ecc_ce_pulse) begin
            ecc_status_out.last_syndrome = dir_ecc_last_syn;
            ecc_status_out.last_set      = dir_ecc_last_set;
            ecc_status_out.last_way      = dir_ecc_last_way;
        end
        ecc_status_out.ce_total = perf_cnt_out.ecc_ce_count;
        ecc_status_out.ue_total = perf_cnt_out.ecc_ue_count;
    end

    // Track per-slice active transaction previous directory state & cause op for live checker
    moesi_dir_state_e          obs_prev_state_r;
    coh_req_op_e               obs_cause_op_r;
    logic [L2_MAX_SHARERS-1:0] obs_cur_sharer_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            obs_prev_state_r <= DIR_ST_I;
            obs_cause_op_r   <= COH_REQ_NONE;
            obs_cur_sharer_r <= '0;
        end else begin
            if (sf_eval_valid && sf_eval_ready) begin
                obs_prev_state_r <= sf_eval_dir_entry.state;
                obs_cause_op_r   <= sf_eval_req.op;
                obs_cur_sharer_r <= sf_eval_dir_entry.sharer_vec;
            end
            if (dir_commit_valid && dir_commit_ready) begin
                obs_prev_state_r <= dir_commit_entry.state;
                obs_cur_sharer_r <= dir_commit_entry.sharer_vec;
            end
        end
    end

    assign dir_obs_upd_valid_out      = dir_commit_valid && dir_commit_ready;
    assign dir_obs_upd_addr_out       = dir_commit_addr;
    assign dir_obs_prev_state_out     = obs_prev_state_r;
    assign dir_obs_new_entry_out      = dir_commit_entry;
    assign dir_obs_cause_op_out       = obs_cause_op_r;
    assign dir_obs_cur_sharer_vec_out = obs_cur_sharer_r;
    assign dir_obs_cur_dir_state_out  = obs_prev_state_r;

    `UNUSED_VAR (ord_issue_requeued)
    `UNUSED_VAR (ord_q_empty)
    `UNUSED_VAR (ord_q_full)
    `UNUSED_VAR (ord_q_occ_count)
    `UNUSED_VAR (ord_conflict_stalls)
    `UNUSED_VAR (ord_ooo_bypasses)
    `UNUSED_VAR (ord_retired_txns)
    `UNUSED_VAR (sf_eval_rem_sharer)
    `UNUSED_VAR (sf_hits_cnt)
    `UNUSED_VAR (sf_misses_cnt)
    `UNUSED_VAR (sf_filtered_cnt)
    `UNUSED_VAR (sf_evictions_cnt)
    `UNUSED_VAR (sf_remote_tracked_cnt)
    `UNUSED_VAR (sf_valid_entries_cnt)
    `UNUSED_VAR (trk_snoop_ack_cnt)
    `UNUSED_VAR (trk_snp_owner_only)
    `UNUSED_VAR (trk_snp_remote_die)
    `UNUSED_VAR (trk_req_already_sharer)
    `UNUSED_VAR (trk_req_is_owner)
    `UNUSED_VAR (trk_has_other_sharers)
    `UNUSED_VAR (trk_other_sharers_mask)
    `UNUSED_VAR (trk_invariant_ok)
    `UNUSED_VAR (trk_invariant_err_sticky)
    `UNUSED_VAR (trk_owner_xfer_cnt)
    `UNUSED_VAR (trk_dirty_share_cnt)
    `UNUSED_VAR (trk_remote_sharer_hits)
    `UNUSED_VAR (snp_gen_busy)
    `UNUSED_VAR (snp_gen_emitted_cnt)
    `UNUSED_VAR (snp_gen_mcast_cnt)
    `UNUSED_VAR (ack_done_addr)
    `UNUSED_VAR (ack_done_received_mask)
    `UNUSED_VAR (ack_unmatched_pulse)
    `UNUSED_VAR (acks_collected_cnt)
    `UNUSED_VAR (dirty_fwds_merged_cnt)
    `UNUSED_VAR (wb_snoop_races_cnt)
    `UNUSED_VAR (upgrade_races_cnt)
    `UNUSED_VAR (evict_snoop_races_cnt)
    `UNUSED_VAR (poison_events_cnt)
    `UNUSED_VAR (slc_mshr_occ_count)
    `UNUSED_VAR (mon_sf_hits)
    `UNUSED_VAR (mon_sf_filtered)
    `UNUSED_VAR (mon_sf_evictions)
    `UNUSED_VAR (mon_race_resolved)
    `UNUSED_VAR (mon_poison_cnt)

endmodule
