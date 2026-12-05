// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_proto_checker #(
    parameter int TRACK_SLOTS    = 16,
    parameter int DWELL_MAX_DEF  = 512,
    parameter int MAX_SHARERS    = VX_l2_moesi_pkg::L2_MAX_SHARERS
) (
    input  logic                                     clk,
    input  logic                                     reset,
    input  logic                                     chk_en,
    input  logic                                     clear_sticky,
    input  logic [11:0]                              dwell_thresh_cfg,
    // Directory state-update observation port (with prior state context)
    input  logic                                     dir_upd_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]      dir_upd_addr,
    input  VX_l2_moesi_pkg::moesi_dir_state_e        dir_prev_state,
    input  VX_l2_moesi_pkg::l2_dir_entry_t           dir_new_entry,
    input  VX_l2_moesi_pkg::coh_req_op_e             dir_cause_op,
    // Outgoing coherence response observation port
    input  logic                                     coh_rsp_valid,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t             coh_rsp,
    input  logic [MAX_SHARERS-1:0]                   coh_cur_sharer_vec,
    input  VX_l2_moesi_pkg::moesi_dir_state_e        coh_cur_dir_state,
    // Transient dwell-time tracking lifecycle ports
    input  logic                                     txn_start_valid,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0]  txn_start_id,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]      txn_start_addr,
    input  VX_l2_moesi_pkg::moesi_dir_state_e        txn_start_state,
    input  logic                                     txn_done_valid,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0]  txn_done_id,
    // Sticky protocol violation alert, code & telemetry outputs
    output logic                                     proto_violation_alert,
    output logic [7:0]                               proto_violation_code,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]      proto_violation_addr,
    output VX_l2_moesi_pkg::moesi_dir_state_e        proto_violation_state,
    output logic [31:0]                              proto_checks_cnt_out,
    output logic [31:0]                              proto_violations_cnt_out,
    output logic [31:0]                              proto_swmr_errs_cnt_out,
    output logic [31:0]                              proto_trans_errs_cnt_out,
    output logic [31:0]                              proto_rsp_errs_cnt_out,
    output logic [31:0]                              proto_dwell_errs_cnt_out,
    output logic [11:0]                              proto_max_dwell_out,
    output logic [4:0]                               proto_active_trans_cnt_out,
    output logic [7:0]                               proto_last_err_code_out,
    output logic [31:0]                              proto_last_err_cycle_out,
    output logic [3:0][7:0]                          proto_err_hist_codes_out,
    output logic [3:0][31:0]                         proto_err_hist_cycles_out
);

    import VX_l2_moesi_pkg::*;

    localparam int TAG_W = L2_PA_W - 7;

    `STATIC_ASSERT(TRACK_SLOTS >= 4 && TRACK_SLOTS <= 32, ("TRACK_SLOTS must be in [4, 32]"))
    `STATIC_ASSERT(MAX_SHARERS == 16, ("MAX_SHARERS must be 16"))

    // Protocol Violation Error Codes (8-bit sticky capture)
    typedef enum logic [7:0] {
        PERR_NONE                  = 8'h00,
        PERR_SWMR_ME_SHARER_CNT    = 8'h01, // M or E state with popcount(sharer_vec) != 1
        PERR_SWMR_ME_OWNER_MISMATCH= 8'h02, // M or E state where owner bit not set in sharer_vec
        PERR_SWMR_O_OWNER_MISSING  = 8'h03, // O state where owner bit not set in sharer_vec
        PERR_SWMR_O_NO_SHARERS     = 8'h04, // O state with zero sharers
        PERR_SWMR_I_NONZERO_SHARER = 8'h05, // I state with non-zero sharer_vec
        PERR_SWMR_S_EMPTY_SHARER   = 8'h06, // S state with zero sharers
        PERR_ILLEGAL_TRANSITION    = 8'h10, // Disallowed prev->new state edge
        PERR_ILLEGAL_OP_STATE      = 8'h11, // Cause op incompatible with transition
        PERR_RSP_GRANT_CONFLICT    = 8'h20, // Exclusive/Modified grant while other sharers exist
        PERR_RSP_POISON_CLEAN_DATA = 8'h21, // Poisoned state issuing non-ERR/non-poison data
        PERR_RSP_INVALID_OP        = 8'h22, // Invalid/NONE coherence response emitted
        PERR_RSP_STATE_MISMATCH    = 8'h23, // Response opcode disagrees with grant_state
        PERR_DWELL_TIMEOUT         = 8'h30, // Transient state exceeded max dwell threshold
        PERR_TAG_ADDR_MISMATCH     = 8'h40  // Directory entry line_tag != dir_upd_addr[47:7]
    } proto_err_code_e;

    typedef struct packed {
        logic                   valid;
        logic [L2_TXN_ID_W-1:0] txn_id;
        logic [L2_PA_W-1:0]     addr;
        moesi_dir_state_e       trans_state;
        logic [11:0]            dwell_cnt;
        logic                   timed_out;
    } dwell_slot_t;

    function automatic logic [4:0] popcnt16(
        input logic [15:0] v
    );
        logic [4:0] c;
        c = 5'd0;
        for (int b = 0; b < 16; ++b) begin
            c = c + {4'd0, v[b]};
        end
        return c;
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

    // Check MOESI Single-Writer-Multiple-Reader (SWMR) invariant on directory entry
    function automatic proto_err_code_e check_swmr_invariant(
        input l2_dir_entry_t ent
    );
        logic [4:0]               sh_cnt;
        logic [MAX_SHARERS-1:0]   owner_bit;
        logic                     owner_in_vec;
        logic                     guard_ent;

        guard_ent = &{1'b0, ent.line_tag, ent.dirty_in_llc, ent.sf_tracked, ent.rrpv, ent.poison};
        if (guard_ent) begin
            return PERR_NONE;
        end

        if (!ent.valid) begin
            if ((ent.state != DIR_ST_I) && (ent.state != DIR_ST_POISON)) begin
                return PERR_ILLEGAL_TRANSITION;
            end
            if (ent.sharer_vec != '0) begin
                return PERR_SWMR_I_NONZERO_SHARER;
            end
            return PERR_NONE;
        end

        sh_cnt       = popcnt16(ent.sharer_vec);
        owner_bit    = node_bitmask(ent.owner_node);
        owner_in_vec = |(ent.sharer_vec & owner_bit);

        case (ent.state)
            DIR_ST_I: begin
                if (sh_cnt != 5'd0) begin
                    return PERR_SWMR_I_NONZERO_SHARER;
                end
            end
            DIR_ST_S: begin
                if (sh_cnt == 5'd0) begin
                    return PERR_SWMR_S_EMPTY_SHARER;
                end
            end
            DIR_ST_E,
            DIR_ST_M: begin
                if (sh_cnt != 5'd1) begin
                    return PERR_SWMR_ME_SHARER_CNT;
                end
                if (!owner_in_vec) begin
                    return PERR_SWMR_ME_OWNER_MISMATCH;
                end
            end
            DIR_ST_O: begin
                if (sh_cnt == 5'd0) begin
                    return PERR_SWMR_O_NO_SHARERS;
                end
                if (!owner_in_vec) begin
                    return PERR_SWMR_O_OWNER_MISSING;
                end
            end
            default: begin
                // Transient and poison states allow intermediate sharer masks while draining acks
                return PERR_NONE;
            end
        endcase
        return PERR_NONE;
    endfunction

    // Legal MOESI Directory State Transition Matrix Verification
    function automatic logic is_transition_legal(
        input moesi_dir_state_e prev_st,
        input moesi_dir_state_e next_st
    );
        // Self-loop or poison containment is always legal
        if ((prev_st == next_st) || (next_st == DIR_ST_POISON)) begin
            return 1'b1;
        end

        case (prev_st)
            DIR_ST_I: begin
                return (next_st == DIR_ST_S) || (next_st == DIR_ST_E) || (next_st == DIR_ST_M) ||
                       (next_st == DIR_ST_IS_D) || (next_st == DIR_ST_IE_D) ||
                       (next_st == DIR_ST_IM_AD) || (next_st == DIR_ST_IM_A) ||
                       (next_st == DIR_ST_IM_D) || (next_st == DIR_ST_SM_A) ||
                       (next_st == DIR_ST_MI_A) || (next_st == DIR_ST_OI_A) ||
                       (next_st == DIR_ST_EI_A) || (next_st == DIR_ST_SI_A) ||
                       (next_st == DIR_ST_II_A);
            end
            DIR_ST_S: begin
                return (next_st == DIR_ST_I) || (next_st == DIR_ST_M) ||
                       (next_st == DIR_ST_SM_AD) || (next_st == DIR_ST_SM_A) ||
                       (next_st == DIR_ST_SI_A) || (next_st == DIR_ST_MI_A) ||
                       (next_st == DIR_ST_OI_A) || (next_st == DIR_ST_EI_A) ||
                       (next_st == DIR_ST_IM_AD) || (next_st == DIR_ST_II_A);
            end
            DIR_ST_E: begin
                return (next_st == DIR_ST_I) || (next_st == DIR_ST_S) || (next_st == DIR_ST_M) ||
                       (next_st == DIR_ST_EM_A) || (next_st == DIR_ST_EI_A) ||
                       (next_st == DIR_ST_SI_A) || (next_st == DIR_ST_OI_A) ||
                       (next_st == DIR_ST_MI_A) || (next_st == DIR_ST_IS_D) ||
                       (next_st == DIR_ST_IM_A) || (next_st == DIR_ST_II_A);
            end
            DIR_ST_O: begin
                return (next_st == DIR_ST_I) || (next_st == DIR_ST_S) || (next_st == DIR_ST_M) ||
                       (next_st == DIR_ST_OM_A) || (next_st == DIR_ST_OI_A) ||
                       (next_st == DIR_ST_SI_A) || (next_st == DIR_ST_EI_A) ||
                       (next_st == DIR_ST_MI_A) || (next_st == DIR_ST_MO_A) ||
                       (next_st == DIR_ST_II_A);
            end
            DIR_ST_M: begin
                return (next_st == DIR_ST_I) || (next_st == DIR_ST_S) || (next_st == DIR_ST_O) ||
                       (next_st == DIR_ST_MI_A) || (next_st == DIR_ST_MO_A) ||
                       (next_st == DIR_ST_MS_A) || (next_st == DIR_ST_IM_A) ||
                       (next_st == DIR_ST_OI_A) || (next_st == DIR_ST_EI_A) ||
                       (next_st == DIR_ST_SI_A) || (next_st == DIR_ST_SM_A) ||
                       (next_st == DIR_ST_II_A);
            end
            // Transient states must resolve to stable states, follow-on drain, or II_A race cleanup
            DIR_ST_IS_D:  return (next_st == DIR_ST_S) || (next_st == DIR_ST_E) || (next_st == DIR_ST_I) || (next_st == DIR_ST_II_A);
            DIR_ST_IE_D:  return (next_st == DIR_ST_E) || (next_st == DIR_ST_S) || (next_st == DIR_ST_I) || (next_st == DIR_ST_II_A);
            DIR_ST_IM_AD: return (next_st == DIR_ST_IM_A) || (next_st == DIR_ST_IM_D) || (next_st == DIR_ST_M) || (next_st == DIR_ST_II_A) || (next_st == DIR_ST_I);
            DIR_ST_IM_A:  return (next_st == DIR_ST_M) || (next_st == DIR_ST_I) || (next_st == DIR_ST_II_A);
            DIR_ST_IM_D:  return (next_st == DIR_ST_M) || (next_st == DIR_ST_I) || (next_st == DIR_ST_II_A);
            DIR_ST_SM_AD: return (next_st == DIR_ST_SM_A) || (next_st == DIR_ST_M) || (next_st == DIR_ST_S) || (next_st == DIR_ST_II_A);
            DIR_ST_SM_A:  return (next_st == DIR_ST_M) || (next_st == DIR_ST_S) || (next_st == DIR_ST_I) || (next_st == DIR_ST_II_A);
            DIR_ST_OM_A:  return (next_st == DIR_ST_M) || (next_st == DIR_ST_O) || (next_st == DIR_ST_I) || (next_st == DIR_ST_II_A);
            DIR_ST_EM_A:  return (next_st == DIR_ST_M) || (next_st == DIR_ST_E) || (next_st == DIR_ST_I) || (next_st == DIR_ST_II_A);
            DIR_ST_MI_A:  return (next_st == DIR_ST_I) || (next_st == DIR_ST_S) || (next_st == DIR_ST_O) || (next_st == DIR_ST_M) || (next_st == DIR_ST_II_A);
            DIR_ST_OI_A:  return (next_st == DIR_ST_I) || (next_st == DIR_ST_S) || (next_st == DIR_ST_O) || (next_st == DIR_ST_II_A);
            DIR_ST_EI_A:  return (next_st == DIR_ST_I) || (next_st == DIR_ST_S) || (next_st == DIR_ST_E) || (next_st == DIR_ST_II_A);
            DIR_ST_SI_A:  return (next_st == DIR_ST_S) || (next_st == DIR_ST_O) || (next_st == DIR_ST_I) || (next_st == DIR_ST_II_A);
            DIR_ST_MO_A:  return (next_st == DIR_ST_O) || (next_st == DIR_ST_S) || (next_st == DIR_ST_I) || (next_st == DIR_ST_II_A);
            DIR_ST_MS_A:  return (next_st == DIR_ST_S) || (next_st == DIR_ST_I) || (next_st == DIR_ST_II_A);
            DIR_ST_II_A:  return (next_st == DIR_ST_I);
            DIR_ST_POISON:return (next_st == DIR_ST_I); // Only explicit reset/scrub recovery clears poison
            default:      return 1'b0;
        endcase
    endfunction

    function automatic logic is_cause_op_compatible(
        input coh_req_op_e      op,
        input moesi_dir_state_e next_st
    );
        if (op == COH_REQ_NONE) begin
            return 1'b1; // Background eviction/completion
        end
        if ((op == COH_REQ_FLUSH_INV) && ((next_st == DIR_ST_M) || (next_st == DIR_ST_E))) begin
            return 1'b0;
        end
        if ((op == COH_REQ_GETM) && (next_st == DIR_ST_S)) begin
            return 1'b0;
        end
        return 1'b1;
    endfunction

    `UNUSED_VAR (dir_new_entry.dirty_in_llc)
    `UNUSED_VAR (dir_new_entry.sf_tracked)
    `UNUSED_VAR (dir_new_entry.rrpv)
    `UNUSED_VAR (dir_new_entry.poison)
    `UNUSED_VAR (coh_rsp.txn_id)
    `UNUSED_VAR (coh_rsp.src_node)
    `UNUSED_VAR (coh_rsp.data)
    `UNUSED_VAR (coh_rsp.sector_mask)
    `UNUSED_VAR (coh_rsp.dirty)
    `UNUSED_VAR (coh_rsp.ecc_ce)
    `UNUSED_VAR (coh_rsp.ecc_ue)

    // -------------------------------------------------------------------------
    // Combinational Protocol Checks (Directory Update & Response Channel)
    // -------------------------------------------------------------------------
    proto_err_code_e dir_swmr_err_w;
    proto_err_code_e dir_trans_err_w;
    proto_err_code_e dir_tag_err_w;
    proto_err_code_e rsp_err_w;

    logic [TAG_W-1:0] dir_upd_tag_w;
    logic             dir_addr_guard_w;
    assign dir_addr_guard_w = &{1'b0, dir_upd_addr[6:0]};
    assign dir_upd_tag_w    = dir_addr_guard_w ? '0 : dir_upd_addr[L2_PA_W-1:7];

    always_comb begin
        dir_swmr_err_w  = PERR_NONE;
        dir_trans_err_w = PERR_NONE;
        dir_tag_err_w   = PERR_NONE;

        if (chk_en && dir_upd_valid) begin
            dir_swmr_err_w = check_swmr_invariant(dir_new_entry);
            if (!is_transition_legal(dir_prev_state, dir_new_entry.state)) begin
                dir_trans_err_w = PERR_ILLEGAL_TRANSITION;
            end else if (!is_cause_op_compatible(dir_cause_op, dir_new_entry.state)) begin
                dir_trans_err_w = PERR_ILLEGAL_OP_STATE;
            end
            if (dir_new_entry.valid && (dir_new_entry.line_tag != dir_upd_tag_w)) begin
                dir_tag_err_w = PERR_TAG_ADDR_MISMATCH;
            end
        end
    end

    always_comb begin
        logic [MAX_SHARERS-1:0] dst_mask;
        logic [MAX_SHARERS-1:0] other_sharers;
        rsp_err_w = PERR_NONE;
        dst_mask  = node_bitmask(coh_rsp.dst_node);
        other_sharers = coh_cur_sharer_vec & (~dst_mask);

        if (chk_en && coh_rsp_valid && coh_rsp.valid) begin
            if (coh_rsp.rsp_op == COH_RSP_NONE) begin
                rsp_err_w = PERR_RSP_INVALID_OP;
            end else if ((coh_cur_dir_state == DIR_ST_POISON) &&
                         (coh_rsp.rsp_op != COH_RSP_ERR) &&
                         (coh_rsp.rsp_op != COH_RSP_NACK) &&
                         !coh_rsp.poison) begin
                rsp_err_w = PERR_RSP_POISON_CLEAN_DATA;
            end else if (((coh_rsp.rsp_op == COH_RSP_DATA_E) || (coh_rsp.rsp_op == COH_RSP_DATA_M)) &&
                         (coh_rsp.grant_state != MOESI_S) && (|other_sharers)) begin
                rsp_err_w = PERR_RSP_GRANT_CONFLICT;
            end else if (((coh_rsp.rsp_op == COH_RSP_DATA_S) && (coh_rsp.grant_state != MOESI_S)) ||
                         ((coh_rsp.rsp_op == COH_RSP_DATA_E) && (coh_rsp.grant_state != MOESI_E)) ||
                         ((coh_rsp.rsp_op == COH_RSP_DATA_O) && (coh_rsp.grant_state != MOESI_O)) ||
                         ((coh_rsp.rsp_op == COH_RSP_DATA_M) && (coh_rsp.grant_state != MOESI_M))) begin
                rsp_err_w = PERR_RSP_STATE_MISMATCH;
            end
        end
    end

    // -------------------------------------------------------------------------
    // Transient State Dwell-Time Watchdog & Sticky Violation Capture
    // -------------------------------------------------------------------------
    dwell_slot_t dwell_slots_r [TRACK_SLOTS-1:0];
    logic [11:0] eff_dwell_thresh_w;
    assign eff_dwell_thresh_w = (dwell_thresh_cfg != 12'd0) ? dwell_thresh_cfg : 12'(DWELL_MAX_DEF);

    logic [4:0] active_trans_cnt_w;
    always_comb begin
        active_trans_cnt_w = 5'd0;
        for (int i = 0; i < TRACK_SLOTS; ++i) begin
            if (dwell_slots_r[i].valid) begin
                active_trans_cnt_w = active_trans_cnt_w + 5'd1;
            end
        end
    end

    logic                  sticky_alert_r;
    logic [7:0]            sticky_code_r;
    logic [L2_PA_W-1:0]    sticky_addr_r;
    moesi_dir_state_e      sticky_state_r;

    logic [31:0]           cycle_ctr_r;
    logic [7:0]            last_err_code_r;
    logic [31:0]           last_err_cycle_r;
    logic [3:0][7:0]       err_hist_codes_r;
    logic [3:0][31:0]      err_hist_cycles_r;
    logic [1:0]            err_hist_wr_ptr_r;

    logic [31:0]           checks_cnt_r;
    logic [31:0]           violations_cnt_r;
    logic [31:0]           swmr_errs_cnt_r;
    logic [31:0]           trans_errs_cnt_r;
    logic [31:0]           rsp_errs_cnt_r;
    logic [31:0]           dwell_errs_cnt_r;
    logic [11:0]           max_dwell_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int i = 0; i < TRACK_SLOTS; ++i) begin
                dwell_slots_r[i] <= '0;
            end
            sticky_alert_r   <= 1'b0;
            sticky_code_r    <= PERR_NONE;
            sticky_addr_r    <= '0;
            sticky_state_r   <= DIR_ST_I;
            cycle_ctr_r      <= 32'd0;
            last_err_code_r  <= PERR_NONE;
            last_err_cycle_r <= 32'd0;
            err_hist_codes_r <= '0;
            err_hist_cycles_r <= '0;
            err_hist_wr_ptr_r <= 2'd0;
            checks_cnt_r     <= 32'd0;
            violations_cnt_r <= 32'd0;
            swmr_errs_cnt_r  <= 32'd0;
            trans_errs_cnt_r <= 32'd0;
            rsp_errs_cnt_r   <= 32'd0;
            dwell_errs_cnt_r <= 32'd0;
            max_dwell_r      <= 12'd0;
        end else begin
            logic                  new_err_hit;
            proto_err_code_e       new_err_code;
            logic [L2_PA_W-1:0]    new_err_addr;
            moesi_dir_state_e      new_err_state;

            cycle_ctr_r <= cycle_ctr_r + 32'd1;

            new_err_hit   = 1'b0;
            new_err_code  = PERR_NONE;
            new_err_addr  = '0;
            new_err_state = DIR_ST_I;

            if (clear_sticky) begin
                sticky_alert_r <= 1'b0;
                sticky_code_r  <= PERR_NONE;
                sticky_addr_r  <= '0;
                sticky_state_r <= DIR_ST_I;
            end

            // Track checks performed
            if (chk_en && (dir_upd_valid || (coh_rsp_valid && coh_rsp.valid))) begin
                checks_cnt_r <= checks_cnt_r + 32'd1;
            end

            // Priority check: directory SWMR, transition matrix, tag integrity, response checks
            if (dir_swmr_err_w != PERR_NONE) begin
                swmr_errs_cnt_r  <= swmr_errs_cnt_r + 32'd1;
                violations_cnt_r <= violations_cnt_r + 32'd1;
                new_err_hit      = 1'b1;
                new_err_code     = dir_swmr_err_w;
                new_err_addr     = dir_upd_addr;
                new_err_state    = dir_new_entry.state;
            end else if (dir_trans_err_w != PERR_NONE) begin
                trans_errs_cnt_r <= trans_errs_cnt_r + 32'd1;
                violations_cnt_r <= violations_cnt_r + 32'd1;
                new_err_hit      = 1'b1;
                new_err_code     = dir_trans_err_w;
                new_err_addr     = dir_upd_addr;
                new_err_state    = dir_new_entry.state;
            end else if (dir_tag_err_w != PERR_NONE) begin
                swmr_errs_cnt_r  <= swmr_errs_cnt_r + 32'd1;
                violations_cnt_r <= violations_cnt_r + 32'd1;
                new_err_hit      = 1'b1;
                new_err_code     = dir_tag_err_w;
                new_err_addr     = dir_upd_addr;
                new_err_state    = dir_new_entry.state;
            end else if (rsp_err_w != PERR_NONE) begin
                rsp_errs_cnt_r   <= rsp_errs_cnt_r + 32'd1;
                violations_cnt_r <= violations_cnt_r + 32'd1;
                new_err_hit      = 1'b1;
                new_err_code     = rsp_err_w;
                new_err_addr     = coh_rsp.addr;
                new_err_state    = coh_cur_dir_state;
            end

            // Update transient dwell-time table
            for (int i = 0; i < TRACK_SLOTS; ++i) begin
                if (dwell_slots_r[i].valid) begin
                    if (txn_done_valid && (dwell_slots_r[i].txn_id == txn_done_id)) begin
                        if (dwell_slots_r[i].dwell_cnt > max_dwell_r) begin
                            max_dwell_r <= dwell_slots_r[i].dwell_cnt;
                        end
                        dwell_slots_r[i].valid <= 1'b0;
                    end else begin
                        logic [11:0] nxt_dwell;
                        nxt_dwell = (dwell_slots_r[i].dwell_cnt == 12'hFFF) ?
                                    12'hFFF : (dwell_slots_r[i].dwell_cnt + 12'd1);
                        dwell_slots_r[i].dwell_cnt <= nxt_dwell;
                        if (nxt_dwell > max_dwell_r) begin
                            max_dwell_r <= nxt_dwell;
                        end
                        if (chk_en && !dwell_slots_r[i].timed_out && (nxt_dwell >= eff_dwell_thresh_w)) begin
                            dwell_slots_r[i].timed_out <= 1'b1;
                            dwell_errs_cnt_r           <= dwell_errs_cnt_r + 32'd1;
                            violations_cnt_r           <= violations_cnt_r + 32'd1;
                            if (!new_err_hit) begin
                                new_err_hit   = 1'b1;
                                new_err_code  = PERR_DWELL_TIMEOUT;
                                new_err_addr  = dwell_slots_r[i].addr;
                                new_err_state = dwell_slots_r[i].trans_state;
                            end
                        end
                    end
                end
            end

            // Allocate new transient dwell tracker slot
            if (txn_start_valid && !l2_state_is_stable(txn_start_state)) begin
                logic placed;
                placed = 1'b0;
                for (int i = 0; i < TRACK_SLOTS; ++i) begin
                    if (!dwell_slots_r[i].valid && !placed) begin
                        dwell_slots_r[i].valid       <= 1'b1;
                        dwell_slots_r[i].txn_id      <= txn_start_id;
                        dwell_slots_r[i].addr        <= txn_start_addr;
                        dwell_slots_r[i].trans_state <= txn_start_state;
                        dwell_slots_r[i].dwell_cnt   <= 12'd0;
                        dwell_slots_r[i].timed_out   <= 1'b0;
                        placed = 1'b1;
                    end
                end
            end

            // Latch first sticky violation and record into 4-entry violation ring buffer
            if (new_err_hit) begin
                last_err_code_r                      <= new_err_code;
                last_err_cycle_r                     <= cycle_ctr_r;
                err_hist_codes_r[err_hist_wr_ptr_r]  <= new_err_code;
                err_hist_cycles_r[err_hist_wr_ptr_r] <= cycle_ctr_r;
                err_hist_wr_ptr_r                    <= err_hist_wr_ptr_r + 2'd1;
                if (!sticky_alert_r) begin
                    sticky_alert_r <= 1'b1;
                    sticky_code_r  <= new_err_code;
                    sticky_addr_r  <= new_err_addr;
                    sticky_state_r <= new_err_state;
                end
            end
        end
    end

    assign proto_violation_alert      = sticky_alert_r;
    assign proto_violation_code       = sticky_code_r;
    assign proto_violation_addr       = sticky_addr_r;
    assign proto_violation_state      = sticky_state_r;
    assign proto_checks_cnt_out       = checks_cnt_r;
    assign proto_violations_cnt_out   = violations_cnt_r;
    assign proto_swmr_errs_cnt_out    = swmr_errs_cnt_r;
    assign proto_trans_errs_cnt_out   = trans_errs_cnt_r;
    assign proto_rsp_errs_cnt_out     = rsp_errs_cnt_r;
    assign proto_dwell_errs_cnt_out   = dwell_errs_cnt_r;
    assign proto_max_dwell_out        = max_dwell_r;
    assign proto_active_trans_cnt_out = active_trans_cnt_w;
    assign proto_last_err_code_out    = last_err_code_r;
    assign proto_last_err_cycle_out   = last_err_cycle_r;
    assign proto_err_hist_codes_out   = err_hist_codes_r;
    assign proto_err_hist_cycles_out  = err_hist_cycles_r;

endmodule
