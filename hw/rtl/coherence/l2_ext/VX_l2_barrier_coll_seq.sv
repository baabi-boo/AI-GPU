// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_barrier_coll_seq #(
    parameter int NUM_SLOTS  = 16,
    parameter int NUM_NODES  = VX_l2_moesi_pkg::L2_MAX_NODES,
    parameter int SLOT_W     = (NUM_SLOTS > 1) ? $clog2(NUM_SLOTS) : 1,
    parameter int NODE_ID_W  = VX_l2_moesi_pkg::L2_NODE_ID_W
) (
    input  logic                                clk,
    input  logic                                reset,
    input  logic                                enable,

    // Barrier / Collective Slot Configuration Port
    input  logic                                slot_cfg_valid,
    input  logic [SLOT_W-1:0]                   slot_cfg_id,
    input  logic [NUM_NODES-1:0]                slot_cfg_member_mask,
    input  logic                                slot_cfg_is_collective,
    input  VX_l2_moesi_pkg::l2_dtype_e          slot_cfg_dtype,
    input  logic [1:0]                          slot_cfg_red_op, // 0=SUM, 1=MIN, 2=MAX, 3=BARRIER_ONLY
    input  logic                                slot_cfg_clear,

    // Node Arrival Port (from NoC/cluster barrier or collective request)
    input  logic                                arrive_valid,
    output logic                                arrive_ready,
    input  logic [SLOT_W-1:0]                   arrive_slot_id,
    input  logic [NODE_ID_W-1:0]                arrive_node_id,
    input  logic                                arrive_phase_parity,
    input  logic [31:0]                         arrive_payload,

    // Downstream Kahan / Reduction ALU Handshake
    output logic                                alu_req_valid,
    input  logic                                alu_req_ready,
    output logic [SLOT_W-1:0]                   alu_req_slot_id,
    output VX_l2_moesi_pkg::l2_dtype_e          alu_req_dtype,
    output logic [1:0]                          alu_req_op,
    output logic                                alu_req_first_term,
    output logic [31:0]                         alu_req_acc_in,
    output logic [31:0]                         alu_req_operand,

    input  logic                                alu_rsp_valid,
    input  logic [SLOT_W-1:0]                   alu_rsp_slot_id,
    input  logic [31:0]                         alu_rsp_result,
    input  logic                                alu_rsp_nan_flag,

    // Broadcast Release Trigger Output
    output logic                                release_valid,
    input  logic                                release_ready,
    output logic [SLOT_W-1:0]                   release_slot_id,
    output logic [NUM_NODES-1:0]                release_mask_out,
    output logic                                release_phase_out,
    output logic [31:0]                         release_red_val_out,
    output logic                                release_nan_out,

    // Watchdog & Observable Barrier / Collective Status + Telemetry
    input  logic [15:0]                         cfg_timeout_cycles,
    output logic [NUM_SLOTS-1:0]                slot_active_vec,
    output logic [NUM_SLOTS-1:0]                slot_phase_vec,
    output logic [NUM_SLOTS-1:0]                slot_timeout_vec,
    output logic [NUM_SLOTS-1:0][NUM_NODES-1:0] slot_missing_mask_vec,
    output logic [31:0]                         barrier_completed_cnt,
    output logic [31:0]                         coll_completed_cnt,
    output logic [31:0]                         aba_race_deferred_cnt,
    output logic [31:0]                         dup_arrival_ignored_cnt,
    output logic [31:0]                         timeout_alert_cnt
);
    import VX_l2_moesi_pkg::*;

    `STATIC_ASSERT((NUM_SLOTS >= 2) && `IS_POW2(NUM_SLOTS), ("NUM_SLOTS must be pow2 >= 2"))
    `STATIC_ASSERT((NUM_NODES >= 2) && (NUM_NODES <= 32), ("NUM_NODES must be in [2, 32]"))

    localparam logic [1:0] RED_OP_BARRIER = 2'd3;

    typedef enum logic [1:0] {
        SLOT_IDLE        = 2'd0,
        SLOT_COLLECTING  = 2'd1,
        SLOT_ALU_WAIT    = 2'd2,
        SLOT_RELEASE_PND = 2'd3
    } slot_state_e;

    typedef struct packed {
        logic                  configured;
        slot_state_e           state;
        logic [NUM_NODES-1:0]  member_mask;
        logic [NUM_NODES-1:0]  cur_arrival_vec;
        logic [NUM_NODES-1:0]  next_arrival_vec; // ABA next-generation early arrival buffer
        logic                  phase_parity;
        logic                  is_collective;
        l2_dtype_e             dtype;
        logic [1:0]            red_op;
        logic [31:0]           acc_value;
        logic [31:0]           next_acc_seed;
        logic                  has_next_seed;
        logic                  first_term_done;
        logic                  nan_seen;
        logic [7:0]            arrivals_in_gen;
        logic [7:0]            pend_alu_cnt;
        logic [15:0]           idle_wait_cycles;
        logic                  timed_out;
    } barrier_slot_t;

    barrier_slot_t [NUM_SLOTS-1:0] slots_r;

    // Pending reduction FIFO queue feeding the Kahan/FP reduction ALU
    localparam int PEND_Q_DEPTH = 16;
    localparam int PEND_PTR_W   = $clog2(PEND_Q_DEPTH);

    typedef struct packed {
        logic              valid;
        logic [SLOT_W-1:0] slot_id;
        l2_dtype_e         dtype;
        logic [1:0]        red_op;
        logic              first_term;
        logic [31:0]       operand;
    } pend_alu_item_t;

    pend_alu_item_t [PEND_Q_DEPTH-1:0] pend_q_r;
    logic [PEND_PTR_W-1:0]             pend_rd_ptr_r;
    logic [PEND_PTR_W-1:0]             pend_wr_ptr_r;
    logic [PEND_PTR_W:0]               pend_count_r;

    logic                              alu_inflight_r;
    logic [SLOT_W-1:0]                 alu_inflight_slot_r;

    // Release round-robin pointer
    logic [SLOT_W-1:0]                 rel_rr_ptr_r;

    // Telemetry counters
    logic [31:0] bar_done_cnt_r;
    logic [31:0] coll_done_cnt_r;
    logic [31:0] aba_def_cnt_r;
    logic [31:0] dup_ign_cnt_r;
    logic [31:0] timeout_cnt_r;

    logic [15:0] eff_timeout_w;
    assign eff_timeout_w = (cfg_timeout_cycles == 16'd0) ? 16'd4096 : cfg_timeout_cycles;

    // -------------------------------------------------------------------------
    // Combinational Arrival Classification (Current Gen vs Next Gen ABA Guard)
    // -------------------------------------------------------------------------
    logic [NUM_NODES-1:0] arrive_node_oh_w;
    logic                 arr_slot_ok_w;
    logic                 arr_is_member_w;
    logic                 arr_phase_match_w;
    logic                 arr_next_phase_w;
    logic                 arr_dup_cur_w;
    logic                 arr_dup_next_w;
    logic                 arr_needs_alu_w;
    logic                 pend_q_full_w;
    logic                 pend_q_empty_w;

    assign pend_q_full_w  = (pend_count_r == (PEND_PTR_W + 1)'(PEND_Q_DEPTH));
    assign pend_q_empty_w = (pend_count_r == '0);

    always_comb begin
        arrive_node_oh_w = '0;
        if (int'(arrive_node_id) < NUM_NODES) begin
            arrive_node_oh_w[arrive_node_id[$clog2(NUM_NODES)-1:0]] = 1'b1;
        end

        arr_slot_ok_w     = slots_r[arrive_slot_id].configured;
        arr_is_member_w   = |(slots_r[arrive_slot_id].member_mask & arrive_node_oh_w);
        arr_phase_match_w = (arrive_phase_parity == slots_r[arrive_slot_id].phase_parity);
        arr_next_phase_w  = (arrive_phase_parity == ~slots_r[arrive_slot_id].phase_parity);
        arr_dup_cur_w     = |(slots_r[arrive_slot_id].cur_arrival_vec & arrive_node_oh_w);
        arr_dup_next_w    = |(slots_r[arrive_slot_id].next_arrival_vec & arrive_node_oh_w);
        arr_needs_alu_w   = slots_r[arrive_slot_id].is_collective &&
                            (slots_r[arrive_slot_id].red_op != RED_OP_BARRIER);
    end

    assign arrive_ready = enable && (!arr_needs_alu_w || !pend_q_full_w);

    // -------------------------------------------------------------------------
    // ALU Request Issue Selection
    // -------------------------------------------------------------------------
    pend_alu_item_t head_alu_w;
    assign head_alu_w = pend_q_r[pend_rd_ptr_r];

    assign alu_req_valid      = enable && !pend_q_empty_w && !alu_inflight_r && head_alu_w.valid;
    assign alu_req_slot_id    = head_alu_w.slot_id;
    assign alu_req_dtype      = head_alu_w.dtype;
    assign alu_req_op         = head_alu_w.red_op;
    assign alu_req_first_term = head_alu_w.first_term;
    assign alu_req_acc_in     = slots_r[head_alu_w.slot_id].acc_value;
    assign alu_req_operand    = head_alu_w.operand;

    // -------------------------------------------------------------------------
    // Release Broadcast Arbiter Across All Slots in SLOT_RELEASE_PND
    // -------------------------------------------------------------------------
    logic              rel_found_w;
    logic [SLOT_W-1:0] rel_idx_w;
    logic [SLOT_W-1:0] rel_cand_t;

    always_comb begin
        rel_found_w = 1'b0;
        rel_idx_w   = '0;
        rel_cand_t  = '0;
        if (enable) begin
            for (int off = 0; off < NUM_SLOTS; ++off) begin
                rel_cand_t = SLOT_W'((int'(rel_rr_ptr_r) + off) % NUM_SLOTS);
                if (!rel_found_w && (slots_r[rel_cand_t].state == SLOT_RELEASE_PND)) begin
                    rel_found_w = 1'b1;
                    rel_idx_w   = rel_cand_t;
                end
            end
        end
    end

    assign release_valid       = rel_found_w;
    assign release_slot_id     = rel_idx_w;
    assign release_mask_out    = slots_r[rel_idx_w].member_mask;
    assign release_phase_out   = slots_r[rel_idx_w].phase_parity;
    assign release_red_val_out = slots_r[rel_idx_w].acc_value;
    assign release_nan_out     = slots_r[rel_idx_w].nan_seen;

    // -------------------------------------------------------------------------
    // Sequential State Machine for Slots, Reduction Queue, Timeout & ABA Flip
    // -------------------------------------------------------------------------
    logic arrive_fire_w;
    logic alu_req_fire_w;
    logic release_fire_w;

    assign arrive_fire_w  = arrive_valid && arrive_ready;
    assign alu_req_fire_w = alu_req_valid && alu_req_ready;
    assign release_fire_w = release_valid && release_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int s = 0; s < NUM_SLOTS; ++s) begin
                slots_r[s] <= '0;
            end
            for (int q = 0; q < PEND_Q_DEPTH; ++q) begin
                pend_q_r[q] <= '0;
            end
            pend_rd_ptr_r       <= '0;
            pend_wr_ptr_r       <= '0;
            pend_count_r        <= '0;
            alu_inflight_r      <= 1'b0;
            alu_inflight_slot_r <= '0;
            rel_rr_ptr_r        <= '0;
            bar_done_cnt_r      <= 32'd0;
            coll_done_cnt_r     <= 32'd0;
            aba_def_cnt_r       <= 32'd0;
            dup_ign_cnt_r       <= 32'd0;
            timeout_cnt_r       <= 32'd0;
        end else begin
            // 1. Per-slot timeout watchdog while waiting on partial arrivals
            if (enable) begin
                for (int s = 0; s < NUM_SLOTS; ++s) begin
                    logic got_progress;
                    got_progress = (arrive_fire_w && (arrive_slot_id == SLOT_W'(s))) ||
                                   (release_fire_w && (rel_idx_w == SLOT_W'(s))) ||
                                   (slot_cfg_valid && (slot_cfg_id == SLOT_W'(s)));
                    if (slots_r[s].configured &&
                        (slots_r[s].state == SLOT_COLLECTING) &&
                        (slots_r[s].cur_arrival_vec != '0) &&
                        !got_progress) begin
                        if (slots_r[s].idle_wait_cycles < eff_timeout_w) begin
                            slots_r[s].idle_wait_cycles <= slots_r[s].idle_wait_cycles + 16'd1;
                            if ((slots_r[s].idle_wait_cycles + 16'd1) == eff_timeout_w) begin
                                slots_r[s].timed_out <= 1'b1;
                                timeout_cnt_r        <= timeout_cnt_r + 32'd1;
                            end
                        end
                    end else if (got_progress) begin
                        slots_r[s].idle_wait_cycles <= 16'd0;
                        slots_r[s].timed_out        <= 1'b0;
                    end
                end
            end

            // 2. Slot configuration / explicit reset
            if (slot_cfg_valid) begin
                if (slot_cfg_clear) begin
                    slots_r[slot_cfg_id] <= '0;
                end else begin
                    slots_r[slot_cfg_id].configured       <= 1'b1;
                    slots_r[slot_cfg_id].state            <= SLOT_COLLECTING;
                    slots_r[slot_cfg_id].member_mask      <= (slot_cfg_member_mask == '0) ?
                                                             {{(NUM_NODES-1){1'b0}}, 1'b1} :
                                                             slot_cfg_member_mask;
                    slots_r[slot_cfg_id].cur_arrival_vec  <= '0;
                    slots_r[slot_cfg_id].next_arrival_vec <= '0;
                    slots_r[slot_cfg_id].phase_parity     <= 1'b0;
                    slots_r[slot_cfg_id].is_collective    <= slot_cfg_is_collective;
                    slots_r[slot_cfg_id].dtype            <= slot_cfg_dtype;
                    slots_r[slot_cfg_id].red_op           <= slot_cfg_red_op;
                    slots_r[slot_cfg_id].acc_value        <= 32'd0;
                    slots_r[slot_cfg_id].next_acc_seed    <= 32'd0;
                    slots_r[slot_cfg_id].has_next_seed    <= 1'b0;
                    slots_r[slot_cfg_id].first_term_done  <= 1'b0;
                    slots_r[slot_cfg_id].nan_seen         <= 1'b0;
                    slots_r[slot_cfg_id].arrivals_in_gen  <= 8'd0;
                    slots_r[slot_cfg_id].pend_alu_cnt     <= 8'd0;
                    slots_r[slot_cfg_id].idle_wait_cycles <= 16'd0;
                    slots_r[slot_cfg_id].timed_out        <= 1'b0;
                end
            end

            // 3. Reduction Queue push/pop tracking
            begin
                logic do_push;
                logic do_pop;
                do_push = arrive_fire_w && arr_slot_ok_w && arr_is_member_w &&
                          arr_phase_match_w && !arr_dup_cur_w && arr_needs_alu_w &&
                          (slots_r[arrive_slot_id].state == SLOT_COLLECTING);
                do_pop  = alu_req_fire_w;

                if (do_push) begin
                    pend_q_r[pend_wr_ptr_r].valid      <= 1'b1;
                    pend_q_r[pend_wr_ptr_r].slot_id    <= arrive_slot_id;
                    pend_q_r[pend_wr_ptr_r].dtype      <= slots_r[arrive_slot_id].dtype;
                    pend_q_r[pend_wr_ptr_r].red_op     <= slots_r[arrive_slot_id].red_op;
                    pend_q_r[pend_wr_ptr_r].first_term <= !slots_r[arrive_slot_id].first_term_done;
                    pend_q_r[pend_wr_ptr_r].operand    <= arrive_payload;
                    pend_wr_ptr_r                      <= pend_wr_ptr_r + PEND_PTR_W'(1);
                    slots_r[arrive_slot_id].first_term_done <= 1'b1;
                    slots_r[arrive_slot_id].pend_alu_cnt    <= slots_r[arrive_slot_id].pend_alu_cnt + 8'd1;
                end

                if (do_pop) begin
                    pend_q_r[pend_rd_ptr_r].valid <= 1'b0;
                    pend_rd_ptr_r                 <= pend_rd_ptr_r + PEND_PTR_W'(1);
                    alu_inflight_r                <= 1'b1;
                    alu_inflight_slot_r           <= head_alu_w.slot_id;
                end

                if (do_push && !do_pop) begin
                    pend_count_r <= pend_count_r + (PEND_PTR_W + 1)'(1);
                end else if (!do_push && do_pop) begin
                    pend_count_r <= pend_count_r - (PEND_PTR_W + 1)'(1);
                end
            end

            // 4. Process incoming node barrier/collective arrival
            if (arrive_fire_w && arr_slot_ok_w && arr_is_member_w) begin
                if (arr_phase_match_w && (slots_r[arrive_slot_id].state == SLOT_COLLECTING)) begin
                    if (arr_dup_cur_w) begin
                        dup_ign_cnt_r <= dup_ign_cnt_r + 32'd1;
                    end else begin
                        logic [NUM_NODES-1:0] new_arr_vec;
                        logic                 all_arrived;
                        new_arr_vec = slots_r[arrive_slot_id].cur_arrival_vec | arrive_node_oh_w;
                        all_arrived = ((new_arr_vec & slots_r[arrive_slot_id].member_mask) ==
                                       slots_r[arrive_slot_id].member_mask);

                        slots_r[arrive_slot_id].cur_arrival_vec <= new_arr_vec;
                        slots_r[arrive_slot_id].arrivals_in_gen <= slots_r[arrive_slot_id].arrivals_in_gen + 8'd1;

                        if (all_arrived) begin
                            if (!arr_needs_alu_w) begin
                                slots_r[arrive_slot_id].state <= SLOT_RELEASE_PND;
                            end else begin
                                slots_r[arrive_slot_id].state <= SLOT_ALU_WAIT;
                            end
                        end
                    end
                end else if (arr_next_phase_w) begin
                    if (arr_dup_next_w) begin
                        dup_ign_cnt_r <= dup_ign_cnt_r + 32'd1;
                    end else begin
                        slots_r[arrive_slot_id].next_arrival_vec <=
                            slots_r[arrive_slot_id].next_arrival_vec | arrive_node_oh_w;
                        if (!slots_r[arrive_slot_id].has_next_seed) begin
                            slots_r[arrive_slot_id].next_acc_seed <= arrive_payload;
                            slots_r[arrive_slot_id].has_next_seed <= 1'b1;
                        end
                        aba_def_cnt_r <= aba_def_cnt_r + 32'd1;
                    end
                end else begin
                    dup_ign_cnt_r <= dup_ign_cnt_r + 32'd1;
                end
            end

            // 5. Process Kahan / Reduction ALU completion response
            if (alu_rsp_valid) begin
                logic [SLOT_W-1:0] rslot;
                logic [7:0]        rem_cnt;
                rslot = alu_rsp_slot_id;
                if (alu_inflight_r && (alu_inflight_slot_r == rslot)) begin
                    alu_inflight_r <= 1'b0;
                end
                slots_r[rslot].acc_value <= alu_rsp_result;
                if (alu_rsp_nan_flag) begin
                    slots_r[rslot].nan_seen <= 1'b1;
                end
                if (slots_r[rslot].pend_alu_cnt > 8'd0) begin
                    rem_cnt = slots_r[rslot].pend_alu_cnt - 8'd1;
                    slots_r[rslot].pend_alu_cnt <= rem_cnt;
                    if ((slots_r[rslot].state == SLOT_ALU_WAIT) && (rem_cnt == 8'd0)) begin
                        slots_r[rslot].state <= SLOT_RELEASE_PND;
                    end
                end
            end

            // 6. Complete broadcast release & flip generation parity safely
            if (release_fire_w) begin
                logic [NUM_NODES-1:0] promoted_vec;
                logic                 promoted_done;
                promoted_vec  = slots_r[rel_idx_w].next_arrival_vec;
                promoted_done = (promoted_vec != '0) &&
                                ((promoted_vec & slots_r[rel_idx_w].member_mask) ==
                                 slots_r[rel_idx_w].member_mask);

                slots_r[rel_idx_w].phase_parity     <= ~slots_r[rel_idx_w].phase_parity;
                slots_r[rel_idx_w].cur_arrival_vec  <= promoted_vec;
                slots_r[rel_idx_w].next_arrival_vec <= '0;
                slots_r[rel_idx_w].acc_value        <= slots_r[rel_idx_w].has_next_seed ?
                                                       slots_r[rel_idx_w].next_acc_seed : 32'd0;
                slots_r[rel_idx_w].next_acc_seed    <= 32'd0;
                slots_r[rel_idx_w].has_next_seed    <= 1'b0;
                slots_r[rel_idx_w].first_term_done  <= 1'b0;
                slots_r[rel_idx_w].nan_seen         <= 1'b0;
                slots_r[rel_idx_w].arrivals_in_gen  <= 8'd0;
                slots_r[rel_idx_w].idle_wait_cycles <= 16'd0;
                slots_r[rel_idx_w].timed_out        <= 1'b0;
                slots_r[rel_idx_w].state            <= promoted_done ? SLOT_RELEASE_PND : SLOT_COLLECTING;

                rel_rr_ptr_r <= SLOT_W'((int'(rel_idx_w) + 1) % NUM_SLOTS);
                if (slots_r[rel_idx_w].is_collective) begin
                    coll_done_cnt_r <= coll_done_cnt_r + 32'd1;
                end else begin
                    bar_done_cnt_r  <= bar_done_cnt_r + 32'd1;
                end
            end
        end
    end

    // Export slot active/phase/timeout/missing vectors and telemetry
    for (genvar s = 0; s < NUM_SLOTS; ++s) begin : g_slot_status
        assign slot_active_vec[s]       = slots_r[s].configured && (slots_r[s].state != SLOT_IDLE);
        assign slot_phase_vec[s]        = slots_r[s].phase_parity;
        assign slot_timeout_vec[s]      = slots_r[s].configured && slots_r[s].timed_out;
        assign slot_missing_mask_vec[s] = slots_r[s].configured ?
                                          (slots_r[s].member_mask & (~slots_r[s].cur_arrival_vec)) : '0;
    end

    assign barrier_completed_cnt   = bar_done_cnt_r;
    assign coll_completed_cnt      = coll_done_cnt_r;
    assign aba_race_deferred_cnt   = aba_def_cnt_r;
    assign dup_arrival_ignored_cnt = dup_ign_cnt_r;
    assign timeout_alert_cnt       = timeout_cnt_r;

`ifdef SIMULATION
    `RUNTIME_ASSERT(pend_count_r <= (PEND_PTR_W + 1)'(PEND_Q_DEPTH), ("pend_count_r overflow"))
`endif

endmodule
