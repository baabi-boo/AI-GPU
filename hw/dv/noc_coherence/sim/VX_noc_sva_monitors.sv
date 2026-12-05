// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"
module VX_noc_sva_monitors
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;
#(
    parameter int MESH_X        = 2,
    parameter int MESH_Y        = 2,
    parameter int NUM_VCS       = NOC_NUM_VCS,
    parameter int VC_DEPTH      = 8,
    parameter int MAX_STALL_CYC = 2048
) (
    input  logic                                            clk,
    input  logic                                            reset,
    // NIU coherence request, snoop, and response channels
    input  l2_coh_req_t [MESH_X*MESH_Y-1:0]                 niu_req_in,
    input  logic        [MESH_X*MESH_Y-1:0]                 niu_req_ready,
    input  l2_coh_req_t [MESH_X*MESH_Y-1:0]                 niu_req_out,
    input  logic        [MESH_X*MESH_Y-1:0]                 niu_req_out_ready,
    input  l2_coh_snp_t [MESH_X*MESH_Y-1:0]                 niu_snp_in,
    input  logic        [MESH_X*MESH_Y-1:0]                 niu_snp_ready,
    input  l2_coh_snp_t [MESH_X*MESH_Y-1:0]                 niu_snp_out,
    input  logic        [MESH_X*MESH_Y-1:0]                 niu_snp_out_ready,
    input  l2_coh_rsp_t [MESH_X*MESH_Y-1:0]                 niu_rsp_in,
    input  logic        [MESH_X*MESH_Y-1:0]                 niu_rsp_ready,
    input  l2_coh_rsp_t [MESH_X*MESH_Y-1:0]                 niu_rsp_out,
    input  logic        [MESH_X*MESH_Y-1:0]                 niu_rsp_out_ready,
    // Internal router link & credit observation
    input  noc_flit_t   [MESH_X*MESH_Y-1:0][NOC_NUM_PORTS-1:0]                rtr_in_flit,
    input  logic        [MESH_X*MESH_Y-1:0][NOC_NUM_PORTS-1:0][NUM_VCS-1:0]   rtr_in_credit_ret,
    input  noc_flit_t   [MESH_X*MESH_Y-1:0][NOC_NUM_PORTS-1:0]                rtr_out_flit,
    input  logic        [MESH_X*MESH_Y-1:0][NOC_NUM_PORTS-1:0][NUM_VCS-1:0]   rtr_out_credit_ret,
    input  logic        [MESH_X*MESH_Y-1:0][NOC_NUM_PORTS-1:0][NUM_VCS-1:0]   rtr_vc_busy,
    // Alerts and telemetry
    input  logic                                            deadlock_alert,
    input  logic                                            ecc_ue_alert,
    input  noc_perf_cnt_t                                   perf_cnt_out
);
    localparam int NUM_NODES = MESH_X * MESH_Y;

    logic          prev_valid_q;
    logic          prev_reset_q;
    noc_perf_cnt_t prev_perf_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            prev_valid_q <= 1'b0;
            prev_reset_q <= 1'b1;
            prev_perf_q  <= '0;
        end else begin
            prev_valid_q <= 1'b1;
            prev_reset_q <= reset;
            prev_perf_q  <= perf_cnt_out;
        end
    end

    // Global NoC invariants: no X on alerts/telemetry, monotonic telemetry, zero deadlock
    always_ff @(posedge clk) begin
        if (!reset && prev_valid_q && !prev_reset_q) begin
            assert (!$isunknown({deadlock_alert, ecc_ue_alert}))
                else $error("VX_noc_sva_monitors: X/Z on NoC alert outputs");
            assert (!$isunknown(perf_cnt_out))
                else $error("VX_noc_sva_monitors: X/Z on NoC perf_cnt_out");
            assert (!deadlock_alert)
                else $error("VX_noc_sva_monitors: NoC deadlock_alert asserted");
            assert (perf_cnt_out.flits_injected >= prev_perf_q.flits_injected)
                else $error("VX_noc_sva_monitors: flits_injected decreased");
            assert (perf_cnt_out.flits_ejected >= prev_perf_q.flits_ejected)
                else $error("VX_noc_sva_monitors: flits_ejected decreased");
            assert (perf_cnt_out.flits_routed >= prev_perf_q.flits_routed)
                else $error("VX_noc_sva_monitors: flits_routed decreased");
            assert (perf_cnt_out.credit_stalls >= prev_perf_q.credit_stalls)
                else $error("VX_noc_sva_monitors: credit_stalls decreased");
            assert (perf_cnt_out.vc_alloc_conflicts >= prev_perf_q.vc_alloc_conflicts)
                else $error("VX_noc_sva_monitors: vc_alloc_conflicts decreased");
            assert (perf_cnt_out.sw_alloc_conflicts >= prev_perf_q.sw_alloc_conflicts)
                else $error("VX_noc_sva_monitors: sw_alloc_conflicts decreased");
            assert (perf_cnt_out.mcast_forks >= prev_perf_q.mcast_forks)
                else $error("VX_noc_sva_monitors: mcast_forks decreased");
            assert (perf_cnt_out.ecc_ce_count >= prev_perf_q.ecc_ce_count)
                else $error("VX_noc_sva_monitors: ecc_ce_count decreased");
            assert (perf_cnt_out.ecc_ue_count >= prev_perf_q.ecc_ue_count)
                else $error("VX_noc_sva_monitors: ecc_ue_count decreased");
            assert (perf_cnt_out.watchdog_trips >= prev_perf_q.watchdog_trips)
                else $error("VX_noc_sva_monitors: watchdog_trips decreased");
        end
    end

    // Per-node NIU handshake stability & flit / credit conservation bounds
    for (genvar n = 0; n < NUM_NODES; ++n) begin : g_node_sva
        l2_coh_req_t prev_req_out_q;
        l2_coh_snp_t prev_snp_out_q;
        l2_coh_rsp_t prev_rsp_out_q;
        logic        prev_req_out_rdy_q;
        logic        prev_snp_out_rdy_q;
        logic        prev_rsp_out_rdy_q;
        logic [15:0] req_out_stall_q;
        logic [15:0] snp_out_stall_q;
        logic [15:0] rsp_out_stall_q;

        // Track credit balance across each router's egress ports (5 ports x 5 VCs)
        logic signed [7:0] port_vc_credits_q [NOC_NUM_PORTS][NUM_VCS];
        logic [15:0]       niu_req_inflight_q;
        logic [15:0]       niu_snp_inflight_q;
        logic [15:0]       rtr_esc_cycles_q;

        always_ff @(posedge clk) begin
            if (reset) begin
                prev_req_out_q     <= '0;
                prev_snp_out_q     <= '0;
                prev_rsp_out_q     <= '0;
                prev_req_out_rdy_q <= 1'b0;
                prev_snp_out_rdy_q <= 1'b0;
                prev_rsp_out_rdy_q <= 1'b0;
                req_out_stall_q    <= 16'd0;
                snp_out_stall_q    <= 16'd0;
                rsp_out_stall_q    <= 16'd0;
                niu_req_inflight_q <= 16'd0;
                niu_snp_inflight_q <= 16'd0;
                rtr_esc_cycles_q   <= 16'd0;
                for (int p = 0; p < NOC_NUM_PORTS; ++p) begin
                    for (int v = 0; v < NUM_VCS; ++v) begin
                        port_vc_credits_q[p][v] <= 8'(VC_DEPTH);
                    end
                end
            end else begin
                prev_req_out_q     <= niu_req_out[n];
                prev_snp_out_q     <= niu_snp_out[n];
                prev_rsp_out_q     <= niu_rsp_out[n];
                prev_req_out_rdy_q <= niu_req_out_ready[n];
                prev_snp_out_rdy_q <= niu_snp_out_ready[n];
                prev_rsp_out_rdy_q <= niu_rsp_out_ready[n];

                if (niu_req_in[n].valid && niu_req_ready[n]) begin
                    niu_req_inflight_q <= niu_req_inflight_q + 16'd1;
                end
                if (niu_snp_in[n].valid && niu_snp_ready[n]) begin
                    niu_snp_inflight_q <= niu_snp_inflight_q + 16'd1;
                end
                if (rtr_vc_busy[n][PORT_LOCAL][VN_ESC]) begin
                    rtr_esc_cycles_q <= rtr_esc_cycles_q + 16'd1;
                end

                if (niu_req_out[n].valid && !niu_req_out_ready[n]) begin
                    if (req_out_stall_q != 16'hFFFF) req_out_stall_q <= req_out_stall_q + 16'd1;
                end else begin
                    req_out_stall_q <= 16'd0;
                end

                if (niu_snp_out[n].valid && !niu_snp_out_ready[n]) begin
                    if (snp_out_stall_q != 16'hFFFF) snp_out_stall_q <= snp_out_stall_q + 16'd1;
                end else begin
                    snp_out_stall_q <= 16'd0;
                end

                if (niu_rsp_out[n].valid && !niu_rsp_out_ready[n]) begin
                    if (rsp_out_stall_q != 16'hFFFF) rsp_out_stall_q <= rsp_out_stall_q + 16'd1;
                end else begin
                    rsp_out_stall_q <= 16'd0;
                end

                for (int p = 0; p < NOC_NUM_PORTS; ++p) begin
                    for (int v = 0; v < NUM_VCS; ++v) begin
                        logic sent_here;
                        logic ret_here;
                        sent_here = rtr_out_flit[n][p].valid && (int'(rtr_out_flit[n][p].hdr.vn) == v);
                        ret_here  = rtr_out_credit_ret[n][p][v];
                        case ({sent_here, ret_here})
                            2'b10:   port_vc_credits_q[p][v] <= port_vc_credits_q[p][v] - 8'sd1;
                            2'b01:   port_vc_credits_q[p][v] <= port_vc_credits_q[p][v] + 8'sd1;
                            default: port_vc_credits_q[p][v] <= port_vc_credits_q[p][v];
                        endcase
                    end
                end
            end
        end

        `UNUSED_VAR (niu_req_inflight_q)
        `UNUSED_VAR (niu_snp_inflight_q)
        `UNUSED_VAR (rtr_esc_cycles_q)

        always_ff @(posedge clk) begin
            if (!reset && prev_valid_q && !prev_reset_q) begin
                // No X on NIU ready / valid outputs
                assert (!$isunknown({
                    niu_req_ready[n], niu_req_out[n].valid,
                    niu_snp_ready[n], niu_snp_out[n].valid,
                    niu_rsp_ready[n], niu_rsp_out[n].valid
                })) else $error("VX_noc_sva_monitors[node %0d]: X/Z on NIU handshake signals", n);

                if (niu_req_in[n].valid) begin
                    assert (!$isunknown(niu_req_in[n]))
                        else $error("VX_noc_sva_monitors[node %0d]: X/Z on niu_req_in", n);
                end
                if (niu_snp_in[n].valid) begin
                    assert (!$isunknown(niu_snp_in[n]))
                        else $error("VX_noc_sva_monitors[node %0d]: X/Z on niu_snp_in", n);
                end
                if (niu_rsp_in[n].valid) begin
                    assert (!$isunknown(niu_rsp_in[n]))
                        else $error("VX_noc_sva_monitors[node %0d]: X/Z on niu_rsp_in", n);
                end

                if (niu_req_out[n].valid) begin
                    assert (!$isunknown(niu_req_out[n]))
                        else $error("VX_noc_sva_monitors[node %0d]: X/Z on niu_req_out payload", n);
                    assert (int'(niu_req_out[n].op) <= int'(COH_REQ_D2D_FWD))
                        else $error("VX_noc_sva_monitors[node %0d]: illegal ejected req op", n);
                end
                if (niu_snp_out[n].valid) begin
                    assert (!$isunknown(niu_snp_out[n]))
                        else $error("VX_noc_sva_monitors[node %0d]: X/Z on niu_snp_out payload", n);
                    assert (int'(niu_snp_out[n].snp_op) <= int'(COH_SNP_BACK_INV))
                        else $error("VX_noc_sva_monitors[node %0d]: illegal ejected snp op", n);
                end
                if (niu_rsp_out[n].valid) begin
                    assert (!$isunknown(niu_rsp_out[n]))
                        else $error("VX_noc_sva_monitors[node %0d]: X/Z on niu_rsp_out payload", n);
                    assert (int'(niu_rsp_out[n].rsp_op) <= int'(COH_RSP_ERR))
                        else $error("VX_noc_sva_monitors[node %0d]: illegal ejected rsp op", n);
                end

                // Valid-ready stability on ejected NIU outputs
                if (prev_req_out_q.valid && !prev_req_out_rdy_q) begin
                    assert (niu_req_out[n].valid && (niu_req_out[n] == prev_req_out_q))
                        else $error("VX_noc_sva_monitors[node %0d]: niu_req_out mutated under stall", n);
                end
                if (prev_snp_out_q.valid && !prev_snp_out_rdy_q) begin
                    assert (niu_snp_out[n].valid && (niu_snp_out[n] == prev_snp_out_q))
                        else $error("VX_noc_sva_monitors[node %0d]: niu_snp_out mutated under stall", n);
                end
                if (prev_rsp_out_q.valid && !prev_rsp_out_rdy_q) begin
                    assert (niu_rsp_out[n].valid && (niu_rsp_out[n] == prev_rsp_out_q))
                        else $error("VX_noc_sva_monitors[node %0d]: niu_rsp_out mutated under stall", n);
                end

                // Bounded stall guard
                if (MAX_STALL_CYC > 0) begin
                    assert (int'(req_out_stall_q) < MAX_STALL_CYC)
                        else $error("VX_noc_sva_monitors[node %0d]: niu_req_out stalled >= %0d", n, MAX_STALL_CYC);
                    assert (int'(snp_out_stall_q) < MAX_STALL_CYC)
                        else $error("VX_noc_sva_monitors[node %0d]: niu_snp_out stalled >= %0d", n, MAX_STALL_CYC);
                    assert (int'(rsp_out_stall_q) < MAX_STALL_CYC)
                        else $error("VX_noc_sva_monitors[node %0d]: niu_rsp_out stalled >= %0d", n, MAX_STALL_CYC);
                end

                // Valid flit integrity & coordinate bounds on router ingress/egress
                for (int p = 0; p < NOC_NUM_PORTS; ++p) begin
                    assert (!$isunknown(rtr_in_credit_ret[n][p]))
                        else $error("VX_noc_sva_monitors[node %0d, p %0d]: X/Z on in_credit_ret", n, p);
                    assert (!$isunknown(rtr_vc_busy[n][p]))
                        else $error("VX_noc_sva_monitors[node %0d, p %0d]: X/Z on vc_busy", n, p);
                    if (rtr_in_flit[n][p].valid) begin
                        assert (!$isunknown(rtr_in_flit[n][p]))
                            else $error("VX_noc_sva_monitors[node %0d, p %0d]: X/Z on rtr_in_flit", n, p);
                        assert (int'(rtr_in_flit[n][p].hdr.vn) < NUM_VCS)
                            else $error("VX_noc_sva_monitors[node %0d, p %0d]: invalid ingress VN", n, p);
                        assert ((int'(rtr_in_flit[n][p].hdr.dst.x) < MESH_X) &&
                                (int'(rtr_in_flit[n][p].hdr.dst.y) < MESH_Y))
                            else $error("VX_noc_sva_monitors[node %0d, p %0d]: dst coord OOB", n, p);
                    end
                    if (rtr_out_flit[n][p].valid) begin
                        assert (!$isunknown(rtr_out_flit[n][p]))
                            else $error("VX_noc_sva_monitors[node %0d, p %0d]: X/Z on rtr_out_flit", n, p);
                        assert (int'(rtr_out_flit[n][p].hdr.vn) < NUM_VCS)
                            else $error("VX_noc_sva_monitors[node %0d, p %0d]: invalid egress VN", n, p);
                        assert ((int'(rtr_out_flit[n][p].hdr.dst.x) < MESH_X) &&
                                (int'(rtr_out_flit[n][p].hdr.dst.y) < MESH_Y))
                            else $error("VX_noc_sva_monitors[node %0d, p %0d]: egress dst coord OOB", n, p);
                        if (rtr_out_flit[n][p].hdr.route_mode == ROUTE_MCAST_XY) begin
                            assert (rtr_out_flit[n][p].hdr.mcast_en)
                                else $error("VX_noc_sva_monitors[node %0d, p %0d]: ROUTE_MCAST_XY without mcast_en", n, p);
                        end
                    end
                end
            end
        end

`ifdef ASSERTIONS
        property p_niu_req_out_stable;
            @(posedge clk) disable iff (reset)
            (niu_req_out[n].valid && !niu_req_out_ready[n]) |=> (niu_req_out[n].valid && $stable(niu_req_out[n]));
        endproperty
        a_niu_req_out_stable: assert property (p_niu_req_out_stable)
            else $error("VX_noc_sva_monitors[node %0d]: SVA niu_req_out unstable", n);

        property p_niu_snp_out_stable;
            @(posedge clk) disable iff (reset)
            (niu_snp_out[n].valid && !niu_snp_out_ready[n]) |=> (niu_snp_out[n].valid && $stable(niu_snp_out[n]));
        endproperty
        a_niu_snp_out_stable: assert property (p_niu_snp_out_stable)
            else $error("VX_noc_sva_monitors[node %0d]: SVA niu_snp_out unstable", n);

        property p_niu_rsp_out_stable;
            @(posedge clk) disable iff (reset)
            (niu_rsp_out[n].valid && !niu_rsp_out_ready[n]) |=> (niu_rsp_out[n].valid && $stable(niu_rsp_out[n]));
        endproperty
        a_niu_rsp_out_stable: assert property (p_niu_rsp_out_stable)
            else $error("VX_noc_sva_monitors[node %0d]: SVA niu_rsp_out unstable", n);

        property p_niu_ctrl_known;
            @(posedge clk) disable iff (reset)
            !$isunknown({niu_req_ready[n], niu_snp_ready[n], niu_rsp_ready[n],
                         niu_req_out[n].valid, niu_snp_out[n].valid, niu_rsp_out[n].valid});
        endproperty
        a_niu_ctrl_known: assert property (p_niu_ctrl_known)
            else $error("VX_noc_sva_monitors[node %0d]: SVA X/Z on NIU ctrl", n);

        property p_no_ecc_ue_alert;
            @(posedge clk) disable iff (reset)
            !ecc_ue_alert || (perf_cnt_out.ecc_ue_count >= prev_perf_q.ecc_ue_count);
        endproperty
        a_no_ecc_ue_alert: assert property (p_no_ecc_ue_alert)
            else $error("VX_noc_sva_monitors[node %0d]: SVA ECC UE telemetry mismatch", n);
`endif

        for (genvar p = 0; p < NOC_NUM_PORTS; ++p) begin : g_port_cred
            for (genvar v = 0; v < NUM_VCS; ++v) begin : g_vc_cred
                logic is_boundary_port;
                assign is_boundary_port =
                    (p == int'(PORT_NORTH) && (n / MESH_X) == 0) ||
                    (p == int'(PORT_SOUTH) && (n / MESH_X) == (MESH_Y - 1)) ||
                    (p == int'(PORT_WEST)  && (n % MESH_X) == 0) ||
                    (p == int'(PORT_EAST)  && (n % MESH_X) == (MESH_X - 1));

                always_ff @(posedge clk) begin
                    if (!reset && prev_valid_q && !prev_reset_q) begin
                        if (!is_boundary_port) begin
                            assert (!port_vc_credits_q[p][v][7])
                                else $error("VX_noc_sva_monitors[n%0d,p%0d,v%0d]: credit underflow", n, p, v);
                            assert (port_vc_credits_q[p][v] <= 8'(VC_DEPTH))
                                else $error("VX_noc_sva_monitors[n%0d,p%0d,v%0d]: credit overflow", n, p, v);
                        end
                    end
                end

`ifdef ASSERTIONS
                property p_credit_bounds;
                    @(posedge clk) disable iff (reset)
                    (!is_boundary_port) |-> (!port_vc_credits_q[p][v][7] &&
                                             (port_vc_credits_q[p][v] <= 8'(VC_DEPTH)));
                endproperty
                a_credit_bounds: assert property (p_credit_bounds)
                    else $error("VX_noc_sva_monitors[n%0d,p%0d,v%0d]: SVA credit conservation violated", n, p, v);
`endif
            end
        end
    end

endmodule
