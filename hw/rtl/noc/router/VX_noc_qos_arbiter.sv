// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Weighted deficit round-robin (DRR) + strict critical override + age-based
// starvation promotion arbiter across N requestors and 4 QoS priority classes.
module VX_noc_qos_arbiter #(
    parameter int NUM_REQS = 5,
    parameter int IDX_W    = (NUM_REQS > 1) ? $clog2(NUM_REQS) : 1
) (
    input  logic                                clk,
    input  logic                                reset,
    input  VX_noc_pkg::noc_qos_cfg_t            qos_cfg,

    // Request vector, per-requester QoS class, age, and escape override
    input  logic [NUM_REQS-1:0]                 reqs,
    input  VX_noc_pkg::noc_qos_e [NUM_REQS-1:0] req_qos,
    input  logic [NUM_REQS-1:0][11:0]           req_age,
    input  logic [NUM_REQS-1:0]                 req_esc,

    // Grant handshake (state updates only when grant_ack is asserted)
    input  logic                                grant_ack,
    output logic                                grant_valid,
    output logic [NUM_REQS-1:0]                 grant_onehot,
    output logic [IDX_W-1:0]                    grant_idx,
    output logic                                grant_was_promoted,
    output logic [3:0][31:0]                    qos_class_grants_out,
    output logic [3:0][5:0]                     deficit_dbg_out,
    output logic [31:0]                         deficit_reloads_out
);
    import VX_noc_pkg::*;

    `STATIC_ASSERT(NUM_REQS >= 1, ("NUM_REQS must be >= 1"))

    // Per-QoS class deficit counters and per-class round-robin pointers
    logic [3:0][5:0]          deficit_r;
    logic [3:0][IDX_W-1:0]    class_rr_r;
    logic [IDX_W-1:0]         esc_rr_r;
    logic [3:0][31:0]         class_grant_cnt_r;
    logic [31:0]              reload_cnt_r;

    logic [NUM_REQS-1:0]      eff_esc;
    logic [NUM_REQS-1:0]      age_promoted;
    noc_qos_e [NUM_REQS-1:0]  eff_qos;

    logic [3:0][NUM_REQS-1:0] class_reqs;
    logic [3:0]               class_has_req;
    logic [3:0]               class_has_budget;
    logic [3:0][IDX_W-1:0]    class_cand_idx;

    logic                     esc_valid;
    logic [IDX_W-1:0]         esc_idx;
    logic [1:0]               win_class;
    logic                     win_from_esc;
    logic                     win_from_crit;
    logic                     need_deficit_reload;

    // Step 1: Age-promote and bucket incoming requests into 4 QoS classes + escape
    always_comb begin
        class_reqs = '0;
        for (int i = 0; i < NUM_REQS; ++i) begin
            logic hit_age;
            hit_age = (qos_cfg.age_boost_thresh != 8'd0) &&
                      (req_age[i] >= {4'd0, qos_cfg.age_boost_thresh});
            age_promoted[i] = reqs[i] && hit_age;
            eff_esc[i]      = reqs[i] && (req_esc[i] ||
                              ((qos_cfg.starvation_limit != 12'd0) && (req_age[i] >= qos_cfg.starvation_limit)));

            if (eff_esc[i]) begin
                eff_qos[i] = QOS_CRITICAL;
            end else if (hit_age) begin
                case (req_qos[i])
                    QOS_LOW:      eff_qos[i] = QOS_NORMAL;
                    QOS_NORMAL:   eff_qos[i] = QOS_HIGH;
                    QOS_HIGH:     eff_qos[i] = QOS_CRITICAL;
                    QOS_CRITICAL: eff_qos[i] = QOS_CRITICAL;
                    default:      eff_qos[i] = QOS_HIGH;
                endcase
            end else begin
                eff_qos[i] = req_qos[i];
            end

            if (reqs[i]) begin
                class_reqs[int'(eff_qos[i])][i] = 1'b1;
            end
        end
    end

    // Step 2: Rotating candidate selection per QoS class and escape override
    always_comb begin
        esc_valid = 1'b0;
        esc_idx   = '0;
        for (int off = 0; off < NUM_REQS; ++off) begin
            logic [IDX_W-1:0] c_idx;
            c_idx = ((int'(esc_rr_r) + off) >= NUM_REQS)
                    ? IDX_W'((int'(esc_rr_r) + off) - NUM_REQS)
                    : IDX_W'(int'(esc_rr_r) + off);
            if (!esc_valid && eff_esc[c_idx]) begin
                esc_valid = 1'b1;
                esc_idx   = c_idx;
            end
        end

        for (int q = 0; q < 4; ++q) begin
            logic             found;
            logic [IDX_W-1:0] c_sel;
            found = 1'b0;
            c_sel = '0;
            for (int off = 0; off < NUM_REQS; ++off) begin
                logic [IDX_W-1:0] c_idx;
                c_idx = ((int'(class_rr_r[q]) + off) >= NUM_REQS)
                        ? IDX_W'((int'(class_rr_r[q]) + off) - NUM_REQS)
                        : IDX_W'(int'(class_rr_r[q]) + off);
                if (!found && class_reqs[q][c_idx]) begin
                    found = 1'b1;
                    c_sel = c_idx;
                end
            end
            class_has_req[q]    = found;
            class_cand_idx[q]   = c_sel;
            class_has_budget[q] = (deficit_r[q] != 6'd0);
        end
    end

    // Step 3: Priority arbitration across Escape -> Strict Critical -> DRR Classes
    always_comb begin
        grant_valid         = |reqs;
        win_from_esc        = 1'b0;
        win_from_crit       = 1'b0;
        win_class           = 2'd0;
        need_deficit_reload = 1'b0;
        grant_idx           = '0;

        if (esc_valid) begin
            win_from_esc = 1'b1;
            win_class    = 2'(QOS_CRITICAL);
            grant_idx    = esc_idx;
        end else if (qos_cfg.strict_critical_en && class_has_req[QOS_CRITICAL]) begin
            win_from_crit = 1'b1;
            win_class     = 2'(QOS_CRITICAL);
            grant_idx     = class_cand_idx[QOS_CRITICAL];
        end else if (class_has_req[3] && class_has_budget[3]) begin
            win_class = 2'd3;
            grant_idx = class_cand_idx[3];
        end else if (class_has_req[2] && class_has_budget[2]) begin
            win_class = 2'd2;
            grant_idx = class_cand_idx[2];
        end else if (class_has_req[1] && class_has_budget[1]) begin
            win_class = 2'd1;
            grant_idx = class_cand_idx[1];
        end else if (class_has_req[0] && class_has_budget[0]) begin
            win_class = 2'd0;
            grant_idx = class_cand_idx[0];
        end else if (|class_has_req) begin
            need_deficit_reload = 1'b1;
            if (class_has_req[3]) begin
                win_class = 2'd3;
                grant_idx = class_cand_idx[3];
            end else if (class_has_req[2]) begin
                win_class = 2'd2;
                grant_idx = class_cand_idx[2];
            end else if (class_has_req[1]) begin
                win_class = 2'd1;
                grant_idx = class_cand_idx[1];
            end else begin
                win_class = 2'd0;
                grant_idx = class_cand_idx[0];
            end
        end

        grant_onehot = '0;
        if (grant_valid) begin
            grant_onehot[grant_idx] = 1'b1;
        end
        grant_was_promoted = grant_valid && (age_promoted[grant_idx] || eff_esc[grant_idx]);
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int q = 0; q < 4; ++q) begin
                logic [3:0] init_w;
                init_w = (qos_cfg.weight[q] != 4'd0) ? qos_cfg.weight[q] : 4'(q + 1);
                deficit_r[q]         <= {2'd0, init_w};
                class_rr_r[q]        <= '0;
                class_grant_cnt_r[q] <= 32'd0;
            end
            esc_rr_r     <= '0;
            reload_cnt_r <= 32'd0;
        end else if (grant_valid && grant_ack) begin
            class_grant_cnt_r[win_class] <= class_grant_cnt_r[win_class] + 32'd1;

            if (win_from_esc) begin
                esc_rr_r <= ((int'(grant_idx) + 1) >= NUM_REQS)
                            ? '0
                            : IDX_W'(int'(grant_idx) + 1);
            end else begin
                class_rr_r[win_class] <= ((int'(grant_idx) + 1) >= NUM_REQS)
                                         ? '0
                                         : IDX_W'(int'(grant_idx) + 1);

                if (!win_from_crit) begin
                    if (need_deficit_reload) begin
                        reload_cnt_r <= reload_cnt_r + 32'd1;
                        for (int q = 0; q < 4; ++q) begin
                            logic [3:0] w_eff;
                            w_eff = (qos_cfg.weight[q] != 4'd0) ? qos_cfg.weight[q] : 4'(q + 1);
                            if (q == int'(win_class)) begin
                                deficit_r[q] <= {2'd0, w_eff} - 6'd1;
                            end else begin
                                deficit_r[q] <= {2'd0, w_eff};
                            end
                        end
                    end else if (deficit_r[win_class] != 6'd0) begin
                        deficit_r[win_class] <= deficit_r[win_class] - 6'd1;
                    end
                end
            end
        end
    end

    assign qos_class_grants_out = class_grant_cnt_r;
    assign deficit_dbg_out      = deficit_r;
    assign deficit_reloads_out  = reload_cnt_r;

`ifdef SIMULATION
    `RUNTIME_ASSERT(!grant_valid || ($countones(grant_onehot) == 1),
                    ("VX_noc_qos_arbiter: grant_onehot is not strictly one-hot"))
`endif

endmodule
