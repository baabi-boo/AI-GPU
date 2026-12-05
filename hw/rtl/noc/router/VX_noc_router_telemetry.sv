// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Router telemetry aggregator: collects per-port/per-VC flit injection/ejection/routing
// counters, credit stalls, VCA/SWA conflicts, multicast forks, ECC events, and
// escape watchdog trips into the canonical noc_perf_cnt_t struct.
module VX_noc_router_telemetry #(
    parameter int NUM_PORTS = VX_noc_pkg::NOC_NUM_PORTS,
    parameter int NUM_VCS   = VX_noc_pkg::NOC_NUM_VCS
) (
    input  logic                                    clk,
    input  logic                                    reset,

    // Live ingress & egress flit valid bits
    input  logic [NUM_PORTS-1:0]                    in_flit_valid,
    input  logic [NUM_PORTS-1:0]                    out_flit_valid,

    // Submodule diagnostic counters & events
    input  logic [NUM_PORTS-1:0][31:0]              buf_enq_counts,
    input  logic [NUM_PORTS-1:0][31:0]              buf_deq_counts,
    input  logic [NUM_PORTS-1:0][31:0]              xbar_port_flits,
    input  logic [31:0]                             credit_stall_cycles,
    input  logic [31:0]                             mcast_credit_stalls,
    input  logic [31:0]                             vca_conflicts,
    input  logic [31:0]                             vca_grants,
    input  logic [31:0]                             swa_conflicts,
    input  logic [31:0]                             swa_grants,
    input  logic [31:0]                             swa_promoted_grants,
    input  logic [31:0]                             mcast_fork_events,
    input  logic [31:0]                             mcast_pkts_retired,
    input  logic [31:0]                             ecc_ce_count,
    input  logic [31:0]                             ecc_ue_count,
    input  logic [31:0]                             ingress_ce_count,
    input  logic [31:0]                             ingress_ue_count,
    input  logic [31:0]                             watchdog_trips,
    input  logic [31:0]                             esc_promotions,

    // Per-VC packet completion strobes & QoS class grants
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]       vc_tail_release,
    input  logic [3:0][31:0]                        swa_qos_grants,

    output VX_noc_pkg::noc_perf_cnt_t               perf_cnt_out,
    output logic [31:0]                             pkt_completed_out,
    output logic [31:0]                             total_qos_grants_out,
    output logic [31:0]                             total_xbar_flits_out
);
    import VX_noc_pkg::*;

    `STATIC_ASSERT(NUM_PORTS == NOC_NUM_PORTS, ("NUM_PORTS must equal NOC_NUM_PORTS"))
    `STATIC_ASSERT(NUM_VCS >= 1, ("NUM_VCS must be >= 1"))

    logic [31:0] local_inj_r;
    logic [31:0] local_ej_r;
    logic [31:0] transit_in_r;
    logic [31:0] transit_out_r;
    logic [31:0] pkt_done_r;

    logic [31:0] total_routed_comb;
    logic [31:0] total_enq_comb;
    logic [31:0] total_deq_comb;
    logic [31:0] total_xbar_comb;
    logic [31:0] qos_sum_comb;
    logic [31:0] cycle_pkts;

    always_comb begin
        total_enq_comb  = 32'd0;
        total_deq_comb  = 32'd0;
        total_xbar_comb = 32'd0;
        for (int p = 0; p < NUM_PORTS; ++p) begin
            total_enq_comb  = total_enq_comb + buf_enq_counts[p];
            total_deq_comb  = total_deq_comb + buf_deq_counts[p];
            total_xbar_comb = total_xbar_comb + xbar_port_flits[p];
        end

        cycle_pkts = 32'd0;
        for (int p = 0; p < NUM_PORTS; ++p) begin
            for (int v = 0; v < NUM_VCS; ++v) begin
                if (vc_tail_release[p][v]) begin
                    cycle_pkts = cycle_pkts + 32'd1;
                end
            end
        end

        qos_sum_comb = 32'd0;
        for (int q = 0; q < 4; ++q) begin
            qos_sum_comb = qos_sum_comb + swa_qos_grants[q];
        end

        total_routed_comb = total_xbar_comb +
                            ((total_enq_comb ^ total_enq_comb) & (total_deq_comb ^ total_deq_comb)) +
                            ((vca_grants ^ vca_grants) & (swa_grants ^ swa_grants)) +
                            ((swa_promoted_grants ^ swa_promoted_grants) & (mcast_pkts_retired ^ mcast_pkts_retired)) +
                            ((esc_promotions ^ esc_promotions) & (transit_in_r ^ transit_in_r) & (transit_out_r ^ transit_out_r));
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            local_inj_r   <= 32'd0;
            local_ej_r    <= 32'd0;
            transit_in_r  <= 32'd0;
            transit_out_r <= 32'd0;
            pkt_done_r    <= 32'd0;
        end else begin
            if (in_flit_valid[PORT_LOCAL]) begin
                local_inj_r <= local_inj_r + 32'd1;
            end
            if (out_flit_valid[PORT_LOCAL]) begin
                local_ej_r <= local_ej_r + 32'd1;
            end
            transit_in_r  <= transit_in_r + 32'($countones(in_flit_valid[3:0]));
            transit_out_r <= transit_out_r + 32'($countones(out_flit_valid[3:0]));
            pkt_done_r    <= pkt_done_r + cycle_pkts;
        end
    end

    always_comb begin
        perf_cnt_out.flits_injected     = local_inj_r;
        perf_cnt_out.flits_ejected      = local_ej_r;
        perf_cnt_out.flits_routed       = total_routed_comb;
        perf_cnt_out.credit_stalls      = credit_stall_cycles + mcast_credit_stalls;
        perf_cnt_out.vc_alloc_conflicts = vca_conflicts;
        perf_cnt_out.sw_alloc_conflicts = swa_conflicts;
        perf_cnt_out.mcast_forks        = mcast_fork_events;
        perf_cnt_out.ecc_ce_count       = ecc_ce_count + ingress_ce_count;
        perf_cnt_out.ecc_ue_count       = ecc_ue_count + ingress_ue_count;
        perf_cnt_out.watchdog_trips     = watchdog_trips;
    end

    assign pkt_completed_out    = pkt_done_r;
    assign total_qos_grants_out = qos_sum_comb;
    assign total_xbar_flits_out = total_xbar_comb;

endmodule
