// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_stride_prefetcher #(
    parameter int NUM_STREAMS    = 16,
    parameter int DUP_FIFO_DEPTH = 16,
    parameter int MAX_DEGREE     = 4,
    parameter int PA_W           = VX_l2_moesi_pkg::L2_PA_W,
    parameter int NODE_ID_W      = VX_l2_moesi_pkg::L2_NODE_ID_W,
    parameter int MSHR_CNT_W     = 5
) (
    input  logic                        clk,
    input  logic                        reset,
    input  logic                        enable,

    // Runtime prefetcher configuration
    input  logic                        cfg_2d_mode,
    input  logic [2:0]                  cfg_max_degree,
    input  logic [MSHR_CNT_W-1:0]       cfg_mshr_thresh,
    input  logic [7:0]                  cfg_tile_cols,
    input  logic [7:0]                  cfg_tile_rows,
    input  logic signed [23:0]          cfg_row_pitch,

    // Demand miss/hit observation port from L2 slice controller
    input  logic                        obs_valid,
    input  logic                        obs_miss,
    input  logic                        obs_hit,
    input  logic                        obs_is_write,
    input  logic [PA_W-1:0]             obs_addr,
    input  logic [NODE_ID_W-1:0]        obs_src_node,
    input  logic [2:0]                  obs_mig_part_id,

    // MSHR occupancy pressure feedback
    input  logic [MSHR_CNT_W-1:0]       mshr_occ_count,
    input  logic                        mshr_full,

    // Snoop / eviction invalidation port (clears stale entries from duplicate filter)
    input  logic                        inv_valid,
    input  logic [PA_W-1:0]             inv_addr,

    // Prefetch issue handshake to L2/NoC request path
    output logic                        prefetch_valid,
    input  logic                        prefetch_ready,
    output logic [PA_W-1:0]             prefetch_addr,
    output logic [NODE_ID_W-1:0]        prefetch_src_node,
    output logic [2:0]                  prefetch_mig_part_id,
    output logic [2:0]                  prefetch_degree_out,
    output logic                        prefetch_is_2d_out,

    // Observable prefetcher telemetry
    output logic [31:0]                 pf_issued_cnt,
    output logic [31:0]                 pf_filtered_cnt,
    output logic [31:0]                 pf_throttled_cnt,
    output logic [31:0]                 pf_useful_cnt,
    output logic [31:0]                 pf_accuracy_q8_cnt,
    output logic [4:0]                  active_streams_out
);
    import VX_l2_moesi_pkg::*;

    localparam int STREAM_IDX_W = (NUM_STREAMS > 1) ? $clog2(NUM_STREAMS) : 1;
    localparam int DUP_PTR_W    = (DUP_FIFO_DEPTH > 1) ? $clog2(DUP_FIFO_DEPTH) : 1;
    localparam int SECTOR_OFF_W = 6;  // 64B sector alignment
    localparam int PAGE_OFF_W   = 12; // 4KiB page boundary check
    localparam int TAG_W        = PA_W - SECTOR_OFF_W;
    localparam int PAGE_W       = PA_W - PAGE_OFF_W;
    localparam logic [2:0] CONF_MAX     = 3'd7;
    localparam logic [2:0] CONF_TRAINED = 3'd3;

    `STATIC_ASSERT((NUM_STREAMS >= 2) && `IS_POW2(NUM_STREAMS), ("NUM_STREAMS must be pow2 >= 2"))
    `STATIC_ASSERT((DUP_FIFO_DEPTH >= 2) && `IS_POW2(DUP_FIFO_DEPTH), ("DUP_FIFO_DEPTH must be pow2 >= 2"))
    `STATIC_ASSERT((MAX_DEGREE >= 1) && (MAX_DEGREE <= 7), ("MAX_DEGREE must be in [1, 7]"))

    typedef struct packed {
        logic                        valid;
        logic                        trained;
        logic                        is_2d;
        logic [TAG_W-1:0]            base_tag;
        logic [TAG_W-1:0]            last_tag;
        logic [TAG_W-1:0]            row_start_tag;
        logic [TAG_W-1:0]            next_pf_tag;
        logic signed [23:0]          stride_1d;
        logic signed [23:0]          row_pitch_2d;
        logic [7:0]                  tile_col_idx;
        logic [7:0]                  tile_row_idx;
        logic [7:0]                  tile_cols;
        logic [7:0]                  tile_rows;
        logic [2:0]                  conf_cnt;
        logic [2:0]                  dyn_degree;
        logic [2:0]                  pending_cnt;
        logic [NODE_ID_W-1:0]        src_node;
        logic [2:0]                  mig_part_id;
        logic [STREAM_IDX_W-1:0]     lru_age;
    } pf_stream_t;

    pf_stream_t [NUM_STREAMS-1:0] streams_r;

    // Duplicate prefetch filter FIFO + issued history ring (for accuracy tracking)
    logic [DUP_FIFO_DEPTH-1:0]            dup_valid_r;
    logic [DUP_FIFO_DEPTH-1:0][TAG_W-1:0] dup_tag_r;
    logic [DUP_FIFO_DEPTH-1:0]            dup_used_r;
    logic [DUP_PTR_W-1:0]                 dup_wr_ptr_r;

    // Round-robin stream issue pointer
    logic [STREAM_IDX_W-1:0] rr_issue_ptr_r;

    // Telemetry & accuracy feedback registers
    logic [31:0] issued_cnt_r;
    logic [31:0] filtered_cnt_r;
    logic [31:0] throttled_cnt_r;
    logic [31:0] useful_cnt_r;
    logic [31:0] late_or_hit_cnt_r;

    // -------------------------------------------------------------------------
    // Sector-Tag Arithmetic Helpers (Avoid Unused Sub-Sector Offset Bits)
    // -------------------------------------------------------------------------
    function automatic logic [TAG_W-1:0] add_byte_offset_to_tag(
        input logic [TAG_W-1:0]   base_tag,
        input logic signed [23:0] byte_off
    );
        logic signed [TAG_W-1:0] sec_off;
        logic [5:0]              sub_sec_unused;
        sub_sec_unused = byte_off[5:0];
        sec_off        = {{(TAG_W - 18){byte_off[23]}}, byte_off[23:6]};
        return (sub_sec_unused == 6'd0) ? (base_tag + sec_off) : (base_tag + sec_off);
    endfunction

    function automatic logic signed [23:0] tag_diff_bytes(
        input logic [TAG_W-1:0] a_tag,
        input logic [TAG_W-1:0] b_tag,
        output logic            in_window
    );
        logic signed [TAG_W:0] diff_sec;
        logic signed [TAG_W:0] abs_sec;
        diff_sec  = $signed({1'b0, a_tag}) - $signed({1'b0, b_tag});
        abs_sec   = (diff_sec < 0) ? (-diff_sec) : diff_sec;
        in_window = (abs_sec != '0) && (abs_sec <= {{(TAG_W+1-11){1'b0}}, 11'd1024});
        return {diff_sec[17:0], 6'b0};
    endfunction

    function automatic logic same_4k_page_num(
        input logic [PAGE_W-1:0] a_pg,
        input logic [PAGE_W-1:0] b_pg
    );
        return (a_pg == b_pg);
    endfunction

    // -------------------------------------------------------------------------
    // Combinational Stream Lookup & Victim Selection for Demand Observation
    // -------------------------------------------------------------------------
    logic [TAG_W-1:0]         obs_tag_w;
    logic                     obs_exact_match_w;
    logic [STREAM_IDX_W-1:0]  obs_exact_idx_w;
    logic                     obs_row_jump_w;
    logic [STREAM_IDX_W-1:0]  obs_row_idx_w;
    logic                     obs_region_match_w;
    logic [STREAM_IDX_W-1:0]  obs_region_idx_w;
    logic signed [23:0]       obs_region_stride_w;
    logic                     obs_useful_pf_w;
    logic                     obs_dup_useful_w;
    logic [DUP_PTR_W-1:0]     obs_dup_idx_w;
    logic                     alloc_free_found_w;
    logic [STREAM_IDX_W-1:0]  alloc_free_idx_w;
    logic [STREAM_IDX_W-1:0]  alloc_lru_idx_w;

    assign obs_tag_w = obs_addr[PA_W-1:SECTOR_OFF_W];

    // Pre-declared combinational loop temporaries (no latches)
    logic [STREAM_IDX_W-1:0]  lk_max_age_t;
    logic [2:0]               lk_min_conf_t;
    logic [TAG_W-1:0]         lk_exp_next_t;
    logic [TAG_W-1:0]         lk_exp_row_t;
    logic signed [23:0]       lk_delta_bytes_t;
    logic                     lk_in_win_t;
    logic signed [23:0]       lk_row_bytes_t;
    logic                     lk_row_in_win_t;

    always_comb begin
        obs_exact_match_w   = 1'b0;
        obs_exact_idx_w     = '0;
        obs_row_jump_w      = 1'b0;
        obs_row_idx_w       = '0;
        obs_region_match_w  = 1'b0;
        obs_region_idx_w    = '0;
        obs_region_stride_w = 24'sd0;
        obs_useful_pf_w     = 1'b0;
        obs_dup_useful_w    = 1'b0;
        obs_dup_idx_w       = '0;
        alloc_free_found_w  = 1'b0;
        alloc_free_idx_w    = '0;
        alloc_lru_idx_w     = '0;
        lk_max_age_t        = '0;
        lk_min_conf_t       = CONF_MAX;
        lk_exp_next_t       = '0;
        lk_exp_row_t        = '0;
        lk_delta_bytes_t    = 24'sd0;
        lk_in_win_t         = 1'b0;
        lk_row_bytes_t      = 24'sd0;
        lk_row_in_win_t     = 1'b0;

        for (int i = 0; i < NUM_STREAMS; ++i) begin
            if (streams_r[i].valid) begin
                lk_exp_next_t    = add_byte_offset_to_tag(streams_r[i].last_tag, streams_r[i].stride_1d);
                lk_exp_row_t     = add_byte_offset_to_tag(streams_r[i].row_start_tag, cfg_row_pitch);
                lk_delta_bytes_t = tag_diff_bytes(obs_tag_w, streams_r[i].last_tag, lk_in_win_t);
                lk_row_bytes_t   = tag_diff_bytes(obs_tag_w, streams_r[i].row_start_tag, lk_row_in_win_t);

                if ((streams_r[i].src_node == obs_src_node) &&
                    (obs_tag_w == lk_exp_next_t) &&
                    (streams_r[i].stride_1d != 24'sd0) &&
                    !obs_exact_match_w) begin
                    obs_exact_match_w = 1'b1;
                    obs_exact_idx_w   = STREAM_IDX_W'(i);
                    if (streams_r[i].trained && obs_hit) begin
                        obs_useful_pf_w = 1'b1;
                    end
                end

                if (cfg_2d_mode &&
                    (streams_r[i].src_node == obs_src_node) &&
                    (cfg_row_pitch != 24'sd0) &&
                    ((obs_tag_w == lk_exp_row_t) ||
                     (lk_row_in_win_t && (lk_row_bytes_t == cfg_row_pitch))) &&
                    !obs_row_jump_w) begin
                    obs_row_jump_w = 1'b1;
                    obs_row_idx_w  = STREAM_IDX_W'(i);
                end

                if ((streams_r[i].src_node == obs_src_node) &&
                    lk_in_win_t &&
                    !obs_region_match_w) begin
                    obs_region_match_w  = 1'b1;
                    obs_region_idx_w    = STREAM_IDX_W'(i);
                    obs_region_stride_w = lk_delta_bytes_t;
                end

                if ((streams_r[i].conf_cnt < lk_min_conf_t) ||
                    ((streams_r[i].conf_cnt == lk_min_conf_t) && (streams_r[i].lru_age >= lk_max_age_t))) begin
                    lk_min_conf_t   = streams_r[i].conf_cnt;
                    lk_max_age_t    = streams_r[i].lru_age;
                    alloc_lru_idx_w = STREAM_IDX_W'(i);
                end
            end else if (!alloc_free_found_w) begin
                alloc_free_found_w = 1'b1;
                alloc_free_idx_w   = STREAM_IDX_W'(i);
            end
        end

        // Cross-check demand hits against issued prefetch history ring
        if (obs_valid && obs_hit) begin
            for (int f = 0; f < DUP_FIFO_DEPTH; ++f) begin
                if (dup_valid_r[f] && !dup_used_r[f] && (dup_tag_r[f] == obs_tag_w) && !obs_dup_useful_w) begin
                    obs_dup_useful_w = 1'b1;
                    obs_dup_idx_w    = DUP_PTR_W'(f);
                end
            end
        end
    end

    // -------------------------------------------------------------------------
    // MSHR Pressure & Dynamic Degree Throttling
    // -------------------------------------------------------------------------
    logic       mshr_hard_throttle_w;
    logic       mshr_soft_throttle_w;
    logic [2:0] eff_degree_cap_w;
    logic [2:0] cfg_cap_t;

    always_comb begin
        cfg_cap_t = (cfg_max_degree == 3'd0) ? 3'd1 :
                    ((int'(cfg_max_degree) > MAX_DEGREE) ? 3'(MAX_DEGREE) : cfg_max_degree);

        mshr_hard_throttle_w = mshr_full || (mshr_occ_count >= cfg_mshr_thresh);
        mshr_soft_throttle_w = (!mshr_hard_throttle_w) &&
                               (mshr_occ_count >= {1'b0, cfg_mshr_thresh[MSHR_CNT_W-1:1]});

        if (mshr_hard_throttle_w) begin
            eff_degree_cap_w = 3'd0;
        end else if (mshr_soft_throttle_w) begin
            eff_degree_cap_w = 3'd1;
        end else begin
            eff_degree_cap_w = cfg_cap_t;
        end
    end

    // -------------------------------------------------------------------------
    // Issue Scheduler & Duplicate Filter Check
    // -------------------------------------------------------------------------
    logic                    sched_found_w;
    logic [STREAM_IDX_W-1:0] sched_idx_w;
    logic [TAG_W-1:0]        sched_tag_w;
    logic [STREAM_IDX_W-1:0] sched_cand_idx_t;
    logic                    sched_dup_hit_w;
    logic                    sched_page_ok_w;

    always_comb begin
        sched_found_w    = 1'b0;
        sched_idx_w      = '0;
        sched_tag_w      = '0;
        sched_cand_idx_t = '0;

        if (enable && !mshr_hard_throttle_w) begin
            for (int off = 0; off < NUM_STREAMS; ++off) begin
                sched_cand_idx_t = STREAM_IDX_W'((int'(rr_issue_ptr_r) + off) % NUM_STREAMS);
                if (!sched_found_w &&
                    streams_r[sched_cand_idx_t].valid &&
                    streams_r[sched_cand_idx_t].trained &&
                    (streams_r[sched_cand_idx_t].pending_cnt != 3'd0)) begin
                    sched_found_w = 1'b1;
                    sched_idx_w   = sched_cand_idx_t;
                    sched_tag_w   = streams_r[sched_cand_idx_t].next_pf_tag;
                end
            end
        end
    end

    always_comb begin
        sched_dup_hit_w = 1'b0;
        for (int f = 0; f < DUP_FIFO_DEPTH; ++f) begin
            if (dup_valid_r[f] && (dup_tag_r[f] == sched_tag_w)) begin
                sched_dup_hit_w = 1'b1;
            end
        end
        sched_page_ok_w = streams_r[sched_idx_w].is_2d ||
                          same_4k_page_num(
                              sched_tag_w[TAG_W-1:(PAGE_OFF_W-SECTOR_OFF_W)],
                              streams_r[sched_idx_w].last_tag[TAG_W-1:(PAGE_OFF_W-SECTOR_OFF_W)]
                          );
    end

    function automatic pf_stream_t advance_stream_pf(input pf_stream_t st);
        pf_stream_t nxt;
        logic [TAG_W-1:0] cand_next;
        nxt = st;
        if (st.pending_cnt > 3'd0) begin
            nxt.pending_cnt = st.pending_cnt - 3'd1;
        end
        if (st.is_2d && (st.tile_cols > 8'd1)) begin
            if ((st.tile_col_idx + 8'd1) >= st.tile_cols) begin
                nxt.tile_col_idx = 8'd0;
                if ((st.tile_row_idx + 8'd1) >= st.tile_rows) begin
                    nxt.tile_row_idx = 8'd0;
                    cand_next        = add_byte_offset_to_tag(st.next_pf_tag, st.stride_1d);
                end else begin
                    nxt.tile_row_idx  = st.tile_row_idx + 8'd1;
                    nxt.row_start_tag = add_byte_offset_to_tag(st.row_start_tag, st.row_pitch_2d);
                    cand_next         = nxt.row_start_tag;
                end
            end else begin
                nxt.tile_col_idx = st.tile_col_idx + 8'd1;
                cand_next        = add_byte_offset_to_tag(st.next_pf_tag, st.stride_1d);
            end
        end else begin
            cand_next = add_byte_offset_to_tag(st.next_pf_tag, st.stride_1d);
        end
        nxt.next_pf_tag = cand_next;
        return nxt;
    endfunction

    // -------------------------------------------------------------------------
    // Prefetcher Sequential State Update
    // -------------------------------------------------------------------------
    logic issue_fire_w;
    logic filter_drop_w;
    logic throttle_event_w;

    assign prefetch_valid       = sched_found_w && !sched_dup_hit_w && sched_page_ok_w;
    assign prefetch_addr        = {sched_tag_w, {SECTOR_OFF_W{1'b0}}};
    assign prefetch_src_node    = streams_r[sched_idx_w].src_node;
    assign prefetch_mig_part_id = streams_r[sched_idx_w].mig_part_id;
    assign prefetch_degree_out  = streams_r[sched_idx_w].dyn_degree;
    assign prefetch_is_2d_out   = streams_r[sched_idx_w].is_2d;

    assign issue_fire_w     = prefetch_valid && prefetch_ready;
    assign filter_drop_w    = sched_found_w && (sched_dup_hit_w || !sched_page_ok_w);
    assign throttle_event_w = enable && mshr_hard_throttle_w && obs_valid && obs_miss;

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int i = 0; i < NUM_STREAMS; ++i) begin
                streams_r[i] <= '0;
            end
            dup_valid_r       <= '0;
            dup_tag_r         <= '0;
            dup_used_r        <= '0;
            dup_wr_ptr_r      <= '0;
            rr_issue_ptr_r    <= '0;
            issued_cnt_r      <= 32'd0;
            filtered_cnt_r    <= 32'd0;
            throttled_cnt_r   <= 32'd0;
            useful_cnt_r      <= 32'd0;
            late_or_hit_cnt_r <= 32'd0;
        end else if (!enable) begin
            rr_issue_ptr_r <= '0;
        end else begin
            if (issue_fire_w || filter_drop_w) begin
                streams_r[sched_idx_w] <= advance_stream_pf(streams_r[sched_idx_w]);
                rr_issue_ptr_r         <= STREAM_IDX_W'((int'(sched_idx_w) + 1) % NUM_STREAMS);
            end

            if (issue_fire_w) begin
                dup_valid_r[dup_wr_ptr_r] <= 1'b1;
                dup_tag_r[dup_wr_ptr_r]   <= sched_tag_w;
                dup_used_r[dup_wr_ptr_r]  <= 1'b0;
                dup_wr_ptr_r              <= dup_wr_ptr_r + DUP_PTR_W'(1);
                issued_cnt_r              <= issued_cnt_r + 32'd1;
            end

            if (filter_drop_w) begin
                filtered_cnt_r <= filtered_cnt_r + 32'd1;
            end

            if (throttle_event_w) begin
                throttled_cnt_r <= throttled_cnt_r + 32'd1;
            end

            // Invalidate matching entries in duplicate filter on external snoop/eviction
            if (inv_valid) begin
                logic [TAG_W-1:0] inv_tag;
                inv_tag = inv_addr[PA_W-1:SECTOR_OFF_W];
                for (int f = 0; f < DUP_FIFO_DEPTH; ++f) begin
                    if (dup_valid_r[f] && (dup_tag_r[f] == inv_tag)) begin
                        dup_valid_r[f] <= 1'b0;
                    end
                end
            end

            if (obs_dup_useful_w && !(issue_fire_w && (obs_dup_idx_w == dup_wr_ptr_r))) begin
                dup_used_r[obs_dup_idx_w] <= 1'b1;
                late_or_hit_cnt_r         <= late_or_hit_cnt_r + 32'd1;
            end

            if (obs_valid) begin
                logic [STREAM_IDX_W-1:0] hit_idx;
                logic                    has_hit_idx;

                has_hit_idx = obs_exact_match_w || obs_row_jump_w || obs_region_match_w;
                hit_idx     = obs_exact_match_w ? obs_exact_idx_w :
                              (obs_row_jump_w   ? obs_row_idx_w   : obs_region_idx_w);

                for (int i = 0; i < NUM_STREAMS; ++i) begin
                    if (streams_r[i].valid && (!has_hit_idx || (STREAM_IDX_W'(i) != hit_idx))) begin
                        if (streams_r[i].lru_age < STREAM_IDX_W'(NUM_STREAMS - 1)) begin
                            streams_r[i].lru_age <= streams_r[i].lru_age + STREAM_IDX_W'(1);
                        end
                    end
                end

                if (obs_useful_pf_w || obs_dup_useful_w) begin
                    useful_cnt_r <= useful_cnt_r + 32'd1;
                end

                if (obs_exact_match_w) begin
                    logic [2:0] next_conf;
                    logic [2:0] next_deg;
                    logic [2:0] eff_pend;

                    next_conf = (streams_r[obs_exact_idx_w].conf_cnt < CONF_MAX) ?
                                (streams_r[obs_exact_idx_w].conf_cnt + 3'd1) : CONF_MAX;

                    if (next_conf >= 3'd6) begin
                        next_deg = 3'd4;
                    end else if (next_conf >= 3'd4) begin
                        next_deg = 3'd2;
                    end else begin
                        next_deg = 3'd1;
                    end
                    if (next_deg > eff_degree_cap_w) begin
                        next_deg = (eff_degree_cap_w == 3'd0) ? 3'd1 : eff_degree_cap_w;
                    end

                    eff_pend = (next_conf >= CONF_TRAINED) ?
                               ((eff_degree_cap_w == 3'd0) ? 3'd0 : next_deg) : 3'd0;

                    streams_r[obs_exact_idx_w].last_tag    <= obs_tag_w;
                    streams_r[obs_exact_idx_w].conf_cnt    <= next_conf;
                    streams_r[obs_exact_idx_w].trained     <= (next_conf >= CONF_TRAINED);
                    streams_r[obs_exact_idx_w].dyn_degree  <= next_deg;
                    streams_r[obs_exact_idx_w].lru_age     <= '0;
                    streams_r[obs_exact_idx_w].mig_part_id <= obs_mig_part_id;

                    if ((streams_r[obs_exact_idx_w].pending_cnt == 3'd0) ||
                        !(issue_fire_w && (sched_idx_w == obs_exact_idx_w))) begin
                        streams_r[obs_exact_idx_w].pending_cnt <= eff_pend;
                        streams_r[obs_exact_idx_w].next_pf_tag <=
                            add_byte_offset_to_tag(obs_tag_w, streams_r[obs_exact_idx_w].stride_1d);
                    end
                end else if (obs_row_jump_w) begin
                    logic [2:0] next_conf_r;
                    logic [2:0] deg_r;
                    next_conf_r = (streams_r[obs_row_idx_w].conf_cnt < CONF_MAX) ?
                                  (streams_r[obs_row_idx_w].conf_cnt + 3'd1) : CONF_MAX;
                    deg_r       = (streams_r[obs_row_idx_w].dyn_degree <= eff_degree_cap_w) ?
                                  streams_r[obs_row_idx_w].dyn_degree : eff_degree_cap_w;

                    streams_r[obs_row_idx_w].is_2d         <= 1'b1;
                    streams_r[obs_row_idx_w].row_pitch_2d  <= cfg_row_pitch;
                    streams_r[obs_row_idx_w].row_start_tag <= obs_tag_w;
                    streams_r[obs_row_idx_w].last_tag      <= obs_tag_w;
                    streams_r[obs_row_idx_w].tile_col_idx  <= 8'd0;
                    streams_r[obs_row_idx_w].tile_row_idx  <=
                        ((streams_r[obs_row_idx_w].tile_row_idx + 8'd1) < streams_r[obs_row_idx_w].tile_rows) ?
                        (streams_r[obs_row_idx_w].tile_row_idx + 8'd1) : 8'd0;
                    streams_r[obs_row_idx_w].tile_cols     <= (cfg_tile_cols == 8'd0) ? 8'd4 : cfg_tile_cols;
                    streams_r[obs_row_idx_w].tile_rows     <= (cfg_tile_rows == 8'd0) ? 8'd4 : cfg_tile_rows;
                    streams_r[obs_row_idx_w].conf_cnt      <= next_conf_r;
                    streams_r[obs_row_idx_w].trained       <= (next_conf_r >= CONF_TRAINED);
                    streams_r[obs_row_idx_w].lru_age       <= '0;
                    streams_r[obs_row_idx_w].next_pf_tag   <=
                        add_byte_offset_to_tag(obs_tag_w, streams_r[obs_row_idx_w].stride_1d);
                    streams_r[obs_row_idx_w].pending_cnt   <=
                        ((next_conf_r >= CONF_TRAINED) && (eff_degree_cap_w != 3'd0)) ? deg_r : 3'd0;
                end else if (obs_region_match_w) begin
                    streams_r[obs_region_idx_w].last_tag    <= obs_tag_w;
                    streams_r[obs_region_idx_w].lru_age     <= '0;
                    streams_r[obs_region_idx_w].mig_part_id <= obs_mig_part_id;

                    if ((obs_region_stride_w == streams_r[obs_region_idx_w].stride_1d) &&
                        (obs_region_stride_w != 24'sd0)) begin
                        logic [2:0] c_inc;
                        c_inc = (streams_r[obs_region_idx_w].conf_cnt < CONF_MAX) ?
                                (streams_r[obs_region_idx_w].conf_cnt + 3'd1) : CONF_MAX;
                        streams_r[obs_region_idx_w].conf_cnt <= c_inc;
                        streams_r[obs_region_idx_w].trained  <= (c_inc >= CONF_TRAINED);
                        if ((c_inc >= CONF_TRAINED) && (eff_degree_cap_w != 3'd0)) begin
                            streams_r[obs_region_idx_w].next_pf_tag <=
                                add_byte_offset_to_tag(obs_tag_w, obs_region_stride_w);
                            streams_r[obs_region_idx_w].pending_cnt <= 3'd1;
                        end
                    end else begin
                        streams_r[obs_region_idx_w].stride_1d   <= obs_region_stride_w;
                        streams_r[obs_region_idx_w].conf_cnt    <= 3'd1;
                        streams_r[obs_region_idx_w].trained     <= 1'b0;
                        streams_r[obs_region_idx_w].pending_cnt <= 3'd0;
                    end
                end else if (obs_miss) begin
                    logic [STREAM_IDX_W-1:0] target_idx;
                    target_idx = alloc_free_found_w ? alloc_free_idx_w : alloc_lru_idx_w;

                    streams_r[target_idx].valid         <= 1'b1;
                    streams_r[target_idx].trained       <= 1'b0;
                    streams_r[target_idx].is_2d         <= 1'b0;
                    streams_r[target_idx].base_tag      <= obs_tag_w;
                    streams_r[target_idx].last_tag      <= obs_tag_w;
                    streams_r[target_idx].row_start_tag <= obs_tag_w;
                    streams_r[target_idx].next_pf_tag   <= obs_tag_w;
                    streams_r[target_idx].stride_1d     <= 24'sd64;
                    streams_r[target_idx].row_pitch_2d  <= cfg_row_pitch;
                    streams_r[target_idx].tile_col_idx  <= 8'd0;
                    streams_r[target_idx].tile_row_idx  <= 8'd0;
                    streams_r[target_idx].tile_cols     <= (cfg_tile_cols == 8'd0) ? 8'd4 : cfg_tile_cols;
                    streams_r[target_idx].tile_rows     <= (cfg_tile_rows == 8'd0) ? 8'd4 : cfg_tile_rows;
                    streams_r[target_idx].conf_cnt      <= 3'd1;
                    streams_r[target_idx].dyn_degree    <= 3'd1;
                    streams_r[target_idx].pending_cnt   <= 3'd0;
                    streams_r[target_idx].src_node      <= obs_src_node;
                    streams_r[target_idx].mig_part_id   <= obs_mig_part_id;
                    streams_r[target_idx].lru_age       <= '0;
                end
            end
        end
    end

    logic [4:0] active_cnt_t;
    always_comb begin
        active_cnt_t = 5'd0;
        for (int i = 0; i < NUM_STREAMS; ++i) begin
            if (streams_r[i].valid) begin
                active_cnt_t = active_cnt_t + 5'd1;
            end
        end
        active_streams_out = active_cnt_t;
    end

    assign pf_issued_cnt      = issued_cnt_r;
    assign pf_filtered_cnt    = filtered_cnt_r;
    assign pf_throttled_cnt   = throttled_cnt_r;
    assign pf_useful_cnt      = useful_cnt_r;
    assign pf_accuracy_q8_cnt = (issued_cnt_r == 32'd0) ? 32'd256 :
                                ((late_or_hit_cnt_r << 8) / issued_cnt_r);

    `UNUSED_VAR (obs_is_write)
    `UNUSED_VAR (obs_addr)
    `UNUSED_VAR (inv_addr)

`ifdef SIMULATION
    `RUNTIME_ASSERT(!prefetch_valid || (prefetch_addr[SECTOR_OFF_W-1:0] == '0), ("prefetch_addr must be 64B aligned"))
`endif

endmodule
