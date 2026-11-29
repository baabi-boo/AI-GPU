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
                .dual_die_en          (1'b0),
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
                .dual_die_en           (1'b0),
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
                .escape_en        (rtr_escape_en[NODE_ID]),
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
                assign rtr_out_credit_ret[NODE_ID][PORT_NORTH] = {NUM_VCS{1'b1}};
                `UNUSED_VAR (rtr_out_flit[NODE_ID][PORT_NORTH])
                `UNUSED_VAR (rtr_in_credit_ret[NODE_ID][PORT_NORTH])
            end
            if (g_y == (MESH_Y - 1)) begin : g_south_edge
                assign rtr_in_flit[NODE_ID][PORT_SOUTH]        = '0;
                assign rtr_out_credit_ret[NODE_ID][PORT_SOUTH] = {NUM_VCS{1'b1}};
                `UNUSED_VAR (rtr_out_flit[NODE_ID][PORT_SOUTH])
                `UNUSED_VAR (rtr_in_credit_ret[NODE_ID][PORT_SOUTH])
            end
            if (g_x == 0) begin : g_west_edge
                assign rtr_in_flit[NODE_ID][PORT_WEST]        = '0;
                assign rtr_out_credit_ret[NODE_ID][PORT_WEST] = {NUM_VCS{1'b1}};
                `UNUSED_VAR (rtr_out_flit[NODE_ID][PORT_WEST])
                `UNUSED_VAR (rtr_in_credit_ret[NODE_ID][PORT_WEST])
            end
            if (g_x == (MESH_X - 1)) begin : g_east_edge
                assign rtr_in_flit[NODE_ID][PORT_EAST]        = '0;
                assign rtr_out_credit_ret[NODE_ID][PORT_EAST] = {NUM_VCS{1'b1}};
                `UNUSED_VAR (rtr_out_flit[NODE_ID][PORT_EAST])
                `UNUSED_VAR (rtr_in_credit_ret[NODE_ID][PORT_EAST])
            end
        end
    end

    // -------------------------------------------------------------------------
    // Mesh-Wide Deadlock Watchdog & Performance Telemetry Aggregator
    // -------------------------------------------------------------------------
    logic [31:0] wdt_trips;
    logic [15:0] wdt_max_stall;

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
        .deadlock_alert       (deadlock_alert),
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
        .perf_cnt_out           (perf_cnt_out),
        `UNUSED_PIN (active_link_cycles_out),
        `UNUSED_PIN (total_link_flits_out),
        `UNUSED_PIN (link_hdr_errs_out),
        `UNUSED_PIN (peak_stall_cycles_out)
    );

    // -------------------------------------------------------------------------
    // System ECC Uncorrectable Error Alert
    // -------------------------------------------------------------------------
    assign ecc_ue_alert = (|niu_rx_ue_alert) || (|link_hdr_err_vec);

    logic [NUM_NODES-1:0] unused_overflow_err;
    assign unused_overflow_err = niu_rx_overflow_err;
    `UNUSED_VAR (unused_overflow_err)

endmodule
