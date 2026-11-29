// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_link_diag_mon #(
    parameter int HIST_DEPTH       = 16,
    parameter int WINDOW_CYCLES    = 64,
    parameter int RETRY_STORM_LIM  = 4
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic [63:0]                       sync_ts_in,
    input  VX_ucie_pkg::ucie_ltssm_state_e    ltssm_state,
    input  logic                              link_up,
    input  logic                              tx_flit_fire,
    input  logic                              rx_flit_fire,
    input  logic                              retry_event,
    input  logic                              retrain_event,
    input  logic                              fec_corr_event,
    input  logic                              fec_uncorr_event,
    input  logic                              auth_fail_event,
    input  logic                              lane_degraded,
    // Ring-buffer readout interface
    input  logic [3:0]                        hist_rd_idx,
    output VX_ucie_pkg::ucie_ltssm_state_e    hist_rd_prev_state,
    output VX_ucie_pkg::ucie_ltssm_state_e    hist_rd_next_state,
    output logic [63:0]                       hist_rd_timestamp,
    output logic [4:0]                        hist_count_out,
    output logic [3:0]                        hist_wr_ptr_out,
    // Sliding-window utilization, retry-storm & consolidated link health
    output logic [7:0]                        tx_util_pct_out,
    output logic [7:0]                        rx_util_pct_out,
    output logic [15:0]                       window_retry_cnt_out,
    output logic                              retry_storm_alert_out,
    output logic [7:0]                        link_health_score_out,
    output logic [31:0]                       ltssm_trans_cnt_out,
    output logic [31:0]                       retry_storm_cnt_out,
    output logic [63:0]                       diag_summary_out
);
    import VX_ucie_pkg::*;

    `STATIC_ASSERT(HIST_DEPTH == 16, ("HIST_DEPTH must be 16"))
    `STATIC_ASSERT((WINDOW_CYCLES >= 16) && (WINDOW_CYCLES <= 255), ("WINDOW_CYCLES out of range"))

    typedef struct packed {
        ucie_ltssm_state_e prev_state;
        ucie_ltssm_state_e next_state;
        logic [63:0]       timestamp;
    } ltssm_hist_entry_t;

    // 16-entry LTSSM state-transition ring buffer
    ltssm_hist_entry_t hist_ring_q [HIST_DEPTH];
    logic [3:0]        hist_wr_ptr_q;
    logic [4:0]        hist_occ_q;
    ucie_ltssm_state_e prev_ltssm_q;
    logic [31:0]       trans_cnt_q;

    // Sliding window sub-epoch tracking (4 sub-buckets of WINDOW_CYCLES/4 cycles each)
    localparam int SUB_WIN_CYCLES = WINDOW_CYCLES / 4;

    logic [7:0]  sub_tick_q;
    logic [7:0]  sub_tx_cnt_q;
    logic [7:0]  sub_rx_cnt_q;
    logic [7:0]  sub_retry_cnt_q;

    logic [7:0]  bucket_tx_q    [4];
    logic [7:0]  bucket_rx_q    [4];
    logic [7:0]  bucket_retry_q [4];

    logic [9:0]  win_tx_sum_w;
    logic [9:0]  win_rx_sum_w;
    logic [9:0]  win_retry_sum_w;

    logic [7:0]  tx_util_pct_q;
    logic [7:0]  rx_util_pct_q;
    logic [15:0] win_retry_cnt_q;
    logic        retry_storm_q;
    logic [31:0] retry_storm_cnt_q;

    // Sticky/decaying error severity accumulators for health scoring (0..100)
    logic [7:0]  fec_corr_pen_q;
    logic [7:0]  uncorr_pen_q;
    logic [7:0]  auth_pen_q;
    logic [7:0]  retrain_pen_q;
    logic [7:0]  health_score_w;
    logic [7:0]  health_score_q;

    // LTSSM state residency cycle counters (11 states), peak utilization watermarks, uptime/downtime
    logic [10:0][31:0] state_residency_q;
    logic [7:0]        peak_tx_util_q;
    logic [7:0]        peak_rx_util_q;
    logic [7:0]        min_health_score_q;
    logic [31:0]       link_up_cycles_q;
    logic [31:0]       link_down_cycles_q;
    logic [31:0]       fec_corr_evt_cnt_q;
    logic [31:0]       fec_uncorr_evt_cnt_q;
    logic [31:0]       auth_fail_evt_cnt_q;
    logic [31:0]       unexpected_trans_cnt_q;
    logic [7:0]        prev_tx_util_q;
    logic signed [8:0] tx_util_trend_q;

    // Classify whether an LTSSM state transition follows standard UCIe 2.0 progression
    function automatic logic is_expected_ltssm_trans(
        input ucie_ltssm_state_e prev_s,
        input ucie_ltssm_state_e next_s
    );
        if ((next_s == UCIE_LTSSM_RESET) || (next_s == UCIE_LTSSM_DISABLED) || (next_s == UCIE_LTSSM_LINKERROR)) begin
            return 1'b1;
        end
        case (prev_s)
            UCIE_LTSSM_RESET:     return (next_s == UCIE_LTSSM_SBINIT);
            UCIE_LTSSM_SBINIT:    return (next_s == UCIE_LTSSM_MBINIT);
            UCIE_LTSSM_MBINIT:    return (next_s == UCIE_LTSSM_MBTRAIN);
            UCIE_LTSSM_MBTRAIN:   return (next_s == UCIE_LTSSM_LINKINIT);
            UCIE_LTSSM_LINKINIT:  return (next_s == UCIE_LTSSM_ACTIVE) || (next_s == UCIE_LTSSM_RETRAIN);
            UCIE_LTSSM_ACTIVE:    return (next_s == UCIE_LTSSM_L1) || (next_s == UCIE_LTSSM_L2) || (next_s == UCIE_LTSSM_RETRAIN);
            UCIE_LTSSM_L1:        return (next_s == UCIE_LTSSM_ACTIVE) || (next_s == UCIE_LTSSM_L2) || (next_s == UCIE_LTSSM_RETRAIN);
            UCIE_LTSSM_L2:        return (next_s == UCIE_LTSSM_SBINIT) || (next_s == UCIE_LTSSM_ACTIVE) || (next_s == UCIE_LTSSM_RETRAIN);
            UCIE_LTSSM_RETRAIN:   return (next_s == UCIE_LTSSM_MBTRAIN) || (next_s == UCIE_LTSSM_LINKINIT) || (next_s == UCIE_LTSSM_ACTIVE);
            default:              return 1'b1;
        endcase
    endfunction

    // Compute sliding-window sums across the 4 sub-buckets plus live partial bucket
    always_comb begin
        win_tx_sum_w    = {2'b00, sub_tx_cnt_q};
        win_rx_sum_w    = {2'b00, sub_rx_cnt_q};
        win_retry_sum_w = {2'b00, sub_retry_cnt_q};
        for (int b = 0; b < 3; ++b) begin
            win_tx_sum_w    = win_tx_sum_w + {2'b00, bucket_tx_q[b]};
            win_rx_sum_w    = win_rx_sum_w + {2'b00, bucket_rx_q[b]};
            win_retry_sum_w = win_retry_sum_w + {2'b00, bucket_retry_q[b]};
        end
    end

    // Convert 0..WINDOW_CYCLES activity counts to 0..100 percentage
    function automatic logic [7:0] calc_util_pct(
        input logic [9:0] count
    );
        logic [17:0] scaled;
        logic [17:0] pct;
        scaled = {8'd0, count} * 18'd100;
        pct    = scaled / 18'(WINDOW_CYCLES);
        return (pct > 18'd100) ? 8'd100 : pct[7:0];
    endfunction

    // Compute consolidated 0..100 link health score from link state, storms, FEC, auth, lane health
    always_comb begin
        logic signed [9:0] score;
        if (!link_up) begin
            score = 10'sd0;
        end else begin
            score = 10'sd100;
            if (retry_storm_q) begin
                score = score - 10'sd35;
            end else if (win_retry_cnt_q > 16'd0) begin
                score = score - $signed({4'd0, win_retry_cnt_q[5:0]});
            end
            if (lane_degraded) begin
                score = score - 10'sd15;
            end
            score = score - $signed({2'b00, fec_corr_pen_q});
            score = score - $signed({2'b00, uncorr_pen_q});
            score = score - $signed({2'b00, auth_pen_q});
            score = score - $signed({2'b00, retrain_pen_q});
        end

        if (score < 10'sd0) begin
            health_score_w = 8'd0;
        end else if (score > 10'sd100) begin
            health_score_w = 8'd100;
        end else begin
            health_score_w = score[7:0];
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int i = 0; i < HIST_DEPTH; ++i) begin
                hist_ring_q[i].prev_state <= UCIE_LTSSM_RESET;
                hist_ring_q[i].next_state <= UCIE_LTSSM_RESET;
                hist_ring_q[i].timestamp  <= 64'd0;
            end
            hist_wr_ptr_q <= 4'd0;
            hist_occ_q    <= 5'd0;
            prev_ltssm_q  <= UCIE_LTSSM_RESET;
            trans_cnt_q   <= 32'd0;

            sub_tick_q      <= 8'd0;
            sub_tx_cnt_q    <= 8'd0;
            sub_rx_cnt_q    <= 8'd0;
            sub_retry_cnt_q <= 8'd0;
            for (int b = 0; b < 4; ++b) begin
                bucket_tx_q[b]    <= 8'd0;
                bucket_rx_q[b]    <= 8'd0;
                bucket_retry_q[b] <= 8'd0;
            end

            tx_util_pct_q     <= 8'd0;
            rx_util_pct_q     <= 8'd0;
            win_retry_cnt_q   <= 16'd0;
            retry_storm_q     <= 1'b0;
            retry_storm_cnt_q <= 32'd0;

            fec_corr_pen_q       <= 8'd0;
            uncorr_pen_q         <= 8'd0;
            auth_pen_q           <= 8'd0;
            retrain_pen_q        <= 8'd0;
            health_score_q       <= 8'd0;
            peak_tx_util_q       <= 8'd0;
            peak_rx_util_q       <= 8'd0;
            min_health_score_q   <= 8'd100;
            link_up_cycles_q     <= 32'd0;
            link_down_cycles_q   <= 32'd0;
            fec_corr_evt_cnt_q     <= 32'd0;
            fec_uncorr_evt_cnt_q   <= 32'd0;
            auth_fail_evt_cnt_q    <= 32'd0;
            unexpected_trans_cnt_q <= 32'd0;
            prev_tx_util_q         <= 8'd0;
            tx_util_trend_q        <= 9'sd0;
            for (int s = 0; s < 11; ++s) begin
                state_residency_q[s] <= 32'd0;
            end
        end else begin
            // Per-state LTSSM residency & uptime/downtime tracking
            if (ltssm_state <= UCIE_LTSSM_DISABLED) begin
                state_residency_q[ltssm_state] <= state_residency_q[ltssm_state] + 32'd1;
            end
            if (link_up) begin
                link_up_cycles_q <= link_up_cycles_q + 32'd1;
            end else begin
                link_down_cycles_q <= link_down_cycles_q + 32'd1;
            end

            // Record LTSSM state transitions in 16-entry circular buffer
            if (ltssm_state != prev_ltssm_q) begin
                hist_ring_q[hist_wr_ptr_q].prev_state <= prev_ltssm_q;
                hist_ring_q[hist_wr_ptr_q].next_state <= ltssm_state;
                hist_ring_q[hist_wr_ptr_q].timestamp  <= sync_ts_in;
                hist_wr_ptr_q                         <= hist_wr_ptr_q + 4'd1;
                if (hist_occ_q < 5'(HIST_DEPTH)) begin
                    hist_occ_q <= hist_occ_q + 5'd1;
                end
                if (!is_expected_ltssm_trans(prev_ltssm_q, ltssm_state)) begin
                    unexpected_trans_cnt_q <= unexpected_trans_cnt_q + 32'd1;
                end
                prev_ltssm_q <= ltssm_state;
                trans_cnt_q  <= trans_cnt_q + 32'd1;
            end

            // Accumulate activity in current sub-bucket; rotate every SUB_WIN_CYCLES
            if (sub_tick_q >= 8'(SUB_WIN_CYCLES - 1)) begin
                bucket_tx_q[3]    <= bucket_tx_q[2];
                bucket_tx_q[2]    <= bucket_tx_q[1];
                bucket_tx_q[1]    <= bucket_tx_q[0];
                bucket_tx_q[0]    <= sub_tx_cnt_q + {7'd0, tx_flit_fire};

                bucket_rx_q[3]    <= bucket_rx_q[2];
                bucket_rx_q[2]    <= bucket_rx_q[1];
                bucket_rx_q[1]    <= bucket_rx_q[0];
                bucket_rx_q[0]    <= sub_rx_cnt_q + {7'd0, rx_flit_fire};

                bucket_retry_q[3] <= bucket_retry_q[2];
                bucket_retry_q[2] <= bucket_retry_q[1];
                bucket_retry_q[1] <= bucket_retry_q[0];
                bucket_retry_q[0] <= sub_retry_cnt_q + {7'd0, retry_event};

                sub_tick_q      <= 8'd0;
                sub_tx_cnt_q    <= 8'd0;
                sub_rx_cnt_q    <= 8'd0;
                sub_retry_cnt_q <= 8'd0;

                // Slowly decay health penalties on clean sub-window boundary
                if (!fec_corr_event && (fec_corr_pen_q > 8'd0)) begin
                    fec_corr_pen_q <= fec_corr_pen_q - 8'd1;
                end
                if (!fec_uncorr_event && (uncorr_pen_q > 8'd0)) begin
                    uncorr_pen_q <= uncorr_pen_q - 8'd2;
                end
                if (!auth_fail_event && (auth_pen_q > 8'd0)) begin
                    auth_pen_q <= auth_pen_q - 8'd2;
                end
                if (!retrain_event && (retrain_pen_q > 8'd0)) begin
                    retrain_pen_q <= retrain_pen_q - 8'd1;
                end
            end else begin
                sub_tick_q <= sub_tick_q + 8'd1;
                if (tx_flit_fire && (sub_tx_cnt_q != 8'hFF)) begin
                    sub_tx_cnt_q <= sub_tx_cnt_q + 8'd1;
                end
                if (rx_flit_fire && (sub_rx_cnt_q != 8'hFF)) begin
                    sub_rx_cnt_q <= sub_rx_cnt_q + 8'd1;
                end
                if (retry_event && (sub_retry_cnt_q != 8'hFF)) begin
                    sub_retry_cnt_q <= sub_retry_cnt_q + 8'd1;
                end
            end

            // Escalate health penalties immediately on fault events
            if (fec_corr_event) begin
                fec_corr_evt_cnt_q <= fec_corr_evt_cnt_q + 32'd1;
                if (fec_corr_pen_q < 8'd15) begin
                    fec_corr_pen_q <= fec_corr_pen_q + 8'd2;
                end
            end
            if (fec_uncorr_event) begin
                fec_uncorr_evt_cnt_q <= fec_uncorr_evt_cnt_q + 32'd1;
                uncorr_pen_q <= (uncorr_pen_q <= 8'd25) ? (uncorr_pen_q + 8'd25) : 8'd50;
            end
            if (auth_fail_event) begin
                auth_fail_evt_cnt_q <= auth_fail_evt_cnt_q + 32'd1;
                auth_pen_q <= (auth_pen_q <= 8'd30) ? (auth_pen_q + 8'd30) : 8'd60;
            end
            if (retrain_event && (retrain_pen_q < 8'd25)) begin
                retrain_pen_q <= retrain_pen_q + 8'd8;
            end

            tx_util_pct_q   <= calc_util_pct(win_tx_sum_w);
            rx_util_pct_q   <= calc_util_pct(win_rx_sum_w);
            win_retry_cnt_q <= {6'd0, win_retry_sum_w};
            prev_tx_util_q  <= tx_util_pct_q;
            tx_util_trend_q <= $signed({1'b0, tx_util_pct_q}) - $signed({1'b0, prev_tx_util_q});

            if (tx_util_pct_q > peak_tx_util_q) begin
                peak_tx_util_q <= tx_util_pct_q;
            end
            if (rx_util_pct_q > peak_rx_util_q) begin
                peak_rx_util_q <= rx_util_pct_q;
            end
            if (link_up && (health_score_w < min_health_score_q)) begin
                min_health_score_q <= health_score_w;
            end

            if ({6'd0, win_retry_sum_w} >= 16'(RETRY_STORM_LIM)) begin
                if (!retry_storm_q) begin
                    retry_storm_cnt_q <= retry_storm_cnt_q + 32'd1;
                end
                retry_storm_q <= 1'b1;
            end else begin
                retry_storm_q <= 1'b0;
            end

            health_score_q <= health_score_w;
        end
    end

    // Ring buffer readback & extended diagnostic assertions
    logic [7:0]  util_asym_diff_w;
    logic        link_asym_warn_w;
    logic        hist_wrapped_w;
    logic [31:0] cur_state_dwell_q;
    logic [31:0] max_retrain_dwell_q;
    logic [31:0] clean_win_streak_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            cur_state_dwell_q   <= 32'd0;
            max_retrain_dwell_q <= 32'd0;
            clean_win_streak_q  <= 32'd0;
        end else begin
            if (ltssm_state != prev_ltssm_q) begin
                cur_state_dwell_q <= 32'd0;
            end else begin
                cur_state_dwell_q <= cur_state_dwell_q + 32'd1;
            end
            if ((ltssm_state == UCIE_LTSSM_RETRAIN) && (cur_state_dwell_q > max_retrain_dwell_q)) begin
                max_retrain_dwell_q <= cur_state_dwell_q;
            end
            if (sub_tick_q >= 8'(SUB_WIN_CYCLES - 1)) begin
                if (!retry_storm_q && !fec_uncorr_event && !auth_fail_event) begin
                    clean_win_streak_q <= clean_win_streak_q + 32'd1;
                end else begin
                    clean_win_streak_q <= 32'd0;
                end
            end
        end
    end

    assign util_asym_diff_w = (tx_util_pct_q >= rx_util_pct_q) ?
                              (tx_util_pct_q - rx_util_pct_q) :
                              (rx_util_pct_q - tx_util_pct_q);
    assign link_asym_warn_w = link_up && (util_asym_diff_w > 8'd75) &&
                              ((tx_util_pct_q > 8'd80) || (rx_util_pct_q > 8'd80));
    assign hist_wrapped_w   = (trans_cnt_q > 32'(HIST_DEPTH));

    assign hist_rd_prev_state = hist_ring_q[hist_rd_idx].prev_state;
    assign hist_rd_next_state = hist_ring_q[hist_rd_idx].next_state;
    assign hist_rd_timestamp  = hist_ring_q[hist_rd_idx].timestamp;
    assign hist_count_out     = hist_occ_q;
    assign hist_wr_ptr_out    = hist_wr_ptr_q;

    assign tx_util_pct_out       = tx_util_pct_q;
    assign rx_util_pct_out       = rx_util_pct_q;
    assign window_retry_cnt_out  = win_retry_cnt_q;
    assign retry_storm_alert_out = retry_storm_q;
    assign link_health_score_out = health_score_q;
    assign ltssm_trans_cnt_out   = trans_cnt_q;
    assign retry_storm_cnt_out   = retry_storm_cnt_q;

    // Consolidated 64-bit diagnostic summary word:
    // [63:56] health_score, [55:48] tx_util, [47:40] rx_util, [39:36] ltssm_state,
    // [35] link_up, [34] retry_storm, [33] lane_degraded, [32] hist_full,
    // [31:16] win_retry_cnt, [15:0] trans_cnt[15:0]
    assign diag_summary_out = {
        health_score_q,
        tx_util_pct_q,
        rx_util_pct_q,
        ltssm_state,
        link_up,
        retry_storm_q,
        lane_degraded,
        (hist_occ_q == 5'(HIST_DEPTH)),
        win_retry_cnt_q,
        trans_cnt_q[15:0]
    };

    `UNUSED_VAR (state_residency_q)
    `UNUSED_VAR (peak_tx_util_q)
    `UNUSED_VAR (peak_rx_util_q)
    `UNUSED_VAR (min_health_score_q)
    `UNUSED_VAR (link_up_cycles_q)
    `UNUSED_VAR (link_down_cycles_q)
    `UNUSED_VAR (fec_corr_evt_cnt_q)
    `UNUSED_VAR (fec_uncorr_evt_cnt_q)
    `UNUSED_VAR (auth_fail_evt_cnt_q)
    `UNUSED_VAR (unexpected_trans_cnt_q)
    `UNUSED_VAR (prev_tx_util_q)
    `UNUSED_VAR (tx_util_trend_q)
    `UNUSED_VAR (link_asym_warn_w)
    `UNUSED_VAR (hist_wrapped_w)
    `UNUSED_VAR (max_retrain_dwell_q)
    `UNUSED_VAR (clean_win_streak_q)

endmodule
