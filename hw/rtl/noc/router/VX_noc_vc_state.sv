// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Per-port, per-VC wormhole state tracker: manages IDLE -> ROUTING -> WAIT_VC ->
// ACTIVE / MCAST_FORK -> DRAIN transitions, output VC locking, wormhole packet
// atomicity checking, age-based QoS escalation, and per-VC residency telemetry.
module VX_noc_vc_state #(
    parameter int NUM_VCS       = VX_noc_pkg::NOC_NUM_VCS,
    parameter int NUM_PORTS     = VX_noc_pkg::NOC_NUM_PORTS,
    parameter int PORT_ID       = 0,
    parameter int MAX_PKT_FLITS = 16
) (
    input  logic                                    clk,
    input  logic                                    reset,

    // Input VC buffer status & head flit metadata
    input  logic [NUM_VCS-1:0]                      vc_valid,
    input  VX_noc_pkg::noc_flit_t [NUM_VCS-1:0]     head_flit,
    input  logic [NUM_VCS-1:0]                      head_is_head,
    input  logic [NUM_VCS-1:0]                      head_is_tail,

    // Route computation outputs per input VC
    input  VX_noc_pkg::noc_route_info_t [NUM_VCS-1:0] route_info,
    input  logic [NUM_VCS-1:0]                        route_valid,

    // VC allocation grants and escape promotion signals
    input  logic [NUM_VCS-1:0]                      vc_alloc_grant,
    input  VX_noc_pkg::noc_vn_e [NUM_VCS-1:0]       vc_alloc_out_vc,
    input  logic [NUM_VCS-1:0]                      esc_promote_en,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]       out_vc_reserved,

    // Switch allocation grants & multicast fork completion
    input  logic [NUM_VCS-1:0]                      sw_grant,
    input  logic [NUM_VCS-1:0]                      mcast_fork_done,
    input  logic [NUM_VCS-1:0]                      flit_retired,

    // QoS age boost threshold from runtime config
    input  logic [7:0]                              age_boost_thresh,

    // Outputs for downstream allocators, fork engine, and telemetry
    output logic [NUM_VCS-1:0]                      vc_busy,
    output logic [NUM_VCS-1:0]                      vc_need_route,
    output logic [NUM_VCS-1:0]                      vc_need_vca,
    output logic [NUM_VCS-1:0]                      vc_need_swa,
    output logic [NUM_VCS-1:0]                      vc_is_mcast,
    output logic [NUM_VCS-1:0]                      vc_in_escape,
    output logic [NUM_VCS-1:0]                      vc_pkt_atomicity_err,
    output VX_noc_pkg::noc_port_e [NUM_VCS-1:0]     assigned_out_port,
    output VX_noc_pkg::noc_vn_e [NUM_VCS-1:0]       assigned_out_vc,
    output logic [NUM_VCS-1:0][NUM_PORTS-1:0]       assigned_mcast_pmask,
    output VX_noc_pkg::noc_qos_e [NUM_VCS-1:0]      effective_qos,
    output logic [NUM_VCS-1:0][11:0]                vc_wait_age,
    output logic [NUM_VCS-1:0]                      vc_tail_release,
    output logic [NUM_VCS-1:0][2:0]                 vc_fsm_state_dbg,
    output logic [NUM_VCS-1:0][31:0]                vc_active_cycles_out,
    output logic [NUM_VCS-1:0][31:0]                vc_stall_cycles_out,
    output logic [NUM_VCS-1:0][31:0]                vc_wait_vca_cycles_out,
    output logic [NUM_VCS-1:0][31:0]                vc_pkts_forwarded_out
);
    import VX_noc_pkg::*;

    localparam int FLIT_CNT_W   = $clog2(MAX_PKT_FLITS + 2);
    localparam int VC_W         = (NUM_VCS > 1) ? $clog2(NUM_VCS) : 1;
    localparam logic IS_MESH_IN = (PORT_ID != int'(PORT_LOCAL));

    `STATIC_ASSERT(NUM_VCS >= 1, ("NUM_VCS must be >= 1"))
    `STATIC_ASSERT(NUM_PORTS >= 1, ("NUM_PORTS must be >= 1"))

    typedef enum logic [2:0] {
        VC_ST_IDLE       = 3'd0,
        VC_ST_ROUTING    = 3'd1,
        VC_ST_WAIT_VC    = 3'd2,
        VC_ST_ACTIVE     = 3'd3,
        VC_ST_MCAST_FORK = 3'd4,
        VC_ST_DRAIN      = 3'd5
    } vc_fsm_e;

    vc_fsm_e [NUM_VCS-1:0]                 state_r, state_n;
    noc_port_e [NUM_VCS-1:0]               out_port_r;
    noc_vn_e [NUM_VCS-1:0]                 out_vc_r;
    logic [NUM_VCS-1:0][NUM_PORTS-1:0]     mcast_pmask_r;
    logic [NUM_VCS-1:0]                    is_mcast_r;
    logic [NUM_VCS-1:0]                    in_esc_r;
    noc_qos_e [NUM_VCS-1:0]                locked_qos_r;
    logic [NUM_VCS-1:0][NOC_PKT_ID_W-1:0]  locked_pkt_id_r;
    noc_coord_t [NUM_VCS-1:0]              locked_src_r;
    noc_coord_t [NUM_VCS-1:0]              locked_dst_r;
    logic [NUM_VCS-1:0][FLIT_CNT_W-1:0]    pkt_flit_cnt_r;
    logic [NUM_VCS-1:0]                    atomicity_err_r;

    logic [NUM_VCS-1:0][11:0]              age_cnt_r;
    logic [NUM_VCS-1:0][31:0]              active_cyc_r;
    logic [NUM_VCS-1:0][31:0]              stall_cyc_r;
    logic [NUM_VCS-1:0][31:0]              wait_vca_cyc_r;
    logic [NUM_VCS-1:0][31:0]              pkts_fwd_r;

    logic [NUM_VCS-1:0]                    comb_mcast_pkt;
    logic [NUM_VCS-1:0]                    comb_mcast_ovc_busy;
    logic [NUM_VCS-1:0]                    comb_atomicity_err;

    // Next-state logic, QoS inheritance + age escalation, and output decode
    always_comb begin
        for (int v = 0; v < NUM_VCS; ++v) begin
            noc_qos_e      base_qos;
            noc_qos_e      boosted_qos;
            logic          age_boost_hit;
            logic          in_locked_state;
            logic          pkt_id_mismatch;
            logic          src_dst_mismatch;
            logic          unexpected_head;
            logic          burst_overflow;
            logic          esc_promo_qos;
            logic [VC_W-1:0] mcast_ovc_idx;
            logic [VC_W-1:0] wait_ovc_idx;
            logic            wait_ovc_busy;

            state_n[v] = state_r[v];
            comb_mcast_pkt[v] = head_flit[v].hdr.mcast_en &&
                                (head_flit[v].hdr.route_mode == ROUTE_MCAST_XY) &&
                                ($countones(route_info[v].mcast_port_mask) > 1);
            mcast_ovc_idx = (int'(route_info[v].out_vc) < NUM_VCS) ? VC_W'(int'(route_info[v].out_vc)) : '0;
            comb_mcast_ovc_busy[v] = 1'b0;
            for (int op = 0; op < NUM_PORTS; ++op) begin
                if (route_info[v].mcast_port_mask[op] && out_vc_reserved[op][mcast_ovc_idx]) begin
                    comb_mcast_ovc_busy[v] = 1'b1;
                end
            end

            wait_ovc_idx  = (int'(out_vc_r[v]) < NUM_VCS) ? VC_W'(int'(out_vc_r[v])) : '0;
            wait_ovc_busy = 1'b0;
            for (int op = 0; op < NUM_PORTS; ++op) begin
                if (mcast_pmask_r[v][op] && out_vc_reserved[op][wait_ovc_idx]) begin
                    wait_ovc_busy = 1'b1;
                end
            end

            case (state_r[v])
                VC_ST_IDLE: begin
                    if (vc_valid[v] && head_is_head[v]) begin
                        if (route_valid[v]) begin
                            if (comb_mcast_pkt[v]) begin
                                state_n[v] = comb_mcast_ovc_busy[v] ? VC_ST_WAIT_VC : VC_ST_MCAST_FORK;
                            end else begin
                                state_n[v] = VC_ST_WAIT_VC;
                            end
                        end else begin
                            state_n[v] = VC_ST_ROUTING;
                        end
                    end
                end

                VC_ST_ROUTING: begin
                    if (!vc_valid[v]) begin
                        state_n[v] = VC_ST_IDLE;
                    end else if (route_valid[v]) begin
                        if (comb_mcast_pkt[v]) begin
                            state_n[v] = comb_mcast_ovc_busy[v] ? VC_ST_WAIT_VC : VC_ST_MCAST_FORK;
                        end else begin
                            state_n[v] = VC_ST_WAIT_VC;
                        end
                    end
                end

                VC_ST_WAIT_VC: begin
                    if (!vc_valid[v]) begin
                        state_n[v] = VC_ST_IDLE;
                    end else if (is_mcast_r[v]) begin
                        if (!wait_ovc_busy) begin
                            state_n[v] = VC_ST_MCAST_FORK;
                        end
                    end else if (vc_alloc_grant[v]) begin
                        state_n[v] = VC_ST_ACTIVE;
                    end
                end

                VC_ST_ACTIVE: begin
                    if (flit_retired[v] && head_is_tail[v]) begin
                        state_n[v] = VC_ST_DRAIN;
                    end
                end

                VC_ST_MCAST_FORK: begin
                    if (mcast_fork_done[v] && head_is_tail[v]) begin
                        state_n[v] = VC_ST_DRAIN;
                    end
                end

                VC_ST_DRAIN: begin
                    if (vc_valid[v] && head_is_head[v]) begin
                        if (route_valid[v]) begin
                            if (comb_mcast_pkt[v]) begin
                                state_n[v] = comb_mcast_ovc_busy[v] ? VC_ST_WAIT_VC : VC_ST_MCAST_FORK;
                            end else begin
                                state_n[v] = VC_ST_WAIT_VC;
                            end
                        end else begin
                            state_n[v] = VC_ST_ROUTING;
                        end
                    end else begin
                        state_n[v] = VC_ST_IDLE;
                    end
                end

                default: begin
                    state_n[v] = VC_ST_IDLE;
                end
            endcase

            in_locked_state  = (state_r[v] == VC_ST_ACTIVE) || (state_r[v] == VC_ST_MCAST_FORK);
            pkt_id_mismatch  = vc_valid[v] && !head_is_head[v] &&
                               (head_flit[v].hdr.pkt_id != locked_pkt_id_r[v]);
            src_dst_mismatch = vc_valid[v] && !head_is_head[v] &&
                               ((head_flit[v].hdr.src != locked_src_r[v]) ||
                                (head_flit[v].hdr.dst != locked_dst_r[v]));
            unexpected_head  = vc_valid[v] && head_is_head[v] && (pkt_flit_cnt_r[v] != '0);
            burst_overflow   = flit_retired[v] && (pkt_flit_cnt_r[v] >= FLIT_CNT_W'(MAX_PKT_FLITS));

            // Mesh ingress links should not see unexpected loopback turns onto same link
            comb_atomicity_err[v] = in_locked_state &&
                                    (pkt_id_mismatch || src_dst_mismatch || unexpected_head || burst_overflow ||
                                     (IS_MESH_IN && !is_mcast_r[v] && (int'(out_port_r[v]) == PORT_ID)));

            base_qos = (state_r[v] == VC_ST_IDLE || state_r[v] == VC_ST_ROUTING || state_r[v] == VC_ST_DRAIN)
                       ? head_flit[v].hdr.qos
                       : locked_qos_r[v];
            age_boost_hit = (age_boost_thresh != 8'd0) &&
                            (age_cnt_r[v] >= {4'd0, age_boost_thresh});

            esc_promo_qos = esc_promote_en[v] && (state_r[v] == VC_ST_WAIT_VC) && !is_mcast_r[v];

            if (in_esc_r[v] || esc_promo_qos) begin
                boosted_qos = QOS_CRITICAL;
            end else if (age_boost_hit) begin
                case (base_qos)
                    QOS_LOW:      boosted_qos = QOS_NORMAL;
                    QOS_NORMAL:   boosted_qos = QOS_HIGH;
                    QOS_HIGH:     boosted_qos = QOS_CRITICAL;
                    QOS_CRITICAL: boosted_qos = QOS_CRITICAL;
                    default:      boosted_qos = QOS_HIGH;
                endcase
            end else begin
                boosted_qos = base_qos;
            end

            vc_busy[v]                = (state_r[v] != VC_ST_IDLE);
            vc_need_route[v]          = (state_r[v] == VC_ST_IDLE && vc_valid[v] && head_is_head[v]) ||
                                        (state_r[v] == VC_ST_ROUTING && vc_valid[v]) ||
                                        (state_r[v] == VC_ST_DRAIN && vc_valid[v] && head_is_head[v]);
            vc_need_vca[v]            = (state_r[v] == VC_ST_WAIT_VC) && vc_valid[v] && !is_mcast_r[v];
            vc_need_swa[v]            = (state_r[v] == VC_ST_ACTIVE) && vc_valid[v];
            vc_is_mcast[v]            = (state_r[v] == VC_ST_MCAST_FORK) ||
                                        ((state_r[v] != VC_ST_IDLE) && is_mcast_r[v]);
            vc_in_escape[v]           = in_esc_r[v];
            vc_pkt_atomicity_err[v]   = atomicity_err_r[v];
            assigned_out_port[v]      = out_port_r[v];
            assigned_out_vc[v]        = out_vc_r[v];
            assigned_mcast_pmask[v]   = mcast_pmask_r[v];
            effective_qos[v]          = boosted_qos;
            vc_wait_age[v]            = age_cnt_r[v];
            vc_tail_release[v]        = ((state_r[v] == VC_ST_ACTIVE) && flit_retired[v] && head_is_tail[v]) ||
                                        ((state_r[v] == VC_ST_MCAST_FORK) && mcast_fork_done[v] && head_is_tail[v]);
            vc_fsm_state_dbg[v]       = 3'(state_r[v]);
            vc_active_cycles_out[v]   = active_cyc_r[v];
            vc_stall_cycles_out[v]    = stall_cyc_r[v];
            vc_wait_vca_cycles_out[v] = wait_vca_cyc_r[v];
            vc_pkts_forwarded_out[v]  = pkts_fwd_r[v];
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int v = 0; v < NUM_VCS; ++v) begin
                state_r[v]         <= VC_ST_IDLE;
                out_port_r[v]      <= PORT_LOCAL;
                out_vc_r[v]        <= noc_vn_e'(v);
                mcast_pmask_r[v]   <= '0;
                is_mcast_r[v]      <= 1'b0;
                in_esc_r[v]        <= 1'b0;
                locked_qos_r[v]    <= QOS_LOW;
                locked_pkt_id_r[v] <= '0;
                locked_src_r[v]    <= '0;
                locked_dst_r[v]    <= '0;
                pkt_flit_cnt_r[v]  <= '0;
                atomicity_err_r[v] <= 1'b0;
                age_cnt_r[v]       <= 12'd0;
                active_cyc_r[v]    <= 32'd0;
                stall_cyc_r[v]     <= 32'd0;
                wait_vca_cyc_r[v]  <= 32'd0;
                pkts_fwd_r[v]      <= 32'd0;
            end
        end else begin
            for (int v = 0; v < NUM_VCS; ++v) begin
                state_r[v] <= state_n[v];

                if (comb_atomicity_err[v]) begin
                    atomicity_err_r[v] <= 1'b1;
                end

                // Capture routing decision and lock packet metadata on head flit acceptance
                if ((state_r[v] == VC_ST_IDLE || state_r[v] == VC_ST_ROUTING || state_r[v] == VC_ST_DRAIN) &&
                    vc_valid[v] && head_is_head[v] && route_valid[v]) begin
                    out_port_r[v]      <= route_info[v].out_port;
                    out_vc_r[v]        <= route_info[v].out_vc;
                    mcast_pmask_r[v]   <= route_info[v].mcast_port_mask;
                    is_mcast_r[v]      <= comb_mcast_pkt[v];
                    in_esc_r[v]        <= route_info[v].turn_is_escape || (head_flit[v].hdr.vn == VN_ESC);
                    locked_qos_r[v]    <= head_flit[v].hdr.qos;
                    locked_pkt_id_r[v] <= head_flit[v].hdr.pkt_id;
                    locked_src_r[v]    <= head_flit[v].hdr.src;
                    locked_dst_r[v]    <= head_flit[v].hdr.dst;
                    pkt_flit_cnt_r[v]  <= '0;
                end

                // Latch allocated output VC from separable VC allocator
                if ((state_r[v] == VC_ST_WAIT_VC) && !is_mcast_r[v] && vc_alloc_grant[v]) begin
                    out_vc_r[v] <= vc_alloc_out_vc[v];
                end

                // Escape promotion elevates a waiting unicast VC onto VN_ESC before VCA grant
                if (esc_promote_en[v] && (state_r[v] == VC_ST_WAIT_VC) &&
                    !is_mcast_r[v] && !vc_alloc_grant[v]) begin
                    in_esc_r[v] <= 1'b1;
                    out_vc_r[v] <= VN_ESC;
                end

                // Track flit progress inside current wormhole packet
                if (flit_retired[v] && !vc_tail_release[v]) begin
                    if (pkt_flit_cnt_r[v] < FLIT_CNT_W'(MAX_PKT_FLITS)) begin
                        pkt_flit_cnt_r[v] <= pkt_flit_cnt_r[v] + FLIT_CNT_W'(1);
                    end
                end

                // Release locked fields cleanly when packet tail departs
                if (vc_tail_release[v]) begin
                    is_mcast_r[v]      <= 1'b0;
                    in_esc_r[v]        <= 1'b0;
                    mcast_pmask_r[v]   <= '0;
                    locked_pkt_id_r[v] <= '0;
                    locked_src_r[v]    <= '0;
                    locked_dst_r[v]    <= '0;
                    pkt_flit_cnt_r[v]  <= '0;
                    pkts_fwd_r[v]      <= pkts_fwd_r[v] + 32'd1;
                end

                // Residence & stall counters
                if (state_r[v] != VC_ST_IDLE) begin
                    active_cyc_r[v] <= active_cyc_r[v] + 32'd1;
                end
                if (state_r[v] == VC_ST_WAIT_VC) begin
                    wait_vca_cyc_r[v] <= wait_vca_cyc_r[v] + 32'd1;
                end

                if (!vc_valid[v] || flit_retired[v] || mcast_fork_done[v] || sw_grant[v]) begin
                    age_cnt_r[v] <= 12'd0;
                end else if (state_r[v] == VC_ST_WAIT_VC || state_r[v] == VC_ST_ACTIVE || state_r[v] == VC_ST_MCAST_FORK) begin
                    stall_cyc_r[v] <= stall_cyc_r[v] + 32'd1;
                    if (age_cnt_r[v] != 12'hFFF) begin
                        age_cnt_r[v] <= age_cnt_r[v] + 12'd1;
                    end
                end else begin
                    age_cnt_r[v] <= 12'd0;
                end
            end
        end
    end

`ifdef SIMULATION
    for (genvar gv = 0; gv < NUM_VCS; ++gv) begin : g_vc_state_chk
        `RUNTIME_ASSERT(!comb_atomicity_err[gv],
                        ("VX_noc_vc_state[port=%0d,vc=%0d]: wormhole atomicity violation", PORT_ID, gv))
    end
`endif

endmodule
