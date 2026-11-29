// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_repl_policy #(
    parameter int NUM_SETS = VX_l2_moesi_pkg::L2_SIM_SETS,
    parameter int NUM_WAYS = VX_l2_moesi_pkg::L2_SIM_WAYS,
    parameter int SET_W    = (NUM_SETS > 1) ? $clog2(NUM_SETS) : 1,
    parameter int WAY_W    = (NUM_WAYS > 1) ? $clog2(NUM_WAYS) : 1
) (
    input  logic                              clk,
    input  logic                              reset,
    input  VX_l2_moesi_pkg::l2_repl_policy_e  repl_policy,
    // Victim selection query
    input  logic [SET_W-1:0]                  query_set,
    input  logic [NUM_WAYS-1:0]               ways_valid,
    input  logic [NUM_WAYS-1:0]               ways_mig_allowed,
    output logic [WAY_W-1:0]                  victim_way_out,
    output logic                              victim_from_invalid,
    // Policy state update on hit or fill/insertion
    input  logic                              upd_en,
    input  logic                              upd_is_hit,
    input  logic [SET_W-1:0]                  upd_set,
    input  logic [WAY_W-1:0]                  upd_way
);
    import VX_l2_moesi_pkg::*;

    `STATIC_ASSERT((NUM_SETS >= 1) && `IS_POW2(NUM_SETS), ("VX_l2_repl_policy: NUM_SETS must be pow2"))
    `STATIC_ASSERT((NUM_WAYS >= 2) && `IS_POW2(NUM_WAYS) && (NUM_WAYS <= 16),
                   ("VX_l2_repl_policy: NUM_WAYS must be pow2 in [2, 16]"))

    localparam int RRPV_BITS   = 2;
    localparam int PLRU_BITS   = NUM_WAYS - 1;
    localparam int TREE_DEPTH  = $clog2(NUM_WAYS);

    // -------------------------------------------------------------------------
    // Replacement Metadata Storage: Per-Set SRRIP RRPV[NUM_WAYS] + PLRU Tree
    // -------------------------------------------------------------------------
    logic [NUM_SETS-1:0][NUM_WAYS-1:0][RRPV_BITS-1:0] rrpv_mem_r;
    logic [NUM_SETS-1:0][PLRU_BITS-1:0]               plru_mem_r;

    // -------------------------------------------------------------------------
    // Candidate Masking: Prefer Invalid Ways First, Respect MIG Way-Masking
    // -------------------------------------------------------------------------
    logic [NUM_WAYS-1:0] allowed_mask;
    logic [NUM_WAYS-1:0] invalid_allowed_vec;
    logic [NUM_WAYS-1:0] invalid_all_vec;
    logic [WAY_W-1:0]    invalid_allowed_idx;
    logic [WAY_W-1:0]    invalid_all_idx;
    logic                has_invalid_allowed;
    logic                has_invalid_all;

    assign allowed_mask        = (|ways_mig_allowed) ? ways_mig_allowed : {NUM_WAYS{1'b1}};
    assign invalid_allowed_vec = (~ways_valid) & allowed_mask;
    assign invalid_all_vec     = (~ways_valid);

    logic [NUM_WAYS-1:0] inv_allow_oh_unused;
    logic [NUM_WAYS-1:0] inv_all_oh_unused;

    VX_priority_encoder #(
        .N       (NUM_WAYS),
        .REVERSE (0)
    ) u_inv_allowed_enc (
        .data_in    (invalid_allowed_vec),
        .onehot_out (inv_allow_oh_unused),
        .index_out  (invalid_allowed_idx),
        .valid_out  (has_invalid_allowed)
    );

    VX_priority_encoder #(
        .N       (NUM_WAYS),
        .REVERSE (0)
    ) u_inv_all_enc (
        .data_in    (invalid_all_vec),
        .onehot_out (inv_all_oh_unused),
        .index_out  (invalid_all_idx),
        .valid_out  (has_invalid_all)
    );

    `UNUSED_VAR (inv_allow_oh_unused)
    `UNUSED_VAR (inv_all_oh_unused)

    // -------------------------------------------------------------------------
    // Mode 0: SRRIP (Static Re-Reference Interval Prediction, 2-bit RRPV 0..3)
    // -------------------------------------------------------------------------
    logic [NUM_WAYS-1:0][RRPV_BITS-1:0] query_rrpv;
    logic [WAY_W-1:0]                   srrip_victim_way;
    logic [1:0]                         srrip_max_rrpv;
    logic [1:0]                         srrip_age_delta;
    logic [NUM_WAYS-1:0]                srrip_dist3_vec;
    logic                               srrip_has_dist3;

    assign query_rrpv = rrpv_mem_r[query_set];

    for (genvar w = 0; w < NUM_WAYS; ++w) begin : g_srrip_dist3
        assign srrip_dist3_vec[w] = allowed_mask[w] && (query_rrpv[w] == 2'd3);
    end
    assign srrip_has_dist3 = |srrip_dist3_vec;

    always_comb begin
        srrip_max_rrpv   = 2'd0;
        srrip_victim_way = '0;
        for (int w = 0; w < NUM_WAYS; ++w) begin
            if (allowed_mask[w]) begin
                if (query_rrpv[w] >= srrip_max_rrpv) begin
                    srrip_max_rrpv = query_rrpv[w];
                end
            end
        end
        for (int w = NUM_WAYS - 1; w >= 0; --w) begin
            if (allowed_mask[w] && (query_rrpv[w] == srrip_max_rrpv)) begin
                srrip_victim_way = WAY_W'(w);
            end
        end
        srrip_age_delta = 2'd3 - srrip_max_rrpv;
    end

    // -------------------------------------------------------------------------
    // Mode 1: Tree-PLRU Victim Decode (Binary Heap Tree of NUM_WAYS - 1 Bits)
    // -------------------------------------------------------------------------
    logic [PLRU_BITS-1:0] query_plru;
    logic [WAY_W-1:0]     plru_raw_victim;
    logic [WAY_W-1:0]     plru_victim_way;
    logic                 plru_mig_fallback;

    assign query_plru = plru_mem_r[query_set];

    always_comb begin
        int node_idx;
        int way_acc;
        node_idx = 0;
        way_acc  = 0;
        for (int lvl = 0; lvl < TREE_DEPTH; ++lvl) begin
            logic dir_bit;
            dir_bit = query_plru[node_idx];
            if (dir_bit == 1'b0) begin
                way_acc  = (way_acc << 1) | 1;
                node_idx = (node_idx << 1) + 2;
            end else begin
                way_acc  = (way_acc << 1);
                node_idx = (node_idx << 1) + 1;
            end
        end
        plru_raw_victim = WAY_W'(way_acc);

        if (allowed_mask[plru_raw_victim]) begin
            plru_victim_way   = plru_raw_victim;
            plru_mig_fallback = 1'b0;
        end else begin
            plru_victim_way   = srrip_victim_way;
            plru_mig_fallback = 1'b1;
        end
    end

    // -------------------------------------------------------------------------
    // Final Victim Arbitration (Invalid Way First -> Selected Replacement Mode)
    // -------------------------------------------------------------------------
    always_comb begin
        if (has_invalid_allowed) begin
            victim_way_out      = invalid_allowed_idx;
            victim_from_invalid = 1'b1;
        end else if (has_invalid_all) begin
            victim_way_out      = invalid_all_idx;
            victim_from_invalid = 1'b1;
        end else begin
            victim_from_invalid = 1'b0;
            if (repl_policy == L2_REPL_PLRU) begin
                victim_way_out = plru_victim_way;
            end else begin
                victim_way_out = srrip_victim_way;
            end
        end
    end

    // -------------------------------------------------------------------------
    // Sequential State Update + Policy Telemetry (SRRIP Hits/Fills/Ages & PLRU)
    // -------------------------------------------------------------------------
    logic [31:0] hit_promote_cnt_r;
    logic [31:0] fill_insert_cnt_r;
    logic [31:0] srrip_age_event_cnt_r;
    logic [31:0] plru_mig_fallback_cnt_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int s = 0; s < NUM_SETS; ++s) begin
                plru_mem_r[s] <= '0;
                for (int w = 0; w < NUM_WAYS; ++w) begin
                    rrpv_mem_r[s][w] <= 2'd3;
                end
            end
            hit_promote_cnt_r       <= 32'd0;
            fill_insert_cnt_r       <= 32'd0;
            srrip_age_event_cnt_r   <= 32'd0;
            plru_mig_fallback_cnt_r <= 32'd0;
        end else if (upd_en) begin
            if (upd_is_hit) begin
                hit_promote_cnt_r            <= hit_promote_cnt_r + 32'd1;
                rrpv_mem_r[upd_set][upd_way] <= 2'd0;
            end else begin
                logic [1:0] max_r;
                logic [1:0] age_inc;
                fill_insert_cnt_r <= fill_insert_cnt_r + 32'd1;
                max_r = 2'd0;
                for (int w = 0; w < NUM_WAYS; ++w) begin
                    if (rrpv_mem_r[upd_set][w] > max_r) begin
                        max_r = rrpv_mem_r[upd_set][w];
                    end
                end
                age_inc = (upd_set == query_set) ? srrip_age_delta : (2'd3 - max_r);
                if (age_inc != 2'd0) begin
                    srrip_age_event_cnt_r <= srrip_age_event_cnt_r + 32'd1;
                end
                for (int w = 0; w < NUM_WAYS; ++w) begin
                    if (WAY_W'(w) == upd_way) begin
                        rrpv_mem_r[upd_set][w] <= 2'd2;
                    end else begin
                        logic [2:0] sum_r;
                        sum_r = {1'b0, rrpv_mem_r[upd_set][w]} + {1'b0, age_inc};
                        rrpv_mem_r[upd_set][w] <= (sum_r > 3'd3) ? 2'd3 : sum_r[1:0];
                    end
                end
            end

            if (plru_mig_fallback && (repl_policy == L2_REPL_PLRU)) begin
                plru_mig_fallback_cnt_r <= plru_mig_fallback_cnt_r + 32'd1;
            end

            begin
                int node_idx;
                node_idx = 0;
                for (int lvl = 0; lvl < TREE_DEPTH; ++lvl) begin
                    logic path_bit;
                    path_bit = upd_way[TREE_DEPTH - 1 - lvl];
                    plru_mem_r[upd_set][node_idx] <= path_bit;
                    if (path_bit == 1'b0) begin
                        node_idx = (node_idx << 1) + 1;
                    end else begin
                        node_idx = (node_idx << 1) + 2;
                    end
                end
            end
        end
    end

    `UNUSED_VAR (srrip_has_dist3)
    `UNUSED_VAR (hit_promote_cnt_r)
    `UNUSED_VAR (fill_insert_cnt_r)
    `UNUSED_VAR (srrip_age_event_cnt_r)
    `UNUSED_VAR (plru_mig_fallback_cnt_r)

endmodule
