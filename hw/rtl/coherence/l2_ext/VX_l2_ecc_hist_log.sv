// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_ecc_hist_log #(
    parameter int LOG_ENTRIES = 8,
    parameter int NUM_BANKS   = VX_l2_moesi_pkg::L2_SIM_BANKS,
    parameter int PA_W        = VX_l2_moesi_pkg::L2_PA_W,
    parameter int LOG_IDX_W   = (LOG_ENTRIES > 1) ? $clog2(LOG_ENTRIES) : 1,
    parameter int BANK_W      = (NUM_BANKS > 1) ? $clog2(NUM_BANKS) : 1
) (
    input  logic                            clk,
    input  logic                            reset,
    input  logic                            enable,

    // Configuration for leaky-bucket CE storm & predictive page retirement
    input  logic [15:0]                     cfg_decay_interval,
    input  logic [15:0]                     cfg_storm_thresh,
    input  logic                            cfg_clear_sticky,

    // ECC event capture port
    input  logic                            evt_valid,
    input  logic                            evt_ce,
    input  logic                            evt_ue,
    input  logic [PA_W-1:0]                 evt_addr,
    input  logic [7:0]                      evt_syndrome,
    input  logic [BANK_W-1:0]               evt_bank_id,
    input  logic [3:0]                      evt_way_id,

    // Ring log readback inspection port
    input  logic [LOG_IDX_W-1:0]            rd_log_idx,
    output logic                            rd_entry_valid,
    output logic                            rd_entry_is_ue,
    output logic [PA_W-1:0]                 rd_entry_addr,
    output logic [7:0]                      rd_entry_syndrome,
    output logic [BANK_W-1:0]               rd_entry_bank,
    output logic [3:0]                      rd_entry_way,
    output logic [31:0]                     rd_entry_timestamp,
    output logic [15:0]                     rd_entry_repeat_cnt,

    // Leaky-bucket storm & predictive retirement alerts
    output logic                            ecc_warn_alert,
    output logic                            ecc_storm_alert,
    output logic [NUM_BANKS-1:0]            bank_storm_vec,
    output logic [NUM_BANKS-1:0][15:0]      bank_bucket_levels,
    output logic [NUM_BANKS-1:0][15:0]      bank_peak_levels,
    output logic                            retire_page_valid,
    output logic [PA_W-1:0]                 retire_page_addr,
    output logic [7:0]                      retire_page_count,
    output logic                            scrub_recommend_valid,
    output logic [BANK_W-1:0]               scrub_recommend_bank,
    output logic [7:0]                      syndrome_hot_bits,

    // Sticky UE capture & telemetry
    output logic                            sticky_ue_valid,
    output logic [PA_W-1:0]                 sticky_ue_addr,
    output logic [7:0]                      sticky_ue_syndrome,
    output logic [BANK_W-1:0]               sticky_ue_bank,
    output logic [3:0]                      sticky_ue_way,
    output logic [LOG_IDX_W:0]              log_occ_out,
    output logic [31:0]                     total_ce_logged,
    output logic [31:0]                     total_ue_logged,
    output logic [31:0]                     dedup_merged_cnt
);
    import VX_l2_moesi_pkg::*;

    `STATIC_ASSERT((LOG_ENTRIES >= 2) && `IS_POW2(LOG_ENTRIES), ("LOG_ENTRIES must be pow2 >= 2"))
    `STATIC_ASSERT((NUM_BANKS >= 1) && (NUM_BANKS <= 16), ("NUM_BANKS must be in [1, 16]"))

    localparam int PAGE_OFF_W   = 12; // 4KiB physical page boundary
    localparam int SECTOR_OFF_W = 6;  // 64B sector alignment
    localparam int TAG_W        = PA_W - SECTOR_OFF_W;
    localparam int PAGE_TAG_W   = PA_W - PAGE_OFF_W;
    localparam int RETIRE_Q_LEN = 4;

    typedef struct packed {
        logic                  valid;
        logic                  is_ue;
        logic [PA_W-1:0]       addr;
        logic [7:0]            syndrome;
        logic [BANK_W-1:0]     bank_id;
        logic [3:0]            way_id;
        logic [31:0]           timestamp;
        logic [15:0]           repeat_cnt;
    } ecc_log_entry_t;

    ecc_log_entry_t [LOG_ENTRIES-1:0] ring_log_r;
    logic [LOG_IDX_W-1:0]             ring_wr_ptr_r;
    logic [LOG_IDX_W:0]               ring_occ_r;

    // Per-bank leaky-bucket CE counters and peak watermarks
    logic [NUM_BANKS-1:0][15:0]       bank_ce_bucket_r;
    logic [NUM_BANKS-1:0][15:0]       bank_ce_peak_r;
    logic [NUM_BANKS-1:0][PA_W-1:0]   bank_last_ce_addr_r;
    logic [15:0]                      decay_timer_r;
    logic [31:0]                      cycle_ts_r;

    // Recently retired physical page filter (prevents duplicate page-retirement spam)
    logic [RETIRE_Q_LEN-1:0]                 retire_hist_valid_r;
    logic [RETIRE_Q_LEN-1:0][PAGE_TAG_W-1:0] retire_hist_page_r;
    logic [1:0]                              retire_hist_ptr_r;
    logic [7:0]                              retire_cnt_r;

    // Sticky UE capture registers
    logic                             ue_sticky_valid_r;
    logic [PA_W-1:0]                  ue_sticky_addr_r;
    logic [7:0]                       ue_sticky_syn_r;
    logic [BANK_W-1:0]                ue_sticky_bank_r;
    logic [3:0]                       ue_sticky_way_r;

    // Page-retirement alert registers
    logic                             retire_valid_r;
    logic [PA_W-1:0]                  retire_addr_r;

    // Telemetry counters & syndrome bit accumulator
    logic [31:0]                      ce_logged_cnt_r;
    logic [31:0]                      ue_logged_cnt_r;
    logic [31:0]                      dedup_merged_cnt_r;
    logic [7:0]                       syndrome_or_mask_r;

    logic [15:0] eff_decay_int_w;
    logic [15:0] eff_storm_thr_w;
    logic [15:0] eff_warn_thr_w;

    assign eff_decay_int_w = (cfg_decay_interval == 16'd0) ? 16'd256 : cfg_decay_interval;
    assign eff_storm_thr_w = (cfg_storm_thresh == 16'd0) ? 16'd8   : cfg_storm_thresh;
    assign eff_warn_thr_w  = (eff_storm_thr_w > 16'd1) ? (eff_storm_thr_w >> 1) : 16'd1;

    // -------------------------------------------------------------------------
    // Combinational Ring-Log Deduplication & Page-Retirement History Lookup
    // -------------------------------------------------------------------------
    logic                 dedup_hit_w;
    logic [LOG_IDX_W-1:0] dedup_idx_w;
    logic                 page_already_retired_w;
    logic [TAG_W-1:0]     evt_sector_tag_w;
    logic [PAGE_TAG_W-1:0] evt_page_tag_w;

    assign evt_sector_tag_w = evt_addr[PA_W-1:SECTOR_OFF_W];
    assign evt_page_tag_w   = evt_addr[PA_W-1:PAGE_OFF_W];

    always_comb begin
        dedup_hit_w            = 1'b0;
        dedup_idx_w            = '0;
        page_already_retired_w = 1'b0;

        for (int i = 0; i < LOG_ENTRIES; ++i) begin
            if (ring_log_r[i].valid &&
                (ring_log_r[i].addr[PA_W-1:SECTOR_OFF_W] == evt_sector_tag_w) &&
                (ring_log_r[i].bank_id == evt_bank_id) &&
                (ring_log_r[i].way_id == evt_way_id) &&
                (ring_log_r[i].is_ue == evt_ue) &&
                !dedup_hit_w) begin
                dedup_hit_w = 1'b1;
                dedup_idx_w = LOG_IDX_W'(i);
            end
        end

        for (int r = 0; r < RETIRE_Q_LEN; ++r) begin
            if (retire_hist_valid_r[r] && (retire_hist_page_r[r] == evt_page_tag_w)) begin
                page_already_retired_w = 1'b1;
            end
        end
    end

    // -------------------------------------------------------------------------
    // Combinational Storm & Early-Warning Threshold Evaluation
    // -------------------------------------------------------------------------
    logic [NUM_BANKS-1:0] storm_vec_w;
    logic [NUM_BANKS-1:0] warn_vec_w;
    logic                 any_storm_w;
    logic                 any_warn_w;

    always_comb begin
        for (int b = 0; b < NUM_BANKS; ++b) begin
            storm_vec_w[b] = enable && (bank_ce_bucket_r[b] >= eff_storm_thr_w);
            warn_vec_w[b]  = enable && (bank_ce_bucket_r[b] >= eff_warn_thr_w);
        end
        any_storm_w = |storm_vec_w;
        any_warn_w  = |warn_vec_w;
    end

    // -------------------------------------------------------------------------
    // Sequential Ring Log, Leaky-Bucket Decay, Deduplication & Sticky UE Capture
    // -------------------------------------------------------------------------
    logic capture_evt_w;
    assign capture_evt_w = enable && evt_valid && (evt_ce || evt_ue);

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int i = 0; i < LOG_ENTRIES; ++i) begin
                ring_log_r[i] <= '0;
            end
            ring_wr_ptr_r       <= '0;
            ring_occ_r          <= '0;
            bank_ce_bucket_r    <= '0;
            bank_ce_peak_r      <= '0;
            bank_last_ce_addr_r <= '0;
            decay_timer_r       <= 16'd0;
            cycle_ts_r          <= 32'd0;
            retire_hist_valid_r <= '0;
            retire_hist_page_r  <= '0;
            retire_hist_ptr_r   <= 2'd0;
            retire_cnt_r        <= 8'd0;
            ue_sticky_valid_r   <= 1'b0;
            ue_sticky_addr_r    <= '0;
            ue_sticky_syn_r     <= 8'd0;
            ue_sticky_bank_r    <= '0;
            ue_sticky_way_r     <= 4'd0;
            retire_valid_r      <= 1'b0;
            retire_addr_r       <= '0;
            ce_logged_cnt_r     <= 32'd0;
            ue_logged_cnt_r     <= 32'd0;
            dedup_merged_cnt_r  <= 32'd0;
            syndrome_or_mask_r  <= 8'd0;
        end else begin
            cycle_ts_r <= cycle_ts_r + 32'd1;

            if (cfg_clear_sticky) begin
                ue_sticky_valid_r   <= 1'b0;
                retire_valid_r      <= 1'b0;
                retire_hist_valid_r <= '0;
                syndrome_or_mask_r  <= 8'd0;
            end

            // Leaky-bucket periodic decay tick
            if (enable) begin
                if ((decay_timer_r + 16'd1) >= eff_decay_int_w) begin
                    decay_timer_r <= 16'd0;
                    for (int b = 0; b < NUM_BANKS; ++b) begin
                        logic ce_same_bank;
                        ce_same_bank = capture_evt_w && evt_ce && (evt_bank_id == BANK_W'(b));
                        if (!ce_same_bank && (bank_ce_bucket_r[b] > 16'd0)) begin
                            bank_ce_bucket_r[b] <= bank_ce_bucket_r[b] - 16'd1;
                        end
                    end
                end else begin
                    decay_timer_r <= decay_timer_r + 16'd1;
                end
            end

            // Capture or deduplicate incoming CE/UE event into 8-entry ring log
            if (capture_evt_w) begin
                syndrome_or_mask_r <= syndrome_or_mask_r | evt_syndrome;
                if (dedup_hit_w) begin
                    ring_log_r[dedup_idx_w].syndrome  <= evt_syndrome;
                    ring_log_r[dedup_idx_w].timestamp <= cycle_ts_r;
                    if (ring_log_r[dedup_idx_w].repeat_cnt < 16'hFFFF) begin
                        ring_log_r[dedup_idx_w].repeat_cnt <= ring_log_r[dedup_idx_w].repeat_cnt + 16'd1;
                    end
                    dedup_merged_cnt_r <= dedup_merged_cnt_r + 32'd1;
                end else begin
                    ring_log_r[ring_wr_ptr_r].valid      <= 1'b1;
                    ring_log_r[ring_wr_ptr_r].is_ue      <= evt_ue;
                    ring_log_r[ring_wr_ptr_r].addr       <= evt_addr;
                    ring_log_r[ring_wr_ptr_r].syndrome   <= evt_syndrome;
                    ring_log_r[ring_wr_ptr_r].bank_id    <= evt_bank_id;
                    ring_log_r[ring_wr_ptr_r].way_id     <= evt_way_id;
                    ring_log_r[ring_wr_ptr_r].timestamp  <= cycle_ts_r;
                    ring_log_r[ring_wr_ptr_r].repeat_cnt <= 16'd1;

                    ring_wr_ptr_r <= ring_wr_ptr_r + LOG_IDX_W'(1);
                    if (ring_occ_r < (LOG_IDX_W + 1)'(LOG_ENTRIES)) begin
                        ring_occ_r <= ring_occ_r + (LOG_IDX_W + 1)'(1);
                    end
                end

                if (evt_ce) begin
                    logic [15:0] next_bucket;
                    ce_logged_cnt_r <= ce_logged_cnt_r + 32'd1;
                    next_bucket = (bank_ce_bucket_r[evt_bank_id] < 16'hFFFF) ?
                                  (bank_ce_bucket_r[evt_bank_id] + 16'd1) : 16'hFFFF;
                    bank_ce_bucket_r[evt_bank_id]    <= next_bucket;
                    bank_last_ce_addr_r[evt_bank_id] <= evt_addr;
                    if (next_bucket > bank_ce_peak_r[evt_bank_id]) begin
                        bank_ce_peak_r[evt_bank_id] <= next_bucket;
                    end

                    // Trigger predictive 4KiB page retirement alert on storm threshold crossing
                    if ((next_bucket >= eff_storm_thr_w) && !page_already_retired_w) begin
                        retire_valid_r                       <= 1'b1;
                        retire_addr_r                        <= {evt_page_tag_w, {PAGE_OFF_W{1'b0}}};
                        retire_hist_valid_r[retire_hist_ptr_r] <= 1'b1;
                        retire_hist_page_r[retire_hist_ptr_r]  <= evt_page_tag_w;
                        retire_hist_ptr_r                    <= retire_hist_ptr_r + 2'd1;
                        if (retire_cnt_r < 8'hFF) begin
                            retire_cnt_r <= retire_cnt_r + 8'd1;
                        end
                    end
                end

                if (evt_ue) begin
                    ue_logged_cnt_r <= ue_logged_cnt_r + 32'd1;
                    if (!ue_sticky_valid_r) begin
                        ue_sticky_valid_r <= 1'b1;
                        ue_sticky_addr_r  <= evt_addr;
                        ue_sticky_syn_r   <= evt_syndrome;
                        ue_sticky_bank_r  <= evt_bank_id;
                        ue_sticky_way_r   <= evt_way_id;
                    end
                    // UE also forces immediate page retirement recommendation
                    if (!page_already_retired_w) begin
                        retire_valid_r                       <= 1'b1;
                        retire_addr_r                        <= {evt_page_tag_w, {PAGE_OFF_W{1'b0}}};
                        retire_hist_valid_r[retire_hist_ptr_r] <= 1'b1;
                        retire_hist_page_r[retire_hist_ptr_r]  <= evt_page_tag_w;
                        retire_hist_ptr_r                    <= retire_hist_ptr_r + 2'd1;
                        if (retire_cnt_r < 8'hFF) begin
                            retire_cnt_r <= retire_cnt_r + 8'd1;
                        end
                    end
                end
            end
        end
    end

    // Select hottest bank for proactive patrol scrub recommendation
    logic               scrub_rec_valid_w;
    logic [BANK_W-1:0]  scrub_rec_bank_w;
    logic [15:0]        scrub_max_lvl_t;

    always_comb begin
        scrub_rec_valid_w = 1'b0;
        scrub_rec_bank_w  = '0;
        scrub_max_lvl_t   = 16'd0;
        for (int b = 0; b < NUM_BANKS; ++b) begin
            if (enable && (bank_ce_bucket_r[b] >= eff_warn_thr_w) &&
                (bank_ce_bucket_r[b] >= scrub_max_lvl_t)) begin
                scrub_rec_valid_w = 1'b1;
                scrub_max_lvl_t   = bank_ce_bucket_r[b];
                scrub_rec_bank_w  = BANK_W'(b);
            end
        end
    end

    // Ring log inspection outputs
    assign rd_entry_valid      = ring_log_r[rd_log_idx].valid;
    assign rd_entry_is_ue      = ring_log_r[rd_log_idx].is_ue;
    assign rd_entry_addr       = ring_log_r[rd_log_idx].addr;
    assign rd_entry_syndrome   = ring_log_r[rd_log_idx].syndrome;
    assign rd_entry_bank       = ring_log_r[rd_log_idx].bank_id;
    assign rd_entry_way        = ring_log_r[rd_log_idx].way_id;
    assign rd_entry_timestamp  = ring_log_r[rd_log_idx].timestamp;
    assign rd_entry_repeat_cnt = ring_log_r[rd_log_idx].repeat_cnt;

    assign ecc_warn_alert        = any_warn_w;
    assign ecc_storm_alert       = any_storm_w;
    assign bank_storm_vec        = storm_vec_w;
    assign bank_bucket_levels    = bank_ce_bucket_r;
    assign bank_peak_levels      = bank_ce_peak_r;
    assign retire_page_valid     = retire_valid_r;
    assign retire_page_addr      = retire_addr_r;
    assign retire_page_count     = retire_cnt_r;
    assign scrub_recommend_valid = scrub_rec_valid_w;
    assign scrub_recommend_bank  = scrub_rec_bank_w;
    assign syndrome_hot_bits     = syndrome_or_mask_r;

    assign sticky_ue_valid    = ue_sticky_valid_r;
    assign sticky_ue_addr     = ue_sticky_addr_r;
    assign sticky_ue_syndrome = ue_sticky_syn_r;
    assign sticky_ue_bank     = ue_sticky_bank_r;
    assign sticky_ue_way      = ue_sticky_way_r;

    assign log_occ_out        = ring_occ_r;
    assign total_ce_logged    = ce_logged_cnt_r;
    assign total_ue_logged    = ue_logged_cnt_r;
    assign dedup_merged_cnt   = dedup_merged_cnt_r;

    `UNUSED_VAR (bank_last_ce_addr_r)

`ifdef SIMULATION
    `RUNTIME_ASSERT(ring_occ_r <= (LOG_IDX_W + 1)'(LOG_ENTRIES), ("ring_occ_r overflow"))
`endif

endmodule
