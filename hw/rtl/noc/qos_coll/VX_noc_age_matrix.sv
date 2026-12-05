// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Exact NxN Upper-Triangular Age-Matrix Oldest-First Fair Arbiter:
// - Maintains an exact upper-triangular pairwise precedence matrix M[i][j] (i < j)
//   for all NUM_REQS virtual channels / ports. M[i][j] = 1 indicates requestor i
//   arrived strictly older than requestor j; M[j][i] = ~M[i][j] is reconstructed
//   combinatorially for zero-duplication storage.
// - Tracks per-requestor waiting age counters and enforces starvation-threshold
//   escalation so any requestor reaching age_escalate_thresh receives priority
//   escalation while preserving exact oldest-first tie-breaking.
// - Supports optional external request arrival strobes and grant ack handshaking,
//   with formal/simulation mutual-exclusion one-hot grant assertions.
module VX_noc_age_matrix #(
    parameter int NUM_REQS = 20, // e.g. 5 ports * 4/5 VCs or mesh node streams
    parameter int IDX_W    = (NUM_REQS > 1) ? $clog2(NUM_REQS) : 1
) (
    input  logic                        clk,
    input  logic                        reset,
    input  logic [11:0]                 age_escalate_thresh,
    input  logic [7:0]                  hog_damp_limit,
    input  logic                        strict_oldest_mode,

    // Active requests, per-requestor priority weights, and grant handshake
    input  logic [NUM_REQS-1:0]         reqs,
    input  logic [NUM_REQS-1:0]         req_boost,
    input  logic [NUM_REQS-1:0][1:0]    req_weight,
    input  logic                        grant_ack,

    // Strictly one-hot oldest-first grant outputs
    output logic                        grant_valid,
    output logic [NUM_REQS-1:0]         age_grant_out,
    output logic [IDX_W-1:0]            grant_idx_out,
    output logic                        grant_escalated_out,
    output logic [NUM_REQS-1:0]         starving_mask_out,
    output logic [11:0]                 max_wait_age_out,
    output logic [3:0][31:0]            wait_hist_buckets_out,
    output logic [31:0]                 grants_total_out,
    output logic [31:0]                 escalations_total_out,
    output logic [31:0]                 max_starve_streak_out,
    output logic [11:0]                 fairness_spread_out,
    output logic [31:0]                 hog_preemptions_out,
    output logic [NUM_REQS-1:0][15:0]   per_req_grants_out
);
    `STATIC_ASSERT(NUM_REQS >= 2 && NUM_REQS <= 32, ("NUM_REQS must be in 2..32"))

    // -------------------------------------------------------------------------
    // Upper-Triangular Age Precedence Matrix (age_ut_r[i][j] for i < j)
    // and Per-Requestor Wait Age, Grant Count & Fairness Spread Counters
    // -------------------------------------------------------------------------
    logic [NUM_REQS-1:0][NUM_REQS-1:0] age_ut_r;
    logic [NUM_REQS-1:0][11:0]         wait_age_r;
    logic [NUM_REQS-1:0]               reqs_prev_r;
    logic [NUM_REQS-1:0][11:0]         peak_wait_r;
    logic [NUM_REQS-1:0][15:0]         per_req_grants_r;
    logic [NUM_REQS-1:0][7:0]          consec_grants_r;
    logic [31:0]                       grants_cnt_r;
    logic [31:0]                       escalate_cnt_r;
    logic [31:0]                       starve_streak_r;
    logic [31:0]                       max_starve_streak_r;
    logic [31:0]                       hog_preempt_cnt_r;
    logic [3:0][31:0]                  wait_hist_r;
    logic [11:0]                       fair_spread_r;

    // Reconstructed full NxN age comparison matrix & candidate priority masks
    logic [NUM_REQS-1:0][NUM_REQS-1:0] full_older;
    logic [NUM_REQS-1:0]               req_starving;
    logic [NUM_REQS-1:0]               req_warn;
    logic [NUM_REQS-1:0]               req_hog_damped;
    logic [NUM_REQS-1:0]               eff_pool;
    logic [NUM_REQS-1:0]               tier_pool;
    logic [NUM_REQS-1:0]               cand_oldest;
    logic [NUM_REQS-1:0]               comb_grant_onehot;
    logic                              comb_grant_valid;
    logic [IDX_W-1:0]                  comb_grant_idx;
    logic                              comb_escalated;
    logic                              comb_hog_preempted;
    logic [11:0]                       comb_max_age;
    logic [11:0]                       comb_min_active_age;
    logic [11:0]                       eff_thresh;
    logic [11:0]                       warn_thresh;
    logic [7:0]                        eff_hog_limit;
    logic [1:0]                        highest_active_weight;

    // Helper: classify wait age into 4 latency histogram bins
    function automatic logic [1:0] age_to_hist_bin(
        input logic [11:0] age_val,
        input logic [11:0] esc_th
    );
        logic [11:0] q1;
        logic [11:0] q2;
        q1 = (esc_th >> 2);
        q2 = (esc_th >> 1);
        if (age_val < q1) begin
            return 2'd0;
        end else if (age_val < q2) begin
            return 2'd1;
        end else if (age_val < esc_th) begin
            return 2'd2;
        end else begin
            return 2'd3;
        end
    endfunction

    always_comb begin
        eff_thresh    = (age_escalate_thresh != 12'd0) ? age_escalate_thresh : 12'd64;
        warn_thresh   = (eff_thresh > 12'd4) ? (eff_thresh - (eff_thresh >> 2)) : eff_thresh;
        eff_hog_limit = (hog_damp_limit != 8'd0) ? hog_damp_limit : 8'd8;
        tier_pool     = '0;

        // Reconstruct full antisymmetric relation from upper triangle (i < j)
        full_older = '0;
        for (int i = 0; i < NUM_REQS; ++i) begin
            for (int j = i + 1; j < NUM_REQS; ++j) begin
                full_older[i][j] = age_ut_r[i][j];
                full_older[j][i] = ~age_ut_r[i][j];
            end
        end

        // Identify starving/warning/hogging requestors, age spread, and max active weight
        comb_max_age          = 12'd0;
        comb_min_active_age   = 12'hFFF;
        highest_active_weight = 2'd0;
        for (int i = 0; i < NUM_REQS; ++i) begin
            req_starving[i]   = reqs[i] && (wait_age_r[i] >= eff_thresh);
            req_warn[i]       = reqs[i] && (wait_age_r[i] >= warn_thresh);
            req_hog_damped[i] = reqs[i] && (consec_grants_r[i] >= eff_hog_limit);
            if (reqs[i] && (wait_age_r[i] > comb_max_age)) begin
                comb_max_age = wait_age_r[i];
            end
            if (reqs[i] && (wait_age_r[i] < comb_min_active_age)) begin
                comb_min_active_age = wait_age_r[i];
            end
            if (reqs[i] && (req_weight[i] > highest_active_weight)) begin
                highest_active_weight = req_weight[i];
            end
        end
        if (!(|reqs)) begin
            comb_min_active_age = 12'd0;
        end

        // Pool selection hierarchy with hogging-dampener guard
        comb_hog_preempted = 1'b0;
        if (|(req_starving | (reqs & req_boost))) begin
            eff_pool       = req_starving | (reqs & req_boost);
            comb_escalated = 1'b1;
        end else if (|req_warn) begin
            eff_pool       = req_warn;
            comb_escalated = 1'b0;
        end else if (!strict_oldest_mode && (|reqs)) begin
            for (int i = 0; i < NUM_REQS; ++i) begin
                if (reqs[i] && !req_hog_damped[i] && (req_weight[i] == highest_active_weight)) begin
                    tier_pool[i] = 1'b1;
                end
            end
            if (|tier_pool) begin
                eff_pool           = tier_pool;
                comb_hog_preempted = |(reqs & req_hog_damped);
            end else if (|(reqs & ~req_hog_damped)) begin
                eff_pool           = reqs & ~req_hog_damped;
                comb_hog_preempted = |(reqs & req_hog_damped);
            end else begin
                eff_pool = reqs;
            end
            comb_escalated = 1'b0;
        end else if (|(reqs & ~req_hog_damped)) begin
            eff_pool           = reqs & ~req_hog_damped;
            comb_hog_preempted = |(reqs & req_hog_damped);
            comb_escalated     = 1'b0;
        end else begin
            eff_pool       = reqs;
            comb_escalated = 1'b0;
        end

        // Oldest-first matrix win: requestor i wins iff no active j in eff_pool is older than i
        cand_oldest = '0;
        for (int i = 0; i < NUM_REQS; ++i) begin
            logic beaten_by_older;
            beaten_by_older = 1'b0;
            for (int j = 0; j < NUM_REQS; ++j) begin
                if ((i != j) && eff_pool[j] && full_older[j][i]) begin
                    beaten_by_older = 1'b1;
                end
            end
            cand_oldest[i] = eff_pool[i] && !beaten_by_older;
        end

        // Deterministic lowest-index tie-breaker guarantees strict mutual-exclusion one-hot
        comb_grant_valid  = |reqs;
        comb_grant_onehot = '0;
        comb_grant_idx    = '0;
        begin
            logic found;
            found = 1'b0;
            for (int i = 0; i < NUM_REQS; ++i) begin
                if (!found && cand_oldest[i]) begin
                    found                = 1'b1;
                    comb_grant_onehot[i] = 1'b1;
                    comb_grant_idx       = IDX_W'(i);
                end
            end
            if (!found && comb_grant_valid) begin
                for (int i = 0; i < NUM_REQS; ++i) begin
                    if (!found && eff_pool[i]) begin
                        found                = 1'b1;
                        comb_grant_onehot[i] = 1'b1;
                        comb_grant_idx       = IDX_W'(i);
                    end
                end
            end
        end
    end

    // Sequential upper-triangular age-matrix updates, wait-age tracking & histogramming
    always_ff @(posedge clk) begin
        if (reset) begin
            for (int i = 0; i < NUM_REQS; ++i) begin
                for (int j = 0; j < NUM_REQS; ++j) begin
                    age_ut_r[i][j] <= (i < j) ? 1'b1 : 1'b0;
                end
                wait_age_r[i]       <= 12'd0;
                peak_wait_r[i]      <= 12'd0;
                per_req_grants_r[i] <= 16'd0;
                consec_grants_r[i]  <= 8'd0;
            end
            for (int b = 0; b < 4; ++b) begin
                wait_hist_r[b] <= 32'd0;
            end
            reqs_prev_r         <= '0;
            grants_cnt_r        <= 32'd0;
            escalate_cnt_r      <= 32'd0;
            starve_streak_r     <= 32'd0;
            max_starve_streak_r <= 32'd0;
            hog_preempt_cnt_r   <= 32'd0;
            fair_spread_r       <= 12'd0;
        end else begin
            reqs_prev_r   <= reqs;
            fair_spread_r <= comb_max_age - comb_min_active_age;

            // Update wait age & per-requestor peak wait counters
            for (int i = 0; i < NUM_REQS; ++i) begin
                if (!reqs[i]) begin
                    wait_age_r[i]      <= 12'd0;
                    consec_grants_r[i] <= 8'd0;
                end else if (grant_ack && comb_grant_valid && comb_grant_onehot[i]) begin
                    wait_age_r[i]       <= 12'd0;
                    per_req_grants_r[i] <= per_req_grants_r[i] + 16'd1;
                    if (consec_grants_r[i] != 8'hFF) begin
                        consec_grants_r[i] <= consec_grants_r[i] + 8'd1;
                    end
                end else begin
                    if (grant_ack && comb_grant_valid) begin
                        consec_grants_r[i] <= 8'd0;
                    end
                    if (wait_age_r[i] > peak_wait_r[i]) begin
                        peak_wait_r[i] <= wait_age_r[i];
                    end
                    if (wait_age_r[i] != 12'hFFF) begin
                        wait_age_r[i] <= wait_age_r[i] + 12'd1;
                    end
                end
            end

            // Update upper-triangular matrix:
            // 1) Any newly arriving requestor i becomes younger than all currently waiting j
            // 2) Granted requestor g becomes younger than all other waiting requestors
            for (int i = 0; i < NUM_REQS; ++i) begin
                for (int j = i + 1; j < NUM_REQS; ++j) begin
                    logic g_i;
                    logic g_j;
                    logic new_i;
                    logic new_j;
                    g_i   = grant_ack && comb_grant_valid && comb_grant_onehot[i];
                    g_j   = grant_ack && comb_grant_valid && comb_grant_onehot[j];
                    new_i = reqs[i] && !reqs_prev_r[i];
                    new_j = reqs[j] && !reqs_prev_r[j];

                    if (g_i && !g_j) begin
                        age_ut_r[i][j] <= 1'b0;
                    end else if (g_j && !g_i) begin
                        age_ut_r[i][j] <= 1'b1;
                    end else if (new_i && !new_j && reqs[j]) begin
                        age_ut_r[i][j] <= 1'b0;
                    end else if (new_j && !new_i && reqs[i]) begin
                        age_ut_r[i][j] <= 1'b1;
                    end
                end
            end

            if (|req_starving) begin
                logic [31:0] nxt_streak;
                nxt_streak      = starve_streak_r + 32'd1;
                starve_streak_r <= nxt_streak;
                if (nxt_streak > max_starve_streak_r) begin
                    max_starve_streak_r <= nxt_streak;
                end
            end else begin
                starve_streak_r <= 32'd0;
            end

            if (comb_grant_valid && grant_ack) begin
                logic [1:0] h_bin;
                h_bin              = age_to_hist_bin(wait_age_r[comb_grant_idx], eff_thresh);
                wait_hist_r[h_bin] <= wait_hist_r[h_bin] + 32'd1;
                grants_cnt_r       <= grants_cnt_r + 32'd1;
                if (comb_escalated) begin
                    escalate_cnt_r <= escalate_cnt_r + 32'd1;
                end
                if (comb_hog_preempted) begin
                    hog_preempt_cnt_r <= hog_preempt_cnt_r + 32'd1;
                end
            end
        end
    end

    assign grant_valid           = comb_grant_valid;
    assign age_grant_out         = comb_grant_onehot;
    assign grant_idx_out         = comb_grant_idx;
    assign grant_escalated_out   = comb_escalated;
    assign starving_mask_out     = req_starving;
    assign max_wait_age_out      = comb_max_age;
    assign wait_hist_buckets_out = wait_hist_r;
    assign grants_total_out      = grants_cnt_r;
    assign escalations_total_out = escalate_cnt_r;
    assign max_starve_streak_out = max_starve_streak_r;
    assign fairness_spread_out   = fair_spread_r;
    assign hog_preemptions_out   = hog_preempt_cnt_r;
    assign per_req_grants_out    = per_req_grants_r;

    `UNUSED_VAR (peak_wait_r)

`ifdef SIMULATION
    `RUNTIME_ASSERT(!comb_grant_valid || ($countones(comb_grant_onehot) == 1),
                    ("VX_noc_age_matrix: age_grant_out violated one-hot mutual exclusion"))
    `RUNTIME_ASSERT(comb_grant_valid || (comb_grant_onehot == '0),
                    ("VX_noc_age_matrix: age_grant_out non-zero when no requests active"))
`endif

endmodule
