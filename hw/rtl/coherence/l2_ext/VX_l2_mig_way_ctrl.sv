// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_mig_way_ctrl #(
    parameter int NUM_PARTS = 8,
    parameter int NUM_WAYS  = 16,
    parameter int NUM_SETS  = VX_l2_moesi_pkg::L2_SIM_SETS,
    parameter int SET_W     = (NUM_SETS > 1) ? $clog2(NUM_SETS) : 1,
    parameter int PART_W    = (NUM_PARTS > 1) ? $clog2(NUM_PARTS) : 1
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    enable,

    // Partition configuration interface (register/MMIO write port)
    input  logic                                    cfg_wr_en,
    input  logic [PART_W-1:0]                       cfg_wr_part_id,
    input  logic [NUM_WAYS-1:0]                     cfg_wr_way_mask,
    input  logic [15:0]                             cfg_wr_hard_cap,
    input  logic [15:0]                             cfg_wr_soft_cap,
    input  logic                                    cfg_wr_steal_en,
    input  logic [1:0]                              cfg_wr_qos_prio,
    input  logic [15:0]                             cfg_idle_thresh,

    // Lookup / allocation query port
    input  logic [PART_W-1:0]                       query_part_id,
    input  logic [SET_W-1:0]                        query_set_idx,
    output logic [NUM_WAYS-1:0]                     mig_way_mask_out,
    output logic [NUM_WAYS-1:0]                     mig_steal_mask_out,
    output logic                                    mig_over_soft_cap_out,
    output logic                                    mig_at_hard_cap_out,
    output logic                                    mig_steal_active_out,
    output logic [1:0]                              mig_qos_tier_out,
    output logic                                    mig_throttle_hint_out,

    // Cache allocation / eviction / hit-miss update events
    input  logic                                    evt_valid,
    input  logic [PART_W-1:0]                       evt_part_id,
    input  logic                                    evt_hit,
    input  logic                                    evt_miss,
    input  logic                                    evt_alloc,
    input  logic                                    evt_evict,
    input  logic [PART_W-1:0]                       evt_evict_part_id,

    // Per-partition telemetry outputs
    output logic [NUM_PARTS-1:0][15:0]              part_occ_lines_out,
    output logic [NUM_PARTS-1:0][15:0]              part_peak_lines_out,
    output logic [NUM_PARTS-1:0][31:0]              part_hits_out,
    output logic [NUM_PARTS-1:0][31:0]              part_misses_out,
    output logic [NUM_PARTS-1:0][31:0]              part_steals_out,
    output logic [NUM_PARTS-1:0][31:0]              part_evicts_out,
    output logic [NUM_PARTS-1:0][15:0]              part_hit_rate_q8_8_out,
    output logic [NUM_PARTS-1:0]                    part_idle_vec_out,
    output logic                                    rebalance_needed_out,
    output logic [PART_W-1:0]                       rebalance_needy_part_out,
    output logic [PART_W-1:0]                       rebalance_donor_part_out,
    output logic [31:0]                             total_steal_grants_out,
    output logic [31:0]                             total_cap_blocks_out
);
    import VX_l2_moesi_pkg::*;

    `STATIC_ASSERT((NUM_PARTS >= 2) && (NUM_PARTS <= 8), ("NUM_PARTS must be in [2, 8]"))
    `STATIC_ASSERT((NUM_WAYS >= 4) && (NUM_WAYS <= 32), ("NUM_WAYS must be in [4, 32]"))
    `STATIC_ASSERT((NUM_SETS >= 1), ("NUM_SETS must be >= 1"))

    localparam int WAYS_PER_PART = (NUM_WAYS >= NUM_PARTS) ? (NUM_WAYS / NUM_PARTS) : 1;
    localparam int TOTAL_LINES   = NUM_SETS * NUM_WAYS;

    typedef struct packed {
        logic [NUM_WAYS-1:0] base_way_mask;
        logic [15:0]         hard_cap_lines;
        logic [15:0]         soft_cap_lines;
        logic                steal_allow;
        logic [1:0]          qos_prio;
        logic [15:0]         occ_lines;
        logic [15:0]         peak_lines;
        logic [15:0]         idle_cycles;
        logic                is_idle;
        logic [31:0]         hit_cnt;
        logic [31:0]         miss_cnt;
        logic [31:0]         steal_cnt;
        logic [31:0]         evict_cnt;
    } mig_part_t;

    mig_part_t [NUM_PARTS-1:0] parts_r;
    logic [31:0]               total_steals_r;
    logic [31:0]               total_cap_blocks_r;

    // Helper: compute balanced default way mask for partition p
    function automatic logic [NUM_WAYS-1:0] default_way_mask(input int p);
        logic [NUM_WAYS-1:0] mask;
        mask = '0;
        if (NUM_WAYS >= NUM_PARTS) begin
            for (int w = 0; w < WAYS_PER_PART; ++w) begin
                int bit_pos;
                bit_pos = p * WAYS_PER_PART + w;
                if (bit_pos < NUM_WAYS) begin
                    mask[bit_pos] = 1'b1;
                end
            end
        end else begin
            mask[p % NUM_WAYS] = 1'b1;
        end
        return mask;
    endfunction

    function automatic logic [15:0] default_hard_cap(input int p);
        logic [NUM_WAYS-1:0] m;
        logic [15:0]         cnt;
        m   = default_way_mask(p);
        cnt = 16'd0;
        for (int w = 0; w < NUM_WAYS; ++w) begin
            if (m[w]) begin
                cnt = cnt + 16'd1;
            end
        end
        return cnt * 16'(NUM_SETS);
    endfunction

    function automatic logic [15:0] default_soft_cap(input int p);
        logic [15:0] hc;
        hc = default_hard_cap(p);
        return (hc >> 1) + (hc >> 2);
    endfunction

    // -------------------------------------------------------------------------
    // Combinational Query Resolution, QoS Contention & Dynamic Way-Stealing
    // -------------------------------------------------------------------------
    logic [NUM_WAYS-1:0] q_base_mask_w;
    logic [NUM_WAYS-1:0] q_steal_mask_w;
    logic [NUM_WAYS-1:0] q_eff_mask_w;
    logic                q_over_soft_w;
    logic                q_at_hard_w;
    logic                q_steal_active_w;
    logic [15:0]         q_steal_cap_bonus_w;
    logic                q_higher_prio_busy_w;

    always_comb begin
        q_base_mask_w        = enable ? parts_r[query_part_id].base_way_mask : {NUM_WAYS{1'b1}};
        q_steal_mask_w       = '0;
        q_steal_cap_bonus_w  = 16'd0;
        q_higher_prio_busy_w = 1'b0;

        // Check whether a strictly higher-QoS partition is currently active and near cap
        for (int p = 0; p < NUM_PARTS; ++p) begin
            if (PART_W'(p) != query_part_id) begin
                if (!parts_r[p].is_idle &&
                    (parts_r[p].qos_prio > parts_r[query_part_id].qos_prio) &&
                    (parts_r[p].occ_lines >= parts_r[p].soft_cap_lines)) begin
                    q_higher_prio_busy_w = 1'b1;
                end
            end
        end

        // Collect stealable ways from idle peer partitions that allow stealing
        if (enable && parts_r[query_part_id].steal_allow && !q_higher_prio_busy_w) begin
            for (int p = 0; p < NUM_PARTS; ++p) begin
                if (PART_W'(p) != query_part_id) begin
                    if (parts_r[p].is_idle &&
                        parts_r[p].steal_allow &&
                        (parts_r[p].qos_prio <= parts_r[query_part_id].qos_prio ||
                         parts_r[p].occ_lines <= (parts_r[p].soft_cap_lines >> 2)) &&
                        (parts_r[p].occ_lines <= (parts_r[p].soft_cap_lines >> 1))) begin
                        q_steal_mask_w      = q_steal_mask_w | parts_r[p].base_way_mask;
                        q_steal_cap_bonus_w = q_steal_cap_bonus_w + 16'(NUM_SETS >> 1);
                    end
                end
            end
        end

        q_steal_mask_w   = q_steal_mask_w & (~q_base_mask_w);
        q_steal_active_w = enable && (|q_steal_mask_w) &&
                           (parts_r[query_part_id].occ_lines >= parts_r[query_part_id].soft_cap_lines);
        q_eff_mask_w     = q_steal_active_w ? (q_base_mask_w | q_steal_mask_w) : q_base_mask_w;

        if (q_eff_mask_w == '0) begin
            q_eff_mask_w[0] = 1'b1;
        end

        q_over_soft_w = enable && (parts_r[query_part_id].occ_lines >= parts_r[query_part_id].soft_cap_lines);
        q_at_hard_w   = enable && (parts_r[query_part_id].occ_lines >=
                                   (parts_r[query_part_id].hard_cap_lines +
                                    (q_steal_active_w ? q_steal_cap_bonus_w : 16'd0)));
    end

    // Deterministic way rotation indexed by query_set_idx hash under steal contention
    logic [NUM_WAYS-1:0] set_rotated_mask_w;
    logic                set_hash_t;

    always_comb begin
        set_hash_t         = ^query_set_idx;
        set_rotated_mask_w = q_eff_mask_w;
        if (q_at_hard_w && !q_steal_active_w && enable) begin
            set_rotated_mask_w = q_base_mask_w;
        end else if (set_hash_t && q_steal_active_w) begin
            set_rotated_mask_w = {q_eff_mask_w[0], q_eff_mask_w[NUM_WAYS-1:1]};
        end
    end

    assign mig_way_mask_out      = set_rotated_mask_w;
    assign mig_steal_mask_out    = q_steal_mask_w;
    assign mig_over_soft_cap_out = q_over_soft_w;
    assign mig_at_hard_cap_out   = q_at_hard_w;
    assign mig_steal_active_out  = q_steal_active_w;
    assign mig_qos_tier_out      = parts_r[query_part_id].qos_prio;
    assign mig_throttle_hint_out = enable && (q_at_hard_w || (q_over_soft_w && q_higher_prio_busy_w));

    // -------------------------------------------------------------------------
    // Sequential Partition State, Occupancy, Idle Aging & Telemetry Update
    // -------------------------------------------------------------------------
    logic [15:0] eff_idle_thresh_w;
    assign eff_idle_thresh_w = (cfg_idle_thresh == 16'd0) ? 16'd64 : cfg_idle_thresh;

    always_ff @(posedge clk) begin
        if (reset) begin
            total_steals_r     <= 32'd0;
            total_cap_blocks_r <= 32'd0;
            for (int p = 0; p < NUM_PARTS; ++p) begin
                parts_r[p].base_way_mask  <= default_way_mask(p);
                parts_r[p].hard_cap_lines <= default_hard_cap(p);
                parts_r[p].soft_cap_lines <= default_soft_cap(p);
                parts_r[p].steal_allow    <= 1'b1;
                parts_r[p].qos_prio       <= (p < 2) ? 2'd2 : 2'd1;
                parts_r[p].occ_lines      <= 16'd0;
                parts_r[p].peak_lines     <= 16'd0;
                parts_r[p].idle_cycles    <= 16'd0;
                parts_r[p].is_idle        <= 1'b1;
                parts_r[p].hit_cnt        <= 32'd0;
                parts_r[p].miss_cnt       <= 32'd0;
                parts_r[p].steal_cnt      <= 32'd0;
                parts_r[p].evict_cnt      <= 32'd0;
            end
        end else begin
            // 1. MMIO/CSR partition config update
            if (cfg_wr_en) begin
                logic [NUM_WAYS-1:0] safe_mask;
                logic [15:0]         safe_hard;
                logic [15:0]         safe_soft;

                safe_mask = (cfg_wr_way_mask == '0) ? {{(NUM_WAYS-1){1'b0}}, 1'b1} : cfg_wr_way_mask;
                safe_hard = (cfg_wr_hard_cap == 16'd0) ? 16'(NUM_SETS) :
                            ((cfg_wr_hard_cap > 16'(TOTAL_LINES)) ? 16'(TOTAL_LINES) : cfg_wr_hard_cap);
                safe_soft = (cfg_wr_soft_cap > safe_hard) ? safe_hard : cfg_wr_soft_cap;

                parts_r[cfg_wr_part_id].base_way_mask  <= safe_mask;
                parts_r[cfg_wr_part_id].hard_cap_lines <= safe_hard;
                parts_r[cfg_wr_part_id].soft_cap_lines <= safe_soft;
                parts_r[cfg_wr_part_id].steal_allow    <= cfg_wr_steal_en;
                parts_r[cfg_wr_part_id].qos_prio       <= cfg_wr_qos_prio;
            end

            // 2. Idle cycle aging for all partitions
            for (int p = 0; p < NUM_PARTS; ++p) begin
                logic active_this_cycle;
                active_this_cycle = evt_valid && (evt_part_id == PART_W'(p));

                if (active_this_cycle) begin
                    parts_r[p].idle_cycles <= 16'd0;
                    parts_r[p].is_idle     <= 1'b0;
                end else if (parts_r[p].idle_cycles < eff_idle_thresh_w) begin
                    parts_r[p].idle_cycles <= parts_r[p].idle_cycles + 16'd1;
                    parts_r[p].is_idle     <= ((parts_r[p].idle_cycles + 16'd1) >= eff_idle_thresh_w);
                end else begin
                    parts_r[p].is_idle     <= 1'b1;
                end
            end

            // 3. Hit / miss / alloc / evict / steal counters
            if (evt_valid) begin
                logic [15:0] occ_next;
                logic        alloc_same_evict;
                logic        steal_used;

                if (evt_hit) begin
                    parts_r[evt_part_id].hit_cnt <= parts_r[evt_part_id].hit_cnt + 32'd1;
                end
                if (evt_miss) begin
                    parts_r[evt_part_id].miss_cnt <= parts_r[evt_part_id].miss_cnt + 32'd1;
                end
                if (evt_evict) begin
                    parts_r[evt_evict_part_id].evict_cnt <= parts_r[evt_evict_part_id].evict_cnt + 32'd1;
                end

                alloc_same_evict = evt_alloc && evt_evict && (evt_part_id == evt_evict_part_id);
                if (!alloc_same_evict) begin
                    if (evt_alloc) begin
                        occ_next = (parts_r[evt_part_id].occ_lines < 16'(TOTAL_LINES)) ?
                                   (parts_r[evt_part_id].occ_lines + 16'd1) : 16'(TOTAL_LINES);
                        parts_r[evt_part_id].occ_lines <= occ_next;
                        if (occ_next > parts_r[evt_part_id].peak_lines) begin
                            parts_r[evt_part_id].peak_lines <= occ_next;
                        end
                    end
                    if (evt_evict) begin
                        if (parts_r[evt_evict_part_id].occ_lines > 16'd0) begin
                            parts_r[evt_evict_part_id].occ_lines <= parts_r[evt_evict_part_id].occ_lines - 16'd1;
                        end
                    end
                end

                if (enable && evt_alloc &&
                    (parts_r[evt_part_id].occ_lines >= parts_r[evt_part_id].hard_cap_lines)) begin
                    total_cap_blocks_r <= total_cap_blocks_r + 32'd1;
                end

                steal_used = enable && evt_alloc &&
                             (parts_r[evt_part_id].occ_lines >= parts_r[evt_part_id].soft_cap_lines) &&
                             parts_r[evt_part_id].steal_allow;
                if (steal_used) begin
                    logic peer_idle_avail;
                    peer_idle_avail = 1'b0;
                    for (int p = 0; p < NUM_PARTS; ++p) begin
                        if ((PART_W'(p) != evt_part_id) && parts_r[p].is_idle && parts_r[p].steal_allow) begin
                            peer_idle_avail = 1'b1;
                        end
                    end
                    if (peer_idle_avail) begin
                        parts_r[evt_part_id].steal_cnt <= parts_r[evt_part_id].steal_cnt + 32'd1;
                        total_steals_r                 <= total_steals_r + 32'd1;
                    end
                end
            end
        end
    end

    // Per-partition Q8.8 hit-rate & dynamic rebalance advisory engine
    logic [NUM_PARTS-1:0][15:0] part_hit_rate_w;
    logic                       reb_needed_w;
    logic [PART_W-1:0]          reb_needy_w;
    logic [PART_W-1:0]          reb_donor_w;
    logic [31:0]                reb_max_miss_t;
    logic [15:0]                reb_min_occ_t;
    logic                       reb_needy_found_t;
    logic                       reb_donor_found_t;
    logic [31:0]                reb_total_acc_t;
    logic [31:0]                reb_scaled_hits_t;
    logic [31:0]                reb_ratio32_t;

    always_comb begin
        reb_total_acc_t   = 32'd0;
        reb_scaled_hits_t = 32'd0;
        reb_ratio32_t     = 32'd0;

        for (int p = 0; p < NUM_PARTS; ++p) begin
            reb_total_acc_t = parts_r[p].hit_cnt + parts_r[p].miss_cnt;
            if (reb_total_acc_t == 32'd0) begin
                part_hit_rate_w[p] = 16'h0100;
            end else begin
                reb_scaled_hits_t  = parts_r[p].hit_cnt << 8;
                reb_ratio32_t      = reb_scaled_hits_t / reb_total_acc_t;
                part_hit_rate_w[p] = (reb_ratio32_t > 32'h0000_0100) ? 16'h0100 : reb_ratio32_t[15:0];
            end
        end

        reb_needy_found_t = 1'b0;
        reb_donor_found_t = 1'b0;
        reb_needy_w       = '0;
        reb_donor_w       = '0;
        reb_max_miss_t    = 32'd0;
        reb_min_occ_t     = 16'hFFFF;

        for (int p = 0; p < NUM_PARTS; ++p) begin
            if (!parts_r[p].is_idle &&
                (parts_r[p].occ_lines >= parts_r[p].soft_cap_lines) &&
                (parts_r[p].miss_cnt > reb_max_miss_t)) begin
                reb_needy_found_t = 1'b1;
                reb_max_miss_t    = parts_r[p].miss_cnt;
                reb_needy_w       = PART_W'(p);
            end
            if (parts_r[p].is_idle &&
                parts_r[p].steal_allow &&
                (parts_r[p].occ_lines <= reb_min_occ_t)) begin
                reb_donor_found_t = 1'b1;
                reb_min_occ_t     = parts_r[p].occ_lines;
                reb_donor_w       = PART_W'(p);
            end
        end
        reb_needed_w = enable && reb_needy_found_t && reb_donor_found_t && (reb_needy_w != reb_donor_w);
    end

    // Export per-partition arrays
    for (genvar p = 0; p < NUM_PARTS; ++p) begin : g_export_part
        assign part_occ_lines_out[p]     = parts_r[p].occ_lines;
        assign part_peak_lines_out[p]    = parts_r[p].peak_lines;
        assign part_hits_out[p]          = parts_r[p].hit_cnt;
        assign part_misses_out[p]        = parts_r[p].miss_cnt;
        assign part_steals_out[p]        = parts_r[p].steal_cnt;
        assign part_evicts_out[p]        = parts_r[p].evict_cnt;
        assign part_hit_rate_q8_8_out[p] = part_hit_rate_w[p];
        assign part_idle_vec_out[p]      = parts_r[p].is_idle;
    end

    assign rebalance_needed_out     = reb_needed_w;
    assign rebalance_needy_part_out = reb_needy_w;
    assign rebalance_donor_part_out = reb_donor_w;
    assign total_steal_grants_out   = total_steals_r;
    assign total_cap_blocks_out     = total_cap_blocks_r;

`ifdef SIMULATION
    `RUNTIME_ASSERT(mig_way_mask_out != '0, ("mig_way_mask_out must always permit >= 1 way"))
`endif

endmodule
