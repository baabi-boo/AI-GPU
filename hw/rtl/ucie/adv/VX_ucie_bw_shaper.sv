// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_bw_shaper #(
    parameter int NUM_VCS     = VX_ucie_pkg::UCIE_CREDIT_VCS,
    parameter int CREDIT_INIT = VX_ucie_pkg::UCIE_CREDIT_INIT,
    parameter int CNT_W       = VX_ucie_pkg::UCIE_CREDIT_CNT_W
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    link_up,
    // Per-VC outgoing slot requests & payload metadata
    input  logic [NUM_VCS-1:0]                      vc_req_valid,
    input  VX_ucie_pkg::ucie_fdi_flit_t [NUM_VCS-1:0] vc_req_flit,
    output logic [NUM_VCS-1:0]                      vc_req_ready,
    // Shared physical credit pool per VC (from VX_ucie_credit_mgr)
    input  logic [NUM_VCS-1:0][CNT_W-1:0]           phys_credits_avail,
    // Runtime DRR weights and headroom configuration
    input  logic [NUM_VCS-1:0][7:0]                 vc_quantum,
    input  logic [3:0]                              coh_headroom_reserve,
    input  logic [7:0]                              starve_limit_cycles,
    // Shaped arbitrated output flit & grant vector
    output logic                                    out_valid,
    input  logic                                    out_ready,
    output VX_ucie_pkg::ucie_fdi_flit_t             out_flit,
    output logic [NUM_VCS-1:0]                      vc_grant_vec,
    output logic [$clog2(NUM_VCS)-1:0]              vc_grant_id,
    // Virtual credit headroom & telemetry
    output logic [NUM_VCS-1:0][CNT_W-1:0]           virt_credits_avail,
    output logic [NUM_VCS-1:0][31:0]                vc_grant_cnt_out,
    output logic [NUM_VCS-1:0][31:0]                vc_throttle_cnt_out,
    output logic                                    headroom_active_out,
    output logic                                    starvation_mitigated_out
);
    import VX_ucie_pkg::*;

    `STATIC_ASSERT(NUM_VCS == 4, ("VX_ucie_bw_shaper requires 4 VCs: REQ/SNP/RSP/DAT"))

    // VC indices align with VX_noc_pkg::noc_vn_e:
    //   VC 0 = REQ, VC 1 = SNP, VC 2 = RSP, VC 3 = DAT
    localparam int VC_REQ = 0;
    localparam int VC_SNP = 1;
    localparam int VC_RSP = 2;
    localparam int VC_DAT = 3;
    localparam int VC_W   = $clog2(NUM_VCS);

    localparam logic [7:0] DEF_QUANTUM_REQ = 8'd4;
    localparam logic [7:0] DEF_QUANTUM_SNP = 8'd6;
    localparam logic [7:0] DEF_QUANTUM_RSP = 8'd8;
    localparam logic [7:0] DEF_QUANTUM_DAT = 8'd4;

    logic [NUM_VCS-1:0][7:0]  eff_quantum_w;
    logic [NUM_VCS-1:0][9:0]  deficit_q;
    logic [NUM_VCS-1:0][7:0]  wait_age_q;
    logic [VC_W-1:0]          rr_ptr_q;
    logic [NUM_VCS-1:0][31:0] grant_cnt_q;
    logic [NUM_VCS-1:0][31:0] throttle_cnt_q;
    logic                     headroom_active_q;
    logic                     starve_mit_q;

    // Normalize quantum configuration with safe non-zero defaults
    always_comb begin
        eff_quantum_w[VC_REQ] = (vc_quantum[VC_REQ] != 8'd0) ? vc_quantum[VC_REQ] : DEF_QUANTUM_REQ;
        eff_quantum_w[VC_SNP] = (vc_quantum[VC_SNP] != 8'd0) ? vc_quantum[VC_SNP] : DEF_QUANTUM_SNP;
        eff_quantum_w[VC_RSP] = (vc_quantum[VC_RSP] != 8'd0) ? vc_quantum[VC_RSP] : DEF_QUANTUM_RSP;
        eff_quantum_w[VC_DAT] = (vc_quantum[VC_DAT] != 8'd0) ? vc_quantum[VC_DAT] : DEF_QUANTUM_DAT;
    end

    // Compute virtualized credits per VC:
    // DAT is throttled whenever total headroom for SNP+RSP falls below coh_headroom_reserve,
    // when SNP/RSP has pending traffic and DAT would encroach on reserved headroom,
    // or when DAT has exhausted its token-bucket burst allowance under coherence pressure.
    logic [CNT_W:0]     snp_rsp_cred_sum_w;
    logic               coh_pressure_w;
    logic               dat_headroom_throttle_w;
    logic [NUM_VCS-1:0] vc_eligible_w;
    logic [NUM_VCS-1:0] vc_has_deficit_w;
    logic [NUM_VCS-1:0] vc_starving_w;
    logic [7:0]         eff_starve_limit_w;
    logic [CNT_W-1:0]   dyn_reserve_w;
    logic [NUM_VCS-1:0][7:0] token_bucket_q;
    logic [NUM_VCS-1:0][7:0] max_wait_age_q;
    logic [3:0]              token_tick_q;
    logic                    burst_budget_ok_w;
    logic [NUM_VCS-1:0]      vc_slot_type_ok_w;
    logic [31:0]             fairness_epoch_cnt_q;
    logic [NUM_VCS-1:0]      epoch_served_mask_q;
    logic [NUM_VCS-1:0][31:0] vc_burst_throttle_cnt_q;
    logic [NUM_VCS-1:0][7:0]  vc_win_grant_cnt_q;
    logic [NUM_VCS-1:0][7:0]  vc_last_epoch_grants_q;
    logic [5:0]               bw_epoch_tick_q;
    logic                     pre_starve_boost_w;

    assign eff_starve_limit_w = (starve_limit_cycles != 8'd0) ? starve_limit_cycles : 8'd16;
    assign snp_rsp_cred_sum_w = {1'b0, phys_credits_avail[VC_SNP]} + {1'b0, phys_credits_avail[VC_RSP]};
    assign coh_pressure_w     = vc_req_valid[VC_SNP] || vc_req_valid[VC_RSP];
    assign burst_budget_ok_w  = !coh_pressure_w || (token_bucket_q[VC_DAT] > 8'd0);
    assign pre_starve_boost_w = (vc_req_valid[VC_RSP] && (wait_age_q[VC_RSP] >= (eff_starve_limit_w >> 1))) ||
                                (vc_req_valid[VC_SNP] && (wait_age_q[VC_SNP] >= (eff_starve_limit_w >> 1)));

    // Validate incoming FDI flit slot_type matches its assigned coherent VC channel
    always_comb begin
        vc_slot_type_ok_w[VC_REQ] = !vc_req_valid[VC_REQ] || (vc_req_flit[VC_REQ].slot_type == UCIE_SLOT_COH_REQ);
        vc_slot_type_ok_w[VC_SNP] = !vc_req_valid[VC_SNP] || (vc_req_flit[VC_SNP].slot_type == UCIE_SLOT_COH_SNP);
        vc_slot_type_ok_w[VC_RSP] = !vc_req_valid[VC_RSP] || (vc_req_flit[VC_RSP].slot_type == UCIE_SLOT_COH_RSP);
        vc_slot_type_ok_w[VC_DAT] = !vc_req_valid[VC_DAT] || (vc_req_flit[VC_DAT].slot_type == UCIE_SLOT_COH_DAT);
    end

    always_comb begin
        logic [CNT_W-1:0] res_v;
        logic [CNT_W-1:0] extra_res;
        res_v = (CNT_W'(coh_headroom_reserve) >= CNT_W'(CREDIT_INIT)) ?
                CNT_W'(CREDIT_INIT - 1) : CNT_W'(coh_headroom_reserve);
        // Add extra guard when both SNP and RSP are simultaneously active or pre-starve triggers
        extra_res = res_v;
        if (vc_req_valid[VC_SNP] && vc_req_valid[VC_RSP] && (extra_res < CNT_W'(CREDIT_INIT - 1))) begin
            extra_res = extra_res + CNT_W'(1);
        end
        if (pre_starve_boost_w && (extra_res < CNT_W'(CREDIT_INIT - 1))) begin
            extra_res = extra_res + CNT_W'(1);
        end
        dyn_reserve_w = extra_res;

        for (int v = 0; v < NUM_VCS; ++v) begin
            virt_credits_avail[v] = phys_credits_avail[v];
        end

        // Apply virtualized headroom reservation against bulk DAT traffic
        if (phys_credits_avail[VC_DAT] > dyn_reserve_w) begin
            virt_credits_avail[VC_DAT] = phys_credits_avail[VC_DAT] - dyn_reserve_w;
        end else begin
            virt_credits_avail[VC_DAT] = {CNT_W{1'b0}};
        end

        dat_headroom_throttle_w = (virt_credits_avail[VC_DAT] == {CNT_W{1'b0}}) ||
                                  (coh_pressure_w && (snp_rsp_cred_sum_w <= {1'b0, dyn_reserve_w})) ||
                                  !burst_budget_ok_w;

        for (int v = 0; v < NUM_VCS; ++v) begin
            vc_has_deficit_w[v] = (deficit_q[v] != 10'd0);
            vc_starving_w[v]    = vc_req_valid[v] && (phys_credits_avail[v] != {CNT_W{1'b0}}) &&
                                  (wait_age_q[v] >= eff_starve_limit_w);
            if (v == VC_DAT) begin
                vc_eligible_w[v] = link_up && vc_req_valid[v] &&
                                   (phys_credits_avail[v] != {CNT_W{1'b0}}) &&
                                   !dat_headroom_throttle_w;
            end else begin
                vc_eligible_w[v] = link_up && vc_req_valid[v] &&
                                   (phys_credits_avail[v] != {CNT_W{1'b0}});
            end
        end
    end

    // Hierarchical priority + DRR selection:
    // 1. Starvation-mitigation override (oldest starving VC with physical credit, RSP/SNP prioritized)
    // 2. Coherence-critical RSP / SNP priority when headroom pressure is active
    // 3. Deficit round-robin among eligible VCs with positive deficit
    // 4. Fallback round-robin refill across any eligible VC so work-conservation holds
    logic               sel_valid_w;
    logic [VC_W-1:0]    sel_vc_w;
    logic               need_refill_w;
    logic               used_starve_ovr_w;
    logic               work_conserving_ok_w;

    // Work conservation invariant: whenever any non-DAT VC is valid with physical credits and link_up,
    // or DAT is eligible, the arbiter must assert out_valid.
    assign work_conserving_ok_w = !(|vc_eligible_w) || sel_valid_w;
    `RUNTIME_ASSERT(work_conserving_ok_w, ("BW shaper violated work conservation"))

    always_comb begin
        logic found;
        logic [VC_W-1:0] cand;

        sel_valid_w       = 1'b0;
        sel_vc_w          = rr_ptr_q;
        need_refill_w     = 1'b0;
        used_starve_ovr_w = 1'b0;
        found             = 1'b0;
        cand              = rr_ptr_q;

        // Tier 1: Anti-starvation age guard (check RSP, SNP, REQ, DAT order rotated by rr_ptr)
        if (|vc_starving_w) begin
            if (vc_starving_w[VC_RSP]) begin
                sel_valid_w       = 1'b1;
                sel_vc_w          = VC_W'(VC_RSP);
                used_starve_ovr_w = 1'b1;
                found             = 1'b1;
            end else if (vc_starving_w[VC_SNP]) begin
                sel_valid_w       = 1'b1;
                sel_vc_w          = VC_W'(VC_SNP);
                used_starve_ovr_w = 1'b1;
                found             = 1'b1;
            end else begin
                for (int off = 0; off < NUM_VCS; ++off) begin
                    cand = VC_W'((int'(rr_ptr_q) + off) % NUM_VCS);
                    if (!found && vc_starving_w[cand]) begin
                        sel_valid_w       = 1'b1;
                        sel_vc_w          = cand;
                        used_starve_ovr_w = 1'b1;
                        found             = 1'b1;
                    end
                end
            end
        end

        // Tier 2: Guaranteed coherence response/snoop headroom priority
        if (!found && (vc_eligible_w[VC_RSP] || vc_eligible_w[VC_SNP]) &&
            (vc_has_deficit_w[VC_RSP] || vc_has_deficit_w[VC_SNP])) begin
            if (vc_eligible_w[VC_RSP] && vc_has_deficit_w[VC_RSP]) begin
                sel_valid_w = 1'b1;
                sel_vc_w    = VC_W'(VC_RSP);
                found       = 1'b1;
            end else if (vc_eligible_w[VC_SNP] && vc_has_deficit_w[VC_SNP]) begin
                sel_valid_w = 1'b1;
                sel_vc_w    = VC_W'(VC_SNP);
                found       = 1'b1;
            end
        end

        // Tier 3: Standard DRR scan from rr_ptr_q over VCs with remaining deficit
        if (!found) begin
            for (int off = 0; off < NUM_VCS; ++off) begin
                cand = VC_W'((int'(rr_ptr_q) + off) % NUM_VCS);
                if (!found && vc_eligible_w[cand] && vc_has_deficit_w[cand]) begin
                    sel_valid_w = 1'b1;
                    sel_vc_w    = cand;
                    found       = 1'b1;
                end
            end
        end

        // Tier 4: Work-conserving refill & fallback if all eligible VCs exhausted deficit
        if (!found && (|vc_eligible_w)) begin
            need_refill_w = 1'b1;
            for (int off = 0; off < NUM_VCS; ++off) begin
                cand = VC_W'((int'(rr_ptr_q) + off) % NUM_VCS);
                if (!found && vc_eligible_w[cand]) begin
                    sel_valid_w = 1'b1;
                    sel_vc_w    = cand;
                    found       = 1'b1;
                end
            end
        end
    end

    // Drive handshake & outputs
    logic fire_w;
    assign out_valid  = sel_valid_w;
    assign out_flit   = vc_req_flit[sel_vc_w];
    assign vc_grant_id = sel_vc_w;
    assign fire_w     = out_valid && out_ready;

    always_comb begin
        vc_req_ready = '0;
        vc_grant_vec = '0;
        if (sel_valid_w) begin
            vc_grant_vec[sel_vc_w] = 1'b1;
            if (out_ready) begin
                vc_req_ready[sel_vc_w] = 1'b1;
            end
        end
    end

    // Update DRR deficits, token-bucket burst budgets, anti-starvation wait timers, and telemetry
    always_ff @(posedge clk) begin
        if (reset) begin
            deficit_q[VC_REQ] <= {2'b00, DEF_QUANTUM_REQ};
            deficit_q[VC_SNP] <= {2'b00, DEF_QUANTUM_SNP};
            deficit_q[VC_RSP] <= {2'b00, DEF_QUANTUM_RSP};
            deficit_q[VC_DAT] <= {2'b00, DEF_QUANTUM_DAT};
            for (int v = 0; v < NUM_VCS; ++v) begin
                wait_age_q[v]              <= 8'd0;
                max_wait_age_q[v]          <= 8'd0;
                grant_cnt_q[v]             <= 32'd0;
                throttle_cnt_q[v]          <= 32'd0;
                vc_burst_throttle_cnt_q[v] <= 32'd0;
                token_bucket_q[v]          <= 8'd8;
                vc_win_grant_cnt_q[v]      <= 8'd0;
                vc_last_epoch_grants_q[v]  <= 8'd0;
            end
            bw_epoch_tick_q      <= 6'd0;
            token_tick_q         <= 4'd0;
            rr_ptr_q             <= VC_W'(0);
            headroom_active_q    <= 1'b0;
            starve_mit_q         <= 1'b0;
            fairness_epoch_cnt_q <= 32'd0;
            epoch_served_mask_q  <= 4'b0000;
        end else begin
            headroom_active_q <= (dat_headroom_throttle_w || !burst_budget_ok_w) && vc_req_valid[VC_DAT];
            starve_mit_q      <= fire_w && used_starve_ovr_w;
            token_tick_q      <= token_tick_q + 4'd1;

            if (bw_epoch_tick_q == 6'd63) begin
                bw_epoch_tick_q <= 6'd0;
                for (int v = 0; v < NUM_VCS; ++v) begin
                    vc_last_epoch_grants_q[v] <= vc_win_grant_cnt_q[v] +
                                                 ((fire_w && (sel_vc_w == VC_W'(v))) ? 8'd1 : 8'd0);
                    vc_win_grant_cnt_q[v]     <= 8'd0;
                end
            end else begin
                bw_epoch_tick_q <= bw_epoch_tick_q + 6'd1;
                if (fire_w && (vc_win_grant_cnt_q[sel_vc_w] != 8'hFF)) begin
                    vc_win_grant_cnt_q[sel_vc_w] <= vc_win_grant_cnt_q[sel_vc_w] + 8'd1;
                end
            end

            if (fire_w) begin
                logic [NUM_VCS-1:0] next_ep_mask;
                next_ep_mask = epoch_served_mask_q | (4'b0001 << sel_vc_w);
                if (&next_ep_mask) begin
                    fairness_epoch_cnt_q <= fairness_epoch_cnt_q + 32'd1;
                    epoch_served_mask_q  <= 4'b0000;
                end else begin
                    epoch_served_mask_q <= next_ep_mask;
                end
            end

            // Track throttling events for DAT when blocked by headroom guard or burst cap
            if (vc_req_valid[VC_DAT] && !vc_eligible_w[VC_DAT] && dat_headroom_throttle_w) begin
                throttle_cnt_q[VC_DAT] <= throttle_cnt_q[VC_DAT] + 32'd1;
                if (!burst_budget_ok_w) begin
                    vc_burst_throttle_cnt_q[VC_DAT] <= vc_burst_throttle_cnt_q[VC_DAT] + 32'd1;
                end
            end
            for (int v = 0; v < NUM_VCS; ++v) begin
                if ((v != VC_DAT) && vc_req_valid[v] && (phys_credits_avail[v] == {CNT_W{1'b0}})) begin
                    throttle_cnt_q[v] <= throttle_cnt_q[v] + 32'd1;
                end
            end

            // Wait-age trackers & high-watermark telemetry for anti-starvation
            for (int v = 0; v < NUM_VCS; ++v) begin
                if (fire_w && (sel_vc_w == VC_W'(v))) begin
                    if (wait_age_q[v] > max_wait_age_q[v]) begin
                        max_wait_age_q[v] <= wait_age_q[v];
                    end
                    wait_age_q[v] <= 8'd0;
                end else if (vc_req_valid[v] && (phys_credits_avail[v] != {CNT_W{1'b0}})) begin
                    if (wait_age_q[v] != 8'hFF) begin
                        wait_age_q[v] <= wait_age_q[v] + 8'd1;
                    end
                end else begin
                    wait_age_q[v] <= 8'd0;
                end
            end

            // Periodic token-bucket replenishment and grant consumption
            for (int v = 0; v < NUM_VCS; ++v) begin
                logic       tok_add;
                logic       tok_sub;
                logic [8:0] tok_next;
                tok_add  = (token_tick_q == 4'hF) && (token_bucket_q[v] < 8'd16);
                tok_sub  = fire_w && (sel_vc_w == VC_W'(v)) && (token_bucket_q[v] > 8'd0);
                tok_next = {1'b0, token_bucket_q[v]} + {8'd0, tok_add} - {8'd0, tok_sub};
                token_bucket_q[v] <= (tok_next > 9'd16) ? 8'd16 : tok_next[7:0];
            end

            // Deficit refill and consumption
            if (fire_w) begin
                grant_cnt_q[sel_vc_w] <= grant_cnt_q[sel_vc_w] + 32'd1;
                rr_ptr_q              <= VC_W'((int'(sel_vc_w) + 1) % NUM_VCS);

                for (int v = 0; v < NUM_VCS; ++v) begin
                    logic [9:0] base_def;
                    logic [9:0] refilled;
                    base_def = deficit_q[v];
                    if (need_refill_w && vc_req_valid[v]) begin
                        refilled = base_def + {2'b00, eff_quantum_w[v]};
                        if (refilled > 10'd255) begin
                            refilled = 10'd255;
                        end
                    end else begin
                        refilled = base_def;
                    end

                    if (VC_W'(v) == sel_vc_w) begin
                        if (refilled > 10'd0) begin
                            deficit_q[v] <= refilled - 10'd1;
                        end else begin
                            deficit_q[v] <= 10'd0;
                        end
                    end else if (!vc_req_valid[v]) begin
                        // Idle VCs hold up to one quantum so they cannot hoard infinite credit
                        deficit_q[v] <= {2'b00, eff_quantum_w[v]};
                    end else begin
                        deficit_q[v] <= refilled;
                    end
                end
            end else if (!(|vc_eligible_w)) begin
                // Reset deficits cleanly when all eligible queues are idle
                for (int v = 0; v < NUM_VCS; ++v) begin
                    if (!vc_req_valid[v]) begin
                        deficit_q[v] <= {2'b00, eff_quantum_w[v]};
                    end
                end
            end
        end
    end

    assign vc_grant_cnt_out         = grant_cnt_q;
    assign vc_throttle_cnt_out      = throttle_cnt_q;
    assign headroom_active_out      = headroom_active_q;
    assign starvation_mitigated_out = starve_mit_q;

    `UNUSED_VAR (max_wait_age_q)
    `UNUSED_VAR (vc_slot_type_ok_w)
    `UNUSED_VAR (fairness_epoch_cnt_q)
    `UNUSED_VAR (vc_burst_throttle_cnt_q)
    `UNUSED_VAR (work_conserving_ok_w)
    `UNUSED_VAR (vc_last_epoch_grants_q)

endmodule
