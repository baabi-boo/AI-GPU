// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Per-Node, Per-QoS-Class Dual-Rate Token-Bucket Bandwidth Shaper:
// - Implements srTCM / trTCM dual-rate (Committed Information Rate CIR and Peak
//   Information Rate PIR) token buckets across all NUM_NODES and 4 QoS classes
//   (QOS_LOW, QOS_NORMAL, QOS_HIGH, QOS_CRITICAL).
// - Supports runtime programmable refill intervals, per-class CIR/PIR increments,
//   committed/excess burst capacities (CBS/PBS), and deficit-aware credit debiting.
// - Drives per-node, per-class grant-throttle masks (`throttle_mask_out`) plus
//   per-class conforming/exceeding/violating color status and drop/shape counters.
module VX_noc_token_bucket #(
    parameter int NUM_NODES = VX_noc_pkg::NOC_ARCH_NUM_NODES,
    parameter int NUM_QOS   = 4,
    parameter int BUCKET_W  = 12
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  VX_noc_pkg::noc_qos_cfg_t                qos_cfg,
    input  logic                                    shaper_en,
    input  logic [1:0]                              ecn_backoff_level,

    // Programmable rate / burst configuration port (per QoS class)
    input  logic                                    rate_cfg_valid,
    input  logic [1:0]                              rate_cfg_qos,
    input  logic [7:0]                              rate_cfg_cir_step,
    input  logic [7:0]                              rate_cfg_pir_step,
    input  logic [BUCKET_W-1:0]                     rate_cfg_cbs_cap,
    input  logic [BUCKET_W-1:0]                     rate_cfg_pbs_cap,
    input  logic [7:0]                              rate_cfg_refill_period,
    input  logic [7:0]                              burst_debt_alert_thresh,

    // Per-node injection request & cost (in flit credits)
    input  logic [NUM_NODES-1:0]                    inj_req_valid,
    input  VX_noc_pkg::noc_qos_e [NUM_NODES-1:0]    inj_req_qos,
    input  logic [NUM_NODES-1:0][3:0]               inj_req_cost,
    input  logic [NUM_NODES-1:0]                    inj_grant_ack,

    // Grant-throttle masks and token conformance telemetry
    output logic [NUM_NODES-1:0][NUM_QOS-1:0]       throttle_mask_out,
    output logic [NUM_NODES-1:0]                    inj_allow_out,
    output logic [NUM_NODES-1:0][1:0]               inj_color_out,      // 0=GREEN, 1=YELLOW, 2=RED
    output logic [NUM_NODES-1:0][NUM_QOS-1:0]       cir_empty_out,
    output logic [NUM_NODES-1:0][NUM_QOS-1:0]       pir_empty_out,
    output logic [NUM_NODES-1:0][7:0]               max_node_debt_out,
    output logic [NUM_NODES-1:0][31:0]              node_throttles_out,
    output logic [NUM_QOS-1:0][BUCKET_W-1:0]        min_class_tokens_out,
    output logic [NUM_QOS-1:0][31:0]                green_grants_out,
    output logic [NUM_QOS-1:0][31:0]                yellow_grants_out,
    output logic [NUM_QOS-1:0][31:0]                red_throttles_out,
    output logic [31:0]                             refill_epochs_out,
    output logic [31:0]                             backoff_cycles_out,
    output logic [31:0]                             total_tokens_debited_out,
    output logic [NUM_NODES-1:0]                    node_debt_alert_out,
    output logic [NUM_QOS-1:0][31:0]                class_cir_empty_cycles_out,
    output logic [31:0]                             rate_cfg_updates_out
);
    import VX_noc_pkg::*;

    `STATIC_ASSERT(NUM_NODES >= 1 && NUM_NODES <= NOC_MAX_NODES, ("NUM_NODES out of range"))
    `STATIC_ASSERT(NUM_QOS == 4, ("NUM_QOS must be 4"))
    `STATIC_ASSERT(BUCKET_W >= 8 && BUCKET_W <= 16, ("BUCKET_W out of range"))

    localparam logic [1:0] COLOR_GREEN  = 2'd0;
    localparam logic [1:0] COLOR_YELLOW = 2'd1;
    localparam logic [1:0] COLOR_RED    = 2'd2;

    // -------------------------------------------------------------------------
    // Per-QoS Rate Parameters & Refill Timer
    // -------------------------------------------------------------------------
    logic [NUM_QOS-1:0][7:0]          cir_step_r;
    logic [NUM_QOS-1:0][7:0]          pir_step_r;
    logic [NUM_QOS-1:0][BUCKET_W-1:0] cbs_cap_r;
    logic [NUM_QOS-1:0][BUCKET_W-1:0] pbs_cap_r;
    logic [7:0]                       refill_period_r;
    logic [7:0]                       refill_timer_r;
    logic                             refill_tick;
    logic [7:0]                       eff_refill_period;

    // -------------------------------------------------------------------------
    // Per-Node, Per-QoS Dual Token Buckets (C = Committed, P = Peak) + Deficit
    // -------------------------------------------------------------------------
    logic [NUM_NODES-1:0][NUM_QOS-1:0][BUCKET_W-1:0] c_tokens_r;
    logic [NUM_NODES-1:0][NUM_QOS-1:0][BUCKET_W-1:0] p_tokens_r;
    logic [NUM_NODES-1:0][NUM_QOS-1:0][7:0]          deficit_debt_r;
    logic [NUM_NODES-1:0][7:0]                       max_node_debt_r;
    logic [NUM_NODES-1:0][31:0]                      node_red_cnt_r;
    logic [NUM_QOS-1:0][BUCKET_W-1:0]                min_class_tok_r;
    logic [NUM_NODES-1:0]                            node_debt_alert_r;

    // Registered outputs & telemetry counters
    logic [NUM_NODES-1:0][NUM_QOS-1:0]               throttle_mask_r;
    logic [NUM_NODES-1:0]                            inj_allow_r;
    logic [NUM_NODES-1:0][1:0]                       inj_color_r;
    logic [NUM_QOS-1:0][31:0]                        green_cnt_r;
    logic [NUM_QOS-1:0][31:0]                        yellow_cnt_r;
    logic [NUM_QOS-1:0][31:0]                        red_cnt_r;
    logic [NUM_QOS-1:0][31:0]                        class_cir_empty_cnt_r;
    logic [31:0]                                     refill_epochs_r;
    logic [31:0]                                     debt_repaid_cnt_r;
    logic [31:0]                                     backoff_cnt_r;
    logic [31:0]                                     tokens_debited_r;
    logic [31:0]                                     rate_cfg_cnt_r;

    // Combinational evaluation signals
    logic [NUM_NODES-1:0][NUM_QOS-1:0]               comb_throttle;
    logic [NUM_NODES-1:0][NUM_QOS-1:0]               comb_cir_empty;
    logic [NUM_NODES-1:0][NUM_QOS-1:0]               comb_pir_empty;
    logic [NUM_QOS-1:0]                              comb_any_cir_empty;
    logic [NUM_NODES-1:0][7:0]                       comb_node_max_debt;
    logic [NUM_NODES-1:0]                            comb_node_debt_alert;
    logic [NUM_QOS-1:0][BUCKET_W-1:0]                comb_min_class_tok;
    logic [NUM_NODES-1:0]                            comb_allow;
    logic [NUM_NODES-1:0][1:0]                       comb_color;
    logic [15:0]                                     cycle_debited_sum;

    // Helper: saturating add for token refill
    function automatic logic [BUCKET_W-1:0] sat_add_bucket(
        input logic [BUCKET_W-1:0] cur_val,
        input logic [7:0]          inc_val,
        input logic [BUCKET_W-1:0] max_cap
    );
        logic [BUCKET_W:0] sum_ext;
        sum_ext = {1'b0, cur_val} + {{(BUCKET_W+1-8){1'b0}}, inc_val};
        if (sum_ext >= {1'b0, max_cap}) begin
            return max_cap;
        end else begin
            return sum_ext[BUCKET_W-1:0];
        end
    endfunction

    // Helper: compute effective per-class debt ceiling scaled by QoS priority
    function automatic logic [7:0] class_debt_limit(input int q_idx);
        case (q_idx)
            0:       return 8'd8;
            1:       return 8'd16;
            2:       return 8'd24;
            default: return 8'd32;
        endcase
    endfunction

    // Helper: scale refill increment under ECN congestion backoff
    function automatic logic [7:0] scale_refill_step(
        input logic [7:0] base_step,
        input logic [1:0] ecn_lvl,
        input int         q_idx
    );
        if (q_idx == int'(QOS_CRITICAL)) begin
            return base_step;
        end else if (ecn_lvl == 2'd3) begin
            return (base_step > 8'd2) ? (base_step >> 2) : 8'd1;
        end else if (ecn_lvl == 2'd2) begin
            return (base_step > 8'd1) ? (base_step >> 1) : 8'd1;
        end else begin
            return base_step;
        end
    endfunction

    always_comb begin
        eff_refill_period = (ecn_backoff_level >= 2'd2)
                            ? ((refill_period_r <= 8'd120) ? (refill_period_r << 1) : 8'd240)
                            : refill_period_r;
        refill_tick        = (refill_timer_r >= eff_refill_period);
        cycle_debited_sum  = 16'd0;
        comb_any_cir_empty = '0;

        for (int q = 0; q < NUM_QOS; ++q) begin
            logic [BUCKET_W-1:0] min_t;
            min_t = {BUCKET_W{1'b1}};
            for (int n = 0; n < NUM_NODES; ++n) begin
                if (p_tokens_r[n][q] < min_t) begin
                    min_t = p_tokens_r[n][q];
                end
                if (c_tokens_r[n][q] == '0) begin
                    comb_any_cir_empty[q] = 1'b1;
                end
            end
            comb_min_class_tok[q] = min_t;
        end

        for (int n = 0; n < NUM_NODES; ++n) begin
            int                  req_q;
            logic [BUCKET_W-1:0] req_cost_ext;
            logic                can_green;
            logic                can_yellow;
            logic [7:0]          n_max_d;

            n_max_d = 8'd0;
            for (int q = 0; q < NUM_QOS; ++q) begin
                logic [7:0] d_lim;
                d_lim                = class_debt_limit(q);
                comb_cir_empty[n][q] = (c_tokens_r[n][q] == '0);
                comb_pir_empty[n][q] = (p_tokens_r[n][q] == '0);
                if (deficit_debt_r[n][q] > n_max_d) begin
                    n_max_d = deficit_debt_r[n][q];
                end

                if (!shaper_en) begin
                    comb_throttle[n][q] = 1'b0;
                end else if (qos_cfg.strict_critical_en && (q == int'(QOS_CRITICAL))) begin
                    comb_throttle[n][q] = 1'b0;
                end else begin
                    comb_throttle[n][q] = (p_tokens_r[n][q] == '0) || (deficit_debt_r[n][q] >= d_lim);
                end
            end
            comb_node_max_debt[n]   = n_max_d;
            comb_node_debt_alert[n] = (n_max_d >= ((burst_debt_alert_thresh != 8'd0) ? burst_debt_alert_thresh : 8'd16));

            req_q        = int'(inj_req_qos[n]);
            req_cost_ext = {{(BUCKET_W-4){1'b0}}, (inj_req_cost[n] == 4'd0) ? 4'd1 : inj_req_cost[n]};
            can_green    = 1'b0;
            can_yellow   = 1'b0;

            if (!shaper_en || (qos_cfg.strict_critical_en && (inj_req_qos[n] == QOS_CRITICAL))) begin
                comb_allow[n] = 1'b1;
                comb_color[n] = COLOR_GREEN;
            end else begin
                can_green  = (c_tokens_r[n][req_q] >= req_cost_ext) && (p_tokens_r[n][req_q] >= req_cost_ext);
                can_yellow = (p_tokens_r[n][req_q] >= req_cost_ext) &&
                             (deficit_debt_r[n][req_q] < class_debt_limit(req_q));

                if (can_green) begin
                    comb_allow[n] = 1'b1;
                    comb_color[n] = COLOR_GREEN;
                end else if (can_yellow) begin
                    comb_allow[n] = 1'b1;
                    comb_color[n] = COLOR_YELLOW;
                end else begin
                    comb_allow[n] = 1'b0;
                    comb_color[n] = COLOR_RED;
                end
            end

            if (shaper_en && inj_req_valid[n] && inj_grant_ack[n] && comb_allow[n]) begin
                cycle_debited_sum = cycle_debited_sum + {12'd0, req_cost_ext[3:0]};
            end
        end
    end

    // Sequential refill, consumption, deficit tracking, and telemetry update
    always_ff @(posedge clk) begin
        if (reset) begin
            refill_period_r   <= 8'd8;
            refill_timer_r    <= 8'd0;
            refill_epochs_r   <= 32'd0;
            debt_repaid_cnt_r <= 32'd0;
            backoff_cnt_r     <= 32'd0;
            tokens_debited_r  <= 32'd0;
            rate_cfg_cnt_r    <= 32'd0;
            node_debt_alert_r <= '0;

            for (int q = 0; q < NUM_QOS; ++q) begin
                logic [BUCKET_W-1:0] init_cap;
                logic [7:0]          init_cir;
                logic [7:0]          init_pir;

                init_cir = (qos_cfg.weight[q] != 4'd0) ? {3'd0, qos_cfg.weight[q], 1'b0} : 8'((q + 1) * 4);
                init_pir = init_cir + 8'd8;
                init_cap = BUCKET_W'((q + 1) * 32);

                cir_step_r[q]            <= init_cir;
                pir_step_r[q]            <= init_pir;
                cbs_cap_r[q]             <= init_cap;
                pbs_cap_r[q]             <= init_cap + BUCKET_W'(32);
                min_class_tok_r[q]       <= init_cap + BUCKET_W'(32);
                green_cnt_r[q]           <= 32'd0;
                yellow_cnt_r[q]          <= 32'd0;
                red_cnt_r[q]             <= 32'd0;
                class_cir_empty_cnt_r[q] <= 32'd0;

                for (int n = 0; n < NUM_NODES; ++n) begin
                    c_tokens_r[n][q]     <= init_cap;
                    p_tokens_r[n][q]     <= init_cap + BUCKET_W'(32);
                    deficit_debt_r[n][q] <= 8'd0;
                end
            end

            for (int n = 0; n < NUM_NODES; ++n) begin
                max_node_debt_r[n] <= 8'd0;
                node_red_cnt_r[n]  <= 32'd0;
            end

            throttle_mask_r <= '0;
            inj_allow_r     <= {NUM_NODES{1'b1}};
            inj_color_r     <= '0;
        end else begin
            tokens_debited_r  <= tokens_debited_r + {16'd0, cycle_debited_sum};
            node_debt_alert_r <= comb_node_debt_alert;
            if (shaper_en && (ecn_backoff_level >= 2'd2)) begin
                backoff_cnt_r <= backoff_cnt_r + 32'd1;
            end

            // Runtime rate configuration update
            if (rate_cfg_valid) begin
                logic [1:0] rq;
                rq = rate_cfg_qos;
                rate_cfg_cnt_r <= rate_cfg_cnt_r + 32'd1;
                if (rate_cfg_cir_step != 8'd0) begin
                    cir_step_r[rq] <= rate_cfg_cir_step;
                end
                if (rate_cfg_pir_step != 8'd0) begin
                    pir_step_r[rq] <= rate_cfg_pir_step;
                end
                if (rate_cfg_cbs_cap != '0) begin
                    cbs_cap_r[rq] <= rate_cfg_cbs_cap;
                end
                if (rate_cfg_pbs_cap != '0) begin
                    pbs_cap_r[rq] <= rate_cfg_pbs_cap;
                end
                if (rate_cfg_refill_period != 8'd0) begin
                    refill_period_r <= rate_cfg_refill_period;
                end
            end

            for (int q = 0; q < NUM_QOS; ++q) begin
                if (comb_min_class_tok[q] < min_class_tok_r[q]) begin
                    min_class_tok_r[q] <= comb_min_class_tok[q];
                end
                if (shaper_en && comb_any_cir_empty[q]) begin
                    class_cir_empty_cnt_r[q] <= class_cir_empty_cnt_r[q] + 32'd1;
                end
            end

            // Refill interval timer
            if (refill_tick) begin
                refill_timer_r  <= 8'd0;
                refill_epochs_r <= refill_epochs_r + 32'd1;
            end else begin
                refill_timer_r <= refill_timer_r + 8'd1;
            end

            // Update each node & QoS bucket with refill and debit
            for (int n = 0; n < NUM_NODES; ++n) begin
                int                  req_q;
                logic [BUCKET_W-1:0] cost_b;
                logic                debit_en;

                req_q    = int'(inj_req_qos[n]);
                cost_b   = {{(BUCKET_W-4){1'b0}}, (inj_req_cost[n] == 4'd0) ? 4'd1 : inj_req_cost[n]};
                debit_en = shaper_en && inj_req_valid[n] && inj_grant_ack[n] && comb_allow[n];

                if (comb_node_max_debt[n] > max_node_debt_r[n]) begin
                    max_node_debt_r[n] <= comb_node_max_debt[n];
                end

                for (int q = 0; q < NUM_QOS; ++q) begin
                    logic [BUCKET_W-1:0] nxt_c;
                    logic [BUCKET_W-1:0] nxt_p;
                    logic [7:0]          nxt_debt;

                    nxt_c    = c_tokens_r[n][q];
                    nxt_p    = p_tokens_r[n][q];
                    nxt_debt = deficit_debt_r[n][q];

                    // Step A: Refill on timer tick (first pay down any deficit debt)
                    if (refill_tick) begin
                        logic [7:0] scaled_cir;
                        logic [7:0] scaled_pir;
                        logic [7:0] eff_cir_add;
                        scaled_cir = scale_refill_step(cir_step_r[q], ecn_backoff_level, q);
                        scaled_pir = scale_refill_step(pir_step_r[q], ecn_backoff_level, q);
                        if (nxt_debt != 8'd0) begin
                            debt_repaid_cnt_r <= debt_repaid_cnt_r + 32'd1;
                        end
                        if (nxt_debt >= scaled_cir) begin
                            nxt_debt    = nxt_debt - scaled_cir;
                            eff_cir_add = 8'd0;
                        end else begin
                            eff_cir_add = scaled_cir - nxt_debt;
                            nxt_debt    = 8'd0;
                        end
                        nxt_c = sat_add_bucket(nxt_c, eff_cir_add, cbs_cap_r[q]);
                        nxt_p = sat_add_bucket(nxt_p, scaled_pir, pbs_cap_r[q]);
                    end

                    // Step B: Debit consumed tokens if this (node, qos) injected a flit
                    if (debit_en && (q == req_q)) begin
                        if (comb_color[n] == COLOR_GREEN) begin
                            nxt_c = (nxt_c >= cost_b) ? (nxt_c - cost_b) : '0;
                            nxt_p = (nxt_p >= cost_b) ? (nxt_p - cost_b) : '0;
                        end else if (comb_color[n] == COLOR_YELLOW) begin
                            nxt_p = (nxt_p >= cost_b) ? (nxt_p - cost_b) : '0;
                            if (nxt_debt <= 8'd240) begin
                                nxt_debt = nxt_debt + {4'd0, cost_b[3:0]};
                            end
                        end
                    end

                    c_tokens_r[n][q]     <= nxt_c;
                    p_tokens_r[n][q]     <= nxt_p;
                    deficit_debt_r[n][q] <= nxt_debt;
                end
            end

            // Accumulate per-QoS & per-node conformance counters
            for (int n = 0; n < NUM_NODES; ++n) begin
                if (inj_req_valid[n]) begin
                    int rq_i;
                    rq_i = int'(inj_req_qos[n]);
                    if (comb_color[n] == COLOR_GREEN && inj_grant_ack[n]) begin
                        green_cnt_r[rq_i] <= green_cnt_r[rq_i] + 32'd1;
                    end else if (comb_color[n] == COLOR_YELLOW && inj_grant_ack[n]) begin
                        yellow_cnt_r[rq_i] <= yellow_cnt_r[rq_i] + 32'd1;
                    end else if (comb_color[n] == COLOR_RED) begin
                        red_cnt_r[rq_i]   <= red_cnt_r[rq_i] + 32'd1;
                        node_red_cnt_r[n] <= node_red_cnt_r[n] + 32'd1;
                    end
                end
            end

            throttle_mask_r <= comb_throttle;
            inj_allow_r     <= comb_allow;
            inj_color_r     <= comb_color;
        end
    end

    assign throttle_mask_out          = throttle_mask_r;
    assign inj_allow_out              = inj_allow_r;
    assign inj_color_out              = inj_color_r;
    assign cir_empty_out              = comb_cir_empty;
    assign pir_empty_out              = comb_pir_empty;
    assign max_node_debt_out          = max_node_debt_r;
    assign node_throttles_out         = node_red_cnt_r;
    assign min_class_tokens_out       = min_class_tok_r;
    assign green_grants_out           = green_cnt_r;
    assign yellow_grants_out          = yellow_cnt_r;
    assign red_throttles_out          = red_cnt_r;
    assign refill_epochs_out          = refill_epochs_r;
    assign backoff_cycles_out         = backoff_cnt_r;
    assign total_tokens_debited_out   = tokens_debited_r;
    assign node_debt_alert_out        = node_debt_alert_r;
    assign class_cir_empty_cycles_out = class_cir_empty_cnt_r;
    assign rate_cfg_updates_out       = rate_cfg_cnt_r;

    `UNUSED_VAR (qos_cfg)
    `UNUSED_VAR (debt_repaid_cnt_r)

`ifdef SIMULATION
    `RUNTIME_ASSERT(refill_period_r >= 8'd1,
                    ("VX_noc_token_bucket: refill_period_r must remain >= 1"))
`endif

endmodule
