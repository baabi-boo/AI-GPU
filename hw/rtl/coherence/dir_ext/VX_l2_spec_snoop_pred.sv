// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_spec_snoop_pred #(
    parameter int TABLE_ENTRIES = 32,
    parameter int REGION_GRAN   = 12, // 4 KiB page region granularity (addr[47:12])
    parameter int MAX_SHARERS   = VX_l2_moesi_pkg::L2_MAX_SHARERS
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    pred_en,
    // Speculative lookup interface (parallel with directory SRAM lookup)
    input  logic                                    qry_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     qry_addr,
    input  VX_l2_moesi_pkg::coh_req_op_e            qry_op,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] qry_src_node,
    output logic                                    spec_hit,
    output logic [1:0]                              spec_pattern_class,
    output logic                                    spec_fwd_hint,
    output logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] spec_fwd_owner_node,
    output logic                                    spec_direct_m_hint,
    output logic [MAX_SHARERS-1:0]                  spec_mcast_hint_mask,
    output logic                                    spec_skip_snoop_hint,
    output logic [1:0]                              spec_confidence_out,
    // Actual directory resolution feedback & accuracy training
    input  logic                                    train_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     train_addr,
    input  VX_l2_moesi_pkg::coh_req_op_e            train_op,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] train_src_node,
    input  VX_l2_moesi_pkg::moesi_dir_state_e       train_dir_state,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] train_owner_node,
    input  logic [MAX_SHARERS-1:0]                  train_sharer_vec,
    input  logic                                    train_snoop_was_needed,
    input  logic                                    train_snoop_was_hit,
    // Predictor accuracy & telemetry counters
    output logic [31:0]                             pred_total_cnt_out,
    output logic [31:0]                             pred_hit_cnt_out,
    output logic [31:0]                             pred_correct_cnt_out,
    output logic [31:0]                             pred_mispred_cnt_out,
    output logic [31:0]                             pred_direct_m_cnt_out,
    output logic [31:0]                             pred_fwd_cnt_out,
    output logic [31:0]                             pred_skip_snp_cnt_out,
    output logic [3:0][31:0]                        pred_class_cnt_out,
    output logic [31:0]                             pred_evict_cnt_out,
    output logic                                    pred_throttled_out
);

    import VX_l2_moesi_pkg::*;

    localparam int IDX_W     = (TABLE_ENTRIES > 1) ? $clog2(TABLE_ENTRIES) : 1;
    localparam int REG_TAG_W = L2_PA_W - REGION_GRAN;

    `STATIC_ASSERT(TABLE_ENTRIES >= 8 && `IS_POW2(TABLE_ENTRIES), ("TABLE_ENTRIES must be power of 2 >= 8"))
    `STATIC_ASSERT(REGION_GRAN >= 7 && REGION_GRAN <= 16, ("REGION_GRAN must be in [7, 16]"))
    `STATIC_ASSERT(MAX_SHARERS == 16, ("MAX_SHARERS must be 16"))

    typedef enum logic [1:0] {
        PAT_PRIVATE           = 2'd0,
        PAT_READ_MOSTLY       = 2'd1,
        PAT_MIGRATORY_RW      = 2'd2,
        PAT_PRODUCER_CONSUMER = 2'd3
    } share_pattern_e;

    typedef struct packed {
        logic                    valid;
        logic [REG_TAG_W-1:0]    region_tag;
        share_pattern_e          pat_class;
        logic [1:0]              hyst_ctr;        // 2-bit hysteresis saturation counter
        logic [1:0]              conf_ctr;        // 2-bit confidence for speculative issuing
        logic [L2_NODE_ID_W-1:0] last_writer;
        logic [L2_NODE_ID_W-1:0] last_reader;
        logic [MAX_SHARERS-1:0]  active_mask;
        logic [2:0]              rd_streak;
        logic [2:0]              wr_handoff_streak;
        logic [4:0]              lru_age;
    } pred_region_entry_t;

    function automatic logic [REG_TAG_W-1:0] addr_to_reg_tag(
        input logic [L2_PA_W-1:0] addr
    );
        logic guard_zero;
        guard_zero = &{1'b0, addr[REGION_GRAN-1:0]};
        return guard_zero ? '0 : addr[L2_PA_W-1:REGION_GRAN];
    endfunction

    function automatic logic [IDX_W-1:0] reg_hash_idx(
        input logic [REG_TAG_W-1:0] rtag
    );
        logic [IDX_W-1:0] folded;
        folded = rtag[IDX_W-1:0] ^ rtag[2*IDX_W-1:IDX_W] ^ rtag[3*IDX_W-1:2*IDX_W] ^
                 rtag[4*IDX_W-1:3*IDX_W] ^ rtag[5*IDX_W-1:4*IDX_W] ^ rtag[6*IDX_W-1:5*IDX_W] ^
                 rtag[7*IDX_W-1:6*IDX_W] ^ {4'd0, rtag[REG_TAG_W-1]};
        return folded;
    endfunction

    function automatic logic [MAX_SHARERS-1:0] node_bitmask(
        input logic [L2_NODE_ID_W-1:0] nid
    );
        logic [MAX_SHARERS-1:0] m;
        logic                   guard_zero;
        guard_zero = &{1'b0, nid[L2_NODE_ID_W-1:4]};
        m = '0;
        m[guard_zero ? 4'd0 : nid[3:0]] = 1'b1;
        return m;
    endfunction

    function automatic logic is_write_req(
        input coh_req_op_e op
    );
        return (op == COH_REQ_GETM) || (op == COH_REQ_UPGRADE) ||
               (op == COH_REQ_ATOMIC) || (op == COH_REQ_TENSOR_RED);
    endfunction

    function automatic logic is_read_req(
        input coh_req_op_e op
    );
        return (op == COH_REQ_GETS);
    endfunction

    function automatic logic [4:0] popcnt16(
        input logic [15:0] v
    );
        logic [4:0] cnt;
        cnt = 5'd0;
        for (int b = 0; b < 16; ++b) begin
            cnt = cnt + {4'd0, v[b]};
        end
        return cnt;
    endfunction

    // -------------------------------------------------------------------------
    // 32-Entry Region Predictor Table & Accuracy Shadow Snapshot
    // -------------------------------------------------------------------------
    pred_region_entry_t table_r [TABLE_ENTRIES-1:0];

    typedef struct packed {
        logic                    valid;
        logic [REG_TAG_W-1:0]    region_tag;
        logic                    issued_fwd;
        logic [L2_NODE_ID_W-1:0] pred_owner;
        logic                    issued_direct_m;
        logic                    issued_skip_snp;
    } last_pred_snap_t;

    last_pred_snap_t last_pred_r;

    // Telemetry counters
    logic [31:0]       pred_total_cnt_r;
    logic [31:0]       pred_hit_cnt_r;
    logic [31:0]       pred_correct_cnt_r;
    logic [31:0]       pred_mispred_cnt_r;
    logic [31:0]       pred_direct_m_cnt_r;
    logic [31:0]       pred_fwd_cnt_r;
    logic [31:0]       pred_skip_snp_cnt_r;
    logic [3:0][31:0]  pred_class_cnt_r;
    logic [31:0]       pred_evict_cnt_r;
    logic [7:0]        throttle_cooldown_r;
    logic              pred_throttled_w;

    assign pred_throttled_w = (throttle_cooldown_r != 8'd0);

    // -------------------------------------------------------------------------
    // Combinational Lookup & Speculative Hint Generation
    // -------------------------------------------------------------------------
    logic [REG_TAG_W-1:0] qry_rtag_w;
    logic                 qry_hit_w;
    pred_region_entry_t   qry_hit_ent_w;
    logic [MAX_SHARERS-1:0] qry_src_bit_w;

    assign qry_rtag_w    = addr_to_reg_tag(qry_addr);
    assign qry_src_bit_w = node_bitmask(qry_src_node);

    always_comb begin
        logic [IDX_W-1:0] primary_idx;
        primary_idx   = reg_hash_idx(qry_rtag_w);
        qry_hit_w     = 1'b0;
        qry_hit_ent_w = '0;

        for (int w = 0; w < 4; ++w) begin
            logic [IDX_W-1:0] probe_idx;
            probe_idx = IDX_W'((int'(primary_idx) + w) % TABLE_ENTRIES);
            if (table_r[probe_idx].valid && (table_r[probe_idx].region_tag == qry_rtag_w)) begin
                qry_hit_w     = 1'b1;
                qry_hit_ent_w = table_r[probe_idx];
            end
        end
    end

    `UNUSED_VAR (qry_hit_ent_w.valid)
    `UNUSED_VAR (qry_hit_ent_w.region_tag)
    `UNUSED_VAR (qry_hit_ent_w.hyst_ctr)
    `UNUSED_VAR (qry_hit_ent_w.last_reader)
    `UNUSED_VAR (qry_hit_ent_w.rd_streak)
    `UNUSED_VAR (qry_hit_ent_w.wr_handoff_streak)
    `UNUSED_VAR (qry_hit_ent_w.lru_age)

    logic                   comb_fwd_hint_w;
    logic [L2_NODE_ID_W-1:0] comb_fwd_owner_w;
    logic                   comb_direct_m_w;
    logic [MAX_SHARERS-1:0] comb_mcast_mask_w;
    logic                   comb_skip_snp_w;
    share_pattern_e         comb_pat_w;
    logic [1:0]             comb_conf_w;

    always_comb begin
        comb_fwd_hint_w   = 1'b0;
        comb_fwd_owner_w  = '0;
        comb_direct_m_w   = 1'b0;
        comb_mcast_mask_w = '0;
        comb_skip_snp_w   = 1'b0;
        comb_pat_w        = PAT_PRIVATE;
        comb_conf_w       = 2'd0;

        if (pred_en && !pred_throttled_w && qry_hit_w) begin
            comb_pat_w  = qry_hit_ent_w.pat_class;
            comb_conf_w = qry_hit_ent_w.conf_ctr;

            case (qry_hit_ent_w.pat_class)
                PAT_PRIVATE: begin
                    if ((qry_hit_ent_w.last_writer == qry_src_node) &&
                        (qry_hit_ent_w.conf_ctr >= 2'd2)) begin
                        comb_skip_snp_w = 1'b1;
                        if (is_read_req(qry_op)) begin
                            comb_direct_m_w = 1'b1;
                        end
                    end
                end

                PAT_READ_MOSTLY: begin
                    if (is_read_req(qry_op) && (qry_hit_ent_w.conf_ctr >= 2'd2)) begin
                        comb_skip_snp_w = 1'b1;
                    end else if (is_write_req(qry_op)) begin
                        comb_mcast_mask_w = qry_hit_ent_w.active_mask & (~qry_src_bit_w);
                    end
                end

                PAT_MIGRATORY_RW: begin
                    if (qry_hit_ent_w.last_writer != qry_src_node) begin
                        if (qry_hit_ent_w.conf_ctr >= 2'd1) begin
                            comb_fwd_hint_w   = 1'b1;
                            comb_fwd_owner_w  = qry_hit_ent_w.last_writer;
                            comb_mcast_mask_w = node_bitmask(qry_hit_ent_w.last_writer);
                        end
                        if (is_read_req(qry_op) && (qry_hit_ent_w.conf_ctr >= 2'd2)) begin
                            comb_direct_m_w = 1'b1;
                        end
                    end else begin
                        comb_skip_snp_w = (qry_hit_ent_w.conf_ctr >= 2'd2);
                    end
                end

                PAT_PRODUCER_CONSUMER: begin
                    if (is_read_req(qry_op) && (qry_hit_ent_w.last_writer != qry_src_node)) begin
                        comb_fwd_hint_w   = (qry_hit_ent_w.conf_ctr >= 2'd1);
                        comb_fwd_owner_w  = qry_hit_ent_w.last_writer;
                        comb_mcast_mask_w = node_bitmask(qry_hit_ent_w.last_writer);
                    end else if (is_write_req(qry_op)) begin
                        comb_mcast_mask_w = qry_hit_ent_w.active_mask & (~qry_src_bit_w);
                    end
                end

                default: begin
                    comb_fwd_hint_w = 1'b0;
                end
            endcase
        end
    end

    // -------------------------------------------------------------------------
    // Training Classification, 2-Bit Hysteresis & Confidence Update
    // -------------------------------------------------------------------------
    logic [REG_TAG_W-1:0] train_rtag_w;
    logic                 train_hit_w;
    logic [IDX_W-1:0]     train_hit_idx_w;
    logic [IDX_W-1:0]     train_alloc_idx_w;
    logic [MAX_SHARERS-1:0] train_src_bit_w;

    assign train_rtag_w    = addr_to_reg_tag(train_addr);
    assign train_src_bit_w = node_bitmask(train_src_node);

    always_comb begin
        logic [IDX_W-1:0] primary_idx;
        logic             free_found;
        logic [4:0]       max_age;

        primary_idx       = reg_hash_idx(train_rtag_w);
        train_hit_w       = 1'b0;
        train_hit_idx_w   = primary_idx;
        train_alloc_idx_w = primary_idx;
        free_found        = 1'b0;
        max_age           = 5'd0;

        for (int w = 0; w < 4; ++w) begin
            logic [IDX_W-1:0] probe_idx;
            probe_idx = IDX_W'((int'(primary_idx) + w) % TABLE_ENTRIES);
            if (table_r[probe_idx].valid && (table_r[probe_idx].region_tag == train_rtag_w)) begin
                train_hit_w     = 1'b1;
                train_hit_idx_w = probe_idx;
            end else if (!table_r[probe_idx].valid && !free_found) begin
                free_found        = 1'b1;
                train_alloc_idx_w = probe_idx;
            end else if (!free_found && (table_r[probe_idx].lru_age >= max_age)) begin
                max_age           = table_r[probe_idx].lru_age;
                train_alloc_idx_w = probe_idx;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int i = 0; i < TABLE_ENTRIES; ++i) begin
                table_r[i] <= '0;
            end
            last_pred_r         <= '0;
            pred_total_cnt_r    <= 32'd0;
            pred_hit_cnt_r      <= 32'd0;
            pred_correct_cnt_r  <= 32'd0;
            pred_mispred_cnt_r  <= 32'd0;
            pred_direct_m_cnt_r <= 32'd0;
            pred_fwd_cnt_r      <= 32'd0;
            pred_skip_snp_cnt_r <= 32'd0;
            pred_class_cnt_r    <= '0;
            pred_evict_cnt_r    <= 32'd0;
            throttle_cooldown_r <= 8'd0;
        end else begin
            if (throttle_cooldown_r != 8'd0) begin
                throttle_cooldown_r <= throttle_cooldown_r - 8'd1;
            end

            if (pred_en && qry_valid) begin
                pred_total_cnt_r <= pred_total_cnt_r + 32'd1;
                if (qry_hit_w) begin
                    pred_hit_cnt_r <= pred_hit_cnt_r + 32'd1;
                    pred_class_cnt_r[comb_pat_w] <= pred_class_cnt_r[comb_pat_w] + 32'd1;
                end
                if (comb_fwd_hint_w) begin
                    pred_fwd_cnt_r <= pred_fwd_cnt_r + 32'd1;
                end
                if (comb_direct_m_w) begin
                    pred_direct_m_cnt_r <= pred_direct_m_cnt_r + 32'd1;
                end
                if (comb_skip_snp_w) begin
                    pred_skip_snp_cnt_r <= pred_skip_snp_cnt_r + 32'd1;
                end

                last_pred_r.valid           <= qry_hit_w;
                last_pred_r.region_tag      <= qry_rtag_w;
                last_pred_r.issued_fwd      <= comb_fwd_hint_w;
                last_pred_r.pred_owner      <= comb_fwd_owner_w;
                last_pred_r.issued_direct_m <= comb_direct_m_w;
                last_pred_r.issued_skip_snp <= comb_skip_snp_w;
            end

            if (train_valid) begin
                pred_region_entry_t ent;
                logic [IDX_W-1:0]   tgt_idx;
                share_pattern_e     observed_pat;
                logic [MAX_SHARERS-1:0] combined_mask;
                logic               pred_matched;

                tgt_idx = train_hit_w ? train_hit_idx_w : train_alloc_idx_w;
                ent     = train_hit_w ? table_r[train_hit_idx_w] : '0;

                combined_mask = ent.active_mask | train_sharer_vec | train_src_bit_w;
                if (!train_hit_w) begin
                    if (table_r[train_alloc_idx_w].valid) begin
                        pred_evict_cnt_r <= pred_evict_cnt_r + 32'd1;
                    end
                    ent.valid       = 1'b1;
                    ent.region_tag  = train_rtag_w;
                    ent.pat_class   = is_write_req(train_op) ? PAT_PRIVATE : PAT_READ_MOSTLY;
                    ent.hyst_ctr    = 2'd1;
                    ent.conf_ctr    = 2'd1;
                    ent.last_writer = is_write_req(train_op) ? train_src_node : train_owner_node;
                    ent.last_reader = is_read_req(train_op) ? train_src_node : '0;
                    ent.active_mask = combined_mask;
                end else begin
                    if (is_write_req(train_op) && (train_src_node != ent.last_writer) &&
                        (popcnt16(combined_mask) <= 5'd3)) begin
                        observed_pat = PAT_MIGRATORY_RW;
                    end else if (is_read_req(train_op) && (train_src_node != ent.last_writer) &&
                                 l2_state_is_dirty_owner(train_dir_state)) begin
                        observed_pat = PAT_PRODUCER_CONSUMER;
                    end else if (popcnt16(combined_mask) <= 5'd1) begin
                        observed_pat = PAT_PRIVATE;
                    end else if (ent.rd_streak >= 3'd3) begin
                        observed_pat = PAT_READ_MOSTLY;
                    end else begin
                        observed_pat = ent.pat_class;
                    end

                    if (observed_pat == ent.pat_class) begin
                        if (ent.hyst_ctr != 2'd3) begin
                            ent.hyst_ctr = ent.hyst_ctr + 2'd1;
                        end
                    end else begin
                        if (ent.hyst_ctr == 2'd0) begin
                            ent.pat_class = observed_pat;
                            ent.hyst_ctr  = 2'd1;
                        end else begin
                            ent.hyst_ctr = ent.hyst_ctr - 2'd1;
                        end
                    end

                    if (is_read_req(train_op)) begin
                        ent.last_reader = train_src_node;
                        if (ent.rd_streak != 3'd7) begin
                            ent.rd_streak = ent.rd_streak + 3'd1;
                        end
                    end else if (is_write_req(train_op)) begin
                        if (train_src_node != ent.last_writer) begin
                            if (ent.wr_handoff_streak != 3'd7) begin
                                ent.wr_handoff_streak = ent.wr_handoff_streak + 3'd1;
                            end
                        end
                        ent.last_writer = train_src_node;
                        ent.rd_streak   = 3'd0;
                    end

                    if (l2_state_has_owner(train_dir_state)) begin
                        ent.last_writer = train_owner_node;
                    end
                    ent.active_mask = combined_mask;
                end

                if (last_pred_r.valid && (last_pred_r.region_tag == train_rtag_w)) begin
                    pred_matched = 1'b1;
                    if (last_pred_r.issued_fwd) begin
                        pred_matched = pred_matched &&
                                       (l2_state_has_owner(train_dir_state) &&
                                        (train_owner_node == last_pred_r.pred_owner));
                    end
                    if (last_pred_r.issued_direct_m) begin
                        pred_matched = pred_matched &&
                                       ((train_dir_state == DIR_ST_M) || (train_dir_state == DIR_ST_E));
                    end
                    if (last_pred_r.issued_skip_snp) begin
                        pred_matched = pred_matched && (!train_snoop_was_needed || !train_snoop_was_hit);
                    end
                    if (pred_matched) begin
                        pred_correct_cnt_r <= pred_correct_cnt_r + 32'd1;
                        if (ent.conf_ctr != 2'd3) begin
                            ent.conf_ctr = ent.conf_ctr + 2'd1;
                        end
                    end else begin
                        pred_mispred_cnt_r <= pred_mispred_cnt_r + 32'd1;
                        if (ent.conf_ctr != 2'd0) begin
                            ent.conf_ctr = ent.conf_ctr - 2'd1;
                        end else begin
                            throttle_cooldown_r <= 8'd16;
                        end
                    end
                    last_pred_r.valid <= 1'b0;
                end

                ent.lru_age      = 5'd0;
                table_r[tgt_idx] <= ent;

                for (int i = 0; i < TABLE_ENTRIES; ++i) begin
                    if ((IDX_W'(i) != tgt_idx) && table_r[i].valid && (table_r[i].lru_age != 5'h1F)) begin
                        table_r[i].lru_age <= table_r[i].lru_age + 5'd1;
                    end
                end
            end
        end
    end

    assign spec_hit              = pred_en && qry_hit_w;
    assign spec_pattern_class    = comb_pat_w;
    assign spec_fwd_hint         = comb_fwd_hint_w;
    assign spec_fwd_owner_node   = comb_fwd_owner_w;
    assign spec_direct_m_hint    = comb_direct_m_w;
    assign spec_mcast_hint_mask  = comb_mcast_mask_w;
    assign spec_skip_snoop_hint  = comb_skip_snp_w;
    assign spec_confidence_out   = comb_conf_w;

    assign pred_total_cnt_out    = pred_total_cnt_r;
    assign pred_hit_cnt_out      = pred_hit_cnt_r;
    assign pred_correct_cnt_out  = pred_correct_cnt_r;
    assign pred_mispred_cnt_out  = pred_mispred_cnt_r;
    assign pred_direct_m_cnt_out = pred_direct_m_cnt_r;
    assign pred_fwd_cnt_out      = pred_fwd_cnt_r;
    assign pred_skip_snp_cnt_out = pred_skip_snp_cnt_r;
    assign pred_class_cnt_out    = pred_class_cnt_r;
    assign pred_evict_cnt_out    = pred_evict_cnt_r;
    assign pred_throttled_out    = pred_throttled_w;

endmodule
