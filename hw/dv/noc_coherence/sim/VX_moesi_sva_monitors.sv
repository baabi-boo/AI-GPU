// SPDX-License-Identifier: Apache-2.0
module VX_moesi_sva_monitors
    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;
#(
    parameter int NUM_SLICES    = 4,
    parameter int MAX_STALL_CYC = 2048
) (
    input  logic                                   clk,
    input  logic                                   reset,
    // Cluster-level slice request, snoop, response, and backing memory ports
    input  l2_coh_req_t         [NUM_SLICES-1:0]   req_in,
    input  logic                [NUM_SLICES-1:0]   req_ready,
    input  l2_coh_rsp_t         [NUM_SLICES-1:0]   snp_rsp_in,
    input  logic                [NUM_SLICES-1:0]   snp_rsp_ready,
    input  l2_coh_snp_t         [NUM_SLICES-1:0]   snp_out,
    input  logic                [NUM_SLICES-1:0]   snp_out_ready,
    input  l2_coh_rsp_t         [NUM_SLICES-1:0]   rsp_out,
    input  logic                [NUM_SLICES-1:0]   rsp_out_ready,
    input  p2_backing_mem_req_t [NUM_SLICES-1:0]   mem_req_out,
    input  logic                [NUM_SLICES-1:0]   mem_req_ready,
    input  p2_backing_mem_rsp_t [NUM_SLICES-1:0]   mem_rsp_in,
    input  logic                [NUM_SLICES-1:0]   mem_rsp_ready,
    // Per-slice internal sharer tracker & directory commit observation
    input  logic                [NUM_SLICES-1:0]   dir_commit_valid,
    input  l2_dir_entry_t       [NUM_SLICES-1:0]   dir_commit_entry,
    input  logic                [NUM_SLICES-1:0]   sharer_inv_ok,
    // Aggregated ECC status and telemetry
    input  l2_ecc_status_t                         ecc_status_out,
    input  l2_perf_cnt_t                           perf_cnt_out
);
    function automatic int popcnt16(input logic [15:0] v);
        int c;
        c = 0;
        for (int i = 0; i < 16; ++i) begin
            if (v[i]) c = c + 1;
        end
        return c;
    endfunction

    function automatic logic dir_entry_swmr_legal(input l2_dir_entry_t e);
        int sh_cnt;
        logic owner_in_sharers;
        logic _unused_e;
        _unused_e = &{1'b0, e.line_tag, e.dirty_in_llc, e.sf_tracked, e.rrpv, e.poison};
        if (_unused_e) begin
            return 1'b0;
        end
        if (!e.valid || (e.state == DIR_ST_I) || (e.state == DIR_ST_POISON)) begin
            return 1'b1;
        end
        sh_cnt = popcnt16(e.sharer_vec);
        owner_in_sharers = (int'(e.owner_node) < L2_MAX_SHARERS) ? e.sharer_vec[e.owner_node[3:0]] : 1'b0;
        case (e.state)
            DIR_ST_M: return (sh_cnt <= 1) && ((sh_cnt == 0) || owner_in_sharers);
            DIR_ST_E: return (sh_cnt <= 1) && ((sh_cnt == 0) || owner_in_sharers);
            DIR_ST_O: return (sh_cnt >= 1) && owner_in_sharers;
            DIR_ST_S: return (sh_cnt >= 1);
            default:  return 1'b1;
        endcase
    endfunction

    function automatic logic rsp_op_is_legal(input coh_rsp_op_e op);
        return (op >= COH_RSP_DATA_S) && (op <= COH_RSP_ERR);
    endfunction

    function automatic logic snp_op_is_legal(input coh_snp_op_e op);
        return (op >= COH_SNP_SHARED) && (op <= COH_SNP_BACK_INV);
    endfunction

    logic           prev_valid_q;
    logic           prev_reset_q;
    l2_ecc_status_t prev_ecc_q;
    l2_perf_cnt_t   prev_perf_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            prev_valid_q <= 1'b0;
            prev_reset_q <= 1'b1;
            prev_ecc_q   <= '0;
            prev_perf_q  <= '0;
        end else begin
            prev_valid_q <= 1'b1;
            prev_reset_q <= reset;
            prev_ecc_q   <= ecc_status_out;
            prev_perf_q  <= perf_cnt_out;
        end
    end

    logic _unused_prev_ecc;
    assign _unused_prev_ecc = &{1'b0, prev_ecc_q.ce_detected, prev_ecc_q.ue_detected,
                                prev_ecc_q.last_syndrome, prev_ecc_q.last_set, prev_ecc_q.last_way};

    // Cluster-level telemetry monotonicity & X-freedom
    always_ff @(posedge clk) begin
        if (!reset && prev_valid_q && !prev_reset_q) begin
            assert (!$isunknown(ecc_status_out))
                else $error("VX_moesi_sva_monitors: X/Z on ecc_status_out");
            assert (!$isunknown(perf_cnt_out))
                else $error("VX_moesi_sva_monitors: X/Z on perf_cnt_out");
            assert (ecc_status_out.ce_total >= prev_ecc_q.ce_total)
                else $error("VX_moesi_sva_monitors: ce_total decreased");
            assert (ecc_status_out.ue_total >= prev_ecc_q.ue_total)
                else $error("VX_moesi_sva_monitors: ue_total decreased");
            assert (ecc_status_out.scrub_cycles >= prev_ecc_q.scrub_cycles)
                else $error("VX_moesi_sva_monitors: scrub_cycles decreased");
            assert (perf_cnt_out.req_count >= prev_perf_q.req_count)
                else $error("VX_moesi_sva_monitors: req_count decreased");
            assert (perf_cnt_out.hit_count >= prev_perf_q.hit_count)
                else $error("VX_moesi_sva_monitors: hit_count decreased");
            assert (perf_cnt_out.miss_count >= prev_perf_q.miss_count)
                else $error("VX_moesi_sva_monitors: miss_count decreased");
            assert (perf_cnt_out.snoop_sent >= prev_perf_q.snoop_sent)
                else $error("VX_moesi_sva_monitors: snoop_sent decreased");
            assert (perf_cnt_out.snoop_hits >= prev_perf_q.snoop_hits)
                else $error("VX_moesi_sva_monitors: snoop_hits decreased");
            assert (perf_cnt_out.wb_count >= prev_perf_q.wb_count)
                else $error("VX_moesi_sva_monitors: wb_count decreased");
            assert (perf_cnt_out.atomic_ops >= prev_perf_q.atomic_ops)
                else $error("VX_moesi_sva_monitors: atomic_ops decreased");
            assert (perf_cnt_out.tensor_red_ops >= prev_perf_q.tensor_red_ops)
                else $error("VX_moesi_sva_monitors: tensor_red_ops decreased");
            assert (perf_cnt_out.mshr_stalls >= prev_perf_q.mshr_stalls)
                else $error("VX_moesi_sva_monitors: mshr_stalls decreased");
            assert (perf_cnt_out.ecc_ce_count >= prev_perf_q.ecc_ce_count)
                else $error("VX_moesi_sva_monitors: ecc_ce_count decreased");
            assert (perf_cnt_out.ecc_ue_count >= prev_perf_q.ecc_ue_count)
                else $error("VX_moesi_sva_monitors: ecc_ue_count decreased");
        end
    end

    for (genvar s = 0; s < NUM_SLICES; ++s) begin : g_slice_sva
        l2_coh_snp_t         prev_snp_out_q;
        l2_coh_rsp_t         prev_rsp_out_q;
        p2_backing_mem_req_t prev_mem_req_q;
        logic                prev_snp_rdy_q;
        logic                prev_rsp_rdy_q;
        logic                prev_mem_rdy_q;
        logic [15:0]         snp_stall_cnt_q;
        logic [15:0]         rsp_stall_cnt_q;
        logic [15:0]         mem_stall_cnt_q;
        logic signed [15:0]  mem_fill_inflight_q;
        logic [15:0]         snp_inflight_q;
        logic [15:0]         wb_sent_cnt_q;

        logic mem_rd_fire_w;
        logic mem_wr_fire_w;
        logic mem_rsp_fire_w;
        assign mem_rd_fire_w  = mem_req_out[s].valid && !mem_req_out[s].is_write && mem_req_ready[s];
        assign mem_wr_fire_w  = mem_req_out[s].valid && mem_req_out[s].is_write && mem_req_ready[s];
        assign mem_rsp_fire_w = mem_rsp_in[s].valid && mem_rsp_ready[s];

        always_ff @(posedge clk) begin
            if (reset) begin
                prev_snp_out_q      <= '0;
                prev_rsp_out_q      <= '0;
                prev_mem_req_q      <= '0;
                prev_snp_rdy_q      <= 1'b0;
                prev_rsp_rdy_q      <= 1'b0;
                prev_mem_rdy_q      <= 1'b0;
                snp_stall_cnt_q     <= 16'd0;
                rsp_stall_cnt_q     <= 16'd0;
                mem_stall_cnt_q     <= 16'd0;
                mem_fill_inflight_q <= 16'sd0;
                snp_inflight_q      <= 16'd0;
                wb_sent_cnt_q       <= 16'd0;
            end else begin
                prev_snp_out_q <= snp_out[s];
                prev_rsp_out_q <= rsp_out[s];
                prev_mem_req_q <= mem_req_out[s];
                prev_snp_rdy_q <= snp_out_ready[s];
                prev_rsp_rdy_q <= rsp_out_ready[s];
                prev_mem_rdy_q <= mem_req_ready[s];

                if (snp_out[s].valid && snp_out_ready[s]) begin
                    snp_inflight_q <= snp_inflight_q + 16'd1;
                end
                if (mem_wr_fire_w) begin
                    wb_sent_cnt_q <= wb_sent_cnt_q + 16'd1;
                end

                if (snp_out[s].valid && !snp_out_ready[s]) begin
                    if (snp_stall_cnt_q != 16'hFFFF) snp_stall_cnt_q <= snp_stall_cnt_q + 16'd1;
                end else begin
                    snp_stall_cnt_q <= 16'd0;
                end

                if (rsp_out[s].valid && !rsp_out_ready[s]) begin
                    if (rsp_stall_cnt_q != 16'hFFFF) rsp_stall_cnt_q <= rsp_stall_cnt_q + 16'd1;
                end else begin
                    rsp_stall_cnt_q <= 16'd0;
                end

                if (mem_req_out[s].valid && !mem_req_ready[s]) begin
                    if (mem_stall_cnt_q != 16'hFFFF) mem_stall_cnt_q <= mem_stall_cnt_q + 16'd1;
                end else begin
                    mem_stall_cnt_q <= 16'd0;
                end

                case ({mem_rd_fire_w, mem_rsp_fire_w})
                    2'b10:   mem_fill_inflight_q <= mem_fill_inflight_q + 16'sd1;
                    2'b01:   mem_fill_inflight_q <= mem_fill_inflight_q - 16'sd1;
                    default: mem_fill_inflight_q <= mem_fill_inflight_q;
                endcase
            end
        end

        logic _unused_slice_cnts;
        assign _unused_slice_cnts = &{1'b0, snp_inflight_q, wb_sent_cnt_q};

        always_ff @(posedge clk) begin
            if (!reset && prev_valid_q && !prev_reset_q) begin
                // No X on slice control/data interfaces
                assert (!$isunknown({
                    req_ready[s], snp_rsp_ready[s],
                    snp_out[s].valid, rsp_out[s].valid,
                    mem_req_out[s].valid, mem_rsp_ready[s],
                    dir_commit_valid[s], sharer_inv_ok[s]
                })) else $error("VX_moesi_sva_monitors[slice %0d]: X/Z on slice control", s);

                if (req_in[s].valid) begin
                    assert (!$isunknown(req_in[s]))
                        else $error("VX_moesi_sva_monitors[slice %0d]: X/Z on req_in", s);
                end
                if (snp_rsp_in[s].valid) begin
                    assert (!$isunknown(snp_rsp_in[s]))
                        else $error("VX_moesi_sva_monitors[slice %0d]: X/Z on snp_rsp_in", s);
                end

                // Snoop & Response legality
                if (snp_out[s].valid) begin
                    assert (!$isunknown(snp_out[s]))
                        else $error("VX_moesi_sva_monitors[slice %0d]: X/Z on snp_out", s);
                    assert (snp_op_is_legal(snp_out[s].snp_op))
                        else $error("VX_moesi_sva_monitors[slice %0d]: illegal snp_op=%0d", s, snp_out[s].snp_op);
                    assert ((snp_out[s].tgt_mask != 16'd0) || (int'(snp_out[s].tgt_node) < L2_MAX_NODES))
                        else $error("VX_moesi_sva_monitors[slice %0d]: invalid snoop target", s);
                end

                if (rsp_out[s].valid) begin
                    assert (!$isunknown(rsp_out[s]))
                        else $error("VX_moesi_sva_monitors[slice %0d]: X/Z on rsp_out", s);
                    assert (rsp_op_is_legal(rsp_out[s].rsp_op))
                        else $error("VX_moesi_sva_monitors[slice %0d]: illegal rsp_op=%0d", s, rsp_out[s].rsp_op);
                    if (rsp_out[s].rsp_op == COH_RSP_DATA_M) begin
                        assert (rsp_out[s].grant_state == MOESI_M)
                            else $error("VX_moesi_sva_monitors[slice %0d]: DATA_M without MOESI_M grant", s);
                    end
                    if (rsp_out[s].rsp_op == COH_RSP_DATA_E) begin
                        assert (rsp_out[s].grant_state == MOESI_E)
                            else $error("VX_moesi_sva_monitors[slice %0d]: DATA_E without MOESI_E grant", s);
                    end
                    if (rsp_out[s].ecc_ue) begin
                        assert (rsp_out[s].poison)
                            else $error("VX_moesi_sva_monitors[slice %0d]: ecc_ue without poison", s);
                    end
                end

                if (mem_req_out[s].valid) begin
                    assert (!$isunknown(mem_req_out[s]))
                        else $error("VX_moesi_sva_monitors[slice %0d]: X/Z on mem_req_out", s);
                end

                // Directory SWMR & sharer tracker invariant check on every commit
                assert (sharer_inv_ok[s])
                    else $error("VX_moesi_sva_monitors[slice %0d]: sharer_inv_ok failed", s);

                if (dir_commit_valid[s]) begin
                    assert (!$isunknown(dir_commit_entry[s]))
                        else $error("VX_moesi_sva_monitors[slice %0d]: X/Z on dir_commit_entry", s);
                    assert (dir_entry_swmr_legal(dir_commit_entry[s]))
                        else $error("VX_moesi_sva_monitors[slice %0d]: SWMR directory violation state=%0d sharers=0x%04x owner=%0d",
                                    s, dir_commit_entry[s].state, dir_commit_entry[s].sharer_vec, dir_commit_entry[s].owner_node);
                end

                // Handshake stability across backpressure
                if (prev_snp_out_q.valid && !prev_snp_rdy_q) begin
                    assert (snp_out[s].valid && (snp_out[s] == prev_snp_out_q))
                        else $error("VX_moesi_sva_monitors[slice %0d]: snp_out mutated under stall", s);
                end
                if (prev_rsp_out_q.valid && !prev_rsp_rdy_q) begin
                    assert (rsp_out[s].valid && (rsp_out[s] == prev_rsp_out_q))
                        else $error("VX_moesi_sva_monitors[slice %0d]: rsp_out mutated under stall", s);
                end
                if (prev_mem_req_q.valid && !prev_mem_rdy_q) begin
                    assert (mem_req_out[s].valid && (mem_req_out[s] == prev_mem_req_q))
                        else $error("VX_moesi_sva_monitors[slice %0d]: mem_req_out mutated under stall", s);
                end

                // Backing memory fill balance (never unexpected response without request)
                assert (mem_fill_inflight_q >= 16'sd0)
                    else $error("VX_moesi_sva_monitors[slice %0d]: unexpected backing memory response", s);
                assert (mem_fill_inflight_q <= 16'sd16)
                    else $error("VX_moesi_sva_monitors[slice %0d]: backing memory inflight overflow", s);

                if (MAX_STALL_CYC > 0) begin
                    assert (int'(snp_stall_cnt_q) < MAX_STALL_CYC)
                        else $error("VX_moesi_sva_monitors[slice %0d]: snp_out stalled >= %0d", s, MAX_STALL_CYC);
                    assert (int'(rsp_stall_cnt_q) < MAX_STALL_CYC)
                        else $error("VX_moesi_sva_monitors[slice %0d]: rsp_out stalled >= %0d", s, MAX_STALL_CYC);
                    assert (int'(mem_stall_cnt_q) < MAX_STALL_CYC)
                        else $error("VX_moesi_sva_monitors[slice %0d]: mem_req_out stalled >= %0d", s, MAX_STALL_CYC);
                end
            end
        end

`ifdef ASSERTIONS
        property p_snp_out_stable;
            @(posedge clk) disable iff (reset)
            (snp_out[s].valid && !snp_out_ready[s]) |=> (snp_out[s].valid && $stable(snp_out[s]));
        endproperty
        a_snp_out_stable: assert property (p_snp_out_stable)
            else $error("VX_moesi_sva_monitors[slice %0d]: SVA snp_out unstable", s);

        property p_rsp_out_stable;
            @(posedge clk) disable iff (reset)
            (rsp_out[s].valid && !rsp_out_ready[s]) |=> (rsp_out[s].valid && $stable(rsp_out[s]));
        endproperty
        a_rsp_out_stable: assert property (p_rsp_out_stable)
            else $error("VX_moesi_sva_monitors[slice %0d]: SVA rsp_out unstable", s);

        property p_mem_req_stable;
            @(posedge clk) disable iff (reset)
            (mem_req_out[s].valid && !mem_req_ready[s]) |=> (mem_req_out[s].valid && $stable(mem_req_out[s]));
        endproperty
        a_mem_req_stable: assert property (p_mem_req_stable)
            else $error("VX_moesi_sva_monitors[slice %0d]: SVA mem_req_out unstable", s);

        property p_dir_commit_swmr;
            @(posedge clk) disable iff (reset)
            dir_commit_valid[s] |-> dir_entry_swmr_legal(dir_commit_entry[s]);
        endproperty
        a_dir_commit_swmr: assert property (p_dir_commit_swmr)
            else $error("VX_moesi_sva_monitors[slice %0d]: SVA SWMR commit violation", s);

        property p_rsp_grant_m_legal;
            @(posedge clk) disable iff (reset)
            (rsp_out[s].valid && (rsp_out[s].rsp_op == COH_RSP_DATA_M)) |-> (rsp_out[s].grant_state == MOESI_M);
        endproperty
        a_rsp_grant_m_legal: assert property (p_rsp_grant_m_legal)
            else $error("VX_moesi_sva_monitors[slice %0d]: SVA DATA_M grant_state mismatch", s);

        property p_rsp_grant_e_legal;
            @(posedge clk) disable iff (reset)
            (rsp_out[s].valid && (rsp_out[s].rsp_op == COH_RSP_DATA_E)) |-> (rsp_out[s].grant_state == MOESI_E);
        endproperty
        a_rsp_grant_e_legal: assert property (p_rsp_grant_e_legal)
            else $error("VX_moesi_sva_monitors[slice %0d]: SVA DATA_E grant_state mismatch", s);

        property p_sharer_inv_holds;
            @(posedge clk) disable iff (reset)
            sharer_inv_ok[s];
        endproperty
        a_sharer_inv_holds: assert property (p_sharer_inv_holds)
            else $error("VX_moesi_sva_monitors[slice %0d]: SVA sharer invariant failed", s);
`endif
    end

endmodule
