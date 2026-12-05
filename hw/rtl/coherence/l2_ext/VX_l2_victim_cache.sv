// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_victim_cache #(
    parameter int NUM_ENTRIES = 8,
    parameter int PA_W        = VX_l2_moesi_pkg::L2_PA_W,
    parameter int SECTOR_BITS = VX_l2_moesi_pkg::L2_SECTOR_BITS,
    parameter int TXN_ID_W    = VX_l2_moesi_pkg::L2_TXN_ID_W,
    parameter int IDX_W       = (NUM_ENTRIES > 1) ? $clog2(NUM_ENTRIES) : 1
) (
    input  logic                                            clk,
    input  logic                                            reset,
    input  logic                                            enable,

    // Single-cycle associative lookup / rescue port (with same-cycle insert bypass)
    input  logic                                            lookup_valid,
    input  logic [PA_W-1:0]                                 lookup_addr,
    input  logic                                            lookup_consume_on_hit,
    output logic                                            victim_hit_out,
    output logic                                            victim_dirty_out,
    output logic [2:0]                                      victim_mig_part_out,
    output logic [SECTOR_BITS-1:0]                          victim_rdata_out,
    output logic [IDX_W-1:0]                                victim_hit_idx_out,
    output logic                                            victim_ecc_err_out,

    // Eviction insert port (from L2 slice replacement path)
    input  logic                                            insert_valid,
    output logic                                            insert_ready,
    input  logic [PA_W-1:0]                                 insert_addr,
    input  logic [SECTOR_BITS-1:0]                          insert_data,
    input  logic                                            insert_dirty,
    input  logic [2:0]                                      insert_mig_part_id,
    input  logic [TXN_ID_W-1:0]                             insert_txn_id,

    // Snoop / writeback invalidation port
    input  logic                                            inv_valid,
    input  logic [PA_W-1:0]                                 inv_addr,
    output logic                                            inv_hit_out,
    output logic                                            inv_hit_dirty_out,
    output logic [SECTOR_BITS-1:0]                          inv_hit_data_out,

    // Backing memory drain port for displaced dirty victim entries
    output VX_p2_coh_bridge_pkg::p2_backing_mem_req_t       mem_wb_req,
    input  logic                                            mem_wb_req_ready,

    // Observable telemetry & occupancy
    output logic [NUM_ENTRIES-1:0]                          entry_valid_vec,
    output logic [NUM_ENTRIES-1:0]                          entry_dirty_vec,
    output logic [IDX_W:0]                                  occupancy_out,
    output logic [31:0]                                     rescue_hit_cnt,
    output logic [31:0]                                     dirty_rescue_cnt,
    output logic [31:0]                                     bypass_hit_cnt,
    output logic [31:0]                                     lookup_cnt,
    output logic [31:0]                                     insert_cnt,
    output logic [31:0]                                     inv_hit_cnt,
    output logic [31:0]                                     wb_drain_cnt
);
    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    localparam int SECTOR_OFF_W = 6; // 64B sector alignment
    localparam int TAG_W        = PA_W - SECTOR_OFF_W;
    localparam int NUM_WORDS64  = SECTOR_BITS / 64;

    `STATIC_ASSERT((NUM_ENTRIES >= 2) && `IS_POW2(NUM_ENTRIES), ("NUM_ENTRIES must be pow2 >= 2"))
    `STATIC_ASSERT((SECTOR_BITS == 512), ("SECTOR_BITS must be 512"))

    typedef struct packed {
        logic                           valid;
        logic                           dirty;
        logic [TAG_W-1:0]               tag;
        logic [2:0]                     mig_part_id;
        logic [TXN_ID_W-1:0]            txn_id;
        logic [SECTOR_BITS-1:0]         data;
        logic [NUM_WORDS64-1:0][7:0]    word_ecc; // Per-64b word Hsiao SECDED checkbits
        logic [IDX_W-1:0]               lru_age;
    } vc_entry_t;

    vc_entry_t [NUM_ENTRIES-1:0] entries_r;

    // Two-entry pending writeback queue for displaced dirty victim entries
    localparam int WBQ_DEPTH = 2;
    p2_backing_mem_req_t [WBQ_DEPTH-1:0] wb_q_r;
    logic                                wb_q_rd_ptr_r;
    logic                                wb_q_wr_ptr_r;
    logic [1:0]                          wb_q_count_r;

    // Telemetry registers
    logic [31:0] rescue_hit_cnt_r;
    logic [31:0] dirty_rescue_cnt_r;
    logic [31:0] bypass_hit_cnt_r;
    logic [31:0] lookup_cnt_r;
    logic [31:0] insert_cnt_r;
    logic [31:0] inv_hit_cnt_r;
    logic [31:0] wb_drain_cnt_r;

    // -------------------------------------------------------------------------
    // Per-Word Hsiao(72,64) SECDED Protection Helpers
    // -------------------------------------------------------------------------
    function automatic logic [NUM_WORDS64-1:0][7:0] compute_sector_ecc(
        input logic [SECTOR_BITS-1:0] sec
    );
        logic [NUM_WORDS64-1:0][7:0] par;
        for (int w = 0; w < NUM_WORDS64; ++w) begin
            par[w] = l2_ecc_parity(sec[w*64 +: 64]);
        end
        return par;
    endfunction

    function automatic logic check_sector_ecc_err(
        input logic [SECTOR_BITS-1:0]        sec,
        input logic [NUM_WORDS64-1:0][7:0]   stored_par
    );
        logic err_any;
        err_any = 1'b0;
        for (int w = 0; w < NUM_WORDS64; ++w) begin
            logic [7:0] syn;
            syn = stored_par[w] ^ l2_ecc_parity(sec[w*64 +: 64]);
            if (syn != 8'd0) begin
                err_any = 1'b1;
            end
        end
        return err_any;
    endfunction

    // -------------------------------------------------------------------------
    // Combinational Associative Lookup, Bypass Match, Invalidation & Victim Select
    // -------------------------------------------------------------------------
    logic [TAG_W-1:0] lookup_tag_w;
    logic [TAG_W-1:0] insert_tag_w;
    logic [TAG_W-1:0] inv_tag_w;

    logic             lk_arr_hit_w;
    logic [IDX_W-1:0] lk_arr_idx_w;
    logic             lk_wbq_hit_w;
    logic             lk_wbq_slot_w;
    logic             lk_bypass_hit_w;
    logic             ins_hit_w;
    logic [IDX_W-1:0] ins_hit_idx_w;
    logic             inv_arr_hit_w;
    logic [IDX_W-1:0] inv_arr_idx_w;
    logic             inv_wbq_hit_w;
    logic             inv_wbq_slot_w;

    logic             free_found_w;
    logic [IDX_W-1:0] free_idx_w;
    logic [IDX_W-1:0] lru_clean_idx_w;
    logic             lru_clean_found_w;
    logic [IDX_W-1:0] lru_any_idx_w;

    assign lookup_tag_w = lookup_addr[PA_W-1:SECTOR_OFF_W];
    assign insert_tag_w = insert_addr[PA_W-1:SECTOR_OFF_W];
    assign inv_tag_w    = inv_addr[PA_W-1:SECTOR_OFF_W];

    // Pre-declared combinational age temporaries
    logic [IDX_W-1:0] max_age_any_t;
    logic [IDX_W-1:0] max_age_clean_t;

    always_comb begin
        lk_arr_hit_w      = 1'b0;
        lk_arr_idx_w      = '0;
        lk_wbq_hit_w      = 1'b0;
        lk_wbq_slot_w     = 1'b0;
        ins_hit_w         = 1'b0;
        ins_hit_idx_w     = '0;
        inv_arr_hit_w     = 1'b0;
        inv_arr_idx_w     = '0;
        inv_wbq_hit_w     = 1'b0;
        inv_wbq_slot_w    = 1'b0;
        free_found_w      = 1'b0;
        free_idx_w        = '0;
        lru_clean_idx_w   = '0;
        lru_clean_found_w = 1'b0;
        lru_any_idx_w     = '0;
        max_age_any_t     = '0;
        max_age_clean_t   = '0;

        for (int i = 0; i < NUM_ENTRIES; ++i) begin
            if (entries_r[i].valid) begin
                if (enable && lookup_valid && (entries_r[i].tag == lookup_tag_w) && !lk_arr_hit_w) begin
                    lk_arr_hit_w = 1'b1;
                    lk_arr_idx_w = IDX_W'(i);
                end
                if (enable && insert_valid && (entries_r[i].tag == insert_tag_w) && !ins_hit_w) begin
                    ins_hit_w     = 1'b1;
                    ins_hit_idx_w = IDX_W'(i);
                end
                if (inv_valid && (entries_r[i].tag == inv_tag_w) && !inv_arr_hit_w) begin
                    inv_arr_hit_w = 1'b1;
                    inv_arr_idx_w = IDX_W'(i);
                end
                if (entries_r[i].lru_age >= max_age_any_t) begin
                    max_age_any_t = entries_r[i].lru_age;
                    lru_any_idx_w = IDX_W'(i);
                end
                if (!entries_r[i].dirty &&
                    (!lru_clean_found_w || (entries_r[i].lru_age >= max_age_clean_t))) begin
                    lru_clean_found_w = 1'b1;
                    max_age_clean_t   = entries_r[i].lru_age;
                    lru_clean_idx_w   = IDX_W'(i);
                end
            end else if (!free_found_w) begin
                free_found_w = 1'b1;
                free_idx_w   = IDX_W'(i);
            end
        end

        // Also snoop/rescue against pending writeback drain queue entries
        for (int q = 0; q < WBQ_DEPTH; ++q) begin
            if (wb_q_r[q].valid) begin
                if (enable && lookup_valid &&
                    (wb_q_r[q].addr[PA_W-1:SECTOR_OFF_W] == lookup_tag_w) && !lk_wbq_hit_w) begin
                    lk_wbq_hit_w  = 1'b1;
                    lk_wbq_slot_w = 1'(q);
                end
                if (inv_valid &&
                    (wb_q_r[q].addr[PA_W-1:SECTOR_OFF_W] == inv_tag_w) && !inv_wbq_hit_w) begin
                    inv_wbq_hit_w  = 1'b1;
                    inv_wbq_slot_w = 1'(q);
                end
            end
        end

        lk_bypass_hit_w = enable && lookup_valid && insert_valid &&
                          (lookup_tag_w == insert_tag_w) && !(inv_valid && (inv_tag_w == lookup_tag_w));
    end

    // Prioritize same-cycle bypass -> victim array -> pending WB queue
    logic inv_blocks_lk_w;
    assign inv_blocks_lk_w = inv_valid && (inv_tag_w == lookup_tag_w);

    always_comb begin
        victim_hit_out      = 1'b0;
        victim_dirty_out    = 1'b0;
        victim_mig_part_out = 3'd0;
        victim_rdata_out    = '0;
        victim_hit_idx_out  = '0;
        victim_ecc_err_out  = 1'b0;

        if (enable && lookup_valid && !inv_blocks_lk_w) begin
            if (lk_bypass_hit_w) begin
                victim_hit_out      = 1'b1;
                victim_dirty_out    = insert_dirty;
                victim_mig_part_out = insert_mig_part_id;
                victim_rdata_out    = insert_data;
                victim_hit_idx_out  = '0;
                victim_ecc_err_out  = 1'b0;
            end else if (lk_arr_hit_w) begin
                victim_hit_out      = 1'b1;
                victim_dirty_out    = entries_r[lk_arr_idx_w].dirty;
                victim_mig_part_out = entries_r[lk_arr_idx_w].mig_part_id;
                victim_rdata_out    = entries_r[lk_arr_idx_w].data;
                victim_hit_idx_out  = lk_arr_idx_w;
                victim_ecc_err_out  = check_sector_ecc_err(
                                          entries_r[lk_arr_idx_w].data,
                                          entries_r[lk_arr_idx_w].word_ecc
                                      );
            end else if (lk_wbq_hit_w) begin
                victim_hit_out      = 1'b1;
                victim_dirty_out    = 1'b1;
                victim_mig_part_out = wb_q_r[lk_wbq_slot_w].mig_part_id;
                victim_rdata_out    = wb_q_r[lk_wbq_slot_w].wdata;
                victim_hit_idx_out  = '0;
                victim_ecc_err_out  = 1'b0;
            end
        end
    end

    assign inv_hit_out       = inv_valid && (inv_arr_hit_w || inv_wbq_hit_w);
    assign inv_hit_dirty_out = inv_valid && ((inv_arr_hit_w && entries_r[inv_arr_idx_w].dirty) || inv_wbq_hit_w);
    assign inv_hit_data_out  = inv_arr_hit_w ? entries_r[inv_arr_idx_w].data :
                               (inv_wbq_hit_w ? wb_q_r[inv_wbq_slot_w].wdata : '0);

    // Prefer displacing clean LRU entries before dirty LRU entries to avoid WB stalls
    logic [IDX_W-1:0] victim_evict_idx_w;
    logic [IDX_W-1:0] target_slot_w;
    logic             need_wb_displace_w;
    logic             wb_q_full_w;

    assign victim_evict_idx_w = lru_clean_found_w ? lru_clean_idx_w : lru_any_idx_w;
    assign target_slot_w      = ins_hit_w ? ins_hit_idx_w :
                                (free_found_w ? free_idx_w : victim_evict_idx_w);
    assign need_wb_displace_w = !ins_hit_w && !free_found_w &&
                                entries_r[victim_evict_idx_w].valid &&
                                entries_r[victim_evict_idx_w].dirty;
    assign wb_q_full_w        = (wb_q_count_r == 2'(WBQ_DEPTH)) && !mem_wb_req_ready;
    assign insert_ready       = enable && (!need_wb_displace_w || !wb_q_full_w);
    assign mem_wb_req         = wb_q_r[wb_q_rd_ptr_r];

    // -------------------------------------------------------------------------
    // Sequential Victim Cache Storage, True-LRU Maintenance & 2-Deep WB Drain
    // -------------------------------------------------------------------------
    logic insert_fire_w;
    logic wb_pop_w;
    logic wb_push_w;
    logic lookup_consumed_bypass_w;

    assign lookup_consumed_bypass_w = lk_bypass_hit_w && lookup_consume_on_hit;
    assign insert_fire_w            = insert_valid && insert_ready && !lookup_consumed_bypass_w;
    assign wb_pop_w                 = wb_q_r[wb_q_rd_ptr_r].valid && mem_wb_req_ready;
    assign wb_push_w                = insert_fire_w && need_wb_displace_w;

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int i = 0; i < NUM_ENTRIES; ++i) begin
                entries_r[i] <= '0;
            end
            for (int q = 0; q < WBQ_DEPTH; ++q) begin
                wb_q_r[q] <= '0;
            end
            wb_q_rd_ptr_r      <= 1'b0;
            wb_q_wr_ptr_r      <= 1'b0;
            wb_q_count_r       <= 2'd0;
            rescue_hit_cnt_r   <= 32'd0;
            dirty_rescue_cnt_r <= 32'd0;
            bypass_hit_cnt_r   <= 32'd0;
            lookup_cnt_r       <= 32'd0;
            insert_cnt_r       <= 32'd0;
            inv_hit_cnt_r      <= 32'd0;
            wb_drain_cnt_r     <= 32'd0;
        end else begin
            // 1. Two-entry writeback queue push/pop
            if (wb_pop_w) begin
                wb_q_r[wb_q_rd_ptr_r].valid <= 1'b0;
                wb_q_rd_ptr_r               <= ~wb_q_rd_ptr_r;
                wb_drain_cnt_r              <= wb_drain_cnt_r + 32'd1;
            end

            if (wb_push_w) begin
                wb_q_r[wb_q_wr_ptr_r].valid       <= 1'b1;
                wb_q_r[wb_q_wr_ptr_r].is_write    <= 1'b1;
                wb_q_r[wb_q_wr_ptr_r].txn_id      <= entries_r[victim_evict_idx_w].txn_id;
                wb_q_r[wb_q_wr_ptr_r].addr        <= {entries_r[victim_evict_idx_w].tag, {SECTOR_OFF_W{1'b0}}};
                wb_q_r[wb_q_wr_ptr_r].wdata       <= entries_r[victim_evict_idx_w].data;
                wb_q_r[wb_q_wr_ptr_r].wstrb       <= {64{1'b1}};
                wb_q_r[wb_q_wr_ptr_r].mig_part_id <= entries_r[victim_evict_idx_w].mig_part_id;
                wb_q_r[wb_q_wr_ptr_r].poison      <= 1'b0;
                wb_q_wr_ptr_r                     <= ~wb_q_wr_ptr_r;
            end

            if (wb_push_w && !wb_pop_w) begin
                wb_q_count_r <= wb_q_count_r + 2'd1;
            end else if (!wb_push_w && wb_pop_w) begin
                wb_q_count_r <= wb_q_count_r - 2'd1;
            end

            // 2. Lookup statistics and optional rescue consumption
            if (enable && lookup_valid) begin
                lookup_cnt_r <= lookup_cnt_r + 32'd1;
                if (victim_hit_out) begin
                    rescue_hit_cnt_r <= rescue_hit_cnt_r + 32'd1;
                    if (victim_dirty_out) begin
                        dirty_rescue_cnt_r <= dirty_rescue_cnt_r + 32'd1;
                    end
                    if (lk_bypass_hit_w) begin
                        bypass_hit_cnt_r <= bypass_hit_cnt_r + 32'd1;
                    end else if (lk_arr_hit_w) begin
                        if (lookup_consume_on_hit) begin
                            entries_r[lk_arr_idx_w].valid <= 1'b0;
                        end else begin
                            for (int i = 0; i < NUM_ENTRIES; ++i) begin
                                if (entries_r[i].valid) begin
                                    if (IDX_W'(i) == lk_arr_idx_w) begin
                                        entries_r[i].lru_age <= '0;
                                    end else if (entries_r[i].lru_age < entries_r[lk_arr_idx_w].lru_age) begin
                                        entries_r[i].lru_age <= entries_r[i].lru_age + IDX_W'(1);
                                    end
                                end
                            end
                        end
                    end else if (lk_wbq_hit_w && lookup_consume_on_hit &&
                                 !(wb_pop_w && (lk_wbq_slot_w == wb_q_rd_ptr_r))) begin
                        wb_q_r[lk_wbq_slot_w].valid <= 1'b0;
                        if (!wb_push_w && !wb_pop_w && (wb_q_count_r > 2'd0)) begin
                            wb_q_count_r <= wb_q_count_r - 2'd1;
                        end
                    end
                end
            end

            // 3. Snoop / writeback invalidation
            if (inv_valid && (inv_arr_hit_w || inv_wbq_hit_w)) begin
                inv_hit_cnt_r <= inv_hit_cnt_r + 32'd1;
                if (inv_arr_hit_w) begin
                    entries_r[inv_arr_idx_w].valid <= 1'b0;
                    entries_r[inv_arr_idx_w].dirty <= 1'b0;
                end
                if (inv_wbq_hit_w) begin
                    wb_q_r[inv_wbq_slot_w].valid <= 1'b0;
                end
            end

            // 4. Victim insertion (and dirty displacement into wb_q_r if full)
            if (insert_fire_w) begin
                logic [IDX_W-1:0] ref_age;
                insert_cnt_r <= insert_cnt_r + 32'd1;

                ref_age = entries_r[target_slot_w].valid ?
                          entries_r[target_slot_w].lru_age : IDX_W'(NUM_ENTRIES - 1);

                for (int i = 0; i < NUM_ENTRIES; ++i) begin
                    if (IDX_W'(i) == target_slot_w) begin
                        entries_r[i].valid       <= 1'b1;
                        entries_r[i].dirty       <= insert_dirty;
                        entries_r[i].tag         <= insert_tag_w;
                        entries_r[i].mig_part_id <= insert_mig_part_id;
                        entries_r[i].txn_id      <= insert_txn_id;
                        entries_r[i].data        <= insert_data;
                        entries_r[i].word_ecc    <= compute_sector_ecc(insert_data);
                        entries_r[i].lru_age     <= '0;
                    end else if (entries_r[i].valid && (entries_r[i].lru_age < ref_age)) begin
                        entries_r[i].lru_age <= entries_r[i].lru_age + IDX_W'(1);
                    end
                end
            end
        end
    end

    // Export occupancy and telemetry
    logic [IDX_W:0] occ_t;
    always_comb begin
        occ_t = '0;
        for (int i = 0; i < NUM_ENTRIES; ++i) begin
            entry_valid_vec[i] = entries_r[i].valid;
            entry_dirty_vec[i] = entries_r[i].valid && entries_r[i].dirty;
            if (entries_r[i].valid) begin
                occ_t = occ_t + (IDX_W + 1)'(1);
            end
        end
        occupancy_out = occ_t;
    end

    assign rescue_hit_cnt   = rescue_hit_cnt_r;
    assign dirty_rescue_cnt = dirty_rescue_cnt_r;
    assign bypass_hit_cnt   = bypass_hit_cnt_r;
    assign lookup_cnt       = lookup_cnt_r;
    assign insert_cnt       = insert_cnt_r;
    assign inv_hit_cnt      = inv_hit_cnt_r;
    assign wb_drain_cnt     = wb_drain_cnt_r;

    `UNUSED_VAR (lookup_addr)
    `UNUSED_VAR (insert_addr)
    `UNUSED_VAR (inv_addr)

`ifdef SIMULATION
    `RUNTIME_ASSERT(wb_q_count_r <= 2'(WBQ_DEPTH), ("wb_q_count_r overflow"))
`endif

endmodule
