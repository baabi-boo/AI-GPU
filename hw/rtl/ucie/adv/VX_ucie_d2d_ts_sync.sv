// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_d2d_ts_sync #(
    parameter int TS_W           = 64,
    parameter int SYNC_PERIOD    = 64,
    parameter int DRIFT_THRESH   = 8,
    parameter int RTT_AVG_SHIFT  = 2
) (
    input  logic                        clk,
    input  logic                        reset,
    input  logic                        die_id,
    input  logic                        link_up,
    input  logic                        sync_enable,
    input  logic                        manual_ping_req,
    // Sideband timestamp ping/pong exchange interface
    output logic                        sb_ping_tx_valid,
    input  logic                        sb_ping_tx_ready,
    output logic [TS_W-1:0]             sb_ping_tx_ts,
    output logic                        sb_ping_is_pong,
    input  logic                        sb_ping_rx_valid,
    input  logic [TS_W-1:0]             sb_ping_rx_ts,
    input  logic                        sb_ping_rx_is_pong,
    // Synchronized die-pair timestamp & RTT calibration outputs
    output logic [TS_W-1:0]             local_ts_out,
    output logic [TS_W-1:0]             sync_ts_out,
    output logic signed [TS_W-1:0]      offset_comp_out,
    output logic [15:0]                 rtt_last_cycles_out,
    output logic [15:0]                 rtt_avg_cycles_out,
    output logic [15:0]                 rtt_min_cycles_out,
    output logic [15:0]                 rtt_max_cycles_out,
    output logic                        sync_locked_out,
    output logic                        drift_alarm_out,
    output logic [31:0]                 sync_exch_cnt_out,
    output logic [31:0]                 drift_alarm_cnt_out
);
    `STATIC_ASSERT(TS_W == 64, ("TS_W must be 64"))
    `STATIC_ASSERT(SYNC_PERIOD >= 8, ("SYNC_PERIOD must be >= 8"))
    `STATIC_ASSERT(RTT_AVG_SHIFT >= 1 && RTT_AVG_SHIFT <= 4, ("RTT_AVG_SHIFT must be in [1..4]"))

    typedef enum logic [1:0] {
        SYNC_IDLE      = 2'd0,
        SYNC_WAIT_PONG = 2'd1,
        SYNC_RESP_PONG = 2'd2
    } sync_state_e;

    sync_state_e state_q;

    // Free-running local monotonic cycle counter and offset-compensated global timestamp
    logic [TS_W-1:0]        local_cnt_q;
    logic signed [TS_W-1:0] offset_q;
    logic [TS_W-1:0]        t1_tx_ts_q;
    logic [TS_W-1:0]        peer_rx_ts_q;
    logic [15:0]            period_cnt_q;
    logic [15:0]            wait_timeout_q;

    logic [15:0]            rtt_last_q;
    logic [15:0]            rtt_avg_q;
    logic [15:0]            rtt_min_q;
    logic [15:0]            rtt_max_q;
    logic [15:0]            rtt_jitter_q;
    logic [15:0]            rtt_prev_q;
    logic [3:0][15:0]       rtt_hist_q;
    logic [1:0]             rtt_hist_ptr_q;
    logic                   rtt_valid_q;
    logic [2:0]             lock_streak_q;
    logic                   sync_locked_q;
    logic                   drift_alarm_q;
    logic [31:0]            sync_exch_cnt_q;
    logic [31:0]            drift_alarm_cnt_q;
    logic [31:0]            ping_timeout_cnt_q;
    logic [31:0]            outlier_drop_cnt_q;
    logic signed [31:0]     drift_rate_ppm_q;

    // 3-tap median helper to reject single-sample RTT spikes caused by transient sideband stalls
    function automatic logic [15:0] median3_u16(
        input logic [15:0] a,
        input logic [15:0] b,
        input logic [15:0] c
    );
        if ((a <= b && b <= c) || (c <= b && b <= a)) begin
            return b;
        end else if ((b <= a && a <= c) || (c <= a && a <= b)) begin
            return a;
        end else begin
            return c;
        end
    endfunction

    // Leader die (die_id == 0) drives reference time; follower die (die_id == 1) aligns offset
    logic                   is_leader_w;
    logic                   ping_due_w;
    logic                   tx_req_valid_w;
    logic [TS_W-1:0]        tx_req_ts_w;
    logic                   tx_req_pong_w;

    assign is_leader_w = !die_id;
    assign ping_due_w  = link_up && sync_enable && ((period_cnt_q >= 16'(SYNC_PERIOD - 1)) || manual_ping_req);

    always_comb begin
        tx_req_valid_w = 1'b0;
        tx_req_ts_w    = local_cnt_q;
        tx_req_pong_w  = 1'b0;

        if (link_up && sync_enable) begin
            if (state_q == SYNC_RESP_PONG) begin
                tx_req_valid_w = 1'b1;
                tx_req_ts_w    = local_cnt_q;
                tx_req_pong_w  = 1'b1;
            end else if ((state_q == SYNC_IDLE) && ping_due_w && !sb_ping_rx_valid) begin
                tx_req_valid_w = 1'b1;
                tx_req_ts_w    = local_cnt_q;
                tx_req_pong_w  = 1'b0;
            end
        end
    end

    assign sb_ping_tx_valid = tx_req_valid_w;
    assign sb_ping_tx_ts    = tx_req_ts_w;
    assign sb_ping_is_pong  = tx_req_pong_w;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q            <= SYNC_IDLE;
            local_cnt_q        <= 64'd0;
            offset_q           <= 64'sd0;
            t1_tx_ts_q         <= 64'd0;
            peer_rx_ts_q       <= 64'd0;
            period_cnt_q       <= 16'd0;
            wait_timeout_q     <= 16'd0;
            rtt_last_q         <= 16'd0;
            rtt_avg_q          <= 16'd0;
            rtt_min_q          <= 16'hFFFF;
            rtt_max_q          <= 16'd0;
            rtt_jitter_q       <= 16'd0;
            rtt_prev_q         <= 16'd0;
            for (int k = 0; k < 4; ++k) begin
                rtt_hist_q[k] <= 16'd0;
            end
            rtt_hist_ptr_q     <= 2'd0;
            rtt_valid_q        <= 1'b0;
            lock_streak_q      <= 3'd0;
            sync_locked_q      <= 1'b0;
            drift_alarm_q      <= 1'b0;
            sync_exch_cnt_q    <= 32'd0;
            drift_alarm_cnt_q  <= 32'd0;
            ping_timeout_cnt_q <= 32'd0;
            outlier_drop_cnt_q <= 32'd0;
            drift_rate_ppm_q   <= 32'sd0;
        end else begin
            local_cnt_q <= local_cnt_q + 64'd1;

            if (!link_up || !sync_enable) begin
                state_q        <= SYNC_IDLE;
                period_cnt_q   <= 16'd0;
                wait_timeout_q <= 16'd0;
                lock_streak_q  <= 3'd0;
                sync_locked_q  <= 1'b0;
                drift_alarm_q  <= 1'b0;
            end else begin
                if (period_cnt_q < 16'(SYNC_PERIOD)) begin
                    period_cnt_q <= period_cnt_q + 16'd1;
                end

                case (state_q)
                    SYNC_IDLE: begin
                        wait_timeout_q <= 16'd0;
                        if (sb_ping_rx_valid && !sb_ping_rx_is_pong) begin
                            // Received peer's PING -> latch peer's T1 and respond with PONG
                            peer_rx_ts_q <= sb_ping_rx_ts;
                            state_q      <= SYNC_RESP_PONG;
                        end else if (tx_req_valid_w && sb_ping_tx_ready && !tx_req_pong_w) begin
                            // Sent PING -> record local departure timestamp T1 and wait for PONG
                            t1_tx_ts_q   <= local_cnt_q;
                            period_cnt_q <= 16'd0;
                            state_q      <= SYNC_WAIT_PONG;
                        end
                    end

                    SYNC_RESP_PONG: begin
                        if (tx_req_valid_w && sb_ping_tx_ready && tx_req_pong_w) begin
                            // On follower die, update offset estimate if one-way RTT estimate available
                            if (!is_leader_w && rtt_valid_q) begin
                                logic signed [TS_W-1:0] half_rtt_s;
                                logic signed [TS_W-1:0] new_off_s;
                                logic signed [TS_W-1:0] delta_s;
                                logic [TS_W-1:0]        abs_delta;

                                half_rtt_s = $signed({48'd0, rtt_avg_q >> 1});
                                new_off_s  = $signed(peer_rx_ts_q) + half_rtt_s - $signed(local_cnt_q);
                                delta_s    = new_off_s - offset_q;
                                abs_delta  = (delta_s < 0) ? $unsigned(-delta_s) : $unsigned(delta_s);

                                // Slew-rate limit large step jumps after lock to suppress single-sample jitter
                                if (sync_locked_q && (abs_delta <= 64'(DRIFT_THRESH))) begin
                                    offset_q         <= offset_q + (delta_s >>> 1);
                                    drift_rate_ppm_q <= 32'(delta_s);
                                    if (lock_streak_q < 3'd7) begin
                                        lock_streak_q <= lock_streak_q + 3'd1;
                                    end
                                end else begin
                                    offset_q         <= new_off_s;
                                    drift_rate_ppm_q <= 32'(delta_s);
                                end

                                if (sync_locked_q && (abs_delta > 64'(DRIFT_THRESH))) begin
                                    drift_alarm_q     <= 1'b1;
                                    drift_alarm_cnt_q <= drift_alarm_cnt_q + 32'd1;
                                    lock_streak_q     <= 3'd0;
                                end else begin
                                    drift_alarm_q <= 1'b0;
                                end
                                sync_locked_q <= 1'b1;
                            end else if (is_leader_w) begin
                                sync_locked_q <= 1'b1;
                                drift_alarm_q <= 1'b0;
                            end
                            sync_exch_cnt_q <= sync_exch_cnt_q + 32'd1;
                            state_q         <= SYNC_IDLE;
                        end
                    end

                    SYNC_WAIT_PONG: begin
                        if (sb_ping_rx_valid && sb_ping_rx_is_pong) begin
                            logic [TS_W-1:0]        raw_rtt;
                            logic [15:0]            meas_rtt;
                            logic [15:0]            filt_rtt;
                            logic [15:0]            next_avg;
                            logic [15:0]            inst_jit;
                            logic signed [TS_W-1:0] half_rtt_s;
                            logic signed [TS_W-1:0] new_off_s;
                            logic signed [TS_W-1:0] delta_s;
                            logic [TS_W-1:0]        abs_delta;

                            raw_rtt  = local_cnt_q - t1_tx_ts_q;
                            meas_rtt = (raw_rtt > 64'h0000_FFFF) ? 16'hFFFF : raw_rtt[15:0];

                            rtt_hist_q[rtt_hist_ptr_q] <= meas_rtt;
                            rtt_hist_ptr_q             <= rtt_hist_ptr_q + 2'd1;
                            rtt_last_q                 <= meas_rtt;
                            rtt_prev_q                 <= rtt_valid_q ? rtt_last_q : meas_rtt;
                            rtt_valid_q                <= 1'b1;

                            if (!rtt_valid_q) begin
                                filt_rtt     = meas_rtt;
                                next_avg     = meas_rtt;
                                rtt_min_q    <= meas_rtt;
                                rtt_max_q    <= meas_rtt;
                                rtt_jitter_q <= 16'd0;
                            end else begin
                                // Median-of-3 filter rejects transient sideband jitter spikes
                                logic signed [16:0] diff_s;
                                logic signed [16:0] jit_diff_s;
                                filt_rtt = (sync_exch_cnt_q >= 32'd2) ?
                                           median3_u16(meas_rtt, rtt_last_q, rtt_prev_q) : meas_rtt;
                                if (meas_rtt > (rtt_avg_q << 1) && (rtt_avg_q > 16'd2)) begin
                                    outlier_drop_cnt_q <= outlier_drop_cnt_q + 32'd1;
                                end
                                diff_s     = $signed({1'b0, filt_rtt}) - $signed({1'b0, rtt_avg_q});
                                next_avg   = 16'($signed({1'b0, rtt_avg_q}) + (diff_s >>> RTT_AVG_SHIFT));
                                inst_jit   = (meas_rtt >= rtt_prev_q) ? (meas_rtt - rtt_prev_q) : (rtt_prev_q - meas_rtt);
                                jit_diff_s = $signed({1'b0, inst_jit}) - $signed({1'b0, rtt_jitter_q});
                                rtt_jitter_q <= 16'($signed({1'b0, rtt_jitter_q}) + (jit_diff_s >>> 2));
                                if (meas_rtt < rtt_min_q) begin
                                    rtt_min_q <= meas_rtt;
                                end
                                if (meas_rtt > rtt_max_q) begin
                                    rtt_max_q <= meas_rtt;
                                end
                            end
                            rtt_avg_q       <= next_avg;
                            sync_exch_cnt_q <= sync_exch_cnt_q + 32'd1;

                            if (!is_leader_w) begin
                                half_rtt_s = $signed({48'd0, filt_rtt >> 1});
                                new_off_s  = $signed(sb_ping_rx_ts) + half_rtt_s - $signed(local_cnt_q);
                                delta_s    = new_off_s - offset_q;
                                abs_delta  = (delta_s < 0) ? $unsigned(-delta_s) : $unsigned(delta_s);
                                offset_q   <= new_off_s;
                                drift_rate_ppm_q <= 32'(delta_s);
                                if (sync_locked_q && (abs_delta > 64'(DRIFT_THRESH))) begin
                                    drift_alarm_q     <= 1'b1;
                                    drift_alarm_cnt_q <= drift_alarm_cnt_q + 32'd1;
                                    lock_streak_q     <= 3'd0;
                                end else begin
                                    drift_alarm_q <= 1'b0;
                                    if (lock_streak_q < 3'd7) begin
                                        lock_streak_q <= lock_streak_q + 3'd1;
                                    end
                                end
                            end else begin
                                offset_q         <= 64'sd0;
                                drift_rate_ppm_q <= 32'sd0;
                                drift_alarm_q    <= 1'b0;
                            end
                            sync_locked_q <= 1'b1;
                            state_q       <= SYNC_IDLE;
                        end else if (sb_ping_rx_valid && !sb_ping_rx_is_pong) begin
                            // Simultaneous PING from peer: service PONG immediately
                            peer_rx_ts_q <= sb_ping_rx_ts;
                            state_q      <= SYNC_RESP_PONG;
                        end else if (wait_timeout_q >= 16'd255) begin
                            state_q            <= SYNC_IDLE;
                            wait_timeout_q     <= 16'd0;
                            ping_timeout_cnt_q <= ping_timeout_cnt_q + 32'd1;
                        end else begin
                            wait_timeout_q <= wait_timeout_q + 16'd1;
                        end
                    end

                    default: begin
                        state_q <= SYNC_IDLE;
                    end
                endcase
            end
        end
    end

    // 4-bin phase-offset delta histogram (<=1 cyc, 2..4 cyc, 5..8 cyc, >8 cyc)
    logic [3:0][31:0] phase_err_hist_q;
    logic [15:0]      rtt_spread_w;
    logic             rtt_stable_w;

    assign rtt_spread_w = rtt_valid_q ? (rtt_max_q - rtt_min_q) : 16'd0;
    assign rtt_stable_w = rtt_valid_q && (rtt_spread_w <= 16'd8) && (lock_streak_q >= 3'd2);

    always_ff @(posedge clk) begin
        if (reset) begin
            phase_err_hist_q <= '0;
        end else if (link_up && sync_enable && (state_q == SYNC_WAIT_PONG) &&
                     sb_ping_rx_valid && sb_ping_rx_is_pong && !is_leader_w) begin
            logic signed [TS_W-1:0] off_err_s;
            logic [TS_W-1:0]        abs_off_err;
            off_err_s   = $signed(sb_ping_rx_ts) + $signed({48'd0, rtt_last_q >> 1}) -
                          $signed(local_cnt_q) - offset_q;
            abs_off_err = (off_err_s < 0) ? $unsigned(-off_err_s) : $unsigned(off_err_s);
            if (abs_off_err <= 64'd1) begin
                phase_err_hist_q[0] <= phase_err_hist_q[0] + 32'd1;
            end else if (abs_off_err <= 64'd4) begin
                phase_err_hist_q[1] <= phase_err_hist_q[1] + 32'd1;
            end else if (abs_off_err <= 64'd8) begin
                phase_err_hist_q[2] <= phase_err_hist_q[2] + 32'd1;
            end else begin
                phase_err_hist_q[3] <= phase_err_hist_q[3] + 32'd1;
            end
        end
    end

    logic [31:0]      lock_loss_cnt_q;
    logic             prev_locked_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            lock_loss_cnt_q <= 32'd0;
            prev_locked_q   <= 1'b0;
        end else begin
            prev_locked_q <= sync_locked_q;
            if (prev_locked_q && !sync_locked_q) begin
                lock_loss_cnt_q <= lock_loss_cnt_q + 32'd1;
            end
        end
    end

    `RUNTIME_ASSERT((!rtt_valid_q || (rtt_min_q <= rtt_max_q)), ("RTT min/max invariant violated"))

    logic signed [TS_W-1:0] sync_ts_signed_w;
    assign sync_ts_signed_w   = $signed(local_cnt_q) + offset_q;

    assign local_ts_out        = local_cnt_q;
    assign sync_ts_out         = $unsigned(sync_ts_signed_w);
    assign offset_comp_out     = offset_q;
    assign rtt_last_cycles_out = rtt_last_q;
    assign rtt_avg_cycles_out  = rtt_avg_q;
    assign rtt_min_cycles_out  = rtt_valid_q ? rtt_min_q : 16'd0;
    assign rtt_max_cycles_out  = rtt_max_q;
    assign sync_locked_out     = sync_locked_q;
    assign drift_alarm_out     = drift_alarm_q;
    assign sync_exch_cnt_out   = sync_exch_cnt_q;
    assign drift_alarm_cnt_out = drift_alarm_cnt_q;

    `UNUSED_VAR (rtt_jitter_q)
    `UNUSED_VAR (lock_streak_q)
    `UNUSED_VAR (ping_timeout_cnt_q)
    `UNUSED_VAR (outlier_drop_cnt_q)
    `UNUSED_VAR (rtt_hist_q)
    `UNUSED_VAR (drift_rate_ppm_q)
    `UNUSED_VAR (phase_err_hist_q)
    `UNUSED_VAR (rtt_stable_w)
    `UNUSED_VAR (lock_loss_cnt_q)

endmodule
