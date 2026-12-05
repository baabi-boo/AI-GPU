// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_dir_adv_ext #(
    parameter int SF_SETS    = VX_l2_moesi_pkg::L2_SIM_SF_SETS,
    parameter int SF_WAYS    = VX_l2_moesi_pkg::L2_SIM_SF_WAYS,
    parameter int OVF_SETS   = 32,
    parameter int OVF_WAYS   = 4,
    parameter int NUM_NODES  = VX_l2_moesi_pkg::L2_MAX_NODES
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    dual_die_en,
    input  logic                                    local_die_id,
    // Extension feature enables & runtime thresholds
    input  logic                                    ovf_en,
    input  logic                                    fair_arb_en,
    input  logic                                    spec_pred_en,
    input  logic                                    scrub_en,
    input  logic                                    proto_chk_en,
    input  logic                                    prof_en,
    input  logic                                    clear_stats,
    input  logic [7:0]                              starve_retry_thresh,
    input  logic [11:0]                             starve_age_thresh,
    input  logic [9:0]                              lock_max_cycles,
    input  logic [7:0]                              scrub_period_cfg,
    input  logic [11:0]                             proto_dwell_thresh_cfg,
    input  logic [11:0]                             d2d_timeout_cfg,
    // Primary snoop filter eviction overflow & coarse recall interface
    input  logic                                    sf_evict_valid,
    output logic                                    sf_evict_ready,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     sf_evict_addr,
    input  VX_l2_moesi_pkg::l2_dir_entry_t          sf_evict_entry,
    input  logic                                    ovf_qry_valid,
    output logic                                    ovf_qry_ready,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     ovf_qry_addr,
    input  VX_l2_moesi_pkg::coh_req_op_e            ovf_qry_op,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] ovf_qry_src_node,
    output logic                                    ovf_rsp_valid,
    input  logic                                    ovf_rsp_ready,
    output logic                                    ovf_rsp_hit,
    output logic [NUM_NODES-1:0]                    ovf_snoop_mask_out,
    output logic [3:0]                              ovf_grp_mask_out,
    output logic                                    ovf_remote_die_out,
    output logic                                    ovf_fast_bloom_hit,
    input  logic                                    ovf_clr_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     ovf_clr_addr,
    input  logic [NUM_NODES-1:0]                    ovf_clr_mask,
    input  logic                                    ovf_clr_full_line,
    output logic                                    ovf_recall_valid,
    input  logic                                    ovf_recall_ready,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     ovf_recall_addr,
    output logic [NUM_NODES-1:0]                    ovf_recall_mask,
    output VX_l2_moesi_pkg::coh_snp_op_e            ovf_recall_snp_op,
    // Fair forward-progress arbiter interface across 16 nodes
    input  logic [NUM_NODES-1:0]                    arb_req_valid,
    input  logic [NUM_NODES-1:0][VX_l2_moesi_pkg::L2_PA_W-1:0] arb_req_addr,
    input  logic [NUM_NODES-1:0][1:0]               arb_req_qos,
    output logic                                    arb_grant_valid,
    input  logic                                    arb_grant_ready,
    output logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] arb_grant_node,
    output logic [NUM_NODES-1:0]                    arb_grant_mask,
    output logic                                    arb_deferred_by_lock,
    input  logic                                    retry_event_valid,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] retry_node,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     retry_addr,
    output logic                                    fair_lock_active,
    output logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] fair_lock_node,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     fair_lock_addr,
    output logic [NUM_NODES-1:0]                    starved_node_mask_out,
    // Speculative sharing-pattern & snoop-ahead predictor interface
    input  logic                                    spec_qry_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     spec_qry_addr,
    input  VX_l2_moesi_pkg::coh_req_op_e            spec_qry_op,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] spec_qry_src_node,
    output logic                                    spec_hit,
    output logic [1:0]                              spec_pattern_class,
    output logic                                    spec_fwd_hint,
    output logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] spec_fwd_owner_node,
    output logic                                    spec_direct_m_hint,
    output logic [NUM_NODES-1:0]                    spec_mcast_hint_mask,
    output logic                                    spec_skip_snoop_hint,
    // Directory patrol SECDED scrubber interface
    input  logic                                    dir_pipeline_busy,
    output logic                                    scrub_rd_valid,
    input  logic                                    scrub_rd_ready,
    output logic [$clog2(SF_SETS > 1 ? SF_SETS : 2)-1:0] scrub_rd_set,
    output logic [$clog2(SF_WAYS > 1 ? SF_WAYS : 2)-1:0] scrub_rd_way,
    input  logic                                    scrub_rsp_valid,
    input  VX_l2_moesi_pkg::l2_dir_entry_t          scrub_rsp_entry,
    input  logic [VX_l2_moesi_pkg::L2_ECC_PARITY_W-1:0] scrub_rsp_parity,
    input  logic                                    ecc_inj_en,
    input  logic [71:0]                             ecc_inj_mask,
    output logic                                    scrub_wr_valid,
    input  logic                                    scrub_wr_ready,
    output logic [$clog2(SF_SETS > 1 ? SF_SETS : 2)-1:0] scrub_wr_set,
    output logic [$clog2(SF_WAYS > 1 ? SF_WAYS : 2)-1:0] scrub_wr_way,
    output VX_l2_moesi_pkg::l2_dir_entry_t          scrub_wr_entry,
    output logic [VX_l2_moesi_pkg::L2_ECC_PARITY_W-1:0] scrub_wr_parity,
    output logic [31:0]                             dir_scrub_ce_cnt,
    output logic [31:0]                             dir_scrub_ue_cnt,
    // Online MOESI protocol checker & directory update observation interface
    input  logic                                    dir_upd_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     dir_upd_addr,
    input  VX_l2_moesi_pkg::moesi_dir_state_e       dir_prev_state,
    input  VX_l2_moesi_pkg::l2_dir_entry_t          dir_new_entry,
    input  VX_l2_moesi_pkg::coh_req_op_e            dir_cause_op,
    input  logic                                    coh_rsp_valid,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t            coh_rsp,
    input  logic [NUM_NODES-1:0]                    coh_cur_sharer_vec,
    input  VX_l2_moesi_pkg::moesi_dir_state_e       coh_cur_dir_state,
    input  logic                                    snoop_was_needed,
    input  logic                                    snoop_was_hit,
    output logic                                    proto_violation_alert,
    output logic [7:0]                              proto_violation_code,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     proto_violation_addr,
    // Transaction lifecycle & latency profiler interface
    input  logic                                    txn_issue_valid,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] txn_issue_id,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     txn_issue_addr,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] txn_issue_src_node,
    input  VX_l2_moesi_pkg::moesi_dir_state_e       txn_issue_state,
    input  logic                                    txn_issue_is_remote,
    input  logic                                    txn_issue_snoop_exp,
    input  logic                                    txn_snoop_mark_valid,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] txn_snoop_mark_id,
    input  logic                                    txn_done_valid,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] txn_done_id,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     txn_done_addr,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] txn_done_node,
    input  logic                                    txn_done_was_snooped,
    // Cross-die coherence proxy & fence-epoch interface
    input  logic                                    d2d_proxy_alloc_valid,
    output logic                                    d2d_proxy_alloc_ready,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] d2d_proxy_alloc_txn_id,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     d2d_proxy_alloc_addr,
    input  VX_l2_moesi_pkg::coh_req_op_e            d2d_proxy_alloc_op,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] d2d_proxy_alloc_src_node,
    input  logic [7:0]                              d2d_proxy_alloc_rmt_mask,
    input  logic                                    d2d_proxy_alloc_need_data,
    output logic [7:0]                              d2d_proxy_alloc_epoch_id,
    input  logic                                    d2d_rmt_rsp_valid,
    output logic                                    d2d_rmt_rsp_ready,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t            d2d_rmt_rsp,
    output logic                                    d2d_proxy_done_valid,
    input  logic                                    d2d_proxy_done_ready,
    output logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] d2d_proxy_done_txn_id,
    output logic [7:0]                              d2d_proxy_done_epoch_id,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     d2d_proxy_done_addr,
    output logic                                    d2d_proxy_done_has_data,
    output logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] d2d_proxy_done_data,
    output logic                                    d2d_proxy_done_dirty,
    output logic                                    d2d_proxy_done_err,
    output logic                                    d2d_proxy_done_poison,
    input  logic                                    d2d_fence_req_valid,
    output logic                                    d2d_fence_req_ready,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] d2d_fence_src_node,
    output logic                                    d2d_fence_ack_valid,
    input  logic                                    d2d_fence_ack_ready,
    output logic [7:0]                              d2d_fence_ack_epoch_id,
    output logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] d2d_fence_ack_node,
    output logic                                    d2d_fence_busy,
    output logic                                    d2d_proxy_full,
    // Aggregated latency & extension telemetry outputs
    output logic [7:0][31:0]                        lat_local_hist_out,
    output logic [7:0][31:0]                        lat_snoop_hist_out,
    output logic [31:0]                             lat_max_cycles_out,
    output logic [31:0]                             lat_total_txns_out,
    output logic [31:0]                             ovf_active_cnt_out,
    output logic [31:0]                             fair_lock_acqs_out,
    output logic [31:0]                             spec_correct_cnt_out,
    output logic [31:0]                             proto_violations_cnt_out,
    output logic [31:0]                             d2d_completions_cnt_out,
    output logic [31:0]                             lat_win_avg_cycles_out,
    output logic [31:0]                             lat_tail_outliers_out,
    output logic [31:0]                             dir_scrub_walks_cnt_out,
    output logic [31:0]                             d2d_hazard_stalls_out,
    output logic [11:0]                             proto_max_dwell_out
);

    import VX_l2_moesi_pkg::*;

    localparam int SF_SET_W = (SF_SETS > 1) ? $clog2(SF_SETS) : 1;
    localparam int SF_WAY_W = (SF_WAYS > 1) ? $clog2(SF_WAYS) : 1;

    `UNUSED_VAR (txn_issue_src_node)

    // -------------------------------------------------------------------------
    // 1. Hierarchical Dual-Die Coarse Directory Overflow Tracker
    // -------------------------------------------------------------------------
    logic [1:0]             ovf_die_mask_w;
    moesi_dir_state_e       ovf_state_hint_w;
    logic [1:0]             ovf_owner_grp_w;
    logic                   ovf_owner_grp_valid_w;
    logic                   ovf_non_empty_w;
    logic [31:0]            ovf_inserts_w;
    logic [31:0]            ovf_hits_w;
    logic [31:0]            ovf_recalls_w;
    logic [31:0]            ovf_remote_hits_w;
    logic [31:0]            ovf_merges_w;

    VX_l2_coarse_dir_ovf #(
        .OVF_SETS       (OVF_SETS),
        .OVF_WAYS       (OVF_WAYS),
        .CLUSTER_GROUPS (4),
        .MAX_SHARERS    (NUM_NODES)
    ) u_coarse_dir_ovf (
        .clk                    (clk),
        .reset                  (reset),
        .dual_die_en            (dual_die_en),
        .local_die_id           (local_die_id),
        .ovf_ins_valid          (ovf_en && sf_evict_valid),
        .ovf_ins_ready          (sf_evict_ready),
        .ovf_ins_addr           (sf_evict_addr),
        .ovf_ins_entry          (sf_evict_entry),
        .qry_valid              (ovf_en && ovf_qry_valid),
        .qry_ready              (ovf_qry_ready),
        .qry_addr               (ovf_qry_addr),
        .qry_op                 (ovf_qry_op),
        .qry_src_node           (ovf_qry_src_node),
        .qry_rsp_valid          (ovf_rsp_valid),
        .qry_rsp_ready          (ovf_rsp_ready),
        .qry_rsp_hit            (ovf_rsp_hit),
        .qry_rsp_snoop_mask     (ovf_snoop_mask_out),
        .qry_rsp_grp_mask       (ovf_grp_mask_out),
        .qry_rsp_die_mask       (ovf_die_mask_w),
        .qry_rsp_remote_die     (ovf_remote_die_out),
        .qry_rsp_state_hint     (ovf_state_hint_w),
        .qry_rsp_owner_grp      (ovf_owner_grp_w),
        .qry_rsp_owner_grp_valid(ovf_owner_grp_valid_w),
        .clr_valid              (ovf_en && ovf_clr_valid),
        .clr_addr               (ovf_clr_addr),
        .clr_node_mask          (ovf_clr_mask),
        .clr_full_line          (ovf_clr_full_line),
        .recall_valid           (ovf_recall_valid),
        .recall_ready           (ovf_recall_ready),
        .recall_addr            (ovf_recall_addr),
        .recall_snoop_mask      (ovf_recall_mask),
        .recall_snp_op          (ovf_recall_snp_op),
        .fast_bloom_hit         (ovf_fast_bloom_hit),
        .ovf_non_empty          (ovf_non_empty_w),
        .ovf_active_cnt_out     (ovf_active_cnt_out),
        .ovf_inserts_cnt_out    (ovf_inserts_w),
        .ovf_hits_cnt_out       (ovf_hits_w),
        .ovf_recalls_cnt_out    (ovf_recalls_w),
        .ovf_remote_hits_cnt_out(ovf_remote_hits_w),
        .ovf_merges_cnt_out     (ovf_merges_w)
    );

    `UNUSED_VAR (ovf_die_mask_w)
    `UNUSED_VAR (ovf_state_hint_w)
    `UNUSED_VAR (ovf_owner_grp_w)
    `UNUSED_VAR (ovf_owner_grp_valid_w)
    `UNUSED_VAR (ovf_non_empty_w)
    `UNUSED_VAR (ovf_inserts_w)
    `UNUSED_VAR (ovf_hits_w)
    `UNUSED_VAR (ovf_recalls_w)
    `UNUSED_VAR (ovf_remote_hits_w)
    `UNUSED_VAR (ovf_merges_w)

    // -------------------------------------------------------------------------
    // 2. Fair Forward-Progress & Livelock-Prevention Arbiter
    // -------------------------------------------------------------------------
    logic [NUM_NODES-1:0]        arb_cooldown_mask_w;
    logic [7:0]                  arb_max_retry_w;
    logic [11:0]                 arb_max_age_w;
    logic [31:0]                 arb_lock_comp_w;
    logic [31:0]                 arb_lock_tmo_w;
    logic [31:0]                 arb_livelock_prev_w;
    logic [NUM_NODES-1:0][15:0]  arb_node_grant_cnt_w;
    logic [NUM_NODES-1:0][15:0]  arb_node_lock_cnt_w;
    logic [31:0]                 arb_hot_switches_w;
    logic [NUM_NODES-1:0]        arb_hot_contenders_w;
    logic                        arb_skew_alert_w;
    logic [15:0]                 arb_grant_imbalance_w;

    VX_l2_fair_prog_arb #(
        .NUM_NODES (NUM_NODES)
    ) u_fair_prog_arb (
        .clk                      (clk),
        .reset                    (reset),
        .fair_arb_en              (fair_arb_en),
        .starve_retry_thresh      (starve_retry_thresh),
        .starve_age_thresh        (starve_age_thresh),
        .lock_max_cycles          (lock_max_cycles),
        .cand_req_valid           (arb_req_valid),
        .cand_req_addr            (arb_req_addr),
        .cand_req_qos             (arb_req_qos),
        .grant_valid              (arb_grant_valid),
        .grant_ready              (arb_grant_ready),
        .grant_node               (arb_grant_node),
        .grant_mask               (arb_grant_mask),
        .cand_deferred_by_lock    (arb_deferred_by_lock),
        .retry_event_valid        (retry_event_valid),
        .retry_node               (retry_node),
        .retry_addr               (retry_addr),
        .txn_done_valid           (txn_done_valid),
        .txn_done_node            (txn_done_node),
        .txn_done_addr            (txn_done_addr),
        .fair_lock_active         (fair_lock_active),
        .fair_lock_node           (fair_lock_node),
        .fair_lock_addr           (fair_lock_addr),
        .starved_node_mask_out    (starved_node_mask_out),
        .cooldown_node_mask_out   (arb_cooldown_mask_w),
        .max_retry_seen_out       (arb_max_retry_w),
        .max_wait_age_out         (arb_max_age_w),
        .lock_acquisitions_out    (fair_lock_acqs_out),
        .lock_completions_out     (arb_lock_comp_w),
        .lock_timeouts_out        (arb_lock_tmo_w),
        .livelock_preventions_out (arb_livelock_prev_w),
        .node_grant_cnt_out       (arb_node_grant_cnt_w),
        .node_lock_cnt_out        (arb_node_lock_cnt_w),
        .hot_line_switches_out    (arb_hot_switches_w),
        .hot_contender_mask_out   (arb_hot_contenders_w),
        .fairness_skew_alert_out  (arb_skew_alert_w),
        .grant_imbalance_out      (arb_grant_imbalance_w)
    );

    `UNUSED_VAR (arb_cooldown_mask_w)
    `UNUSED_VAR (arb_max_retry_w)
    `UNUSED_VAR (arb_max_age_w)
    `UNUSED_VAR (arb_lock_comp_w)
    `UNUSED_VAR (arb_lock_tmo_w)
    `UNUSED_VAR (arb_livelock_prev_w)
    `UNUSED_VAR (arb_node_grant_cnt_w)
    `UNUSED_VAR (arb_node_lock_cnt_w)
    `UNUSED_VAR (arb_hot_switches_w)
    `UNUSED_VAR (arb_hot_contenders_w)
    `UNUSED_VAR (arb_skew_alert_w)
    `UNUSED_VAR (arb_grant_imbalance_w)

    // -------------------------------------------------------------------------
    // 3. Hardware Sharing-Pattern & Speculative Snoop-Ahead Predictor
    // -------------------------------------------------------------------------
    logic [1:0]       spec_conf_w;
    logic [31:0]      spec_total_w;
    logic [31:0]      spec_hit_cnt_w;
    logic [31:0]      spec_mispred_w;
    logic [31:0]      spec_direct_m_cnt_w;
    logic [31:0]      spec_fwd_cnt_w;
    logic [31:0]      spec_skip_cnt_w;
    logic [3:0][31:0] spec_class_cnt_w;
    logic [31:0]      spec_evict_cnt_w;
    logic             spec_throttled_w;

    VX_l2_spec_snoop_pred #(
        .TABLE_ENTRIES (32),
        .REGION_GRAN   (12),
        .MAX_SHARERS   (NUM_NODES)
    ) u_spec_snoop_pred (
        .clk                    (clk),
        .reset                  (reset),
        .pred_en                (spec_pred_en),
        .qry_valid              (spec_qry_valid),
        .qry_addr               (spec_qry_addr),
        .qry_op                 (spec_qry_op),
        .qry_src_node           (spec_qry_src_node),
        .spec_hit               (spec_hit),
        .spec_pattern_class     (spec_pattern_class),
        .spec_fwd_hint          (spec_fwd_hint),
        .spec_fwd_owner_node    (spec_fwd_owner_node),
        .spec_direct_m_hint     (spec_direct_m_hint),
        .spec_mcast_hint_mask   (spec_mcast_hint_mask),
        .spec_skip_snoop_hint   (spec_skip_snoop_hint),
        .spec_confidence_out    (spec_conf_w),
        .train_valid            (dir_upd_valid && dir_new_entry.valid),
        .train_addr             (dir_upd_addr),
        .train_op               (dir_cause_op),
        .train_src_node         (spec_qry_src_node),
        .train_dir_state        (dir_new_entry.state),
        .train_owner_node       (dir_new_entry.owner_node),
        .train_sharer_vec       (dir_new_entry.sharer_vec),
        .train_snoop_was_needed (snoop_was_needed),
        .train_snoop_was_hit    (snoop_was_hit),
        .pred_total_cnt_out     (spec_total_w),
        .pred_hit_cnt_out       (spec_hit_cnt_w),
        .pred_correct_cnt_out   (spec_correct_cnt_out),
        .pred_mispred_cnt_out   (spec_mispred_w),
        .pred_direct_m_cnt_out  (spec_direct_m_cnt_w),
        .pred_fwd_cnt_out       (spec_fwd_cnt_w),
        .pred_skip_snp_cnt_out  (spec_skip_cnt_w),
        .pred_class_cnt_out     (spec_class_cnt_w),
        .pred_evict_cnt_out     (spec_evict_cnt_w),
        .pred_throttled_out     (spec_throttled_w)
    );

    `UNUSED_VAR (spec_conf_w)
    `UNUSED_VAR (spec_total_w)
    `UNUSED_VAR (spec_hit_cnt_w)
    `UNUSED_VAR (spec_mispred_w)
    `UNUSED_VAR (spec_direct_m_cnt_w)
    `UNUSED_VAR (spec_fwd_cnt_w)
    `UNUSED_VAR (spec_skip_cnt_w)
    `UNUSED_VAR (spec_class_cnt_w)
    `UNUSED_VAR (spec_evict_cnt_w)
    `UNUSED_VAR (spec_throttled_w)

    // -------------------------------------------------------------------------
    // 4. Background Directory SRAM SECDED Patrol Scrubber
    // -------------------------------------------------------------------------
    logic        scrub_active_w;
    logic        scrub_ce_pulse_w;
    logic        scrub_ue_pulse_w;
    logic [31:0] scrub_lockouts_w;
    logic [31:0] scrub_clean_w;
    logic [7:0]  scrub_last_syn_w;
    logic [15:0] scrub_last_set_w;
    logic [3:0]  scrub_last_way_w;

    VX_l2_dir_scrubber #(
        .SF_SETS         (SF_SETS),
        .SF_WAYS         (SF_WAYS),
        .SCRUB_INTERVAL  (16),
        .LOCKOUT_ENTRIES (8)
    ) u_dir_scrubber (
        .clk                    (clk),
        .reset                  (reset),
        .scrub_en               (scrub_en),
        .dir_pipeline_busy      (dir_pipeline_busy),
        .scrub_period_cfg       (scrub_period_cfg),
        .lockout_alloc_valid    (txn_issue_valid),
        .lockout_alloc_addr     (txn_issue_addr),
        .lockout_retire_valid   (txn_done_valid),
        .lockout_retire_addr    (txn_done_addr),
        .scrub_rd_valid         (scrub_rd_valid),
        .scrub_rd_ready         (scrub_rd_ready),
        .scrub_rd_set           (scrub_rd_set),
        .scrub_rd_way           (scrub_rd_way),
        .scrub_rsp_valid        (scrub_rsp_valid),
        .scrub_rsp_entry        (scrub_rsp_entry),
        .scrub_rsp_parity       (scrub_rsp_parity),
        .ecc_inj_en             (ecc_inj_en),
        .ecc_inj_mask           (ecc_inj_mask),
        .scrub_wr_valid         (scrub_wr_valid),
        .scrub_wr_ready         (scrub_wr_ready),
        .scrub_wr_set           (scrub_wr_set),
        .scrub_wr_way           (scrub_wr_way),
        .scrub_wr_entry         (scrub_wr_entry),
        .scrub_wr_parity        (scrub_wr_parity),
        .scrub_active           (scrub_active_w),
        .dir_scrub_ce_pulse     (scrub_ce_pulse_w),
        .dir_scrub_ue_pulse     (scrub_ue_pulse_w),
        .dir_scrub_ce_cnt       (dir_scrub_ce_cnt),
        .dir_scrub_ue_cnt       (dir_scrub_ue_cnt),
        .dir_scrub_walks_cnt    (dir_scrub_walks_cnt_out),
        .dir_scrub_lockouts_cnt (scrub_lockouts_w),
        .dir_scrub_clean_cnt    (scrub_clean_w),
        .dir_scrub_last_syn     (scrub_last_syn_w),
        .dir_scrub_last_set     (scrub_last_set_w),
        .dir_scrub_last_way     (scrub_last_way_w)
    );

    `UNUSED_VAR (scrub_active_w)
    `UNUSED_VAR (scrub_ce_pulse_w)
    `UNUSED_VAR (scrub_ue_pulse_w)
    `UNUSED_VAR (scrub_lockouts_w)
    `UNUSED_VAR (scrub_clean_w)
    `UNUSED_VAR (scrub_last_syn_w)
    `UNUSED_VAR (scrub_last_set_w)
    `UNUSED_VAR (scrub_last_way_w)

    // -------------------------------------------------------------------------
    // 5. Online MOESI Protocol Compliance & Invariant Checker
    // -------------------------------------------------------------------------
    moesi_dir_state_e proto_viol_state_w;
    logic [31:0]      proto_checks_cnt_w;
    logic [31:0]      proto_swmr_errs_w;
    logic [31:0]      proto_trans_errs_w;
    logic [31:0]      proto_rsp_errs_w;
    logic [31:0]      proto_dwell_errs_w;
    logic [4:0]       proto_active_trans_w;
    logic [7:0]       proto_last_err_code_w;
    logic [31:0]      proto_last_err_cyc_w;
    logic [3:0][7:0]  proto_err_hist_codes_w;
    logic [3:0][31:0] proto_err_hist_cycles_w;

    VX_l2_proto_checker #(
        .TRACK_SLOTS (16),
        .MAX_SHARERS (NUM_NODES)
    ) u_proto_checker (
        .clk                        (clk),
        .reset                      (reset),
        .chk_en                     (proto_chk_en),
        .clear_sticky               (clear_stats),
        .dwell_thresh_cfg           (proto_dwell_thresh_cfg),
        .dir_upd_valid              (dir_upd_valid),
        .dir_upd_addr               (dir_upd_addr),
        .dir_prev_state             (dir_prev_state),
        .dir_new_entry              (dir_new_entry),
        .dir_cause_op               (dir_cause_op),
        .coh_rsp_valid              (coh_rsp_valid),
        .coh_rsp                    (coh_rsp),
        .coh_cur_sharer_vec         (coh_cur_sharer_vec),
        .coh_cur_dir_state          (coh_cur_dir_state),
        .txn_start_valid            (txn_issue_valid),
        .txn_start_id               (txn_issue_id),
        .txn_start_addr             (txn_issue_addr),
        .txn_start_state            (txn_issue_state),
        .txn_done_valid             (txn_done_valid),
        .txn_done_id                (txn_done_id),
        .proto_violation_alert      (proto_violation_alert),
        .proto_violation_code       (proto_violation_code),
        .proto_violation_addr       (proto_violation_addr),
        .proto_violation_state      (proto_viol_state_w),
        .proto_checks_cnt_out       (proto_checks_cnt_w),
        .proto_violations_cnt_out   (proto_violations_cnt_out),
        .proto_swmr_errs_cnt_out    (proto_swmr_errs_w),
        .proto_trans_errs_cnt_out   (proto_trans_errs_w),
        .proto_rsp_errs_cnt_out     (proto_rsp_errs_w),
        .proto_dwell_errs_cnt_out   (proto_dwell_errs_w),
        .proto_max_dwell_out        (proto_max_dwell_out),
        .proto_active_trans_cnt_out (proto_active_trans_w),
        .proto_last_err_code_out    (proto_last_err_code_w),
        .proto_last_err_cycle_out   (proto_last_err_cyc_w),
        .proto_err_hist_codes_out   (proto_err_hist_codes_w),
        .proto_err_hist_cycles_out  (proto_err_hist_cycles_w)
    );

    `UNUSED_VAR (proto_viol_state_w)
    `UNUSED_VAR (proto_checks_cnt_w)
    `UNUSED_VAR (proto_swmr_errs_w)
    `UNUSED_VAR (proto_trans_errs_w)
    `UNUSED_VAR (proto_rsp_errs_w)
    `UNUSED_VAR (proto_dwell_errs_w)
    `UNUSED_VAR (proto_active_trans_w)
    `UNUSED_VAR (proto_last_err_code_w)
    `UNUSED_VAR (proto_last_err_cyc_w)
    `UNUSED_VAR (proto_err_hist_codes_w)
    `UNUSED_VAR (proto_err_hist_cycles_w)

    // -------------------------------------------------------------------------
    // 6. Cross-Die Directory Proxy & Fence-Epoch Tracking Table
    // -------------------------------------------------------------------------
    logic        d2d_line_hazard_w;
    logic [4:0]  d2d_active_cnt_w;
    logic [7:0]  d2d_cur_epoch_w;
    logic        d2d_tmo_alert_w;
    logic [31:0] d2d_allocs_w;
    logic [31:0] d2d_fences_w;
    logic [31:0] d2d_timeouts_w;
    logic [31:0] d2d_orphans_w;
    logic [31:0] d2d_nacks_w;

    VX_l2_d2d_dir_proxy_tbl #(
        .PROXY_ENTRIES (16),
        .EPOCH_W       (8)
    ) u_d2d_dir_proxy_tbl (
        .clk                     (clk),
        .reset                   (reset),
        .dual_die_en             (dual_die_en),
        .local_die_id            (local_die_id),
        .d2d_timeout_cfg         (d2d_timeout_cfg),
        .proxy_alloc_valid       (d2d_proxy_alloc_valid),
        .proxy_alloc_ready       (d2d_proxy_alloc_ready),
        .proxy_alloc_txn_id      (d2d_proxy_alloc_txn_id),
        .proxy_alloc_addr        (d2d_proxy_alloc_addr),
        .proxy_alloc_op          (d2d_proxy_alloc_op),
        .proxy_alloc_src_node    (d2d_proxy_alloc_src_node),
        .proxy_alloc_rmt_mask    (d2d_proxy_alloc_rmt_mask),
        .proxy_alloc_need_data   (d2d_proxy_alloc_need_data),
        .proxy_alloc_epoch_id    (d2d_proxy_alloc_epoch_id),
        .rmt_rsp_valid           (d2d_rmt_rsp_valid),
        .rmt_rsp_ready           (d2d_rmt_rsp_ready),
        .rmt_rsp                 (d2d_rmt_rsp),
        .proxy_done_valid        (d2d_proxy_done_valid),
        .proxy_done_ready        (d2d_proxy_done_ready),
        .proxy_done_txn_id       (d2d_proxy_done_txn_id),
        .proxy_done_epoch_id     (d2d_proxy_done_epoch_id),
        .proxy_done_addr         (d2d_proxy_done_addr),
        .proxy_done_has_data     (d2d_proxy_done_has_data),
        .proxy_done_data         (d2d_proxy_done_data),
        .proxy_done_dirty        (d2d_proxy_done_dirty),
        .proxy_done_err          (d2d_proxy_done_err),
        .proxy_done_poison       (d2d_proxy_done_poison),
        .fence_req_valid         (d2d_fence_req_valid),
        .fence_req_ready         (d2d_fence_req_ready),
        .fence_src_node          (d2d_fence_src_node),
        .fence_ack_valid         (d2d_fence_ack_valid),
        .fence_ack_ready         (d2d_fence_ack_ready),
        .fence_ack_epoch_id      (d2d_fence_ack_epoch_id),
        .fence_ack_node          (d2d_fence_ack_node),
        .d2d_fence_busy          (d2d_fence_busy),
        .d2d_proxy_full          (d2d_proxy_full),
        .d2d_line_hazard_stall   (d2d_line_hazard_w),
        .d2d_active_cnt_out      (d2d_active_cnt_w),
        .d2d_cur_epoch_out       (d2d_cur_epoch_w),
        .d2d_timeout_alert_out   (d2d_tmo_alert_w),
        .d2d_allocs_cnt_out      (d2d_allocs_w),
        .d2d_completions_cnt_out (d2d_completions_cnt_out),
        .d2d_fences_cnt_out      (d2d_fences_w),
        .d2d_timeouts_cnt_out    (d2d_timeouts_w),
        .d2d_orphans_cnt_out     (d2d_orphans_w),
        .d2d_nacks_cnt_out       (d2d_nacks_w),
        .d2d_hazard_stalls_cnt_out(d2d_hazard_stalls_out)
    );

    `UNUSED_VAR (d2d_line_hazard_w)
    `UNUSED_VAR (d2d_active_cnt_w)
    `UNUSED_VAR (d2d_cur_epoch_w)
    `UNUSED_VAR (d2d_tmo_alert_w)
    `UNUSED_VAR (d2d_allocs_w)
    `UNUSED_VAR (d2d_fences_w)
    `UNUSED_VAR (d2d_timeouts_w)
    `UNUSED_VAR (d2d_orphans_w)
    `UNUSED_VAR (d2d_nacks_w)

    // -------------------------------------------------------------------------
    // 7. Coherence Transaction Latency Histogram & Watermark Profiler
    // -------------------------------------------------------------------------
    logic [7:0][31:0] lat_remote_hist_w;
    logic [31:0]      lat_min_cyc_w;
    logic [31:0]      lat_local_max_w;
    logic [31:0]      lat_snoop_max_w;
    logic [31:0]      lat_remote_max_w;
    logic [31:0]      lat_last_cyc_w;
    logic [31:0]      lat_local_txns_w;
    logic [31:0]      lat_snoop_txns_w;
    logic [31:0]      lat_remote_txns_w;
    logic [31:0]      lat_read_txns_w;
    logic [31:0]      lat_write_txns_w;
    logic [31:0]      lat_atomic_txns_w;
    logic [63:0]      lat_accum_cyc_w;
    logic [4:0]       lat_inflight_w;
    logic             lat_slot_ovf_w;
    logic [31:0]      lat_p95_est_w;
    logic [7:0]       lat_slow_streak_w;
    logic [7:0]       lat_slow_streak_max_w;

    VX_l2_coh_latency_hist #(
        .INFLIGHT_SLOTS (16),
        .NUM_BUCKETS    (8),
        .SLIDING_WIN    (16)
    ) u_coh_latency_hist (
        .clk                    (clk),
        .reset                  (reset),
        .prof_en                (prof_en),
        .clear_stats            (clear_stats),
        .tail_thresh_cfg        (32'd256),
        .issue_valid            (txn_issue_valid),
        .issue_txn_id           (txn_issue_id),
        .issue_is_remote_die    (txn_issue_is_remote),
        .issue_snoop_expected   (txn_issue_snoop_exp),
        .issue_req_op           (dir_cause_op),
        .snoop_mark_valid       (txn_snoop_mark_valid),
        .snoop_mark_txn_id      (txn_snoop_mark_id),
        .done_valid             (txn_done_valid),
        .done_txn_id            (txn_done_id),
        .done_was_snooped       (txn_done_was_snooped),
        .local_hist_bins_out    (lat_local_hist_out),
        .snoop_hist_bins_out    (lat_snoop_hist_out),
        .remote_hist_bins_out   (lat_remote_hist_w),
        .lat_max_cycles_out     (lat_max_cycles_out),
        .lat_min_cycles_out     (lat_min_cyc_w),
        .lat_local_max_out      (lat_local_max_w),
        .lat_snoop_max_out      (lat_snoop_max_w),
        .lat_remote_max_out     (lat_remote_max_w),
        .lat_last_cycles_out    (lat_last_cyc_w),
        .lat_win_avg_cycles_out (lat_win_avg_cycles_out),
        .lat_tail_outliers_out  (lat_tail_outliers_out),
        .lat_total_txns_out     (lat_total_txns_out),
        .lat_local_txns_out     (lat_local_txns_w),
        .lat_snoop_txns_out     (lat_snoop_txns_w),
        .lat_remote_txns_out    (lat_remote_txns_w),
        .lat_read_txns_out      (lat_read_txns_w),
        .lat_write_txns_out     (lat_write_txns_w),
        .lat_atomic_txns_out    (lat_atomic_txns_w),
        .lat_accum_cycles_out   (lat_accum_cyc_w),
        .lat_inflight_cnt_out    (lat_inflight_w),
        .lat_slot_ovf_out        (lat_slot_ovf_w),
        .lat_p95_est_cycles_out  (lat_p95_est_w),
        .lat_slow_streak_out     (lat_slow_streak_w),
        .lat_slow_streak_max_out (lat_slow_streak_max_w)
    );

    `UNUSED_VAR (lat_remote_hist_w)
    `UNUSED_VAR (lat_min_cyc_w)
    `UNUSED_VAR (lat_local_max_w)
    `UNUSED_VAR (lat_snoop_max_w)
    `UNUSED_VAR (lat_remote_max_w)
    `UNUSED_VAR (lat_last_cyc_w)
    `UNUSED_VAR (lat_local_txns_w)
    `UNUSED_VAR (lat_snoop_txns_w)
    `UNUSED_VAR (lat_remote_txns_w)
    `UNUSED_VAR (lat_read_txns_w)
    `UNUSED_VAR (lat_write_txns_w)
    `UNUSED_VAR (lat_atomic_txns_w)
    `UNUSED_VAR (lat_accum_cyc_w)
    `UNUSED_VAR (lat_inflight_w)
    `UNUSED_VAR (lat_slot_ovf_w)
    `UNUSED_VAR (lat_p95_est_w)
    `UNUSED_VAR (lat_slow_streak_w)
    `UNUSED_VAR (lat_slow_streak_max_w)

    `UNUSED_PARAM (SF_SET_W)
    `UNUSED_PARAM (SF_WAY_W)

endmodule
