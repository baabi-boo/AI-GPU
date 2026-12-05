// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_lane_repair #(
    parameter int LOGICAL_LANES = VX_ucie_pkg::UCIE_LANES_PER_MODULE,
    parameter int SPARE_LANES   = 4,
    parameter int BER_THRESH    = 8,
    parameter int EYE_MIN_MV    = 12
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  VX_ucie_pkg::ucie_ltssm_state_e          ltssm_state,
    input  logic                                    sample_valid,
    input  logic [LOGICAL_LANES+SPARE_LANES-1:0]    lane_err_pulse,
    input  logic [LOGICAL_LANES+SPARE_LANES-1:0][7:0] lane_eye_margin_mv,
    input  logic                                    force_remap_req,
    input  logic                                    clear_err_cnts,
    // Active datapath mapping interface (TX logical -> physical, RX physical -> logical)
    input  logic [LOGICAL_LANES-1:0][7:0]           tx_logical_bytes,
    output logic [LOGICAL_LANES+SPARE_LANES-1:0][7:0] tx_phys_bytes,
    input  logic [LOGICAL_LANES+SPARE_LANES-1:0][7:0] rx_phys_bytes,
    output logic [LOGICAL_LANES-1:0][7:0]           rx_logical_bytes,
    // Remap table & health telemetry
    output logic [LOGICAL_LANES-1:0][6:0]           lane_remap_idx,
    output logic [LOGICAL_LANES+SPARE_LANES-1:0]    lane_bad_mask,
    output logic [LOGICAL_LANES-1:0]                lane_health_mask,
    output logic [SPARE_LANES-1:0]                  spare_used_mask,
    output logic                                    remap_active_out,
    output logic                                    degraded_mode_out,
    output logic                                    repair_exhausted_out,
    output logic                                    retrain_needed_out,
    output logic [2:0]                              bad_lane_count_out,
    output logic [31:0]                             total_lane_errs_out,
    output logic [31:0]                             remap_events_out
);
    import VX_ucie_pkg::*;

    localparam int PHYS_LANES = LOGICAL_LANES + SPARE_LANES; // 64 + 4 = 68 physical lanes
    localparam int ERR_CNT_W  = 16;

    `STATIC_ASSERT(LOGICAL_LANES == 64, ("LOGICAL_LANES must be 64"))
    `STATIC_ASSERT(SPARE_LANES == 4, ("SPARE_LANES must be 4"))

    // Per-physical-lane BER error accumulator, sliding window counter, and latched fault mask
    logic [PHYS_LANES-1:0][ERR_CNT_W-1:0] lane_err_cnt_q;
    logic [PHYS_LANES-1:0][7:0]           lane_eye_filt_q;
    logic [PHYS_LANES-1:0]                lane_ber_fault_q;
    logic [PHYS_LANES-1:0]                lane_eye_fault_q;
    logic [PHYS_LANES-1:0]                lane_fault_raw_w;
    logic [PHYS_LANES-1:0]                active_bad_mask_q;
    logic [LOGICAL_LANES-1:0][6:0]        remap_table_q;
    logic [SPARE_LANES-1:0]               spare_used_q;
    logic                                 remap_active_q;
    logic                                 degraded_q;
    logic                                 exhausted_q;
    logic                                 retrain_req_q;
    logic [2:0]                           bad_cnt_q;
    logic [31:0]                          total_errs_q;
    logic [31:0]                          remap_events_q;
    logic [7:0]                           window_tick_q;
    logic                                 training_window_w;
    logic                                 pending_fault_change_w;

    assign training_window_w = (ltssm_state == UCIE_LTSSM_MBINIT) ||
                               (ltssm_state == UCIE_LTSSM_MBTRAIN) ||
                               (ltssm_state == UCIE_LTSSM_RETRAIN) ||
                               force_remap_req;

    // Combine BER threshold violation and eye-margin collapse per physical lane
    genvar g_p;
    generate
        for (g_p = 0; g_p < PHYS_LANES; ++g_p) begin : g_phys_fault
            assign lane_fault_raw_w[g_p] = lane_ber_fault_q[g_p] || lane_eye_fault_q[g_p];
        end
    endgenerate

    assign pending_fault_change_w = (lane_fault_raw_w != active_bad_mask_q);

    // Combinational shift-around spare-lane allocator over 68 physical lanes -> 64 logical lanes
    // Scans physical lanes 0..67 in order, assigning the first 64 healthy lanes to logical 0..63.
    // Any bad physical lane is skipped and its logical index shifts upward into spare lanes 64..67.
    logic [LOGICAL_LANES-1:0][6:0] next_remap_w;
    logic [SPARE_LANES-1:0]        next_spare_used_w;
    logic                          next_remap_active_w;
    logic                          next_degraded_w;
    logic                          next_exhausted_w;
    logic [2:0]                    next_bad_cnt_w;

    always_comb begin
        int assigned_cnt;
        int bad_total;
        logic [6:0] last_fallback;

        assigned_cnt        = 0;
        bad_total           = 0;
        next_spare_used_w   = '0;
        next_remap_active_w = 1'b0;
        next_degraded_w     = 1'b0;
        next_exhausted_w    = 1'b0;
        last_fallback       = 7'(PHYS_LANES - 1);

        for (int l = 0; l < LOGICAL_LANES; ++l) begin
            next_remap_w[l] = last_fallback;
        end

        // Count faulty physical lanes
        for (int p = 0; p < PHYS_LANES; ++p) begin
            if (lane_fault_raw_w[p]) begin
                bad_total = bad_total + 1;
            end
        end

        // Allocate healthy physical lanes greedily in ascending physical order
        for (int p = 0; p < PHYS_LANES; ++p) begin
            if (!lane_fault_raw_w[p] && (assigned_cnt < LOGICAL_LANES)) begin
                next_remap_w[assigned_cnt] = 7'(p);
                if (p >= LOGICAL_LANES) begin
                    next_spare_used_w[p - LOGICAL_LANES] = 1'b1;
                    next_remap_active_w = 1'b1;
                end
                if (7'(p) != 7'(assigned_cnt)) begin
                    next_remap_active_w = 1'b1;
                end
                assigned_cnt = assigned_cnt + 1;
            end
        end

        // If more than SPARE_LANES physical lanes failed, fill remaining logical slots with
        // faulty physical lanes (already pre-filled with last_fallback beyond that) and flag exhausted
        if (assigned_cnt < LOGICAL_LANES) begin
            next_exhausted_w = 1'b1;
            next_degraded_w  = 1'b1;
            for (int p = 0; p < PHYS_LANES; ++p) begin
                if (lane_fault_raw_w[p] && (assigned_cnt < LOGICAL_LANES)) begin
                    next_remap_w[assigned_cnt] = 7'(p);
                    assigned_cnt = assigned_cnt + 1;
                end
            end
        end else if (bad_total > 0) begin
            next_degraded_w = 1'b1;
        end

        next_bad_cnt_w = (bad_total > 7) ? 3'd7 : 3'(bad_total);
    end

    // Deterministic per-lane walking-XOR signature generator for offline/retrain lane BIST
    function automatic logic [7:0] gen_lane_bist_byte(
        input logic [6:0] phys_idx,
        input logic [7:0] epoch
    );
        logic [7:0] idx_b;
        logic [7:0] rot_b;
        idx_b = {1'b0, phys_idx};
        rot_b = {epoch[4:0], epoch[7:5]};
        return (idx_b ^ rot_b ^ 8'hA5);
    endfunction

    // Reverse physical-to-logical remap lookup table and per-lane eye min-watermark
    logic [PHYS_LANES-1:0][6:0]    rev_remap_q;
    logic [PHYS_LANES-1:0]         rev_remap_valid_q;
    logic [PHYS_LANES-1:0][7:0]    lane_eye_min_q;
    logic [PHYS_LANES-1:0][3:0]    lane_burst_cnt_q;
    logic [PHYS_LANES-1:0]         lane_burst_fault_q;
    logic [PHYS_LANES-1:0]         bist_mismatch_w;
    logic [7:0]                    bist_epoch_q;
    logic [31:0]                   bist_err_cnt_q;
    logic [3:0][15:0]              group_health_vec_w;
    logic [3:0]                    group_degraded_w;
    logic [PHYS_LANES-1:0][6:0]    next_rev_remap_w;
    logic [PHYS_LANES-1:0]         next_rev_valid_w;
    logic                          remap_bijective_w;
    logic [2:0]                    healthy_spares_w;

    always_comb begin
        for (int p = 0; p < PHYS_LANES; ++p) begin
            bist_mismatch_w[p] = (ltssm_state == UCIE_LTSSM_MBTRAIN) &&
                                 (rx_phys_bytes[p] != gen_lane_bist_byte(7'(p), bist_epoch_q));
        end
    end

    always_comb begin
        logic [PHYS_LANES-1:0] seen_phys;
        logic [2:0]            sp_cnt;
        seen_phys         = '0;
        remap_bijective_w = 1'b1;
        sp_cnt            = 3'd0;
        for (int p = 0; p < PHYS_LANES; ++p) begin
            next_rev_remap_w[p] = 7'd0;
            next_rev_valid_w[p] = 1'b0;
            if ((p >= LOGICAL_LANES) && !lane_fault_raw_w[p]) begin
                sp_cnt = sp_cnt + 3'd1;
            end
        end
        healthy_spares_w = sp_cnt;
        for (int l = 0; l < LOGICAL_LANES; ++l) begin
            logic [6:0] p_idx;
            p_idx = next_remap_w[l];
            if (p_idx < 7'(PHYS_LANES)) begin
                if (seen_phys[p_idx]) begin
                    remap_bijective_w = 1'b0;
                end
                seen_phys[p_idx]        = 1'b1;
                next_rev_remap_w[p_idx] = 7'(l);
                next_rev_valid_w[p_idx] = 1'b1;
            end else begin
                remap_bijective_w = 1'b0;
            end
        end
    end

    // Sequential BER/eye filtering, fault latching, and training-window remap table commit
    always_ff @(posedge clk) begin
        if (reset) begin
            for (int p = 0; p < PHYS_LANES; ++p) begin
                lane_err_cnt_q[p]     <= '0;
                lane_eye_filt_q[p]    <= 8'd32;
                lane_eye_min_q[p]     <= 8'd32;
                lane_burst_cnt_q[p]   <= 4'd0;
                lane_burst_fault_q[p] <= 1'b0;
                lane_ber_fault_q[p]   <= 1'b0;
                lane_eye_fault_q[p]   <= 1'b0;
                rev_remap_q[p]        <= (p < LOGICAL_LANES) ? 7'(p) : 7'd0;
                rev_remap_valid_q[p]  <= (p < LOGICAL_LANES);
            end
            active_bad_mask_q <= '0;
            for (int l = 0; l < LOGICAL_LANES; ++l) begin
                remap_table_q[l] <= 7'(l);
            end
            spare_used_q   <= '0;
            remap_active_q <= 1'b0;
            degraded_q     <= 1'b0;
            exhausted_q    <= 1'b0;
            retrain_req_q  <= 1'b0;
            bad_cnt_q      <= 3'd0;
            total_errs_q   <= 32'd0;
            remap_events_q <= 32'd0;
            window_tick_q  <= 8'd0;
            bist_epoch_q   <= 8'd0;
            bist_err_cnt_q <= 32'd0;
        end else begin
            logic [6:0] step_err_sum;
            step_err_sum = 7'd0;
            if (ltssm_state == UCIE_LTSSM_MBTRAIN) begin
                bist_epoch_q <= bist_epoch_q + 8'd1;
                if (|bist_mismatch_w) begin
                    bist_err_cnt_q <= bist_err_cnt_q + 32'd1;
                end
            end

            if (clear_err_cnts) begin
                for (int p = 0; p < PHYS_LANES; ++p) begin
                    lane_err_cnt_q[p]     <= '0;
                    lane_eye_min_q[p]     <= lane_eye_filt_q[p];
                    lane_burst_cnt_q[p]   <= 4'd0;
                    lane_burst_fault_q[p] <= 1'b0;
                    lane_ber_fault_q[p]   <= 1'b0;
                    lane_eye_fault_q[p]   <= 1'b0;
                end
                window_tick_q <= 8'd0;
                retrain_req_q <= 1'b0;
            end else if (sample_valid) begin
                window_tick_q <= window_tick_q + 8'd1;
                for (int p = 0; p < PHYS_LANES; ++p) begin
                    logic [ERR_CNT_W-1:0] next_err_c;
                    logic [7:0]           avg_eye;

                    // Exponential moving average on eye margin: (3*old + new)/4
                    avg_eye = 8'(({2'b00, lane_eye_filt_q[p]} * 10'd3 + {2'b00, lane_eye_margin_mv[p]}) >> 2);
                    lane_eye_filt_q[p] <= avg_eye;
                    if (lane_eye_margin_mv[p] < lane_eye_min_q[p]) begin
                        lane_eye_min_q[p] <= lane_eye_margin_mv[p];
                    end

                    if (lane_err_pulse[p]) begin
                        step_err_sum = step_err_sum + 7'd1;
                        if (lane_burst_cnt_q[p] < 4'hF) begin
                            lane_burst_cnt_q[p] <= lane_burst_cnt_q[p] + 4'd1;
                        end
                        if (lane_burst_cnt_q[p] >= 4'd3) begin
                            lane_burst_fault_q[p] <= 1'b1;
                        end
                        if (lane_err_cnt_q[p] != {ERR_CNT_W{1'b1}}) begin
                            next_err_c = lane_err_cnt_q[p] + ERR_CNT_W'(1);
                        end else begin
                            next_err_c = lane_err_cnt_q[p];
                        end
                    end else begin
                        if (lane_burst_cnt_q[p] > 4'd0) begin
                            lane_burst_cnt_q[p] <= lane_burst_cnt_q[p] - 4'd1;
                        end
                        if ((window_tick_q == 8'hFF) && (lane_err_cnt_q[p] != '0) && !lane_ber_fault_q[p]) begin
                            // Leak healthy lanes slightly across long windows so transient noise decays
                            next_err_c = lane_err_cnt_q[p] - ERR_CNT_W'(1);
                        end else begin
                            next_err_c = lane_err_cnt_q[p];
                        end
                    end

                    lane_err_cnt_q[p] <= next_err_c;
                    if ((next_err_c >= ERR_CNT_W'(BER_THRESH)) || lane_burst_fault_q[p]) begin
                        lane_ber_fault_q[p] <= 1'b1;
                    end
                    if ((avg_eye < 8'(EYE_MIN_MV)) && (lane_eye_margin_mv[p] < 8'(EYE_MIN_MV))) begin
                        lane_eye_fault_q[p] <= 1'b1;
                    end else if (avg_eye >= 8'(EYE_MIN_MV + 4)) begin
                        lane_eye_fault_q[p] <= 1'b0;
                    end
                end
                total_errs_q <= total_errs_q + {25'd0, step_err_sum};
            end

            // Request retrain if a newly detected fault has not yet been committed into remap_table_q
            if (pending_fault_change_w && !training_window_w) begin
                retrain_req_q <= 1'b1;
            end else if (training_window_w) begin
                retrain_req_q <= 1'b0;
            end

            // Commit updated shift-around remap table during MBINIT / MBTRAIN / RETRAIN
            if (training_window_w && (pending_fault_change_w || force_remap_req)) begin
                active_bad_mask_q <= lane_fault_raw_w;
                remap_table_q     <= next_remap_w;
                rev_remap_q       <= next_rev_remap_w;
                rev_remap_valid_q <= next_rev_valid_w;
                spare_used_q      <= next_spare_used_w;
                remap_active_q    <= next_remap_active_w;
                degraded_q        <= next_degraded_w;
                exhausted_q       <= next_exhausted_w;
                bad_cnt_q         <= next_bad_cnt_w;
                if (pending_fault_change_w) begin
                    remap_events_q <= remap_events_q + 32'd1;
                end
            end
        end
    end

    // Datapath TX logical-to-physical scatter & RX physical-to-logical gather
    always_comb begin
        for (int p = 0; p < PHYS_LANES; ++p) begin
            if (rev_remap_valid_q[p]) begin
                tx_phys_bytes[p] = tx_logical_bytes[rev_remap_q[p][5:0]];
            end else begin
                tx_phys_bytes[p] = 8'h00;
            end
        end
        for (int l = 0; l < LOGICAL_LANES; ++l) begin
            logic [6:0] phys_idx;
            phys_idx = remap_table_q[l];
            if (phys_idx < 7'(PHYS_LANES)) begin
                rx_logical_bytes[l] = rx_phys_bytes[phys_idx];
            end else begin
                rx_logical_bytes[l] = 8'h00;
            end
        end
    end

    // Per-logical-lane health status, eye quality tiering, and 16-lane quadrant group degradation summary
    logic [7:0] healthy_lane_count_w;
    logic [7:0] marginal_eye_count_w;

    always_comb begin
        logic [7:0] h_cnt;
        logic [7:0] m_cnt;
        h_cnt = 8'd0;
        m_cnt = 8'd0;
        for (int l = 0; l < LOGICAL_LANES; ++l) begin
            logic [6:0] phys_idx;
            phys_idx = remap_table_q[l];
            if (phys_idx < 7'(PHYS_LANES)) begin
                lane_health_mask[l] = !active_bad_mask_q[phys_idx] && !lane_fault_raw_w[phys_idx];
                if (lane_health_mask[l]) begin
                    h_cnt = h_cnt + 8'd1;
                    if (lane_eye_filt_q[phys_idx] < 8'(EYE_MIN_MV + 8)) begin
                        m_cnt = m_cnt + 8'd1;
                    end
                end
            end else begin
                lane_health_mask[l] = 1'b0;
            end
        end
        healthy_lane_count_w = h_cnt;
        marginal_eye_count_w = m_cnt;
        for (int g = 0; g < 4; ++g) begin
            group_health_vec_w[g] = lane_health_mask[g*16 +: 16];
            group_degraded_w[g]   = ~(&group_health_vec_w[g]);
        end
    end

    logic [6:0] bad_popcnt_w;
    always_comb begin
        logic [6:0] bc;
        bc = 7'd0;
        for (int p = 0; p < PHYS_LANES; ++p) begin
            bc = bc + {6'd0, active_bad_mask_q[p]};
        end
        bad_popcnt_w = bc;
    end

    `RUNTIME_ASSERT(remap_bijective_w, ("Lane remap allocator produced non-bijective mapping"))
    `RUNTIME_ASSERT((bad_popcnt_w <= 7'(SPARE_LANES)) || exhausted_q,
                    ("Repair exhausted flag must assert when bad lanes exceed spare pool"))

    assign lane_remap_idx       = remap_table_q;
    assign lane_bad_mask        = active_bad_mask_q;
    assign spare_used_mask      = spare_used_q;
    assign remap_active_out     = remap_active_q;
    assign degraded_mode_out    = degraded_q;
    assign repair_exhausted_out = exhausted_q;
    assign retrain_needed_out   = retrain_req_q;
    assign bad_lane_count_out   = bad_cnt_q;
    assign total_lane_errs_out  = total_errs_q;
    assign remap_events_out     = remap_events_q;

    `UNUSED_VAR (lane_eye_min_q)
    `UNUSED_VAR (group_degraded_w)
    `UNUSED_VAR (remap_bijective_w)
    `UNUSED_VAR (healthy_spares_w)
    `UNUSED_VAR (bist_err_cnt_q)
    `UNUSED_VAR (healthy_lane_count_w)
    `UNUSED_VAR (marginal_eye_count_w)
    `UNUSED_VAR (bad_popcnt_w)

endmodule
