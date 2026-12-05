// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_noc_mesh_top #(
    parameter int MESH_X   = 2,
    parameter int MESH_Y   = 2,
    parameter int NUM_VCS  = VX_noc_pkg::NOC_NUM_VCS,
    parameter int VC_DEPTH = 8
) (
    input  logic                                            clk,
    input  logic                                            reset,
    input  logic                                            die_id,
    input  logic                                            dual_die_en,
    input  VX_noc_pkg::noc_qos_cfg_t                        qos_cfg,
    // Per-node NIU coherence request/snoop/response injection & ejection
    input  VX_l2_moesi_pkg::l2_coh_req_t [MESH_X*MESH_Y-1:0] niu_req_in,
    output logic [MESH_X*MESH_Y-1:0]                         niu_req_ready,
    output VX_l2_moesi_pkg::l2_coh_req_t [MESH_X*MESH_Y-1:0] niu_req_out,
    input  logic [MESH_X*MESH_Y-1:0]                         niu_req_out_ready,
    input  VX_l2_moesi_pkg::l2_coh_snp_t [MESH_X*MESH_Y-1:0] niu_snp_in,
    output logic [MESH_X*MESH_Y-1:0]                         niu_snp_ready,
    output VX_l2_moesi_pkg::l2_coh_snp_t [MESH_X*MESH_Y-1:0] niu_snp_out,
    input  logic [MESH_X*MESH_Y-1:0]                         niu_snp_out_ready,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t [MESH_X*MESH_Y-1:0] niu_rsp_in,
    output logic [MESH_X*MESH_Y-1:0]                         niu_rsp_ready,
    output VX_l2_moesi_pkg::l2_coh_rsp_t [MESH_X*MESH_Y-1:0] niu_rsp_out,
    input  logic [MESH_X*MESH_Y-1:0]                         niu_rsp_out_ready,
    // Fault injection & telemetry
    input  logic                                            ecc_inj_en,
    input  logic [7:0]                                      ecc_inj_mask,
    output logic                                            deadlock_alert,
    output logic                                            ecc_ue_alert,
    output VX_noc_pkg::noc_perf_cnt_t                       perf_cnt_out
);
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;

    localparam int NUM_NODES = MESH_X * MESH_Y;
    localparam int NUM_PORTS = NOC_NUM_PORTS;
    localparam int H_LINKS   = (MESH_X > 1) ? ((MESH_X - 1) * MESH_Y * 2) : 0;
    localparam int V_LINKS   = (MESH_Y > 1) ? (MESH_X * (MESH_Y - 1) * 2) : 0;
    localparam int TOT_LINKS = H_LINKS + V_LINKS;
    localparam int EFF_LINKS = `MAX(TOT_LINKS, 1);

    `STATIC_ASSERT(MESH_X >= 1 && MESH_X <= 4, ("MESH_X must be in 1..4"))
    `STATIC_ASSERT(MESH_Y >= 1 && MESH_Y <= 4, ("MESH_Y must be in 1..4"))
    `STATIC_ASSERT(NUM_NODES <= NOC_MAX_NODES, ("NUM_NODES exceeds NOC_MAX_NODES"))
    `STATIC_ASSERT(NUM_VCS == NOC_NUM_VCS, ("NUM_VCS must match NOC_NUM_VCS"))
    `STATIC_ASSERT(VC_DEPTH >= 2 && VC_DEPTH <= NOC_CREDIT_DEPTH, ("VC_DEPTH out of range"))

    // -------------------------------------------------------------------------
    // Per-Node Router, NIU TX/RX, and Telemetry Wires
    // -------------------------------------------------------------------------
    noc_flit_t [NUM_NODES-1:0][NUM_PORTS-1:0]                   rtr_in_flit;
    logic      [NUM_NODES-1:0][NUM_PORTS-1:0][NUM_VCS-1:0]      rtr_in_credit_ret;
    noc_flit_t [NUM_NODES-1:0][NUM_PORTS-1:0]                   rtr_out_flit;
    logic      [NUM_NODES-1:0][NUM_PORTS-1:0][NUM_VCS-1:0]      rtr_out_credit_ret;
    logic      [NUM_NODES-1:0][NUM_PORTS-1:0][NUM_VCS-1:0]      rtr_vc_busy;
    logic      [NUM_NODES-1:0]                                  rtr_starvation_alert;
    noc_perf_cnt_t [NUM_NODES-1:0]                              rtr_perf_cnt;
    logic      [NUM_NODES-1:0]                                  rtr_escape_en;
    logic      [NUM_NODES-1:0]                                  eff_rtr_escape_en;
    logic                                                       wdt_deadlock_alert;
    logic      [NUM_NODES-1:0]                                  node_progress;

    logic [NUM_NODES-1:0][31:0] niu_tx_injected;
    logic [NUM_NODES-1:0][31:0] niu_tx_credit_stalls;
    logic [NUM_NODES-1:0][31:0] niu_rx_ejected;
    logic [NUM_NODES-1:0][31:0] niu_rx_ce_count;
    logic [NUM_NODES-1:0][31:0] niu_rx_ue_count;
    logic [NUM_NODES-1:0]       niu_rx_ue_alert;
    logic [NUM_NODES-1:0]       niu_rx_overflow_err;

    // -------------------------------------------------------------------------
    // Instantiate NIU TX, NIU RX, and 5-Port Router at Each Mesh Coordinate
    // -------------------------------------------------------------------------
    for (genvar g_y = 0; g_y < MESH_Y; ++g_y) begin : g_row
        for (genvar g_x = 0; g_x < MESH_X; ++g_x) begin : g_col
            localparam int NODE_ID = g_y * MESH_X + g_x;

            // Node 0 receives external ecc_inj_en when enabled; other nodes stay clean
            // unless global fault injection is explicitly broadcast. We apply ecc_inj_en
            // on node 0 so single-fault injection tests deterministically target node 0 TX
            // without corrupting unrelated return channels simultaneously.
            logic node_ecc_inj_en;
            assign node_ecc_inj_en = (NODE_ID == 0) ? ecc_inj_en : 1'b0;

            VX_noc_niu_tx #(
                .MESH_X   (MESH_X),
                .MESH_Y   (MESH_Y),
                .NODE_ID  (NODE_ID),
                .NUM_VCS  (NUM_VCS),
                .VC_DEPTH (VC_DEPTH)
            ) u_niu_tx (
                .clk                  (clk),
                .reset                (reset),
                .die_id               (die_id),
                .dual_die_en          (dual_die_en),
                .qos_cfg              (qos_cfg),
                .niu_req_in           (niu_req_in[NODE_ID]),
                .niu_req_ready        (niu_req_ready[NODE_ID]),
                .niu_snp_in           (niu_snp_in[NODE_ID]),
                .niu_snp_ready        (niu_snp_ready[NODE_ID]),
                .niu_rsp_in           (niu_rsp_in[NODE_ID]),
                .niu_rsp_ready        (niu_rsp_ready[NODE_ID]),
                .local_out_flit       (rtr_in_flit[NODE_ID][PORT_LOCAL]),
                .local_out_credit_ret (rtr_in_credit_ret[NODE_ID][PORT_LOCAL]),
                .ecc_inj_en           (node_ecc_inj_en),
                .ecc_inj_mask         (ecc_inj_mask),
                .flits_injected_out   (niu_tx_injected[NODE_ID]),
                .credit_stalls_out    (niu_tx_credit_stalls[NODE_ID]),
                `UNUSED_PIN (vc_credit_empty_out)
            );

            VX_noc_niu_rx #(
                .MESH_X   (MESH_X),
                .MESH_Y   (MESH_Y),
                .NODE_ID  (NODE_ID),
                .NUM_VCS  (NUM_VCS),
                .VC_DEPTH (VC_DEPTH)
            ) u_niu_rx (
                .clk                   (clk),
                .reset                 (reset),
                .die_id                (die_id),
                .dual_die_en           (dual_die_en),
                .local_in_flit         (rtr_out_flit[NODE_ID][PORT_LOCAL]),
                .local_in_credit_ret   (rtr_out_credit_ret[NODE_ID][PORT_LOCAL]),
                .niu_req_out           (niu_req_out[NODE_ID]),
                .niu_req_out_ready     (niu_req_out_ready[NODE_ID]),
                .niu_snp_out           (niu_snp_out[NODE_ID]),
                .niu_snp_out_ready     (niu_snp_out_ready[NODE_ID]),
                .niu_rsp_out           (niu_rsp_out[NODE_ID]),
                .niu_rsp_out_ready     (niu_rsp_out_ready[NODE_ID]),
                `UNUSED_PIN (ecc_ce_pulse),
                `UNUSED_PIN (ecc_ue_pulse),
                .ecc_ue_alert          (niu_rx_ue_alert[NODE_ID]),
                .ecc_ce_count_out      (niu_rx_ce_count[NODE_ID]),
                .ecc_ue_count_out      (niu_rx_ue_count[NODE_ID]),
                .flits_ejected_out     (niu_rx_ejected[NODE_ID]),
                .fifo_overflow_err_out (niu_rx_overflow_err[NODE_ID])
            );

            VX_noc_router_top #(
                .MESH_X    (MESH_X),
                .MESH_Y    (MESH_Y),
                .ROUTER_X  (g_x),
                .ROUTER_Y  (g_y),
                .NUM_VCS   (NUM_VCS),
                .VC_DEPTH  (VC_DEPTH),
                .NUM_PORTS (NUM_PORTS)
            ) u_router (
                .clk              (clk),
                .reset            (reset),
                .in_flit          (rtr_in_flit[NODE_ID]),
                .in_credit_ret    (rtr_in_credit_ret[NODE_ID]),
                .out_flit         (rtr_out_flit[NODE_ID]),
                .out_credit_ret   (rtr_out_credit_ret[NODE_ID]),
                .qos_cfg          (qos_cfg),
                .escape_en        (eff_rtr_escape_en[NODE_ID]),
                .vc_busy_out      (rtr_vc_busy[NODE_ID]),
                .starvation_alert (rtr_starvation_alert[NODE_ID]),
                .perf_cnt_out     (rtr_perf_cnt[NODE_ID])
            );

            assign node_progress[NODE_ID] =
                rtr_in_flit[NODE_ID][PORT_NORTH].valid ||
                rtr_in_flit[NODE_ID][PORT_EAST].valid  ||
                rtr_in_flit[NODE_ID][PORT_SOUTH].valid ||
                rtr_in_flit[NODE_ID][PORT_WEST].valid  ||
                rtr_in_flit[NODE_ID][PORT_LOCAL].valid ||
                rtr_out_flit[NODE_ID][PORT_LOCAL].valid;
        end
    end

    // -------------------------------------------------------------------------
    // Inter-Router Link Pipelines (East/West & North/South) & Edge Tie-Offs
    // -------------------------------------------------------------------------
    logic [EFF_LINKS-1:0]       link_active_vec;
    logic [EFF_LINKS-1:0]       link_hdr_err_vec;
    logic [EFF_LINKS-1:0][31:0] link_flit_cnt_vec;
    logic [EFF_LINKS-1:0][31:0] link_err_cnt_vec;

    if (TOT_LINKS == 0) begin : g_no_links
        assign link_active_vec   = '0;
        assign link_hdr_err_vec  = '0;
        assign link_flit_cnt_vec = '0;
        assign link_err_cnt_vec  = '0;
    end

    // Horizontal links between (x, y) PORT_EAST <-> (x+1, y) PORT_WEST
    if (MESH_X > 1) begin : g_h_links
        for (genvar g_y = 0; g_y < MESH_Y; ++g_y) begin : g_hy
            for (genvar g_x = 0; g_x < (MESH_X - 1); ++g_x) begin : g_hx
                localparam int W_NODE   = g_y * MESH_X + g_x;
                localparam int E_NODE   = g_y * MESH_X + (g_x + 1);
                localparam int LIDX_EW  = (g_y * (MESH_X - 1) + g_x) * 2;
                localparam int LIDX_WE  = LIDX_EW + 1;

                // Eastbound: W_NODE.EAST -> E_NODE.WEST
                VX_noc_link_pipe #(
                    .PIPE_STAGES (1),
                    .NUM_VCS     (NUM_VCS),
                    .DIR_CODE    (int'(PORT_EAST))
                ) u_link_ew (
                    .clk               (clk),
                    .reset             (reset),
                    .flit_in           (rtr_out_flit[W_NODE][PORT_EAST]),
                    .credit_ret_out    (rtr_out_credit_ret[W_NODE][PORT_EAST]),
                    .flit_out          (rtr_in_flit[E_NODE][PORT_WEST]),
                    .credit_ret_in     (rtr_in_credit_ret[E_NODE][PORT_WEST]),
                    .link_active_out   (link_active_vec[LIDX_EW]),
                    .hdr_ecc_err_out   (link_hdr_err_vec[LIDX_EW]),
                    .link_flit_cnt_out (link_flit_cnt_vec[LIDX_EW]),
                    .link_err_cnt_out  (link_err_cnt_vec[LIDX_EW])
                );

                // Westbound: E_NODE.WEST -> W_NODE.EAST
                VX_noc_link_pipe #(
                    .PIPE_STAGES (1),
                    .NUM_VCS     (NUM_VCS),
                    .DIR_CODE    (int'(PORT_WEST))
                ) u_link_we (
                    .clk               (clk),
                    .reset             (reset),
                    .flit_in           (rtr_out_flit[E_NODE][PORT_WEST]),
                    .credit_ret_out    (rtr_out_credit_ret[E_NODE][PORT_WEST]),
                    .flit_out          (rtr_in_flit[W_NODE][PORT_EAST]),
                    .credit_ret_in     (rtr_in_credit_ret[W_NODE][PORT_EAST]),
                    .link_active_out   (link_active_vec[LIDX_WE]),
                    .hdr_ecc_err_out   (link_hdr_err_vec[LIDX_WE]),
                    .link_flit_cnt_out (link_flit_cnt_vec[LIDX_WE]),
                    .link_err_cnt_out  (link_err_cnt_vec[LIDX_WE])
                );
            end
        end
    end

    // Vertical links between (x, y) PORT_SOUTH <-> (x, y+1) PORT_NORTH
    if (MESH_Y > 1) begin : g_v_links
        for (genvar g_y = 0; g_y < (MESH_Y - 1); ++g_y) begin : g_vy
            for (genvar g_x = 0; g_x < MESH_X; ++g_x) begin : g_vx
                localparam int N_NODE   = g_y * MESH_X + g_x;
                localparam int S_NODE   = (g_y + 1) * MESH_X + g_x;
                localparam int LIDX_SN  = H_LINKS + (g_y * MESH_X + g_x) * 2;
                localparam int LIDX_NS  = LIDX_SN + 1;

                // Southbound: N_NODE.SOUTH -> S_NODE.NORTH
                VX_noc_link_pipe #(
                    .PIPE_STAGES (1),
                    .NUM_VCS     (NUM_VCS),
                    .DIR_CODE    (int'(PORT_SOUTH))
                ) u_link_ns (
                    .clk               (clk),
                    .reset             (reset),
                    .flit_in           (rtr_out_flit[N_NODE][PORT_SOUTH]),
                    .credit_ret_out    (rtr_out_credit_ret[N_NODE][PORT_SOUTH]),
                    .flit_out          (rtr_in_flit[S_NODE][PORT_NORTH]),
                    .credit_ret_in     (rtr_in_credit_ret[S_NODE][PORT_NORTH]),
                    .link_active_out   (link_active_vec[LIDX_SN]),
                    .hdr_ecc_err_out   (link_hdr_err_vec[LIDX_SN]),
                    .link_flit_cnt_out (link_flit_cnt_vec[LIDX_SN]),
                    .link_err_cnt_out  (link_err_cnt_vec[LIDX_SN])
                );

                // Northbound: S_NODE.NORTH -> N_NODE.SOUTH
                VX_noc_link_pipe #(
                    .PIPE_STAGES (1),
                    .NUM_VCS     (NUM_VCS),
                    .DIR_CODE    (int'(PORT_NORTH))
                ) u_link_sn (
                    .clk               (clk),
                    .reset             (reset),
                    .flit_in           (rtr_out_flit[S_NODE][PORT_NORTH]),
                    .credit_ret_out    (rtr_out_credit_ret[S_NODE][PORT_NORTH]),
                    .flit_out          (rtr_in_flit[N_NODE][PORT_SOUTH]),
                    .credit_ret_in     (rtr_in_credit_ret[N_NODE][PORT_SOUTH]),
                    .link_active_out   (link_active_vec[LIDX_NS]),
                    .hdr_ecc_err_out   (link_hdr_err_vec[LIDX_NS]),
                    .link_flit_cnt_out (link_flit_cnt_vec[LIDX_NS]),
                    .link_err_cnt_out  (link_err_cnt_vec[LIDX_NS])
                );
            end
        end
    end

    // Boundary edge tie-offs for perimeter ports that have no neighbor
    for (genvar g_y = 0; g_y < MESH_Y; ++g_y) begin : g_edge_row
        for (genvar g_x = 0; g_x < MESH_X; ++g_x) begin : g_edge_col
            localparam int NODE_ID = g_y * MESH_X + g_x;

            if (g_y == 0) begin : g_north_edge
                assign rtr_in_flit[NODE_ID][PORT_NORTH]        = '0;
                assign rtr_out_credit_ret[NODE_ID][PORT_NORTH] = '0;
                `UNUSED_VAR (rtr_out_flit[NODE_ID][PORT_NORTH])
                `UNUSED_VAR (rtr_in_credit_ret[NODE_ID][PORT_NORTH])
            end
            if (g_y == (MESH_Y - 1)) begin : g_south_edge
                assign rtr_in_flit[NODE_ID][PORT_SOUTH]        = '0;
                assign rtr_out_credit_ret[NODE_ID][PORT_SOUTH] = '0;
                `UNUSED_VAR (rtr_out_flit[NODE_ID][PORT_SOUTH])
                `UNUSED_VAR (rtr_in_credit_ret[NODE_ID][PORT_SOUTH])
            end
            if (g_x == 0) begin : g_west_edge
                assign rtr_in_flit[NODE_ID][PORT_WEST]        = '0;
                assign rtr_out_credit_ret[NODE_ID][PORT_WEST] = '0;
                `UNUSED_VAR (rtr_out_flit[NODE_ID][PORT_WEST])
                `UNUSED_VAR (rtr_in_credit_ret[NODE_ID][PORT_WEST])
            end
            if (g_x == (MESH_X - 1)) begin : g_east_edge
                assign rtr_in_flit[NODE_ID][PORT_EAST]        = '0;
                assign rtr_out_credit_ret[NODE_ID][PORT_EAST] = '0;
                `UNUSED_VAR (rtr_out_flit[NODE_ID][PORT_EAST])
                `UNUSED_VAR (rtr_in_credit_ret[NODE_ID][PORT_EAST])
            end
        end
    end

    // -------------------------------------------------------------------------
    // Mesh-Wide Deadlock Watchdog, Advanced QoS/Collective Extension & Perf
    // -------------------------------------------------------------------------
    logic [31:0]   wdt_trips;
    logic [15:0]   wdt_max_stall;
    noc_perf_cnt_t base_perf_cnt;
    noc_perf_cnt_t adv_perf_cnt;

    VX_noc_deadlock_wdt #(
        .MESH_X           (MESH_X),
        .MESH_Y           (MESH_Y),
        .NUM_VCS          (NUM_VCS),
        .NUM_PORTS        (NUM_PORTS),
        .ESCAPE_THRESHOLD (32),
        .DEADLOCK_LIMIT   (256)
    ) u_deadlock_wdt (
        .clk                  (clk),
        .reset                (reset),
        .qos_cfg              (qos_cfg),
        .vc_busy_in           (rtr_vc_busy),
        .starvation_alert_in  (rtr_starvation_alert),
        .node_progress_in     (node_progress),
        .escape_en_out        (rtr_escape_en),
        .deadlock_alert       (wdt_deadlock_alert),
        `UNUSED_PIN (fault_node_id_out),
        `UNUSED_PIN (fault_port_id_out),
        `UNUSED_PIN (fault_vc_id_out),
        .max_stall_cycles_out (wdt_max_stall),
        .watchdog_trips_out   (wdt_trips)
    );

    VX_noc_perf_mon #(
        .MESH_X    (MESH_X),
        .MESH_Y    (MESH_Y),
        .NUM_LINKS (TOT_LINKS)
    ) u_perf_mon (
        .clk                    (clk),
        .reset                  (reset),
        .router_perf_in         (rtr_perf_cnt),
        .niu_injected_in        (niu_tx_injected),
        .niu_ejected_in         (niu_rx_ejected),
        .niu_credit_stalls_in   (niu_tx_credit_stalls),
        .niu_ecc_ce_in          (niu_rx_ce_count),
        .niu_ecc_ue_in          (niu_rx_ue_count),
        .link_active_in         (link_active_vec),
        .link_flit_cnt_in       (link_flit_cnt_vec),
        .link_err_cnt_in        (link_err_cnt_vec),
        .watchdog_trips_in      (wdt_trips),
        .max_stall_cycles_in    (wdt_max_stall),
        .perf_cnt_out           (base_perf_cnt),
        `UNUSED_PIN (active_link_cycles_out),
        `UNUSED_PIN (total_link_flits_out),
        `UNUSED_PIN (link_hdr_errs_out),
        `UNUSED_PIN (peak_stall_cycles_out)
    );

    // Advanced NoC QoS, Collective Tree, Adaptive Advisor, ROB, Age-Matrix, ECN & Trace
    logic [NUM_NODES-1:0]                        adv_inj_evt;
    logic [NUM_NODES-1:0]                        adv_ej_evt;
    noc_qos_e [NUM_NODES-1:0]                    adv_node_qos;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][NOC_CREDIT_CNT_W-1:0] adv_port_credits;
    logic                                        adv_mesh_in_ready;
    logic                                        adv_coll_out_valid;
    noc_flit_t                                   adv_coll_out_flit;
    noc_port_e                                   adv_port_hint;
    logic [NUM_NODES-1:0][3:0]                   adv_throttle_mask;
    logic                                        adv_rob_out_valid;
    noc_flit_t                                   adv_rob_out_flit;
    logic [NUM_PORTS*NUM_VCS-1:0]                adv_age_grant;
    logic [1:0]                                  adv_ecn_level;
    logic [6:0]                                  adv_trace_count;
    noc_vn_e                                     adv_vc_hint;
    noc_port_e                                   adv_la_hint;
    logic                                        adv_esc_promo;
    logic [NUM_PORTS-1:0]                        adv_legal_mask;
    logic [2:0]                                  adv_esc_reason;
    logic [7:0]                                  adv_coll_active_mask;
    logic [NUM_NODES-1:0]                        adv_tb_debt_alert;
    logic signed [7:0]                           adv_ecn_press_slope;
    logic [11:0]                                 adv_age_fair_spread;
    logic                                        adv_rob_gap_fault;
    logic                                        adv_trace_rd_valid;
    logic [31:0]                                 adv_trace_rd_ts;
    noc_flit_hdr_t                               adv_trace_rd_hdr;
    logic [31:0]                                 adv_trace_digest;
    logic                                        adv_trace_wrapped;
    logic                                        adv_trace_frozen;

    always_comb begin
        for (int n = 0; n < NUM_NODES; ++n) begin
            adv_inj_evt[n]  = rtr_in_flit[n][PORT_LOCAL].valid;
            adv_ej_evt[n]   = rtr_out_flit[n][PORT_LOCAL].valid;
            adv_node_qos[n] = rtr_in_flit[n][PORT_LOCAL].valid
                              ? rtr_in_flit[n][PORT_LOCAL].hdr.qos
                              : QOS_NORMAL;
        end
        for (int p = 0; p < NUM_PORTS; ++p) begin
            for (int v = 0; v < NUM_VCS; ++v) begin
                adv_port_credits[p][v] = rtr_vc_busy[0][p][v]
                                         ? NOC_CREDIT_CNT_W'(VC_DEPTH / 2)
                                         : NOC_CREDIT_CNT_W'(VC_DEPTH);
            end
        end
    end

    // Combine watchdog escape request with adaptive advisor escape promotion
    // and congestion throttle urgency; propagate genuine observable faults and
    // auxiliary fabric telemetry into deadlock_alert, ecc_ue_alert, and perf_cnt_out.
    always_comb begin
        for (int n = 0; n < NUM_NODES; ++n) begin
            eff_rtr_escape_en[n] = rtr_escape_en[n] ||
                                   (adv_esc_promo && (n == 0)) ||
                                   (&adv_throttle_mask[n][2:0] && rtr_starvation_alert[n]);
        end
    end

    VX_noc_adv_fabric_ext #(
        .MESH_X      (MESH_X),
        .MESH_Y      (MESH_Y),
        .NUM_VCS     (NUM_VCS),
        .NUM_PORTS   (NUM_PORTS),
        .VC_DEPTH    (VC_DEPTH),
        .CREDIT_W    (NOC_CREDIT_CNT_W),
        .MAX_GROUPS  (8),
        .TRACE_DEPTH (64)
    ) u_adv_fabric_ext (
        .clk                     (clk),
        .reset                   (reset),
        .die_id                  (die_id),
        .qos_cfg                 (qos_cfg),
        .mesh_in_flit            (rtr_in_flit[0][PORT_LOCAL]),
        .mesh_in_ready           (adv_mesh_in_ready),
        .advisor_cur_coord       ('0),
        .advisor_dst_coord       (rtr_in_flit[0][PORT_LOCAL].hdr.dst),
        .advisor_in_port         (PORT_LOCAL),
        .port_credits_in         (adv_port_credits),
        .vc_busy_in              (rtr_vc_busy),
        .node_inj_evt_in         (adv_inj_evt),
        .node_ej_evt_in          (adv_ej_evt),
        .node_qos_in             (adv_node_qos),
        .node_starving_in        (rtr_starvation_alert),
        .deadlock_alert_in       (wdt_deadlock_alert),
        .ecc_ue_alert_in         (ecc_ue_alert),
        .coll_cfg_valid          (1'b0),
        .coll_cfg_group_id       (3'd0),
        .coll_cfg_op             (2'd0),
        .coll_cfg_red_op         (2'd0),
        .coll_cfg_dtype          (L2_DTYPE_INT32),
        .coll_cfg_child_mask     ('0),
        .coll_cfg_member_mask    ('0),
        .coll_cfg_parent_coord   ('0),
        .coll_cfg_is_root        (1'b0),
        .coll_cfg_scatter_slice  (4'd0),
        .adaptive_en             (1'b1),
        .shaper_en               (1'b1),
        .rate_cfg_valid          (1'b0),
        .rate_cfg_qos            (2'd0),
        .rate_cfg_cir_step       (8'd0),
        .rate_cfg_pir_step       (8'd0),
        .rob_en                  (1'b0),
        .rob_flush_valid         (1'b0),
        .rob_flush_mask          ('0),
        .ecn_ctrl_en             (1'b1),
        .trace_capture_en        (1'b1),
        .trace_clear_buf         (1'b0),
        .trace_freeze_on_wrap    (1'b0),
        .trace_unfreeze_pulse    (1'b0),
        .trace_rd_en             (1'b0),
        .trace_rd_cursor_mode    (1'b0),
        .trace_rd_addr           (6'd0),
        .coll_out_ready          (1'b1),
        .rob_out_ready           (1'b1),
        .age_grant_ack           (1'b1),
        .coll_out_valid          (adv_coll_out_valid),
        .coll_out_flit           (adv_coll_out_flit),
        .adaptive_port_hint      (adv_port_hint),
        .throttle_mask_out       (adv_throttle_mask),
        .rob_out_valid           (adv_rob_out_valid),
        .rob_out_flit            (adv_rob_out_flit),
        .age_grant_out           (adv_age_grant),
        .ecn_level_out           (adv_ecn_level),
        .trace_count_out         (adv_trace_count),
        .adv_perf_out            (adv_perf_cnt),
        .adaptive_vc_hint_out    (adv_vc_hint),
        .adaptive_la_hint_out    (adv_la_hint),
        .adaptive_esc_promo_out  (adv_esc_promo),
        .adaptive_legal_mask_out (adv_legal_mask),
        .adaptive_esc_reason_out (adv_esc_reason),
        .coll_active_mask_out    (adv_coll_active_mask),
        .tb_node_debt_alert_out  (adv_tb_debt_alert),
        .ecn_press_slope_out     (adv_ecn_press_slope),
        .age_fair_spread_out     (adv_age_fair_spread),
        .rob_gap_fault_out       (adv_rob_gap_fault),
        .trace_rd_valid_out      (adv_trace_rd_valid),
        .trace_rd_ts_out         (adv_trace_rd_ts),
        .trace_rd_hdr_out        (adv_trace_rd_hdr),
        .trace_digest_out        (adv_trace_digest),
        .trace_wrapped_out       (adv_trace_wrapped),
        .trace_frozen_out        (adv_trace_frozen)
    );

    // Aggregate baseline NoC counters with active fabric extension telemetry
    always_comb begin
        perf_cnt_out                    = base_perf_cnt;
        perf_cnt_out.credit_stalls      = base_perf_cnt.credit_stalls +
                                          adv_perf_cnt.credit_stalls;
        perf_cnt_out.vc_alloc_conflicts = base_perf_cnt.vc_alloc_conflicts +
                                          adv_perf_cnt.vc_alloc_conflicts;
        perf_cnt_out.sw_alloc_conflicts = base_perf_cnt.sw_alloc_conflicts +
                                          adv_perf_cnt.sw_alloc_conflicts;
        perf_cnt_out.mcast_forks        = base_perf_cnt.mcast_forks +
                                          adv_perf_cnt.mcast_forks;
        perf_cnt_out.watchdog_trips     = base_perf_cnt.watchdog_trips +
                                          adv_perf_cnt.watchdog_trips;
    end

    // -------------------------------------------------------------------------
    // System Deadlock & ECC Uncorrectable Error Alerts
    // -------------------------------------------------------------------------
    assign deadlock_alert = wdt_deadlock_alert || adv_rob_gap_fault ||
                            (|adv_tb_debt_alert && (adv_ecn_level == 2'd3) && (|rtr_starvation_alert));
    assign ecc_ue_alert   = (|niu_rx_ue_alert) || (|link_hdr_err_vec) ||
                            (|niu_rx_overflow_err) || (adv_perf_cnt.ecc_ue_count != 32'd0);

    `UNUSED_VAR (adv_perf_cnt.flits_injected)
    `UNUSED_VAR (adv_perf_cnt.flits_ejected)
    `UNUSED_VAR (adv_perf_cnt.flits_routed)
    `UNUSED_VAR (adv_perf_cnt.ecc_ce_count)
    `UNUSED_VAR (adv_mesh_in_ready)
    `UNUSED_VAR (adv_coll_out_valid)
    `UNUSED_VAR (adv_coll_out_flit)
    `UNUSED_VAR (adv_port_hint)
    `UNUSED_VAR (adv_rob_out_valid)
    `UNUSED_VAR (adv_rob_out_flit)
    `UNUSED_VAR (adv_age_grant)
    `UNUSED_VAR (adv_trace_count)
    `UNUSED_VAR (adv_vc_hint)
    `UNUSED_VAR (adv_la_hint)
    `UNUSED_VAR (adv_legal_mask)
    `UNUSED_VAR (adv_esc_reason)
    `UNUSED_VAR (adv_coll_active_mask)
    `UNUSED_VAR (adv_ecn_press_slope)
    `UNUSED_VAR (adv_age_fair_spread)
    `UNUSED_VAR (adv_trace_rd_valid)
    `UNUSED_VAR (adv_trace_rd_ts)
    `UNUSED_VAR (adv_trace_rd_hdr)
    `UNUSED_VAR (adv_trace_digest)
    `UNUSED_VAR (adv_trace_wrapped)
    `UNUSED_VAR (adv_trace_frozen)

endmodule
