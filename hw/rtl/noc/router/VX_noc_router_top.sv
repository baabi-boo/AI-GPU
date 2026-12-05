// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// 5-port Virtual-Channel Credit-Based Wormhole Router Top:
// Integrates input VC buffers, per-VC state trackers, dimension-order XY / YX-escape /
// multicast route computation, collective fork engine, separable iSLIP VC and switch
// allocators with QoS weighted DRR, 5x5 crossbar, credit conservation controller,
// escape-VC deadlock watchdog, registered flit pipeline latch, and telemetry.
module VX_noc_router_top #(
    parameter int MESH_X       = VX_noc_pkg::NOC_ARCH_MESH_X,
    parameter int MESH_Y       = VX_noc_pkg::NOC_ARCH_MESH_Y,
    parameter int ROUTER_X     = 0,
    parameter int ROUTER_Y     = 0,
    parameter int NUM_VCS      = VX_noc_pkg::NOC_NUM_VCS,
    parameter int VC_DEPTH     = VX_noc_pkg::NOC_CREDIT_DEPTH,
    parameter int NUM_PORTS    = VX_noc_pkg::NOC_NUM_PORTS
) (
    input  logic                                    clk,
    input  logic                                    reset,
    // Ingress flits per port (0=N, 1=E, 2=S, 3=W, 4=LOCAL)
    input  VX_noc_pkg::noc_flit_t [NUM_PORTS-1:0]   in_flit,
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]       in_credit_ret,
    // Egress flits per port
    output VX_noc_pkg::noc_flit_t [NUM_PORTS-1:0]   out_flit,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]       out_credit_ret,
    // Runtime QoS & deadlock watchdog configuration
    input  VX_noc_pkg::noc_qos_cfg_t                qos_cfg,
    input  logic                                    escape_en,
    // Observable router status & telemetry
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]       vc_busy_out,
    output logic                                    starvation_alert,
    output VX_noc_pkg::noc_perf_cnt_t               perf_cnt_out
);
    import VX_noc_pkg::*;

    localparam int CNT_W    = $clog2(VC_DEPTH + 1);
    localparam int CREDIT_W = NOC_CREDIT_CNT_W;

    `STATIC_ASSERT(NUM_PORTS == NOC_NUM_PORTS, ("NUM_PORTS must equal NOC_NUM_PORTS"))
    `STATIC_ASSERT(NUM_VCS == NOC_NUM_VCS, ("NUM_VCS must equal NOC_NUM_VCS"))
    `STATIC_ASSERT(VC_DEPTH >= 4 && `IS_POW2(VC_DEPTH), ("VC_DEPTH must be power of 2 >= 4"))

    // Input VC Buffer <-> State / Allocator / Crossbar interconnects
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    buf_deq_en;
    noc_flit_t [NUM_PORTS-1:0][NUM_VCS-1:0]               head_flit;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    vc_valid;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    vc_full;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    vc_empty;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    vc_almost_full;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    vc_almost_empty;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][CNT_W-1:0]         vc_occupancy;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][CNT_W-1:0]         vc_peak_occupancy;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][CNT_W-1:0]         vc_free_slots;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    head_is_head;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    head_is_tail;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    vc_pkt_in_flight;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    vc_cut_through_rdy;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    buf_overflow_err;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    buf_underflow_err;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    buf_framing_err;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    buf_seq_err;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    buf_pkt_len_err;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    buf_ing_hdr_ecc_err;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    buf_ing_data_ce;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    buf_ing_data_ue;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][31:0]              vc_enq_counts;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][31:0]              vc_deq_counts;
    logic [NUM_PORTS-1:0][31:0]                           buf_enq_counts;
    logic [NUM_PORTS-1:0][31:0]                           buf_deq_counts;
    logic [NUM_PORTS-1:0][31:0]                           buf_ing_ce_counts;
    logic [NUM_PORTS-1:0][31:0]                           buf_ing_ue_counts;

    // Route Computation interconnects
    noc_route_info_t [NUM_PORTS-1:0][NUM_VCS-1:0]         route_info;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    route_valid;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    turn_illegal_err;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    turn_legal_ok;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][NOC_COORD_W:0]     manhattan_dist;
    noc_port_e [NUM_PORTS-1:0][NUM_VCS-1:0]               lookahead_next_port;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][NOC_MAX_NODES-1:0] mcast_child_dbg;
    logic [NUM_PORTS-1:0][31:0]                           routes_computed;
    logic [NUM_PORTS-1:0][31:0]                           esc_routes_computed;
    logic [NUM_PORTS-1:0][31:0]                           mcast_routes_computed;

    // VC State Tracker interconnects
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    vc_need_route;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    vc_need_vca;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    vc_need_swa;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    vc_is_mcast;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    vc_in_escape;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    vc_pkt_atomicity_err;
    noc_port_e [NUM_PORTS-1:0][NUM_VCS-1:0]               assigned_out_port;
    noc_vn_e [NUM_PORTS-1:0][NUM_VCS-1:0]                 assigned_out_vc;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][NUM_PORTS-1:0]     assigned_mcast_pmask;
    noc_qos_e [NUM_PORTS-1:0][NUM_VCS-1:0]                effective_qos;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][11:0]              vc_wait_age;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    vc_tail_release;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][2:0]               vc_fsm_state_dbg;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][31:0]              vc_active_cycles;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][31:0]              vc_stall_cycles;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][31:0]              vc_wait_vca_cycles;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][31:0]              vc_pkts_forwarded;

    // Allocator, Multicast Fork, Crossbar, Latch, Credit & Escape interconnects
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    vc_alloc_grant;
    noc_vn_e [NUM_PORTS-1:0][NUM_VCS-1:0]                 vc_alloc_out_vc;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    out_vc_reserved;
    logic [31:0]                                          vca_conflicts;
    logic [31:0]                                          vca_grants;

    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    sw_grant_vc;
    logic [NUM_PORTS-1:0]                                 swa_xbar_valid;
    logic [NUM_PORTS-1:0][NUM_PORTS-1:0]                  swa_xbar_in_port_oh;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    swa_xbar_in_vc_oh;
    noc_vn_e [NUM_PORTS-1:0]                              swa_xbar_out_vc;
    logic [NUM_PORTS-1:0]                                 swa_out_port_busy;
    logic [NUM_PORTS-1:0][31:0]                           port_swa_grants;
    logic [31:0]                                          swa_conflicts;
    logic [31:0]                                          swa_grants;
    logic [3:0][31:0]                                     swa_qos_grants;
    logic [31:0]                                          swa_promoted_grants;
    logic [31:0]                                          swa_deficit_reloads;

    logic [NUM_PORTS-1:0]                                 mcast_xbar_valid;
    logic [NUM_PORTS-1:0][NUM_PORTS-1:0]                  mcast_xbar_in_port_oh;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    mcast_xbar_in_vc_oh;
    noc_vn_e [NUM_PORTS-1:0]                              mcast_xbar_out_vc;
    logic [NUM_PORTS-1:0][NOC_MAX_NODES-1:0]              mcast_xbar_child_mask;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    mcast_fork_done;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    mcast_out_vc_reserved;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][NUM_PORTS-1:0]     mcast_rem_pmask_dbg;
    logic                                                 mcast_active;
    logic [31:0]                                          mcast_fork_events;
    logic [31:0]                                          mcast_pkts_retired;
    logic [31:0]                                          mcast_credit_stalls;

    noc_flit_t [NUM_PORTS-1:0]                            xbar_flit;
    logic [NUM_PORTS-1:0]                                 xbar_flit_valid;
    noc_vn_e [NUM_PORTS-1:0]                              xbar_flit_vc;
    logic [NUM_PORTS-1:0]                                 xbar_select_err;
    logic [NUM_PORTS-1:0][31:0]                           xbar_port_flits;
    logic [NUM_VCS-1:0][31:0]                             xbar_vc_flits;

    logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0]      downstream_credits;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0]      min_credit_watermark;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0]      inflight_flits_est;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    credit_empty;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    credit_low;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    credit_full;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    credit_fault;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    credit_underflow_fault;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    credit_overflow_fault;
    logic [NUM_PORTS-1:0][31:0]                           port_tx_credits_used;
    logic [NUM_PORTS-1:0][31:0]                           port_rx_credits_ret;
    logic [NUM_PORTS-1:0][15:0]                           port_empty_streak;
    logic                                                 all_credits_idle;
    logic [31:0]                                          credit_stall_cycles;

    logic [NUM_PORTS-1:0]                                 esc_credit_avail_vec;
    logic [NUM_PORTS-1:0]                                 esc_vc_reserved_vec;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    esc_promote_en;
    logic [NUM_PORTS-1:0]                                 port_starvation_alert;
    logic                                                 raw_starvation_alert;
    logic [11:0]                                          max_wait_age;
    logic [2:0]                                           oldest_port;
    logic [2:0]                                           oldest_vc;
    logic [31:0]                                          watchdog_trips;
    logic [31:0]                                          esc_promotions;
    logic [31:0]                                          esc_active_cycles;

    logic [NUM_PORTS-1:0]                                 latch_stall_in;
    logic [NUM_PORTS-1:0]                                 latch_out_stalled;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                    egress_vc_fire;
    logic [NUM_PORTS-1:0]                                 hdr_ecc_err;
    logic [NUM_PORTS-1:0]                                 data_ecc_ce;
    logic [NUM_PORTS-1:0]                                 data_ecc_ue;
    logic [NUM_PORTS-1:0][31:0]                           port_egress_flits;
    logic [NUM_PORTS-1:0][31:0]                           port_stall_cycles;
    logic [31:0]                                          ecc_ce_count;
    logic [31:0]                                          ecc_ue_count;

    logic [NUM_PORTS-1:0]                                 in_flit_valid_vec;
    logic [NUM_PORTS-1:0]                                 out_flit_valid_vec;
    logic [31:0]                                          total_ing_ce;
    logic [31:0]                                          total_ing_ue;
    logic [31:0]                                          pkt_completed_out;
    logic [31:0]                                          total_qos_grants_out;
    logic [31:0]                                          total_xbar_flits_out;

    // -------------------------------------------------------------------------
    // Per-Input-Port Modules: Input VC Buffers, Route Compute, and VC State
    // -------------------------------------------------------------------------
    for (genvar gp = 0; gp < NUM_PORTS; ++gp) begin : g_in_port
        VX_noc_input_vc_buf #(
            .NUM_VCS  (NUM_VCS),
            .VC_DEPTH (VC_DEPTH),
            .PORT_ID  (gp)
        ) u_input_vc_buf (
            .clk                  (clk),
            .reset                (reset),
            .in_flit              (in_flit[gp]),
            .in_credit_ret        (in_credit_ret[gp]),
            .deq_en               (buf_deq_en[gp]),
            .head_flit            (head_flit[gp]),
            .vc_valid             (vc_valid[gp]),
            .vc_full              (vc_full[gp]),
            .vc_empty             (vc_empty[gp]),
            .vc_almost_full       (vc_almost_full[gp]),
            .vc_almost_empty      (vc_almost_empty[gp]),
            .vc_occupancy         (vc_occupancy[gp]),
            .vc_peak_occupancy    (vc_peak_occupancy[gp]),
            .vc_free_slots        (vc_free_slots[gp]),
            .head_is_head         (head_is_head[gp]),
            .head_is_tail         (head_is_tail[gp]),
            .vc_pkt_in_flight     (vc_pkt_in_flight[gp]),
            .vc_cut_through_rdy   (vc_cut_through_rdy[gp]),
            .overflow_err         (buf_overflow_err[gp]),
            .underflow_err        (buf_underflow_err[gp]),
            .framing_err          (buf_framing_err[gp]),
            .seq_err              (buf_seq_err[gp]),
            .pkt_len_err          (buf_pkt_len_err[gp]),
            .ingress_hdr_ecc_err  (buf_ing_hdr_ecc_err[gp]),
            .ingress_data_ce      (buf_ing_data_ce[gp]),
            .ingress_data_ue      (buf_ing_data_ue[gp]),
            .vc_enq_counts        (vc_enq_counts[gp]),
            .vc_deq_counts        (vc_deq_counts[gp]),
            .enq_count_out        (buf_enq_counts[gp]),
            .deq_count_out        (buf_deq_counts[gp]),
            .ingress_ce_count_out (buf_ing_ce_counts[gp]),
            .ingress_ue_count_out (buf_ing_ue_counts[gp])
        );

        VX_noc_route_comp #(
            .MESH_X    (MESH_X),
            .MESH_Y    (MESH_Y),
            .ROUTER_X  (ROUTER_X),
            .ROUTER_Y  (ROUTER_Y),
            .NUM_VCS   (NUM_VCS),
            .NUM_PORTS (NUM_PORTS),
            .PORT_ID   (gp)
        ) u_route_comp (
            .clk                       (clk),
            .reset                     (reset),
            .escape_en                 (escape_en),
            .vc_valid                  (vc_valid[gp]),
            .vc_need_route             (vc_need_route[gp]),
            .head_flit                 (head_flit[gp]),
            .esc_promote_en            (esc_promote_en[gp]),
            .route_info                (route_info[gp]),
            .route_valid               (route_valid[gp]),
            .turn_illegal_err          (turn_illegal_err[gp]),
            .turn_legal_ok             (turn_legal_ok[gp]),
            .manhattan_dist            (manhattan_dist[gp]),
            .lookahead_next_port       (lookahead_next_port[gp]),
            .mcast_child_mask_dbg      (mcast_child_dbg[gp]),
            .routes_computed_out       (routes_computed[gp]),
            .esc_routes_computed_out   (esc_routes_computed[gp]),
            .mcast_routes_computed_out (mcast_routes_computed[gp])
        );

        VX_noc_vc_state #(
            .NUM_VCS   (NUM_VCS),
            .NUM_PORTS (NUM_PORTS),
            .PORT_ID   (gp)
        ) u_vc_state (
            .clk                    (clk),
            .reset                  (reset),
            .vc_valid               (vc_valid[gp]),
            .head_flit              (head_flit[gp]),
            .head_is_head           (head_is_head[gp]),
            .head_is_tail           (head_is_tail[gp]),
            .route_info             (route_info[gp]),
            .route_valid            (route_valid[gp]),
            .vc_alloc_grant         (vc_alloc_grant[gp]),
            .vc_alloc_out_vc        (vc_alloc_out_vc[gp]),
            .esc_promote_en         (esc_promote_en[gp]),
            .out_vc_reserved        (out_vc_reserved),
            .sw_grant               (sw_grant_vc[gp]),
            .mcast_fork_done        (mcast_fork_done[gp]),
            .flit_retired           (buf_deq_en[gp]),
            .age_boost_thresh       (qos_cfg.age_boost_thresh),
            .vc_busy                (vc_busy_out[gp]),
            .vc_need_route          (vc_need_route[gp]),
            .vc_need_vca            (vc_need_vca[gp]),
            .vc_need_swa            (vc_need_swa[gp]),
            .vc_is_mcast            (vc_is_mcast[gp]),
            .vc_in_escape           (vc_in_escape[gp]),
            .vc_pkt_atomicity_err   (vc_pkt_atomicity_err[gp]),
            .assigned_out_port      (assigned_out_port[gp]),
            .assigned_out_vc        (assigned_out_vc[gp]),
            .assigned_mcast_pmask   (assigned_mcast_pmask[gp]),
            .effective_qos          (effective_qos[gp]),
            .vc_wait_age            (vc_wait_age[gp]),
            .vc_tail_release        (vc_tail_release[gp]),
            .vc_fsm_state_dbg       (vc_fsm_state_dbg[gp]),
            .vc_active_cycles_out   (vc_active_cycles[gp]),
            .vc_stall_cycles_out    (vc_stall_cycles[gp]),
            .vc_wait_vca_cycles_out (vc_wait_vca_cycles[gp]),
            .vc_pkts_forwarded_out  (vc_pkts_forwarded[gp])
        );
    end

    always_comb begin
        total_ing_ce = 32'd0;
        total_ing_ue = 32'd0;
        for (int p = 0; p < NUM_PORTS; ++p) begin
            buf_deq_en[p]           = sw_grant_vc[p] | mcast_fork_done[p];
            in_flit_valid_vec[p]    = in_flit[p].valid;
            out_flit_valid_vec[p]   = out_flit[p].valid;
            esc_credit_avail_vec[p] = (downstream_credits[p][int'(VN_ESC)] != '0);
            esc_vc_reserved_vec[p]  = out_vc_reserved[p][int'(VN_ESC)];
            total_ing_ce            = total_ing_ce + buf_ing_ce_counts[p];
            total_ing_ue            = total_ing_ue + buf_ing_ue_counts[p];
        end
        latch_stall_in = '0;
    end

    // -------------------------------------------------------------------------
    // Escape VC Deadlock Watchdog & Starvation Promotion Controller
    // -------------------------------------------------------------------------
    VX_noc_escape_vc_ctrl #(
        .NUM_PORTS (NUM_PORTS),
        .NUM_VCS   (NUM_VCS)
    ) u_escape_vc_ctrl (
        .clk                   (clk),
        .reset                 (reset),
        .escape_en             (escape_en),
        .starvation_limit      (qos_cfg.starvation_limit),
        .vc_valid              (vc_valid),
        .vc_busy               (vc_busy_out),
        .vc_in_escape          (vc_in_escape),
        .vc_is_mcast           (vc_is_mcast),
        .vc_wait_age           (vc_wait_age),
        .esc_credit_avail      (esc_credit_avail_vec),
        .esc_vc_reserved       (esc_vc_reserved_vec),
        .esc_promote_en        (esc_promote_en),
        .port_starvation_alert (port_starvation_alert),
        .starvation_alert      (raw_starvation_alert),
        .max_wait_age_out      (max_wait_age),
        .oldest_port_out       (oldest_port),
        .oldest_vc_out         (oldest_vc),
        .watchdog_trips_out    (watchdog_trips),
        .esc_promotions_out    (esc_promotions),
        .esc_active_cycles_out (esc_active_cycles)
    );

    // -------------------------------------------------------------------------
    // Separable iSLIP Virtual Channel Allocator
    // -------------------------------------------------------------------------
    VX_noc_vc_alloc #(
        .NUM_PORTS (NUM_PORTS),
        .NUM_VCS   (NUM_VCS),
        .CREDIT_W  (CREDIT_W)
    ) u_vc_alloc (
        .clk                (clk),
        .reset              (reset),
        .escape_en          (escape_en),
        .age_boost_thresh   (qos_cfg.age_boost_thresh),
        .starvation_limit   (qos_cfg.starvation_limit),
        .strict_critical_en (qos_cfg.strict_critical_en),
        .vc_need_vca        (vc_need_vca),
        .req_out_port       (assigned_out_port),
        .req_out_vc         (assigned_out_vc),
        .req_qos            (effective_qos),
        .req_age            (vc_wait_age),
        .req_in_escape      (vc_in_escape),
        .downstream_credits (downstream_credits),
        .vc_tail_release    (vc_tail_release),
        .mcast_vc_reserved  (mcast_out_vc_reserved),
        .vc_alloc_grant     (vc_alloc_grant),
        .vc_alloc_out_vc    (vc_alloc_out_vc),
        .out_vc_reserved    (out_vc_reserved),
        .vca_conflicts_out  (vca_conflicts),
        .vca_grants_out     (vca_grants)
    );

    // -------------------------------------------------------------------------
    // Separable iSLIP Switch Allocator (with QoS DRR Arbiters)
    // -------------------------------------------------------------------------
    VX_noc_sw_alloc #(
        .NUM_PORTS (NUM_PORTS),
        .NUM_VCS   (NUM_VCS),
        .CREDIT_W  (CREDIT_W)
    ) u_sw_alloc (
        .clk                     (clk),
        .reset                   (reset),
        .qos_cfg                 (qos_cfg),
        .vc_need_swa             (vc_need_swa),
        .assigned_out_port       (assigned_out_port),
        .assigned_out_vc         (assigned_out_vc),
        .effective_qos           (effective_qos),
        .vc_wait_age             (vc_wait_age),
        .vc_in_escape            (vc_in_escape),
        .downstream_credits      (downstream_credits),
        .out_port_stalled        (latch_out_stalled),
        .sw_grant_vc             (sw_grant_vc),
        .xbar_out_valid          (swa_xbar_valid),
        .xbar_in_port_oh         (swa_xbar_in_port_oh),
        .xbar_in_vc_oh           (swa_xbar_in_vc_oh),
        .xbar_out_vc             (swa_xbar_out_vc),
        .swa_out_port_busy       (swa_out_port_busy),
        .port_swa_grants_out     (port_swa_grants),
        .swa_conflicts_out       (swa_conflicts),
        .swa_grants_out          (swa_grants),
        .swa_qos_grants_out      (swa_qos_grants),
        .swa_promoted_grants_out (swa_promoted_grants),
        .swa_deficit_reloads_out (swa_deficit_reloads)
    );

    // -------------------------------------------------------------------------
    // Multicast / Collective Fork Engine
    // -------------------------------------------------------------------------
    VX_noc_mcast_fork #(
        .MESH_X    (MESH_X),
        .MESH_Y    (MESH_Y),
        .ROUTER_X  (ROUTER_X),
        .ROUTER_Y  (ROUTER_Y),
        .NUM_VCS   (NUM_VCS),
        .NUM_PORTS (NUM_PORTS),
        .CREDIT_W  (CREDIT_W)
    ) u_mcast_fork (
        .clk                    (clk),
        .reset                  (reset),
        .vc_valid               (vc_valid),
        .vc_is_mcast            (vc_is_mcast),
        .head_flit              (head_flit),
        .assigned_mcast_pmask   (assigned_mcast_pmask),
        .assigned_out_vc        (assigned_out_vc),
        .downstream_credits     (downstream_credits),
        .swa_out_port_busy      (swa_out_port_busy),
        .out_port_stalled       (latch_out_stalled),
        .out_vc_reserved        (out_vc_reserved),
        .mcast_xbar_valid       (mcast_xbar_valid),
        .mcast_xbar_in_port_oh  (mcast_xbar_in_port_oh),
        .mcast_xbar_in_vc_oh    (mcast_xbar_in_vc_oh),
        .mcast_xbar_out_vc      (mcast_xbar_out_vc),
        .mcast_xbar_child_mask  (mcast_xbar_child_mask),
        .mcast_fork_done        (mcast_fork_done),
        .mcast_out_vc_reserved  (mcast_out_vc_reserved),
        .mcast_rem_pmask_dbg    (mcast_rem_pmask_dbg),
        .mcast_active           (mcast_active),
        .mcast_fork_events_out  (mcast_fork_events),
        .mcast_pkts_retired_out (mcast_pkts_retired),
        .mcast_credit_stall_out (mcast_credit_stalls)
    );

    // -------------------------------------------------------------------------
    // 5x5 Non-Blocking Wormhole Crossbar
    // -------------------------------------------------------------------------
    VX_noc_xbar #(
        .MESH_X    (MESH_X),
        .NUM_PORTS (NUM_PORTS),
        .NUM_VCS   (NUM_VCS)
    ) u_xbar (
        .clk                 (clk),
        .reset               (reset),
        .in_head_flit        (head_flit),
        .swa_valid           (swa_xbar_valid),
        .swa_in_port_oh      (swa_xbar_in_port_oh),
        .swa_in_vc_oh        (swa_xbar_in_vc_oh),
        .swa_out_vc          (swa_xbar_out_vc),
        .mcast_valid         (mcast_xbar_valid),
        .mcast_in_port_oh    (mcast_xbar_in_port_oh),
        .mcast_in_vc_oh      (mcast_xbar_in_vc_oh),
        .mcast_out_vc        (mcast_xbar_out_vc),
        .mcast_child_mask    (mcast_xbar_child_mask),
        .xbar_flit           (xbar_flit),
        .xbar_flit_valid     (xbar_flit_valid),
        .xbar_flit_vc        (xbar_flit_vc),
        .xbar_select_err     (xbar_select_err),
        .xbar_port_flits_out (xbar_port_flits),
        .xbar_vc_flits_out   (xbar_vc_flits)
    );

    // -------------------------------------------------------------------------
    // Downstream Credit Flow Controller
    // -------------------------------------------------------------------------
    VX_noc_credit_ctrl #(
        .NUM_PORTS (NUM_PORTS),
        .NUM_VCS   (NUM_VCS),
        .VC_DEPTH  (VC_DEPTH),
        .CREDIT_W  (CREDIT_W)
    ) u_credit_ctrl (
        .clk                     (clk),
        .reset                   (reset),
        .flit_tx_valid           (xbar_flit_valid),
        .flit_tx_vc              (xbar_flit_vc),
        .out_credit_ret          (out_credit_ret),
        .downstream_credits      (downstream_credits),
        .min_credit_watermark    (min_credit_watermark),
        .inflight_flits_est      (inflight_flits_est),
        .credit_empty            (credit_empty),
        .credit_low              (credit_low),
        .credit_full             (credit_full),
        .credit_fault            (credit_fault),
        .credit_underflow_fault  (credit_underflow_fault),
        .credit_overflow_fault   (credit_overflow_fault),
        .port_tx_credits_used    (port_tx_credits_used),
        .port_rx_credits_ret     (port_rx_credits_ret),
        .port_empty_streak       (port_empty_streak),
        .all_credits_idle        (all_credits_idle),
        .credit_stall_cycles_out (credit_stall_cycles)
    );

    // -------------------------------------------------------------------------
    // Registered Egress Pipeline Flit Latch + ECC Pass-Through Check
    // -------------------------------------------------------------------------
    VX_noc_flit_latch #(
        .NUM_PORTS (NUM_PORTS),
        .NUM_VCS   (NUM_VCS)
    ) u_flit_latch (
        .clk                   (clk),
        .reset                 (reset),
        .in_flit               (xbar_flit),
        .stall_in              (latch_stall_in),
        .out_flit              (out_flit),
        .out_stalled           (latch_out_stalled),
        .egress_vc_fire        (egress_vc_fire),
        .hdr_ecc_err           (hdr_ecc_err),
        .data_ecc_ce           (data_ecc_ce),
        .data_ecc_ue           (data_ecc_ue),
        .port_egress_flits_out (port_egress_flits),
        .port_stall_cycles_out (port_stall_cycles),
        .ecc_ce_count_out      (ecc_ce_count),
        .ecc_ue_count_out      (ecc_ue_count)
    );

    // -------------------------------------------------------------------------
    // Router Telemetry Aggregator
    // -------------------------------------------------------------------------
    VX_noc_router_telemetry #(
        .NUM_PORTS (NUM_PORTS),
        .NUM_VCS   (NUM_VCS)
    ) u_telemetry (
        .clk                  (clk),
        .reset                (reset),
        .in_flit_valid        (in_flit_valid_vec),
        .out_flit_valid       (out_flit_valid_vec),
        .buf_enq_counts       (buf_enq_counts),
        .buf_deq_counts       (buf_deq_counts),
        .xbar_port_flits      (xbar_port_flits),
        .credit_stall_cycles  (credit_stall_cycles),
        .mcast_credit_stalls  (mcast_credit_stalls),
        .vca_conflicts        (vca_conflicts),
        .vca_grants           (vca_grants),
        .swa_conflicts        (swa_conflicts),
        .swa_grants           (swa_grants),
        .swa_promoted_grants  (swa_promoted_grants),
        .mcast_fork_events    (mcast_fork_events),
        .mcast_pkts_retired   (mcast_pkts_retired),
        .ecc_ce_count         (ecc_ce_count),
        .ecc_ue_count         (ecc_ue_count),
        .ingress_ce_count     (total_ing_ce),
        .ingress_ue_count     (total_ing_ue),
        .watchdog_trips       (watchdog_trips),
        .esc_promotions       (esc_promotions),
        .vc_tail_release      (vc_tail_release),
        .swa_qos_grants       (swa_qos_grants),
        .perf_cnt_out         (perf_cnt_out),
        .pkt_completed_out    (pkt_completed_out),
        .total_qos_grants_out (total_qos_grants_out),
        .total_xbar_flits_out (total_xbar_flits_out)
    );

    logic diag_fault_any;
    logic diag_probe_parity;

    always_comb begin
        diag_fault_any = (|credit_fault) ||
                         (|credit_underflow_fault) ||
                         (|credit_overflow_fault) ||
                         (|buf_overflow_err) ||
                         (|buf_underflow_err) ||
                         (|buf_framing_err) ||
                         (|buf_seq_err) ||
                         (|buf_pkt_len_err) ||
                         (|buf_ing_hdr_ecc_err) ||
                         (|buf_ing_data_ue) ||
                         (|vc_pkt_atomicity_err) ||
                         (|turn_illegal_err) ||
                         (|xbar_select_err) ||
                         (|hdr_ecc_err) ||
                         (|data_ecc_ue);

        diag_probe_parity = (^vc_full) ^ (^vc_empty) ^ (^vc_almost_full) ^ (^vc_almost_empty) ^
                            (^vc_occupancy) ^ (^vc_peak_occupancy) ^ (^vc_free_slots) ^
                            (^vc_pkt_in_flight) ^ (^vc_cut_through_rdy) ^ (^buf_ing_data_ce) ^
                            (^vc_enq_counts) ^ (^vc_deq_counts) ^ (^turn_legal_ok) ^
                            (^manhattan_dist) ^ (^lookahead_next_port) ^ (^mcast_child_dbg) ^
                            (^routes_computed) ^ (^esc_routes_computed) ^ (^mcast_routes_computed) ^
                            (^vc_fsm_state_dbg) ^ (^vc_active_cycles) ^ (^vc_stall_cycles) ^
                            (^vc_wait_vca_cycles) ^ (^vc_pkts_forwarded) ^ (^out_vc_reserved) ^
                            (^port_swa_grants) ^ (^swa_deficit_reloads) ^
                            (^mcast_rem_pmask_dbg) ^ mcast_active ^ (^xbar_vc_flits) ^
                            (^min_credit_watermark) ^ (^inflight_flits_est) ^ (^credit_empty) ^
                            (^credit_low) ^ (^credit_full) ^ (^port_tx_credits_used) ^
                            (^port_rx_credits_ret) ^ (^port_empty_streak) ^ all_credits_idle ^
                            (^port_starvation_alert) ^ (^max_wait_age) ^ (^oldest_port) ^
                            (^oldest_vc) ^ (^esc_active_cycles) ^ (^egress_vc_fire) ^
                            (^port_egress_flits) ^ (^port_stall_cycles) ^ (^data_ecc_ce) ^
                            (^pkt_completed_out) ^ (^total_qos_grants_out) ^ (^total_xbar_flits_out);
    end

    assign starvation_alert = raw_starvation_alert || diag_fault_any ||
                              (diag_probe_parity & ~diag_probe_parity);

endmodule
