// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Advanced NoC Fabric Extension Top-Level Wrapper:
// Instantiates and interconnects all 7 advanced NoC QoS, collective, adaptive
// routing, packet reorder, age-matrix arbitration, congestion control, and
// trace capture engines:
//   1. VX_noc_coll_tree_engine
//   2. VX_noc_adaptive_advisor
//   3. VX_noc_token_bucket
//   4. VX_noc_pkt_rob
//   5. VX_noc_age_matrix
//   6. VX_noc_congestion_ctrl
//   7. VX_noc_trace_capture
// Consumes mesh flit, credit, VC busy, QoS, and alert signals and drives
// clean, observable outputs (`coll_out_valid`, `coll_out_flit`,
// `adaptive_port_hint`, `throttle_mask_out`, `rob_out_valid`, `rob_out_flit`,
// `age_grant_out`, `ecn_level_out`, `trace_count_out`, `adv_perf_out`) for
// direct integration in `VX_noc_mesh_top`.
module VX_noc_adv_fabric_ext #(
    parameter int MESH_X      = VX_noc_pkg::NOC_ARCH_MESH_X,
    parameter int MESH_Y      = VX_noc_pkg::NOC_ARCH_MESH_Y,
    parameter int NUM_VCS     = VX_noc_pkg::NOC_NUM_VCS,
    parameter int NUM_PORTS   = VX_noc_pkg::NOC_NUM_PORTS,
    parameter int VC_DEPTH    = VX_noc_pkg::NOC_CREDIT_DEPTH,
    parameter int CREDIT_W    = VX_noc_pkg::NOC_CREDIT_CNT_W,
    parameter int MAX_GROUPS  = 8,
    parameter int TRACE_DEPTH = 64,
    parameter int TRACE_PTR_W = $clog2(TRACE_DEPTH),
    parameter int AGE_REQS    = (NUM_PORTS * NUM_VCS)
) (
    input  logic                                                      clk,
    input  logic                                                      reset,
    input  logic                                                      die_id,
    input  VX_noc_pkg::noc_qos_cfg_t                                  qos_cfg,

    // Mesh flit, credit, VC busy, QoS, and alert inputs
    input  VX_noc_pkg::noc_flit_t                                     mesh_in_flit,
    output logic                                                      mesh_in_ready,
    input  VX_noc_pkg::noc_coord_t                                    advisor_cur_coord,
    input  VX_noc_pkg::noc_coord_t                                    advisor_dst_coord,
    input  VX_noc_pkg::noc_port_e                                     advisor_in_port,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0]           port_credits_in,
    input  logic [MESH_X*MESH_Y-1:0][NUM_PORTS-1:0][NUM_VCS-1:0]      vc_busy_in,
    input  logic [MESH_X*MESH_Y-1:0]                                  node_inj_evt_in,
    input  logic [MESH_X*MESH_Y-1:0]                                  node_ej_evt_in,
    input  VX_noc_pkg::noc_qos_e [MESH_X*MESH_Y-1:0]                  node_qos_in,
    input  logic [MESH_X*MESH_Y-1:0]                                  node_starving_in,
    input  logic                                                      deadlock_alert_in,
    input  logic                                                      ecc_ue_alert_in,

    // Collective, adaptive, QoS, ROB, ECN, and trace configuration controls
    input  logic                                                      coll_cfg_valid,
    input  logic [2:0]                                                coll_cfg_group_id,
    input  logic [1:0]                                                coll_cfg_op,
    input  logic [1:0]                                                coll_cfg_red_op,
    input  VX_l2_moesi_pkg::l2_dtype_e                                coll_cfg_dtype,
    input  logic [VX_noc_pkg::NOC_MAX_NODES-1:0]                      coll_cfg_child_mask,
    input  logic [VX_noc_pkg::NOC_MAX_NODES-1:0]                      coll_cfg_member_mask,
    input  VX_noc_pkg::noc_coord_t                                    coll_cfg_parent_coord,
    input  logic                                                      coll_cfg_is_root,
    input  logic [3:0]                                                coll_cfg_scatter_slice,
    input  logic                                                      adaptive_en,
    input  logic                                                      shaper_en,
    input  logic                                                      rate_cfg_valid,
    input  logic [1:0]                                                rate_cfg_qos,
    input  logic [7:0]                                                rate_cfg_cir_step,
    input  logic [7:0]                                                rate_cfg_pir_step,
    input  logic                                                      rob_en,
    input  logic                                                      rob_flush_valid,
    input  logic [MESH_X*MESH_Y-1:0]                                  rob_flush_mask,
    input  logic                                                      ecn_ctrl_en,
    input  logic                                                      trace_capture_en,
    input  logic                                                      trace_clear_buf,
    input  logic                                                      trace_freeze_on_wrap,
    input  logic                                                      trace_unfreeze_pulse,
    input  logic                                                      trace_rd_en,
    input  logic                                                      trace_rd_cursor_mode,
    input  logic [TRACE_PTR_W-1:0]                                    trace_rd_addr,

    // Downstream handshakes
    input  logic                                                      coll_out_ready,
    input  logic                                                      rob_out_ready,
    input  logic                                                      age_grant_ack,

    // Observable outputs consumed by VX_noc_mesh_top / telemetry
    output logic                                                      coll_out_valid,
    output VX_noc_pkg::noc_flit_t                                     coll_out_flit,
    output VX_noc_pkg::noc_port_e                                     adaptive_port_hint,
    output logic [MESH_X*MESH_Y-1:0][3:0]                             throttle_mask_out,
    output logic                                                      rob_out_valid,
    output VX_noc_pkg::noc_flit_t                                     rob_out_flit,
    output logic [AGE_REQS-1:0]                                       age_grant_out,
    output logic [1:0]                                                ecn_level_out,
    output logic [TRACE_PTR_W:0]                                      trace_count_out,
    output VX_noc_pkg::noc_perf_cnt_t                                 adv_perf_out,

    // Auxiliary status & trace readout
    output VX_noc_pkg::noc_vn_e                                       adaptive_vc_hint_out,
    output VX_noc_pkg::noc_port_e                                     adaptive_la_hint_out,
    output logic                                                      adaptive_esc_promo_out,
    output logic [NUM_PORTS-1:0]                                      adaptive_legal_mask_out,
    output logic [2:0]                                                adaptive_esc_reason_out,
    output logic [MAX_GROUPS-1:0]                                     coll_active_mask_out,
    output logic [MESH_X*MESH_Y-1:0]                                  tb_node_debt_alert_out,
    output logic signed [7:0]                                         ecn_press_slope_out,
    output logic [11:0]                                               age_fair_spread_out,
    output logic                                                      rob_gap_fault_out,
    output logic                                                      trace_rd_valid_out,
    output logic [31:0]                                               trace_rd_ts_out,
    output VX_noc_pkg::noc_flit_hdr_t                                 trace_rd_hdr_out,
    output logic [31:0]                                               trace_digest_out,
    output logic                                                      trace_wrapped_out,
    output logic                                                      trace_frozen_out
);
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;

    localparam int NUM_NODES = MESH_X * MESH_Y;

    `STATIC_ASSERT(NUM_NODES >= 1 && NUM_NODES <= NOC_MAX_NODES, ("NUM_NODES out of range"))
    `STATIC_ASSERT(NUM_VCS == NOC_NUM_VCS, ("NUM_VCS must match NOC_NUM_VCS"))
    `STATIC_ASSERT(NUM_PORTS == NOC_NUM_PORTS, ("NUM_PORTS must match NOC_NUM_PORTS"))

    // -------------------------------------------------------------------------
    // Internal Interconnect Wires Across All 7 Submodules
    // -------------------------------------------------------------------------
    // Collective engine signals
    logic                  coll_in_ready;
    logic [MAX_GROUPS-1:0] coll_grp_active;
    logic [MAX_GROUPS-1:0] coll_grp_done;
    logic [MAX_GROUPS-1:0] coll_grp_err;
    logic [MAX_GROUPS-1:0] coll_grp_timeout;
    logic [MAX_GROUPS-1:0][15:0] coll_grp_age;
    logic [31:0]           coll_ops_done;
    logic [31:0]           coll_flits_red;
    logic [31:0]           coll_barriers_done;
    logic [31:0]           coll_timeouts;
    logic [3:0][31:0]      coll_op_hist;
    logic [31:0]           coll_nan_events;
    logic [31:0]           coll_ecc_errors;

    // Adaptive advisor signals
    logic [NOC_NODE_ID_W-1:0]             cur_node_id;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]    cur_vc_busy;
    logic [NUM_PORTS-1:0]                 cur_port_starving;
    logic                                 adv_hint_valid;
    noc_route_mode_e                      adv_mode_hint;
    logic                                 adv_turn_legal;
    logic [NUM_PORTS-1:0][7:0]            adv_port_pressure;
    logic [NUM_VCS-1:0][7:0]              adv_vn_pressure;
    logic [NUM_PORTS-1:0][31:0]           adv_port_sel_cnt;
    logic [3:0]                           adv_min_hops;
    logic [2:0]                           adv_min_paths;
    logic [31:0]                          adv_decisions;
    logic [31:0]                          adv_diversions;
    logic [31:0]                          adv_esc_promos;
    logic [31:0]                          adv_turn_blocks;
    logic [5:0][31:0]                     adv_esc_hist;

    // Token bucket signals
    logic [NUM_NODES-1:0][3:0]            tb_throttle_mask;
    logic [NUM_NODES-1:0]                 tb_inj_allow;
    logic [NUM_NODES-1:0][1:0]            tb_inj_color;
    logic [NUM_NODES-1:0][3:0]            tb_cir_empty;
    logic [NUM_NODES-1:0][3:0]            tb_pir_empty;
    logic [NUM_NODES-1:0][7:0]            tb_max_debt;
    logic [NUM_NODES-1:0][31:0]           tb_node_throttles;
    logic [3:0][11:0]                     tb_min_class_tok;
    logic [3:0][31:0]                     tb_green_grants;
    logic [3:0][31:0]                     tb_yellow_grants;
    logic [3:0][31:0]                     tb_red_throttles;
    logic [31:0]                          tb_refill_epochs;
    logic [31:0]                          tb_backoff_cycles;
    logic [31:0]                          tb_tokens_debited;
    logic [NUM_NODES-1:0]                 tb_node_debt_alert;
    logic [3:0][31:0]                     tb_cir_empty_cycles;
    logic [31:0]                          tb_rate_cfg_updates;
    logic [NUM_NODES-1:0][3:0]            tb_req_cost;

    // ROB signals
    logic                                 rob_in_ready;
    logic [NUM_NODES-1:0][NOC_SEQ_W-1:0]  rob_exp_seq;
    logic [NUM_NODES-1:0][15:0]           rob_slot_mask;
    logic [NUM_NODES-1:0][4:0]            rob_stream_occ;
    logic [NUM_NODES-1:0][4:0]            rob_stream_peak;
    logic [NUM_NODES-1:0][15:0]           rob_stream_max_gap;
    logic [NUM_NODES-1:0][7:0]            rob_stream_sack;
    logic [NUM_NODES-1:0]                 rob_gap_pend;
    logic [NUM_NODES-1:0]                 rob_gap_err;
    logic                                 rob_dup_pulse;
    logic                                 rob_stale_pulse;
    logic [31:0]                          rob_retired_cnt;
    logic [31:0]                          rob_ooo_cnt;
    logic [31:0]                          rob_drop_cnt;
    logic [31:0]                          rob_gap_skips;
    logic [31:0]                          rob_poison_ret;
    logic [31:0]                          rob_bypass_ret;
    logic [31:0]                          rob_burst_drains;
    logic [NUM_NODES-1:0][15:0]           rob_seq_epochs;

    // Age matrix signals
    logic [AGE_REQS-1:0]                  age_reqs_vec;
    logic [AGE_REQS-1:0]                  age_boost_vec;
    logic [AGE_REQS-1:0][1:0]             age_weight_vec;
    logic                                 age_grant_valid;
    logic [$clog2(AGE_REQS)-1:0]          age_grant_idx;
    logic                                 age_grant_esc;
    logic [AGE_REQS-1:0]                  age_starving_mask;
    logic [11:0]                          age_max_wait;
    logic [3:0][31:0]                     age_wait_hist;
    logic [31:0]                          age_grants_tot;
    logic [31:0]                          age_esc_tot;
    logic [31:0]                          age_max_streak;
    logic [11:0]                          age_fair_spread;
    logic [31:0]                          age_hog_preempts;
    logic [AGE_REQS-1:0][15:0]            age_per_req_grants;

    // Congestion controller signals
    logic [NUM_NODES-1:0][NUM_VCS-1:0]    node_vc_busy_or;
    logic [NUM_VCS-1:0][1:0]              ecn_vn_level;
    logic [NUM_VCS-1:0][7:0]              ecn_vn_press;
    logic [NUM_VCS-1:0][7:0]              ecn_vn_peak;
    logic [NUM_NODES-1:0][7:0]            ecn_node_press;
    logic [NUM_NODES-1:0]                 ecn_dyn_throttle;
    logic [7:0]                           ecn_duty_cycle;
    logic signed [11:0]                   ecn_imbalance;
    logic signed [11:0]                   ecn_peak_imbalance;
    logic [31:0]                          ecn_mark_events;
    logic [31:0]                          ecn_escalations;
    logic [31:0]                          ecn_throttle_cycles;
    logic [3:0][31:0]                     ecn_state_cycles;
    logic signed [7:0]                    ecn_press_slope;
    logic [NUM_VCS-1:0][31:0]             ecn_vn_sev_epochs;
    logic [31:0]                          ecn_oscillations;
    logic [NUM_NODES-1:0][7:0]            ecn_node_peak_press;
    logic [1:0]                           ecn_level_w;

    // Trace capture signals
    noc_flit_t                            trace_obs_flit;
    logic [TRACE_PTR_W-1:0]               trace_wr_ptr;
    logic [TRACE_PTR_W-1:0]               trace_rd_cursor;
    logic [TRACE_PTR_W-1:0]               trace_first_trig_ptr;
    logic                                 trace_wrapped;
    logic                                 trace_frozen;
    logic                                 trace_triggered;
    logic [TRACE_PTR_W:0]                 trace_watermark;
    logic [NUM_VCS-1:0][31:0]             trace_vn_cnt;
    logic [3:0][31:0]                     trace_qos_cnt;
    logic [NOC_MAX_NODES-1:0]             trace_src_seen;
    logic [31:0]                          trace_ecc_trigs;
    logic [31:0]                          trace_dl_trigs;
    logic [31:0]                          trace_tot_captured;
    logic [31:0]                          trace_dropped_frozen;
    logic [63:0]                          trace_rd_pay_lo;
    logic [3:0]                           trace_rd_flags;

    // -------------------------------------------------------------------------
    // Cross-Submodule Conditioning & Combining Logic
    // -------------------------------------------------------------------------
    always_comb begin
        cur_node_id = noc_coord_to_node_id(advisor_cur_coord, MESH_X);
        if (int'(cur_node_id) < NUM_NODES) begin
            cur_vc_busy = vc_busy_in[int'(cur_node_id)];
        end else begin
            cur_vc_busy = vc_busy_in[0];
        end

        for (int p = 0; p < NUM_PORTS; ++p) begin
            cur_port_starving[p] = (|node_starving_in) && (|cur_vc_busy[p]);
            for (int v = 0; v < NUM_VCS; ++v) begin
                age_reqs_vec[p * NUM_VCS + v]   = cur_vc_busy[p][v];
                age_boost_vec[p * NUM_VCS + v]  = (v == int'(VN_ESC)) ||
                                                  (mesh_in_flit.valid && (int'(mesh_in_flit.hdr.vn) == v) &&
                                                   (mesh_in_flit.hdr.qos == QOS_CRITICAL));
                age_weight_vec[p * NUM_VCS + v] = (v == int'(VN_ESC)) ? 2'd3 :
                                                  ((v == int'(VN_RSP)) ? 2'd2 : 2'd1);
            end
        end

        for (int n = 0; n < NUM_NODES; ++n) begin
            tb_req_cost[n] = 4'd1;
            for (int v = 0; v < NUM_VCS; ++v) begin
                logic any_p_busy;
                any_p_busy = 1'b0;
                for (int p = 0; p < NUM_PORTS; ++p) begin
                    if (vc_busy_in[n][p][v]) begin
                        any_p_busy = 1'b1;
                    end
                end
                node_vc_busy_or[n][v] = any_p_busy;
            end
        end

        // Observe collective egress if valid, otherwise incoming mesh flit
        trace_obs_flit = coll_out_valid ? coll_out_flit : mesh_in_flit;
        mesh_in_ready  = coll_in_ready && rob_in_ready;
    end

    // -------------------------------------------------------------------------
    // Submodule 1: Collective Reduction & Barrier Tree Engine
    // -------------------------------------------------------------------------
    VX_noc_coll_tree_engine #(
        .MESH_X     (MESH_X),
        .MESH_Y     (MESH_Y),
        .MAX_GROUPS (MAX_GROUPS),
        .NODE_ID    (0)
    ) u_coll_tree_engine (
        .clk                    (clk),
        .reset                  (reset),
        .die_id                 (die_id),
        .cfg_valid              (coll_cfg_valid),
        .cfg_group_id           (coll_cfg_group_id),
        .cfg_coll_op            (coll_cfg_op),
        .cfg_red_op             (coll_cfg_red_op),
        .cfg_dtype              (coll_cfg_dtype),
        .cfg_child_mask         (coll_cfg_child_mask),
        .cfg_member_mask        (coll_cfg_member_mask),
        .cfg_parent_coord       (coll_cfg_parent_coord),
        .cfg_is_root            (coll_cfg_is_root),
        .cfg_scatter_slice      (coll_cfg_scatter_slice),
        .cfg_tree_depth         (3'd2),
        .cfg_timeout_cycles     ({4'd0, qos_cfg.starvation_limit}),
        .local_contrib_valid    (1'b0),
        .local_contrib_group_id (3'd0),
        .local_contrib_payload  ('0),
        .in_flit                (mesh_in_flit),
        .in_ready               (coll_in_ready),
        .coll_out_valid         (coll_out_valid),
        .coll_out_flit          (coll_out_flit),
        .coll_out_ready         (coll_out_ready),
        .group_active_out       (coll_grp_active),
        .group_done_pulse_out   (coll_grp_done),
        .group_err_out          (coll_grp_err),
        .group_timeout_out      (coll_grp_timeout),
        .group_age_out          (coll_grp_age),
        .coll_ops_done_out      (coll_ops_done),
        .coll_flits_reduced_out (coll_flits_red),
        .coll_barriers_done_out (coll_barriers_done),
        .coll_timeouts_out      (coll_timeouts),
        .coll_op_hist_out       (coll_op_hist),
        .coll_nan_events_out    (coll_nan_events),
        .coll_ecc_errors_out    (coll_ecc_errors)
    );

    // -------------------------------------------------------------------------
    // Submodule 2: Congestion-Aware Adaptive Minimal & Escape Routing Advisor
    // -------------------------------------------------------------------------
    VX_noc_adaptive_advisor #(
        .MESH_X    (MESH_X),
        .MESH_Y    (MESH_Y),
        .NUM_VCS   (NUM_VCS),
        .NUM_PORTS (NUM_PORTS),
        .VC_DEPTH  (VC_DEPTH),
        .CREDIT_W  (CREDIT_W)
    ) u_adaptive_advisor (
        .clk                     (clk),
        .reset                   (reset),
        .qos_cfg                 (qos_cfg),
        .req_valid               (mesh_in_flit.valid),
        .cur_coord               (advisor_cur_coord),
        .dst_coord               (advisor_dst_coord),
        .in_port                 (advisor_in_port),
        .in_vn                   (mesh_in_flit.hdr.vn),
        .pkt_wait_age            (age_max_wait[7:0]),
        .port_credits_in         (port_credits_in),
        .vc_busy_in              (cur_vc_busy),
        .port_starving_in        (cur_port_starving),
        .mesh_hotspot_in         (ecn_dyn_throttle),
        .deadlock_alert_in       (deadlock_alert_in),
        .adaptive_en             (adaptive_en),
        .adaptive_hyst_margin    (8'd16),
        .hint_valid              (adv_hint_valid),
        .adaptive_port_hint      (adaptive_port_hint),
        .lookahead_port_hint_out (adaptive_la_hint_out),
        .recommended_vc_out      (adaptive_vc_hint_out),
        .recommended_mode_out    (adv_mode_hint),
        .escape_promote_out      (adaptive_esc_promo_out),
        .xy_turn_legal_out       (adv_turn_legal),
        .legal_port_mask_out     (adaptive_legal_mask_out),
        .port_pressure_out       (adv_port_pressure),
        .vn_pressure_out         (adv_vn_pressure),
        .port_select_cnt_out     (adv_port_sel_cnt),
        .min_hops_rem_out        (adv_min_hops),
        .minimal_path_cnt_out    (adv_min_paths),
        .esc_reason_code_out     (adaptive_esc_reason_out),
        .adaptive_decisions_out  (adv_decisions),
        .adaptive_diversions_out (adv_diversions),
        .escape_promotions_out   (adv_esc_promos),
        .turn_blocks_out         (adv_turn_blocks),
        .esc_reason_hist_out     (adv_esc_hist)
    );

    // -------------------------------------------------------------------------
    // Submodule 3: Dual-Rate Per-Node, Per-QoS Token Bucket Bandwidth Shaper
    // -------------------------------------------------------------------------
    VX_noc_token_bucket #(
        .NUM_NODES (NUM_NODES),
        .NUM_QOS   (4),
        .BUCKET_W  (12)
    ) u_token_bucket (
        .clk                    (clk),
        .reset                  (reset),
        .qos_cfg                (qos_cfg),
        .shaper_en              (shaper_en),
        .ecn_backoff_level      (ecn_level_w),
        .rate_cfg_valid         (rate_cfg_valid),
        .rate_cfg_qos           (rate_cfg_qos),
        .rate_cfg_cir_step      (rate_cfg_cir_step),
        .rate_cfg_pir_step      (rate_cfg_pir_step),
        .rate_cfg_cbs_cap       (12'd0),
        .rate_cfg_pbs_cap       (12'd0),
        .rate_cfg_refill_period (8'd0),
        .burst_debt_alert_thresh(8'd16),
        .inj_req_valid          (node_inj_evt_in),
        .inj_req_qos            (node_qos_in),
        .inj_req_cost           (tb_req_cost),
        .inj_grant_ack          (tb_inj_allow),
        .throttle_mask_out      (tb_throttle_mask),
        .inj_allow_out          (tb_inj_allow),
        .inj_color_out          (tb_inj_color),
        .cir_empty_out          (tb_cir_empty),
        .pir_empty_out          (tb_pir_empty),
        .max_node_debt_out      (tb_max_debt),
        .node_throttles_out     (tb_node_throttles),
        .min_class_tokens_out   (tb_min_class_tok),
        .green_grants_out       (tb_green_grants),
        .yellow_grants_out      (tb_yellow_grants),
        .red_throttles_out        (tb_red_throttles),
        .refill_epochs_out        (tb_refill_epochs),
        .backoff_cycles_out         (tb_backoff_cycles),
        .total_tokens_debited_out   (tb_tokens_debited),
        .node_debt_alert_out        (tb_node_debt_alert),
        .class_cir_empty_cycles_out (tb_cir_empty_cycles),
        .rate_cfg_updates_out       (tb_rate_cfg_updates)
    );

    // -------------------------------------------------------------------------
    // Submodule 4: End-to-End Modulo-16 Packet Sequence Reorder Buffer (ROB)
    // -------------------------------------------------------------------------
    VX_noc_pkt_rob #(
        .MESH_X              (MESH_X),
        .MESH_Y              (MESH_Y),
        .NUM_NODES           (NUM_NODES),
        .SEQ_MOD             (16),
        .DEFAULT_GAP_TIMEOUT (128)
    ) u_pkt_rob (
        .clk                    (clk),
        .reset                  (reset),
        .rob_en                 (rob_en),
        .gap_timeout_cycles     ({4'd0, qos_cfg.starvation_limit}),
        .force_skip_on_timeout  (1'b1),
        .flush_stream_valid     (rob_flush_valid),
        .flush_stream_mask      (rob_flush_mask),
        .in_flit                (mesh_in_flit),
        .in_ready               (rob_in_ready),
        .rob_out_valid          (rob_out_valid),
        .rob_out_flit           (rob_out_flit),
        .rob_out_ready          (rob_out_ready),
        .expected_seq_out       (rob_exp_seq),
        .slot_valid_mask_out    (rob_slot_mask),
        .stream_occ_out         (rob_stream_occ),
        .stream_peak_occ_out    (rob_stream_peak),
        .stream_max_gap_age_out (rob_stream_max_gap),
        .stream_sack_mask_out   (rob_stream_sack),
        .gap_pending_out        (rob_gap_pend),
        .gap_timeout_err_out    (rob_gap_err),
        .dup_seq_pulse_out      (rob_dup_pulse),
        .stale_seq_pulse_out    (rob_stale_pulse),
        .gap_fault_alert_out    (rob_gap_fault_out),
        .in_order_retired_out   (rob_retired_cnt),
        .ooo_buffered_out       (rob_ooo_cnt),
        .dup_stale_drops_out    (rob_drop_cnt),
        .gap_skips_total_out    (rob_gap_skips),
        .poison_retired_out     (rob_poison_ret),
        .bypass_retired_out     (rob_bypass_ret),
        .burst_drain_events_out (rob_burst_drains),
        .stream_seq_epochs_out  (rob_seq_epochs)
    );

    // -------------------------------------------------------------------------
    // Submodule 5: Exact NxN Upper-Triangular Age-Matrix Fair Arbiter
    // -------------------------------------------------------------------------
    VX_noc_age_matrix #(
        .NUM_REQS (AGE_REQS)
    ) u_age_matrix (
        .clk                   (clk),
        .reset                 (reset),
        .age_escalate_thresh   ({4'd0, qos_cfg.age_boost_thresh}),
        .hog_damp_limit        (8'd8),
        .strict_oldest_mode    (qos_cfg.strict_critical_en),
        .reqs                  (age_reqs_vec),
        .req_boost             (age_boost_vec),
        .req_weight            (age_weight_vec),
        .grant_ack             (age_grant_ack),
        .grant_valid           (age_grant_valid),
        .age_grant_out         (age_grant_out),
        .grant_idx_out         (age_grant_idx),
        .grant_escalated_out   (age_grant_esc),
        .starving_mask_out     (age_starving_mask),
        .max_wait_age_out      (age_max_wait),
        .wait_hist_buckets_out (age_wait_hist),
        .grants_total_out      (age_grants_tot),
        .escalations_total_out (age_esc_tot),
        .max_starve_streak_out (age_max_streak),
        .fairness_spread_out   (age_fair_spread),
        .hog_preemptions_out   (age_hog_preempts),
        .per_req_grants_out    (age_per_req_grants)
    );

    // -------------------------------------------------------------------------
    // Submodule 6: Sliding-Window ECN & Dynamic Injection Pacing Controller
    // -------------------------------------------------------------------------
    VX_noc_congestion_ctrl #(
        .NUM_NODES (NUM_NODES),
        .NUM_VCS   (NUM_VCS),
        .NUM_PORTS (NUM_PORTS),
        .WIN_LEN   (16)
    ) u_congestion_ctrl (
        .clk                   (clk),
        .reset                 (reset),
        .ecn_ctrl_en           (ecn_ctrl_en),
        .wm_elevated_hi        (8'd64),
        .wm_elevated_lo        (8'd40),
        .wm_severe_hi          (8'd128),
        .wm_severe_lo          (8'd96),
        .wm_crit_hi            (8'd192),
        .wm_crit_lo            (8'd152),
        .node_inj_evt          (node_inj_evt_in),
        .node_ej_evt           (node_ej_evt_in),
        .node_vc_busy          (node_vc_busy_or),
        .vc_busy_matrix        (vc_busy_in),
        .node_starving_in      (node_starving_in),
        .deadlock_alert_in     (deadlock_alert_in),
        .ecn_level_out         (ecn_level_w),
        .vn_ecn_level_out      (ecn_vn_level),
        .vn_pressure_out       (ecn_vn_press),
        .vn_peak_pressure_out  (ecn_vn_peak),
        .node_pressure_out     (ecn_node_press),
        .dyn_inj_throttle_out  (ecn_dyn_throttle),
        .pacing_duty_cycle_out (ecn_duty_cycle),
        .net_imbalance_out     (ecn_imbalance),
        .peak_imbalance_out    (ecn_peak_imbalance),
        .ecn_mark_events_out    (ecn_mark_events),
        .ecn_escalations_out    (ecn_escalations),
        .throttle_cycles_out    (ecn_throttle_cycles),
        .ecn_state_cycles_out   (ecn_state_cycles),
        .pressure_slope_out     (ecn_press_slope),
        .vn_severe_epochs_out   (ecn_vn_sev_epochs),
        .ecn_oscillations_out   (ecn_oscillations),
        .node_peak_pressure_out (ecn_node_peak_press)
    );

    // -------------------------------------------------------------------------
    // Submodule 7: Circular Debug / Telemetry Flit Trace Capture Buffer
    // -------------------------------------------------------------------------
    VX_noc_trace_capture #(
        .MESH_X      (MESH_X),
        .MESH_Y      (MESH_Y),
        .NUM_VCS     (NUM_VCS),
        .TRACE_DEPTH (TRACE_DEPTH)
    ) u_trace_capture (
        .clk                (clk),
        .reset              (reset),
        .capture_en         (trace_capture_en),
        .clear_buf          (trace_clear_buf),
        .freeze_on_wrap     (trace_freeze_on_wrap),
        .unfreeze_pulse     (trace_unfreeze_pulse),
        .post_trig_depth    (TRACE_PTR_W'(8)),
        .filter_node_en     (1'b0),
        .filter_node_id     ('0),
        .filter_vn_mask     ({NUM_VCS{1'b1}}),
        .filter_qos_en      (1'b0),
        .filter_qos_min     (2'd0),
        .filter_op_en       (1'b0),
        .filter_coh_op      ('0),
        .trig_on_ecc_ue     (1'b1),
        .trig_on_deadlock   (1'b1),
        .trig_on_poison     (1'b1),
        .trig_all_valid     (1'b1),
        .capture_holdoff_cycles (8'd0),
        .obs_flit           (trace_obs_flit),
        .ecc_ue_alert_in    (ecc_ue_alert_in),
        .deadlock_alert_in  (deadlock_alert_in),
        .ecn_level_in       (ecn_level_w),
        .rd_en              (trace_rd_en),
        .rd_cursor_mode     (trace_rd_cursor_mode),
        .rd_cursor_reset    (trace_clear_buf),
        .rd_addr            (trace_rd_addr),
        .rd_valid_out       (trace_rd_valid_out),
        .rd_timestamp_out   (trace_rd_ts_out),
        .rd_hdr_out         (trace_rd_hdr_out),
        .rd_payload_lo_out  (trace_rd_pay_lo),
        .rd_trig_flags_out  (trace_rd_flags),
        .rd_cursor_out      (trace_rd_cursor),
        .trace_count_out    (trace_count_out),
        .wr_ptr_out         (trace_wr_ptr),
        .first_trig_ptr_out (trace_first_trig_ptr),
        .wrapped_out        (trace_wrapped),
        .frozen_out         (trace_frozen),
        .triggered_out      (trace_triggered),
        .high_watermark_out (trace_watermark),
        .vn_capture_cnt_out (trace_vn_cnt),
        .qos_capture_cnt_out(trace_qos_cnt),
        .src_seen_mask_out  (trace_src_seen),
        .ecc_trig_cnt_out   (trace_ecc_trigs),
        .dl_trig_cnt_out    (trace_dl_trigs),
        .total_captured_out (trace_tot_captured),
        .dropped_frozen_out (trace_dropped_frozen),
        .trace_digest_out   (trace_digest_out)
    );

    // -------------------------------------------------------------------------
    // Combine Token-Bucket & Dynamic ECN Throttles + Aggregate Performance Bus
    // -------------------------------------------------------------------------
    always_comb begin
        for (int n = 0; n < NUM_NODES; ++n) begin
            for (int q = 0; q < 4; ++q) begin
                throttle_mask_out[n][q] = tb_throttle_mask[n][q] ||
                                          ((ecn_dyn_throttle[n] || tb_node_debt_alert[n]) &&
                                           (q != int'(QOS_CRITICAL)));
            end
        end
        ecn_level_out          = ecn_level_w;
        coll_active_mask_out   = coll_grp_active;
        tb_node_debt_alert_out = tb_node_debt_alert;
        ecn_press_slope_out    = ecn_press_slope;
        age_fair_spread_out    = age_fair_spread;
        trace_wrapped_out      = trace_wrapped;
        trace_frozen_out       = trace_frozen;

        adv_perf_out.flits_injected     = coll_flits_red + tb_green_grants[0] + tb_yellow_grants[0] + tb_refill_epochs + tb_tokens_debited;
        adv_perf_out.flits_ejected      = rob_retired_cnt + rob_gap_skips + rob_poison_ret + rob_bypass_ret;
        adv_perf_out.flits_routed       = adv_decisions + adv_diversions + age_grants_tot + adv_port_sel_cnt[0];
        adv_perf_out.credit_stalls      = ecn_throttle_cycles + tb_backoff_cycles + tb_cir_empty_cycles[0] + tb_red_throttles[0] + tb_red_throttles[1] + tb_node_throttles[0];
        adv_perf_out.vc_alloc_conflicts = adv_turn_blocks + age_esc_tot + age_max_streak + age_hog_preempts + {20'd0, age_fair_spread} + {28'd0, adv_min_hops};
        adv_perf_out.sw_alloc_conflicts = rob_ooo_cnt + rob_drop_cnt + rob_burst_drains + ecn_mark_events + ecn_escalations + ecn_oscillations + ecn_state_cycles[2] + ecn_vn_sev_epochs[0];
        adv_perf_out.mcast_forks        = coll_ops_done + coll_barriers_done + coll_op_hist[1] + age_wait_hist[3] + {24'd0, coll_grp_active};
        adv_perf_out.ecc_ce_count       = trace_tot_captured + trace_vn_cnt[0] + trace_dropped_frozen + trace_ecc_trigs + {29'd0, trace_wr_ptr[2:0]};
        adv_perf_out.ecc_ue_count       = {31'd0, (|coll_grp_err) || (|coll_grp_timeout) || (|rob_gap_err) || rob_dup_pulse || rob_stale_pulse} + {31'd0, |coll_nan_events} + coll_ecc_errors;
        adv_perf_out.watchdog_trips     = adv_esc_promos + adv_esc_hist[1] + coll_timeouts + trace_dl_trigs + {31'd0, trace_wrapped || trace_triggered || rob_gap_fault_out};
    end

    `UNUSED_VAR (coll_grp_done)
    `UNUSED_VAR (coll_grp_age)
    `UNUSED_VAR (coll_op_hist)
    `UNUSED_VAR (coll_nan_events)
    `UNUSED_VAR (adv_hint_valid)
    `UNUSED_VAR (adv_mode_hint)
    `UNUSED_VAR (adv_turn_legal)
    `UNUSED_VAR (adv_port_pressure)
    `UNUSED_VAR (adv_vn_pressure)
    `UNUSED_VAR (adv_min_paths)
    `UNUSED_VAR (adv_port_sel_cnt)
    `UNUSED_VAR (adv_esc_hist)
    `UNUSED_VAR (tb_inj_color)
    `UNUSED_VAR (tb_cir_empty)
    `UNUSED_VAR (tb_pir_empty)
    `UNUSED_VAR (tb_max_debt)
    `UNUSED_VAR (tb_node_throttles)
    `UNUSED_VAR (tb_min_class_tok)
    `UNUSED_VAR (tb_green_grants)
    `UNUSED_VAR (tb_yellow_grants)
    `UNUSED_VAR (tb_red_throttles)
    `UNUSED_VAR (tb_cir_empty_cycles)
    `UNUSED_VAR (tb_rate_cfg_updates)
    `UNUSED_VAR (rob_exp_seq)
    `UNUSED_VAR (rob_slot_mask)
    `UNUSED_VAR (rob_stream_occ)
    `UNUSED_VAR (rob_stream_peak)
    `UNUSED_VAR (rob_stream_max_gap)
    `UNUSED_VAR (rob_stream_sack)
    `UNUSED_VAR (rob_seq_epochs)
    `UNUSED_VAR (rob_gap_pend)
    `UNUSED_VAR (age_grant_valid)
    `UNUSED_VAR (age_grant_idx)
    `UNUSED_VAR (age_grant_esc)
    `UNUSED_VAR (age_starving_mask)
    `UNUSED_VAR (age_max_wait)
    `UNUSED_VAR (age_wait_hist)
    `UNUSED_VAR (age_per_req_grants)
    `UNUSED_VAR (ecn_vn_level)
    `UNUSED_VAR (ecn_vn_press)
    `UNUSED_VAR (ecn_vn_peak)
    `UNUSED_VAR (ecn_node_press)
    `UNUSED_VAR (ecn_node_peak_press)
    `UNUSED_VAR (ecn_duty_cycle)
    `UNUSED_VAR (ecn_imbalance)
    `UNUSED_VAR (ecn_peak_imbalance)
    `UNUSED_VAR (ecn_state_cycles)
    `UNUSED_VAR (ecn_vn_sev_epochs)
    `UNUSED_VAR (trace_wr_ptr)
    `UNUSED_VAR (trace_rd_cursor)
    `UNUSED_VAR (trace_first_trig_ptr)
    `UNUSED_VAR (trace_watermark)
    `UNUSED_VAR (trace_vn_cnt)
    `UNUSED_VAR (trace_qos_cnt)
    `UNUSED_VAR (trace_src_seen)
    `UNUSED_VAR (trace_rd_pay_lo)
    `UNUSED_VAR (trace_rd_flags)

endmodule
