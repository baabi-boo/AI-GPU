// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_coh_order_q #(
    parameter int Q_DEPTH      = 16,
    parameter int ACTIVE_DEPTH = VX_l2_moesi_pkg::L2_SIM_MSHR_DEPTH,
    parameter int SF_SETS     = VX_l2_moesi_pkg::L2_SIM_SF_SETS
) (
    input  logic                                   clk,
    input  logic                                   reset,
    // Incoming coherence requests (from NoC / UCIe)
    input  VX_l2_moesi_pkg::l2_coh_req_t           req_in,
    output logic                                   req_ready,
    // Out-of-order issue interface to snoop filter & MOESI FSM
    output logic                                   issue_valid,
    input  logic                                   issue_ready,
    output VX_l2_moesi_pkg::l2_coh_req_t           issue_req,
    output logic                                   issue_was_requeued,
    input  logic                                   lookup_pending_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    lookup_pending_addr,
    input  logic                                   evaluation_pending_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    evaluation_pending_addr,
    input  logic                                   fsm_request_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    fsm_request_addr,
    // Active transaction table tracking (updated by MOESI FSM)
    input  logic                                   active_alloc_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    active_alloc_addr,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] active_alloc_txn_id,
    input  VX_l2_moesi_pkg::moesi_dir_state_e      active_alloc_state,
    input  logic                                   active_retire_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    active_retire_addr,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] active_retire_txn_id,
    // Optional direct race-bypass notification for PutM/PutO/PutS while line active
    output logic                                   race_bypass_valid,
    input  logic                                   race_bypass_ready,
    output VX_l2_moesi_pkg::l2_coh_req_t           race_bypass_req,
    // Ordering queue status & telemetry
    output logic                                   q_empty,
    output logic                                   q_full,
    output logic [$clog2(Q_DEPTH+1)-1:0]           q_occ_count,
    output logic [31:0]                            conflict_stalls_out,
    output logic [31:0]                            ooo_bypasses_out,
    output logic [31:0]                            retired_txns_out
);

    import VX_l2_moesi_pkg::*;

    localparam int LINE_TAG_W = L2_PA_W - 7;
    localparam int SF_SET_W   = (SF_SETS > 1) ? $clog2(SF_SETS) : 1;
    localparam int Q_IDX_W    = (Q_DEPTH > 1) ? $clog2(Q_DEPTH) : 1;
    localparam int Q_CNT_W    = $clog2(Q_DEPTH + 1);

    `STATIC_ASSERT(Q_DEPTH >= 2 && `IS_POW2(Q_DEPTH), ("Q_DEPTH must be power of 2 >= 2"))
    `STATIC_ASSERT(ACTIVE_DEPTH >= 1, ("ACTIVE_DEPTH must be >= 1"))

    function automatic logic [LINE_TAG_W-1:0] line_key(
        input logic [L2_PA_W-1:0] addr
    );
        logic guard_zero;
        guard_zero = &{1'b0, addr[6:0]};
        return guard_zero ? '0 : addr[L2_PA_W-1:7];
    endfunction

    function automatic logic is_writeback_or_evict(
        input coh_req_op_e op
    );
        return (op == COH_REQ_PUTS) ||
               (op == COH_REQ_PUTE) ||
               (op == COH_REQ_PUTO) ||
               (op == COH_REQ_PUTM);
    endfunction

    typedef struct packed {
        logic                  valid;
        logic [LINE_TAG_W-1:0] key;
        logic [L2_TXN_ID_W-1:0] txn_id;
        moesi_dir_state_e      state;
    } active_line_t;

    typedef struct packed {
        logic        valid;
        l2_coh_req_t req;
        logic [15:0] seq_num;
        logic        blocked_once;
    } wait_slot_t;

    active_line_t [ACTIVE_DEPTH-1:0] active_r;
    wait_slot_t   [Q_DEPTH-1:0]      slots_r;
    logic         [15:0]             next_seq_r;

    // Registered issue & race-bypass outputs
    logic                            issue_valid_r;
    l2_coh_req_t                     issue_req_r;
    logic                            issue_requeued_r;
    logic                            race_bypass_valid_r;
    l2_coh_req_t                     race_bypass_req_r;

    // Telemetry counters
    logic [31:0]                     conflict_stalls_r;
    logic [31:0]                     ooo_bypasses_r;
    logic [31:0]                     retired_txns_r;

    // Queue occupancy & free slot selection
    logic [Q_DEPTH-1:0]              slot_free_vec_w;
    logic                            has_free_slot_w;
    logic [Q_IDX_W-1:0]              free_slot_idx_w;
    logic [Q_CNT_W-1:0]              occ_cnt_w;

    VX_popcount #(
        .MODEL (1),
        .N     (Q_DEPTH)
    ) u_occ_popcnt (
        .data_in  (~slot_free_vec_w),
        .data_out (occ_cnt_w)
    );

    always_comb begin
        has_free_slot_w = 1'b0;
        free_slot_idx_w = '0;
        for (int i = 0; i < Q_DEPTH; ++i) begin
            slot_free_vec_w[i] = !slots_r[i].valid;
            if (!slots_r[i].valid && !has_free_slot_w) begin
                has_free_slot_w = 1'b1;
                free_slot_idx_w = Q_IDX_W'(i);
            end
        end
    end

    assign q_empty     = (occ_cnt_w == '0);
    assign q_full      = !has_free_slot_w;
    assign q_occ_count = occ_cnt_w;

    // Race bypass is only safe once the directory transaction is transient.
    function automatic logic addr_is_active(
        input logic [LINE_TAG_W-1:0] key
    );
        logic hit;
        hit = 1'b0;
        for (int a = 0; a < ACTIVE_DEPTH; ++a) begin
            if (active_r[a].valid && (active_r[a].key == key) && !l2_state_is_stable(active_r[a].state)) begin
                hit = 1'b1;
            end
        end
        return hit;
    endfunction

    function automatic logic same_directory_set(
        input logic [LINE_TAG_W-1:0] left,
        input logic [LINE_TAG_W-1:0] right
    );
        logic guard_zero;
        guard_zero = &{1'b0, left[LINE_TAG_W-1:SF_SET_W], right[LINE_TAG_W-1:SF_SET_W]};
        return !guard_zero && (SF_SETS == 1 || left[SF_SET_W-1:0] == right[SF_SET_W-1:0]);
    endfunction

    function automatic logic addr_is_reserved(input logic [LINE_TAG_W-1:0] key);
        // The address and victim way are sampled by a lookup. Keep later
        // lookups to the same set behind that transaction until its commit.
        return addr_is_active(key) ||
               (issue_valid_r && same_directory_set(line_key(issue_req_r.addr), key)) ||
               (lookup_pending_valid && same_directory_set(line_key(lookup_pending_addr), key)) ||
               (evaluation_pending_valid && same_directory_set(line_key(evaluation_pending_addr), key)) ||
               (fsm_request_valid && same_directory_set(line_key(fsm_request_addr), key));
    endfunction

    // Select oldest non-conflicting entry from the ordering queue (with same-address FIFO order)
    logic               pick_valid_w;
    logic [Q_IDX_W-1:0] pick_idx_w;
    logic               pick_is_ooo_w;
    logic               pick_race_wb_w;

    always_comb begin
        logic [15:0] best_seq;
        logic [15:0] oldest_overall_seq;

        pick_valid_w       = 1'b0;
        pick_idx_w         = '0;
        pick_is_ooo_w      = 1'b0;
        pick_race_wb_w     = 1'b0;
        best_seq           = 16'hFFFF;
        oldest_overall_seq = 16'hFFFF;

        for (int i = 0; i < Q_DEPTH; ++i) begin
            if (slots_r[i].valid && (slots_r[i].seq_num < oldest_overall_seq)) begin
                oldest_overall_seq = slots_r[i].seq_num;
            end
        end

        for (int i = 0; i < Q_DEPTH; ++i) begin
            logic [LINE_TAG_W-1:0] k_i;
            logic                  older_same_key;
            logic                  line_busy;
            logic                  is_wb;

            k_i            = line_key(slots_r[i].req.addr);
            line_busy      = addr_is_reserved(k_i);
            is_wb          = is_writeback_or_evict(slots_r[i].req.op);
            older_same_key = 1'b0;

            if (slots_r[i].valid) begin
                // Preserve strict FIFO ordering among queued requests targeting the same cacheline
                for (int j = 0; j < Q_DEPTH; ++j) begin
                    if (slots_r[j].valid && (j != i) &&
                        (line_key(slots_r[j].req.addr) == k_i) &&
                        (slots_r[j].seq_num < slots_r[i].seq_num)) begin
                        older_same_key = 1'b1;
                    end
                end

                // Writebacks/evictions on an active transient line route via race-bypass channel
                if (addr_is_active(k_i) && is_wb && !race_bypass_valid_r && !pick_race_wb_w) begin
                    pick_race_wb_w = 1'b1;
                    pick_idx_w     = Q_IDX_W'(i);
                end else if (!line_busy && !older_same_key && !pick_race_wb_w) begin
                    if (!pick_valid_w || (slots_r[i].seq_num < best_seq)) begin
                        pick_valid_w = 1'b1;
                        pick_idx_w   = Q_IDX_W'(i);
                        best_seq     = slots_r[i].seq_num;
                    end
                end
            end
        end

        if (pick_valid_w && (best_seq != oldest_overall_seq)) begin
            pick_is_ooo_w = 1'b1;
        end
    end

    // Active line table allocation slot lookup
    logic                            act_match_found_w;
    logic [$clog2(ACTIVE_DEPTH)-1:0] act_match_idx_w;
    logic                            act_free_found_w;
    logic [$clog2(ACTIVE_DEPTH)-1:0] act_free_idx_w;

    always_comb begin
        act_match_found_w = 1'b0;
        act_match_idx_w   = '0;
        act_free_found_w  = 1'b0;
        act_free_idx_w    = '0;
        for (int a = 0; a < ACTIVE_DEPTH; ++a) begin
            if (active_r[a].valid && (active_r[a].key == line_key(active_alloc_addr)) && !act_match_found_w) begin
                act_match_found_w = 1'b1;
                act_match_idx_w   = a[$clog2(ACTIVE_DEPTH)-1:0];
            end
            if (!active_r[a].valid && !act_free_found_w) begin
                act_free_found_w = 1'b1;
                act_free_idx_w   = a[$clog2(ACTIVE_DEPTH)-1:0];
            end
        end
    end

    assign req_ready         = has_free_slot_w;
    assign issue_valid       = issue_valid_r;
    assign issue_req         = issue_req_r;
    assign issue_was_requeued = issue_requeued_r;
    assign race_bypass_valid = race_bypass_valid_r;
    assign race_bypass_req   = race_bypass_req_r;

    assign conflict_stalls_out = conflict_stalls_r;
    assign ooo_bypasses_out    = ooo_bypasses_r;
    assign retired_txns_out    = retired_txns_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            next_seq_r          <= 16'd1;
            issue_valid_r       <= 1'b0;
            issue_req_r         <= '0;
            issue_requeued_r    <= 1'b0;
            race_bypass_valid_r <= 1'b0;
            race_bypass_req_r   <= '0;
            conflict_stalls_r   <= 32'd0;
            ooo_bypasses_r      <= 32'd0;
            retired_txns_r      <= 32'd0;
            for (int i = 0; i < Q_DEPTH; ++i) begin
                slots_r[i] <= '0;
            end
            for (int a = 0; a < ACTIVE_DEPTH; ++a) begin
                active_r[a] <= '0;
            end
        end else begin
            logic can_advance_issue;
            logic popped_from_q;
            logic [Q_IDX_W-1:0] popped_idx;
            logic [31:0] new_conflicts;

            can_advance_issue = (~issue_valid_r) || issue_ready;
            popped_from_q     = 1'b0;
            popped_idx        = '0;
            new_conflicts     = '0;

            // Update active line tracking table (retire first, then alloc/update)
            if (active_retire_valid) begin
                for (int a = 0; a < ACTIVE_DEPTH; ++a) begin
                    if (active_r[a].valid &&
                        ((active_r[a].key == line_key(active_retire_addr)) ||
                         (active_r[a].txn_id == active_retire_txn_id))) begin
                        active_r[a].valid <= 1'b0;
                        active_r[a].state <= DIR_ST_I;
                    end
                end
                retired_txns_r <= retired_txns_r + 32'd1;
            end

            if (active_alloc_valid) begin
                if (act_match_found_w) begin
                    active_r[act_match_idx_w].valid  <= 1'b1;
                    active_r[act_match_idx_w].txn_id <= active_alloc_txn_id;
                    active_r[act_match_idx_w].state  <= active_alloc_state;
                end else if (act_free_found_w) begin
                    active_r[act_free_idx_w].valid  <= 1'b1;
                    active_r[act_free_idx_w].key    <= line_key(active_alloc_addr);
                    active_r[act_free_idx_w].txn_id <= active_alloc_txn_id;
                    active_r[act_free_idx_w].state  <= active_alloc_state;
                end
            end

            // Race-bypass channel handshake for PutM/PutO/PutS while line is transient
            if (race_bypass_valid_r && race_bypass_ready) begin
                race_bypass_valid_r <= 1'b0;
            end
            // The normal output can be consumed while a queue slot is
            // assigned to the separate bypass channel.
            if (issue_valid_r && issue_ready) begin
                issue_valid_r <= 1'b0;
            end
            if (pick_race_wb_w && !race_bypass_valid_r) begin
                race_bypass_valid_r <= 1'b1;
                race_bypass_req_r   <= slots_r[pick_idx_w].req;
                popped_from_q       = 1'b1;
                popped_idx          = pick_idx_w;
            end else if (can_advance_issue) begin
                if (pick_valid_w) begin
                    issue_valid_r    <= 1'b1;
                    issue_req_r      <= slots_r[pick_idx_w].req;
                    issue_requeued_r <= slots_r[pick_idx_w].blocked_once;
                    popped_from_q    = 1'b1;
                    popped_idx       = pick_idx_w;
                    if (pick_is_ooo_w) begin
                        ooo_bypasses_r <= ooo_bypasses_r + 32'd1;
                    end
                end
            end

            // Clear popped slot & mark any remaining blocked waiters
            if (popped_from_q) begin
                slots_r[popped_idx].valid <= 1'b0;
            end
            for (int i = 0; i < Q_DEPTH; ++i) begin
                if (slots_r[i].valid && (!popped_from_q || (Q_IDX_W'(i) != popped_idx))) begin
                    if (addr_is_reserved(line_key(slots_r[i].req.addr)) && !slots_r[i].blocked_once) begin
                        slots_r[i].blocked_once <= 1'b1;
                        new_conflicts += 32'd1;
                    end
                end
            end

            // Enqueue incoming coherence request
            if (req_in.valid && req_ready) begin
                logic [Q_IDX_W-1:0] dst_idx;
                dst_idx = popped_from_q ? popped_idx : free_slot_idx_w;
                slots_r[dst_idx].valid        <= 1'b1;
                slots_r[dst_idx].req          <= req_in;
                slots_r[dst_idx].seq_num      <= next_seq_r;
                slots_r[dst_idx].blocked_once <= addr_is_reserved(line_key(req_in.addr));
                next_seq_r                    <= next_seq_r + 16'd1;
                if (addr_is_reserved(line_key(req_in.addr))) begin
                    new_conflicts += 32'd1;
                end
            end
            if (new_conflicts != 0) begin
                conflict_stalls_r <= conflict_stalls_r + new_conflicts;
            end
        end
    end

    `UNUSED_VAR (req_in.addr[6:0])
    `UNUSED_VAR (active_alloc_addr[6:0])
    `UNUSED_VAR (active_retire_addr[6:0])

endmodule
