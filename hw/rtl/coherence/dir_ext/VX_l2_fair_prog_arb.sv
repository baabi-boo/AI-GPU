// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_fair_prog_arb #(
    parameter int NUM_NODES         = VX_l2_moesi_pkg::L2_MAX_NODES,
    parameter int RETRY_THRESH_DEF  = 8,
    parameter int AGE_THRESH_DEF    = 64,
    parameter int LOCK_TIMEOUT_DEF  = 256,
    parameter int COOLDOWN_CYCLES   = 4
) (
    input  logic                                     clk,
    input  logic                                     reset,
    // Runtime starvation & bounded lock thresholds
    input  logic                                     fair_arb_en,
    input  logic [7:0]                               starve_retry_thresh,
    input  logic [11:0]                              starve_age_thresh,
    input  logic [9:0]                               lock_max_cycles,
    // Competing requester vector across all 16 nodes
    input  logic [NUM_NODES-1:0]                     cand_req_valid,
    input  logic [NUM_NODES-1:0][VX_l2_moesi_pkg::L2_PA_W-1:0] cand_req_addr,
    input  logic [NUM_NODES-1:0][1:0]                cand_req_qos,
    output logic                                     grant_valid,
    input  logic                                     grant_ready,
    output logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] grant_node,
    output logic [NUM_NODES-1:0]                     grant_mask,
    output logic                                     cand_deferred_by_lock,
    // Retry/NACK & completion feedback from coherence pipeline
    input  logic                                     retry_event_valid,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] retry_node,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]      retry_addr,
    input  logic                                     txn_done_valid,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] txn_done_node,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]      txn_done_addr,
    // Observable forward-progress lock & starvation telemetry
    output logic                                     fair_lock_active,
    output logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] fair_lock_node,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]      fair_lock_addr,
    output logic [NUM_NODES-1:0]                     starved_node_mask_out,
    output logic [NUM_NODES-1:0]                     cooldown_node_mask_out,
    output logic [7:0]                               max_retry_seen_out,
    output logic [11:0]                              max_wait_age_out,
    output logic [31:0]                              lock_acquisitions_out,
    output logic [31:0]                              lock_completions_out,
    output logic [31:0]                              lock_timeouts_out,
    output logic [31:0]                              livelock_preventions_out,
    output logic [NUM_NODES-1:0][15:0]               node_grant_cnt_out,
    output logic [NUM_NODES-1:0][15:0]               node_lock_cnt_out,
    output logic [31:0]                              hot_line_switches_out,
    output logic [NUM_NODES-1:0]                     hot_contender_mask_out,
    output logic                                     fairness_skew_alert_out,
    output logic [15:0]                              grant_imbalance_out
);

    import VX_l2_moesi_pkg::*;

    localparam int NODE_IDX_W = (NUM_NODES > 1) ? $clog2(NUM_NODES) : 1;

    `STATIC_ASSERT(NUM_NODES == 16, ("NUM_NODES must equal 16"))

    typedef enum logic [1:0] {
        LOCK_IDLE     = 2'd0,
        LOCK_ACTIVE   = 2'd1,
        LOCK_COOLDOWN = 2'd2
    } lock_fsm_e;

    function automatic logic same_cacheline(
        input logic [L2_PA_W-1:0] a,
        input logic [L2_PA_W-1:0] b
    );
        logic guard_zero;
        guard_zero = &{1'b0, a[6:0], b[6:0]};
        return guard_zero ? 1'b0 : (a[L2_PA_W-1:7] == b[L2_PA_W-1:7]);
    endfunction

    function automatic logic [NODE_IDX_W-1:0] clamp_node_idx(
        input logic [L2_NODE_ID_W-1:0] nid
    );
        logic guard_zero;
        guard_zero = &{1'b0, nid[L2_NODE_ID_W-1:NODE_IDX_W]};
        return guard_zero ? '0 : nid[NODE_IDX_W-1:0];
    endfunction

    // Effective thresholds (fall back to defaults when runtime config is 0)
    logic [7:0]  eff_retry_thresh_w;
    logic [11:0] eff_age_thresh_w;
    logic [9:0]  eff_lock_max_w;

    assign eff_retry_thresh_w = (starve_retry_thresh != 8'd0) ? starve_retry_thresh : 8'(RETRY_THRESH_DEF);
    assign eff_age_thresh_w   = (starve_age_thresh != 12'd0) ? starve_age_thresh : 12'(AGE_THRESH_DEF);
    assign eff_lock_max_w     = (lock_max_cycles != 10'd0) ? lock_max_cycles : 10'(LOCK_TIMEOUT_DEF);

    // Per-node starvation, anti-thrash cooldown, and fairness audit tables
    logic [7:0]                retry_cnt_r      [NUM_NODES-1:0];
    logic [11:0]               wait_age_r       [NUM_NODES-1:0];
    logic [L2_PA_W-1:0]        conflict_addr_r  [NUM_NODES-1:0];
    logic [3:0]                node_holdoff_r   [NUM_NODES-1:0];
    logic [NUM_NODES-1:0][15:0] node_grant_cnt_r;
    logic [NUM_NODES-1:0][15:0] node_lock_cnt_r;

    // Lock reservation FSM state
    lock_fsm_e                 lock_state_r;
    logic [NODE_IDX_W-1:0]     locked_node_r;
    logic [L2_PA_W-1:0]        locked_addr_r;
    logic [9:0]                lock_hold_cnt_r;
    logic [3:0]                cooldown_cnt_r;
    logic [NODE_IDX_W-1:0]     rr_ptr_r;
    logic [NODE_IDX_W-1:0]     lock_rr_ptr_r;

    // Telemetry counters & hot-line contention tracking
    logic [7:0]                max_retry_seen_r;
    logic [11:0]               max_wait_age_r;
    logic [31:0]               lock_acquisitions_r;
    logic [31:0]               lock_completions_r;
    logic [31:0]               lock_timeouts_r;
    logic [31:0]               livelock_preventions_r;
    logic [31:0]               hot_line_switches_r;
    logic [L2_PA_W-1:0]        prev_locked_addr_r;
    logic [NUM_NODES-1:0]      hot_contender_mask_w;
    logic [15:0]               grant_imbalance_w;
    logic                      fairness_skew_alert_w;

    always_comb begin
        logic [15:0] min_g;
        logic [15:0] max_g;
        logic        seen_active;

        hot_contender_mask_w = '0;
        min_g                = 16'hFFFF;
        max_g                = 16'd0;
        seen_active          = 1'b0;

        for (int i = 0; i < NUM_NODES; ++i) begin
            if (cand_req_valid[i] && (retry_cnt_r[i] != 8'd0) &&
                same_cacheline(cand_req_addr[i], conflict_addr_r[i])) begin
                hot_contender_mask_w[i] = 1'b1;
            end
            if (node_grant_cnt_r[i] != 16'd0) begin
                seen_active = 1'b1;
                if (node_grant_cnt_r[i] < min_g) begin
                    min_g = node_grant_cnt_r[i];
                end
                if (node_grant_cnt_r[i] > max_g) begin
                    max_g = node_grant_cnt_r[i];
                end
            end
        end

        grant_imbalance_w     = seen_active ? (max_g - min_g) : 16'd0;
        fairness_skew_alert_w = (grant_imbalance_w >= 16'd64);
    end

    // -------------------------------------------------------------------------
    // Starvation & Holdoff Vector + Victim-Node Election
    // -------------------------------------------------------------------------
    logic [NUM_NODES-1:0]  starved_vec_w;
    logic [NUM_NODES-1:0]  cooldown_vec_w;
    logic                  any_starved_w;
    logic [NODE_IDX_W-1:0] elected_starved_node_w;
    logic [L2_PA_W-1:0]    elected_starved_addr_w;

    always_comb begin
        logic [12:0]           best_weight;
        logic [NODE_IDX_W-1:0] idx;
        logic                  is_retry_starved;
        logic                  is_age_starved;
        logic                  in_holdoff;
        logic [12:0]           weight;

        starved_vec_w          = '0;
        cooldown_vec_w         = '0;
        any_starved_w          = 1'b0;
        elected_starved_node_w = lock_rr_ptr_r;
        elected_starved_addr_w = conflict_addr_r[lock_rr_ptr_r];
        best_weight            = 13'd0;
        idx                    = '0;
        is_retry_starved       = 1'b0;
        is_age_starved         = 1'b0;
        in_holdoff             = 1'b0;
        weight                 = 13'd0;

        for (int off = 0; off < NUM_NODES; ++off) begin
            idx              = NODE_IDX_W'((int'(lock_rr_ptr_r) + off) % NUM_NODES);
            in_holdoff       = (node_holdoff_r[idx] != 4'd0);
            cooldown_vec_w[idx] = in_holdoff;
            is_retry_starved = (retry_cnt_r[idx] >= eff_retry_thresh_w);
            is_age_starved   = cand_req_valid[idx] && (wait_age_r[idx] >= eff_age_thresh_w);

            if ((is_retry_starved || is_age_starved) && !in_holdoff) begin
                starved_vec_w[idx] = 1'b1;
                any_starved_w      = 1'b1;
                weight = {1'b0, wait_age_r[idx]} + {3'd0, retry_cnt_r[idx], 2'b00};
                if ((weight > best_weight) || (best_weight == 13'd0)) begin
                    best_weight            = weight;
                    elected_starved_node_w = idx;
                    elected_starved_addr_w = cand_req_valid[idx] ? cand_req_addr[idx] : conflict_addr_r[idx];
                end
            end
        end
    end

    // -------------------------------------------------------------------------
    // Line-Granular Reservation Gate & Fair Weighted Round-Robin Arbiter
    // -------------------------------------------------------------------------
    logic [NUM_NODES-1:0]  eligible_vec_w;
    logic                  blocked_any_w;
    logic                  arb_win_valid_w;
    logic [NODE_IDX_W-1:0] arb_win_node_w;
    logic [NUM_NODES-1:0]  arb_win_mask_w;

    always_comb begin
        logic [13:0]           best_score;
        logic                  blocked_by_resv;
        logic [NODE_IDX_W-1:0] idx;
        logic [13:0]           score;

        eligible_vec_w  = '0;
        blocked_any_w   = 1'b0;
        arb_win_valid_w = 1'b0;
        arb_win_node_w  = '0;
        arb_win_mask_w  = '0;
        best_score      = 14'd0;
        blocked_by_resv = 1'b0;
        idx             = '0;
        score           = 14'd0;

        for (int i = 0; i < NUM_NODES; ++i) begin
            blocked_by_resv = 1'b0;
            if (fair_arb_en && (lock_state_r == LOCK_ACTIVE)) begin
                if ((NODE_IDX_W'(i) != locked_node_r) &&
                    same_cacheline(cand_req_addr[i], locked_addr_r)) begin
                    blocked_by_resv = 1'b1;
                end
            end
            if (cand_req_valid[i]) begin
                if (blocked_by_resv) begin
                    blocked_any_w = 1'b1;
                end else begin
                    eligible_vec_w[i] = 1'b1;
                end
            end
        end

        // Locked owner gets immediate strict priority if requesting its reserved line
        if (fair_arb_en && (lock_state_r == LOCK_ACTIVE) &&
            eligible_vec_w[locked_node_r] &&
            same_cacheline(cand_req_addr[locked_node_r], locked_addr_r)) begin
            arb_win_valid_w               = 1'b1;
            arb_win_node_w                = locked_node_r;
            arb_win_mask_w[locked_node_r] = 1'b1;
        end else begin
            // Age + QoS + Starvation-boosted Rotating Priority Arbiter
            for (int off = 0; off < NUM_NODES; ++off) begin
                idx = NODE_IDX_W'((int'(rr_ptr_r) + off) % NUM_NODES);
                if (eligible_vec_w[idx]) begin
                    score = {1'b0, starved_vec_w[idx], cand_req_qos[idx], 10'd0} +
                            {2'b00, wait_age_r[idx]} +
                            {4'd0, retry_cnt_r[idx], 2'b00};
                    if (!arb_win_valid_w || (score > best_score)) begin
                        arb_win_valid_w = 1'b1;
                        arb_win_node_w  = idx;
                        best_score      = score;
                    end
                end
            end
            if (arb_win_valid_w) begin
                arb_win_mask_w[arb_win_node_w] = 1'b1;
            end
        end
    end

    // -------------------------------------------------------------------------
    // Sequential State: Counters, Holdoff, Reservation FSM & Fair Pointers
    // -------------------------------------------------------------------------
    logic [NODE_IDX_W-1:0] retry_idx_w;
    logic [NODE_IDX_W-1:0] done_idx_w;
    assign retry_idx_w = clamp_node_idx(retry_node);
    assign done_idx_w  = clamp_node_idx(txn_done_node);

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int i = 0; i < NUM_NODES; ++i) begin
                retry_cnt_r[i]     <= 8'd0;
                wait_age_r[i]      <= 12'd0;
                conflict_addr_r[i] <= '0;
                node_holdoff_r[i]  <= 4'd0;
                node_grant_cnt_r[i] <= 16'd0;
                node_lock_cnt_r[i]  <= 16'd0;
            end
            lock_state_r           <= LOCK_IDLE;
            locked_node_r          <= '0;
            locked_addr_r          <= '0;
            lock_hold_cnt_r        <= 10'd0;
            cooldown_cnt_r         <= 4'd0;
            rr_ptr_r               <= '0;
            lock_rr_ptr_r          <= '0;
            max_retry_seen_r       <= 8'd0;
            max_wait_age_r         <= 12'd0;
            lock_acquisitions_r    <= 32'd0;
            lock_completions_r     <= 32'd0;
            lock_timeouts_r        <= 32'd0;
            livelock_preventions_r <= 32'd0;
            hot_line_switches_r    <= 32'd0;
            prev_locked_addr_r     <= '0;
        end else begin
            // Update per-node waiting age, holdoff timers, and reset age on grant
            for (int i = 0; i < NUM_NODES; ++i) begin
                if (node_holdoff_r[i] != 4'd0) begin
                    node_holdoff_r[i] <= node_holdoff_r[i] - 4'd1;
                end

                if (arb_win_valid_w && grant_ready && (arb_win_node_w == NODE_IDX_W'(i))) begin
                    wait_age_r[i] <= 12'd0;
                    if (node_grant_cnt_r[i] != 16'hFFFF) begin
                        node_grant_cnt_r[i] <= node_grant_cnt_r[i] + 16'd1;
                    end
                end else if (cand_req_valid[i]) begin
                    logic [11:0] nxt_age;
                    nxt_age = (wait_age_r[i] == 12'hFFF) ? 12'hFFF : (wait_age_r[i] + 12'd1);
                    wait_age_r[i] <= nxt_age;
                    if (nxt_age > max_wait_age_r) begin
                        max_wait_age_r <= nxt_age;
                    end
                end else begin
                    wait_age_r[i] <= 12'd0;
                end
            end

            // Update retry counts from NACK feedback
            if (retry_event_valid) begin
                logic [7:0] nxt_retry;
                nxt_retry = (retry_cnt_r[retry_idx_w] == 8'hFF) ?
                            8'hFF : (retry_cnt_r[retry_idx_w] + 8'd1);
                retry_cnt_r[retry_idx_w]     <= nxt_retry;
                conflict_addr_r[retry_idx_w] <= retry_addr;
                if (nxt_retry > max_retry_seen_r) begin
                    max_retry_seen_r <= nxt_retry;
                end
            end

            // Clear retry count on successful transaction completion
            if (txn_done_valid) begin
                retry_cnt_r[done_idx_w] <= 8'd0;
            end

            // Advance round-robin pointer on grant handshake
            if (arb_win_valid_w && grant_ready) begin
                rr_ptr_r <= NODE_IDX_W'((int'(arb_win_node_w) + 1) % NUM_NODES);
            end

            // Track livelock preventions (each time a competing request on locked line is deferred)
            if (blocked_any_w && (lock_state_r == LOCK_ACTIVE)) begin
                livelock_preventions_r <= livelock_preventions_r + 32'd1;
            end

            // Bounded Reservation-Lock FSM
            case (lock_state_r)
                LOCK_IDLE: begin
                    lock_hold_cnt_r <= 10'd0;
                    if (fair_arb_en && any_starved_w) begin
                        lock_state_r        <= LOCK_ACTIVE;
                        locked_node_r       <= elected_starved_node_w;
                        locked_addr_r       <= elected_starved_addr_w;
                        lock_hold_cnt_r     <= 10'd0;
                        lock_acquisitions_r <= lock_acquisitions_r + 32'd1;
                        if (!same_cacheline(elected_starved_addr_w, prev_locked_addr_r)) begin
                            hot_line_switches_r <= hot_line_switches_r + 32'd1;
                            prev_locked_addr_r  <= elected_starved_addr_w;
                        end
                        if (node_lock_cnt_r[elected_starved_node_w] != 16'hFFFF) begin
                            node_lock_cnt_r[elected_starved_node_w] <=
                                node_lock_cnt_r[elected_starved_node_w] + 16'd1;
                        end
                    end
                end

                LOCK_ACTIVE: begin
                    if (!fair_arb_en) begin
                        lock_state_r <= LOCK_IDLE;
                    end else if (txn_done_valid && (done_idx_w == locked_node_r) &&
                                 same_cacheline(txn_done_addr, locked_addr_r)) begin
                        lock_state_r                  <= LOCK_COOLDOWN;
                        cooldown_cnt_r                <= 4'(COOLDOWN_CYCLES);
                        node_holdoff_r[locked_node_r] <= 4'(COOLDOWN_CYCLES * 2);
                        lock_rr_ptr_r                 <= NODE_IDX_W'((int'(locked_node_r) + 1) % NUM_NODES);
                        lock_completions_r            <= lock_completions_r + 32'd1;
                    end else if (lock_hold_cnt_r >= eff_lock_max_w) begin
                        lock_state_r                  <= LOCK_COOLDOWN;
                        cooldown_cnt_r                <= 4'(COOLDOWN_CYCLES);
                        node_holdoff_r[locked_node_r] <= 4'(COOLDOWN_CYCLES * 3);
                        lock_rr_ptr_r                 <= NODE_IDX_W'((int'(locked_node_r) + 1) % NUM_NODES);
                        lock_timeouts_r               <= lock_timeouts_r + 32'd1;
                        retry_cnt_r[locked_node_r]    <= 8'd0;
                    end else begin
                        lock_hold_cnt_r <= lock_hold_cnt_r + 10'd1;
                    end
                end

                LOCK_COOLDOWN: begin
                    if (cooldown_cnt_r <= 4'd1) begin
                        lock_state_r <= LOCK_IDLE;
                    end else begin
                        cooldown_cnt_r <= cooldown_cnt_r - 4'd1;
                    end
                end

                default: begin
                    lock_state_r <= LOCK_IDLE;
                end
            endcase
        end
    end

    assign grant_valid              = arb_win_valid_w;
    assign grant_node               = {{(L2_NODE_ID_W-NODE_IDX_W){1'b0}}, arb_win_node_w};
    assign grant_mask               = arb_win_mask_w;
    assign cand_deferred_by_lock    = blocked_any_w;

    assign fair_lock_active         = (lock_state_r == LOCK_ACTIVE);
    assign fair_lock_node           = {{(L2_NODE_ID_W-NODE_IDX_W){1'b0}}, locked_node_r};
    assign fair_lock_addr           = locked_addr_r;
    assign starved_node_mask_out    = starved_vec_w;
    assign cooldown_node_mask_out   = cooldown_vec_w;
    assign max_retry_seen_out       = max_retry_seen_r;
    assign max_wait_age_out         = max_wait_age_r;
    assign lock_acquisitions_out    = lock_acquisitions_r;
    assign lock_completions_out     = lock_completions_r;
    assign lock_timeouts_out        = lock_timeouts_r;
    assign livelock_preventions_out = livelock_preventions_r;
    assign node_grant_cnt_out       = node_grant_cnt_r;
    assign node_lock_cnt_out        = node_lock_cnt_r;
    assign hot_line_switches_out    = hot_line_switches_r;
    assign hot_contender_mask_out   = hot_contender_mask_w;
    assign fairness_skew_alert_out  = fairness_skew_alert_w;
    assign grant_imbalance_out      = grant_imbalance_w;

endmodule
