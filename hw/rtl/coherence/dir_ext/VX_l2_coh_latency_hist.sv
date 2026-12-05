// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_coh_latency_hist #(
    parameter int INFLIGHT_SLOTS = 16,
    parameter int NUM_BUCKETS    = 8,
    parameter int SLIDING_WIN    = 16
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    prof_en,
    input  logic                                    clear_stats,
    input  logic [31:0]                             tail_thresh_cfg,
    // Transaction issue & snoop classification event
    input  logic                                    issue_valid,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] issue_txn_id,
    input  logic                                    issue_is_remote_die,
    input  logic                                    issue_snoop_expected,
    input  VX_l2_moesi_pkg::coh_req_op_e            issue_req_op,
    // Late snoop-triggered notification (if snoop happens after issue)
    input  logic                                    snoop_mark_valid,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] snoop_mark_txn_id,
    // Transaction completion event
    input  logic                                    done_valid,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] done_txn_id,
    input  logic                                    done_was_snooped,
    // Log-spaced 8-bucket latency histograms:
    //   [0]: <8, [1]: 8..15, [2]: 16..31, [3]: 32..63,
    //   [4]: 64..127, [5]: 128..255, [6]: 256..511, [7]: >=512 cycles
    output logic [NUM_BUCKETS-1:0][31:0]            local_hist_bins_out,
    output logic [NUM_BUCKETS-1:0][31:0]            snoop_hist_bins_out,
    output logic [NUM_BUCKETS-1:0][31:0]            remote_hist_bins_out,
    // Latency watermarks, sliding-window mean, tail outliers & profiler counters
    output logic [31:0]                             lat_max_cycles_out,
    output logic [31:0]                             lat_min_cycles_out,
    output logic [31:0]                             lat_local_max_out,
    output logic [31:0]                             lat_snoop_max_out,
    output logic [31:0]                             lat_remote_max_out,
    output logic [31:0]                             lat_last_cycles_out,
    output logic [31:0]                             lat_win_avg_cycles_out,
    output logic [31:0]                             lat_tail_outliers_out,
    output logic [31:0]                             lat_total_txns_out,
    output logic [31:0]                             lat_local_txns_out,
    output logic [31:0]                             lat_snoop_txns_out,
    output logic [31:0]                             lat_remote_txns_out,
    output logic [31:0]                             lat_read_txns_out,
    output logic [31:0]                             lat_write_txns_out,
    output logic [31:0]                             lat_atomic_txns_out,
    output logic [63:0]                             lat_accum_cycles_out,
    output logic [4:0]                              lat_inflight_cnt_out,
    output logic                                    lat_slot_ovf_out,
    output logic [31:0]                             lat_p95_est_cycles_out,
    output logic [7:0]                              lat_slow_streak_out,
    output logic [7:0]                              lat_slow_streak_max_out
);

    import VX_l2_moesi_pkg::*;

    localparam int PTR_W = (INFLIGHT_SLOTS > 1) ? $clog2(INFLIGHT_SLOTS) : 1;
    localparam int WIN_W = (SLIDING_WIN > 1) ? $clog2(SLIDING_WIN) : 1;
    localparam logic [31:0] DEFAULT_TAIL_THRESH = 32'd256;

    `STATIC_ASSERT(INFLIGHT_SLOTS >= 4 && INFLIGHT_SLOTS <= 32, ("INFLIGHT_SLOTS must be in [4, 32]"))
    `STATIC_ASSERT(NUM_BUCKETS == 8, ("NUM_BUCKETS must equal 8"))
    `STATIC_ASSERT(`IS_POW2(SLIDING_WIN) && SLIDING_WIN >= 4, ("SLIDING_WIN must be pow2 >= 4"))

    typedef enum logic [1:0] {
        OP_CLS_READ   = 2'd0,
        OP_CLS_WRITE  = 2'd1,
        OP_CLS_ATOMIC = 2'd2,
        OP_CLS_OTHER  = 2'd3
    } lat_op_class_e;

    typedef struct packed {
        logic                   valid;
        logic [L2_TXN_ID_W-1:0] txn_id;
        logic [31:0]            issue_cycle;
        logic                   was_snooped;
        logic                   is_remote;
        lat_op_class_e          op_class;
    } lat_slot_t;

    function automatic lat_op_class_e classify_req_op(
        input coh_req_op_e op
    );
        case (op)
            COH_REQ_GETS:                          return OP_CLS_READ;
            COH_REQ_GETM, COH_REQ_UPGRADE,
            COH_REQ_PUTM, COH_REQ_PUTO:            return OP_CLS_WRITE;
            COH_REQ_ATOMIC, COH_REQ_TENSOR_RED:    return OP_CLS_ATOMIC;
            default:                               return OP_CLS_OTHER;
        endcase
    endfunction

    function automatic logic [2:0] latency_to_bucket(
        input logic [31:0] cycles
    );
        if (cycles < 32'd8) begin
            return 3'd0;
        end else if (cycles < 32'd16) begin
            return 3'd1;
        end else if (cycles < 32'd32) begin
            return 3'd2;
        end else if (cycles < 32'd64) begin
            return 3'd3;
        end else if (cycles < 32'd128) begin
            return 3'd4;
        end else if (cycles < 32'd256) begin
            return 3'd5;
        end else if (cycles < 32'd512) begin
            return 3'd6;
        end else begin
            return 3'd7;
        end
    endfunction

    // -------------------------------------------------------------------------
    // Monotonic Cycle Counter, In-Flight Timestamp Table & Histogram Banks
    // -------------------------------------------------------------------------
    logic [31:0] cycle_ctr_r;
    lat_slot_t   slots_r [INFLIGHT_SLOTS-1:0];

    logic [NUM_BUCKETS-1:0][31:0] local_bins_r;
    logic [NUM_BUCKETS-1:0][31:0] snoop_bins_r;
    logic [NUM_BUCKETS-1:0][31:0] remote_bins_r;

    // Sliding window ring buffer for bounded-error moving average latency
    logic [31:0]      win_ring_r [SLIDING_WIN-1:0];
    logic [WIN_W-1:0] win_wr_ptr_r;
    logic [WIN_W:0]   win_fill_cnt_r;
    logic [35:0]      win_sum_r;

    logic [31:0] lat_max_cycles_r;
    logic [31:0] lat_min_cycles_r;
    logic        lat_min_valid_r;
    logic [31:0] lat_local_max_r;
    logic [31:0] lat_snoop_max_r;
    logic [31:0] lat_remote_max_r;
    logic [31:0] lat_last_cycles_r;
    logic [31:0] lat_tail_outliers_r;
    logic [31:0] lat_total_txns_r;
    logic [31:0] lat_local_txns_r;
    logic [31:0] lat_snoop_txns_r;
    logic [31:0] lat_remote_txns_r;
    logic [31:0] lat_read_txns_r;
    logic [31:0] lat_write_txns_r;
    logic [31:0] lat_atomic_txns_r;
    logic [63:0] lat_accum_cycles_r;
    logic        lat_slot_ovf_r;
    logic [7:0]  lat_slow_streak_r;
    logic [7:0]  lat_slow_streak_max_r;
    logic [31:0] lat_p95_est_cycles_w;

    // Estimate 95th-percentile latency upper bound from cumulative histogram bins
    always_comb begin
        logic [31:0] target_rank;
        logic [31:0] cum_cnt;
        logic [2:0]  p95_bkt;
        target_rank = lat_total_txns_r - (lat_total_txns_r >> 5) - (lat_total_txns_r >> 6);
        cum_cnt     = 32'd0;
        p95_bkt     = 3'd0;
        for (int b = 0; b < NUM_BUCKETS; ++b) begin
            cum_cnt = cum_cnt + local_bins_r[b] + snoop_bins_r[b];
            if ((lat_total_txns_r != 32'd0) && (cum_cnt <= target_rank)) begin
                p95_bkt = (b < (NUM_BUCKETS - 1)) ? 3'(b + 1) : 3'd7;
            end
        end
        case (p95_bkt)
            3'd0: lat_p95_est_cycles_w = 32'd7;
            3'd1: lat_p95_est_cycles_w = 32'd15;
            3'd2: lat_p95_est_cycles_w = 32'd31;
            3'd3: lat_p95_est_cycles_w = 32'd63;
            3'd4: lat_p95_est_cycles_w = 32'd127;
            3'd5: lat_p95_est_cycles_w = 32'd255;
            3'd6: lat_p95_est_cycles_w = 32'd511;
            default: lat_p95_est_cycles_w = lat_max_cycles_r;
        endcase
    end

    logic [31:0] eff_tail_thresh_w;
    assign eff_tail_thresh_w = (tail_thresh_cfg != 32'd0) ? tail_thresh_cfg : DEFAULT_TAIL_THRESH;

    // Combinational lookup for free slot, done match, and snoop-mark match
    logic             free_found_w;
    logic [PTR_W-1:0] free_idx_w;
    logic             done_found_w;
    logic [PTR_W-1:0] done_idx_w;
    logic             snoop_found_w;
    logic [PTR_W-1:0] snoop_idx_w;
    logic [4:0]       inflight_cnt_w;

    always_comb begin
        free_found_w   = 1'b0;
        free_idx_w     = '0;
        done_found_w   = 1'b0;
        done_idx_w     = '0;
        snoop_found_w  = 1'b0;
        snoop_idx_w    = '0;
        inflight_cnt_w = 5'd0;

        for (int i = 0; i < INFLIGHT_SLOTS; ++i) begin
            if (slots_r[i].valid) begin
                inflight_cnt_w = inflight_cnt_w + 5'd1;
                if (done_valid && (slots_r[i].txn_id == done_txn_id) && !done_found_w) begin
                    done_found_w = 1'b1;
                    done_idx_w   = PTR_W'(i);
                end
                if (snoop_mark_valid && (slots_r[i].txn_id == snoop_mark_txn_id) && !snoop_found_w) begin
                    snoop_found_w = 1'b1;
                    snoop_idx_w   = PTR_W'(i);
                end
            end else if (!free_found_w) begin
                free_found_w = 1'b1;
                free_idx_w   = PTR_W'(i);
            end
        end
    end

    // Compute sliding-window average latency
    logic [31:0] win_avg_w;
    always_comb begin
        if (win_fill_cnt_r == '0) begin
            win_avg_w = 32'd0;
        end else if (int'(win_fill_cnt_r) == SLIDING_WIN) begin
            win_avg_w = win_sum_r[WIN_W +: 32];
        end else begin
            win_avg_w = 32'(win_sum_r / {31'd0, win_fill_cnt_r});
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            cycle_ctr_r <= 32'd0;
            for (int i = 0; i < INFLIGHT_SLOTS; ++i) begin
                slots_r[i] <= '0;
            end
            for (int b = 0; b < NUM_BUCKETS; ++b) begin
                local_bins_r[b]  <= 32'd0;
                snoop_bins_r[b]  <= 32'd0;
                remote_bins_r[b] <= 32'd0;
            end
            for (int w = 0; w < SLIDING_WIN; ++w) begin
                win_ring_r[w] <= 32'd0;
            end
            win_wr_ptr_r        <= '0;
            win_fill_cnt_r      <= '0;
            win_sum_r           <= 36'd0;
            lat_max_cycles_r    <= 32'd0;
            lat_min_cycles_r    <= 32'd0;
            lat_min_valid_r     <= 1'b0;
            lat_local_max_r     <= 32'd0;
            lat_snoop_max_r     <= 32'd0;
            lat_remote_max_r    <= 32'd0;
            lat_last_cycles_r   <= 32'd0;
            lat_tail_outliers_r <= 32'd0;
            lat_total_txns_r    <= 32'd0;
            lat_local_txns_r    <= 32'd0;
            lat_snoop_txns_r    <= 32'd0;
            lat_remote_txns_r   <= 32'd0;
            lat_read_txns_r     <= 32'd0;
            lat_write_txns_r    <= 32'd0;
            lat_atomic_txns_r   <= 32'd0;
            lat_accum_cycles_r    <= 64'd0;
            lat_slot_ovf_r        <= 1'b0;
            lat_slow_streak_r     <= 8'd0;
            lat_slow_streak_max_r <= 8'd0;
        end else begin
            cycle_ctr_r <= cycle_ctr_r + 32'd1;

            if (clear_stats) begin
                for (int b = 0; b < NUM_BUCKETS; ++b) begin
                    local_bins_r[b]  <= 32'd0;
                    snoop_bins_r[b]  <= 32'd0;
                    remote_bins_r[b] <= 32'd0;
                end
                for (int w = 0; w < SLIDING_WIN; ++w) begin
                    win_ring_r[w] <= 32'd0;
                end
                win_wr_ptr_r        <= '0;
                win_fill_cnt_r      <= '0;
                win_sum_r           <= 36'd0;
                lat_max_cycles_r    <= 32'd0;
                lat_min_cycles_r    <= 32'd0;
                lat_min_valid_r     <= 1'b0;
                lat_local_max_r     <= 32'd0;
                lat_snoop_max_r     <= 32'd0;
                lat_remote_max_r    <= 32'd0;
                lat_last_cycles_r   <= 32'd0;
                lat_tail_outliers_r <= 32'd0;
                lat_total_txns_r    <= 32'd0;
                lat_local_txns_r    <= 32'd0;
                lat_snoop_txns_r    <= 32'd0;
                lat_remote_txns_r   <= 32'd0;
                lat_read_txns_r     <= 32'd0;
                lat_write_txns_r    <= 32'd0;
                lat_atomic_txns_r   <= 32'd0;
                lat_accum_cycles_r    <= 64'd0;
                lat_slot_ovf_r        <= 1'b0;
                lat_slow_streak_r     <= 8'd0;
                lat_slow_streak_max_r <= 8'd0;
            end else if (prof_en) begin
                if (snoop_mark_valid && snoop_found_w) begin
                    slots_r[snoop_idx_w].was_snooped <= 1'b1;
                end

                if (done_valid && done_found_w) begin
                    logic [31:0] delta_cyc;
                    logic [2:0]  bkt;
                    logic        eff_snooped;

                    delta_cyc   = cycle_ctr_r - slots_r[done_idx_w].issue_cycle;
                    bkt         = latency_to_bucket(delta_cyc);
                    eff_snooped = slots_r[done_idx_w].was_snooped || done_was_snooped;

                    slots_r[done_idx_w].valid <= 1'b0;
                    lat_last_cycles_r         <= delta_cyc;
                    lat_total_txns_r          <= lat_total_txns_r + 32'd1;
                    lat_accum_cycles_r        <= lat_accum_cycles_r + {32'd0, delta_cyc};

                    // Sliding window update
                    win_ring_r[win_wr_ptr_r] <= delta_cyc;
                    win_wr_ptr_r             <= win_wr_ptr_r + 1'b1;
                    if (int'(win_fill_cnt_r) < SLIDING_WIN) begin
                        win_sum_r      <= win_sum_r + {4'd0, delta_cyc};
                        win_fill_cnt_r <= win_fill_cnt_r + 1'b1;
                    end else begin
                        win_sum_r <= win_sum_r + {4'd0, delta_cyc} - {4'd0, win_ring_r[win_wr_ptr_r]};
                    end

                    if (delta_cyc > lat_max_cycles_r) begin
                        lat_max_cycles_r <= delta_cyc;
                    end
                    if (!lat_min_valid_r || (delta_cyc < lat_min_cycles_r)) begin
                        lat_min_cycles_r <= delta_cyc;
                        lat_min_valid_r  <= 1'b1;
                    end
                    if (delta_cyc >= eff_tail_thresh_w) begin
                        logic [7:0] nxt_streak;
                        lat_tail_outliers_r <= lat_tail_outliers_r + 32'd1;
                        nxt_streak          = (lat_slow_streak_r == 8'hFF) ? 8'hFF : (lat_slow_streak_r + 8'd1);
                        lat_slow_streak_r   <= nxt_streak;
                        if (nxt_streak > lat_slow_streak_max_r) begin
                            lat_slow_streak_max_r <= nxt_streak;
                        end
                    end else begin
                        lat_slow_streak_r <= 8'd0;
                    end

                    case (slots_r[done_idx_w].op_class)
                        OP_CLS_READ:   lat_read_txns_r   <= lat_read_txns_r + 32'd1;
                        OP_CLS_WRITE:  lat_write_txns_r  <= lat_write_txns_r + 32'd1;
                        OP_CLS_ATOMIC: lat_atomic_txns_r <= lat_atomic_txns_r + 32'd1;
                        default:       lat_read_txns_r   <= lat_read_txns_r;
                    endcase

                    if (slots_r[done_idx_w].is_remote) begin
                        lat_remote_txns_r  <= lat_remote_txns_r + 32'd1;
                        remote_bins_r[bkt] <= remote_bins_r[bkt] + 32'd1;
                        if (delta_cyc > lat_remote_max_r) begin
                            lat_remote_max_r <= delta_cyc;
                        end
                    end

                    if (eff_snooped) begin
                        snoop_bins_r[bkt] <= snoop_bins_r[bkt] + 32'd1;
                        lat_snoop_txns_r  <= lat_snoop_txns_r + 32'd1;
                        if (delta_cyc > lat_snoop_max_r) begin
                            lat_snoop_max_r <= delta_cyc;
                        end
                    end else begin
                        local_bins_r[bkt] <= local_bins_r[bkt] + 32'd1;
                        lat_local_txns_r  <= lat_local_txns_r + 32'd1;
                        if (delta_cyc > lat_local_max_r) begin
                            lat_local_max_r <= delta_cyc;
                        end
                    end
                end

                if (issue_valid) begin
                    logic             target_avail;
                    logic [PTR_W-1:0] target_idx;
                    if (free_found_w) begin
                        target_avail = 1'b1;
                        target_idx   = free_idx_w;
                    end else if (done_valid && done_found_w) begin
                        target_avail = 1'b1;
                        target_idx   = done_idx_w;
                    end else begin
                        target_avail = 1'b0;
                        target_idx   = '0;
                    end

                    if (target_avail) begin
                        slots_r[target_idx].valid       <= 1'b1;
                        slots_r[target_idx].txn_id      <= issue_txn_id;
                        slots_r[target_idx].issue_cycle <= cycle_ctr_r;
                        slots_r[target_idx].was_snooped <= issue_snoop_expected;
                        slots_r[target_idx].is_remote   <= issue_is_remote_die;
                        slots_r[target_idx].op_class    <= classify_req_op(issue_req_op);
                    end else begin
                        lat_slot_ovf_r <= 1'b1;
                    end
                end
            end
        end
    end

    assign local_hist_bins_out    = local_bins_r;
    assign snoop_hist_bins_out    = snoop_bins_r;
    assign remote_hist_bins_out   = remote_bins_r;
    assign lat_max_cycles_out     = lat_max_cycles_r;
    assign lat_min_cycles_out     = lat_min_cycles_r;
    assign lat_local_max_out      = lat_local_max_r;
    assign lat_snoop_max_out      = lat_snoop_max_r;
    assign lat_remote_max_out     = lat_remote_max_r;
    assign lat_last_cycles_out    = lat_last_cycles_r;
    assign lat_win_avg_cycles_out = win_avg_w;
    assign lat_tail_outliers_out  = lat_tail_outliers_r;
    assign lat_total_txns_out     = lat_total_txns_r;
    assign lat_local_txns_out     = lat_local_txns_r;
    assign lat_snoop_txns_out     = lat_snoop_txns_r;
    assign lat_remote_txns_out    = lat_remote_txns_r;
    assign lat_read_txns_out      = lat_read_txns_r;
    assign lat_write_txns_out     = lat_write_txns_r;
    assign lat_atomic_txns_out    = lat_atomic_txns_r;
    assign lat_accum_cycles_out   = lat_accum_cycles_r;
    assign lat_inflight_cnt_out    = inflight_cnt_w;
    assign lat_slot_ovf_out        = lat_slot_ovf_r;
    assign lat_p95_est_cycles_out  = lat_p95_est_cycles_w;
    assign lat_slow_streak_out     = lat_slow_streak_r;
    assign lat_slow_streak_max_out = lat_slow_streak_max_r;

endmodule
