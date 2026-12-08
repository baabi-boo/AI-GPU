// SPDX-License-Identifier: Apache-2.0
//
// Failure-only custody classification. The selected borrowable projection
// is withdrawn by the actual lender; neither slot becomes free here.
module VX_dxa_failed_source_lender_custody_owner (
    input wire clk,
    input wire reset,
    input wire maintenance_paid,
    input wire [31:0] maintenance_tag,
    input wire maintenance_slot,
    input wire [31:0] maintenance_source_epoch,
    input wire [31:0] maintenance_group_epoch,
    input wire [31:0] maintenance_source_base,
    input wire [31:0] maintenance_source_end,
    input wire [2:0] maintenance_status,
    input wire [5:0][1:0] maintenance_progress,

    input wire bound_scope_live,
    input wire bound_slot,
    input wire [31:0] bound_source_epoch,
    input wire [31:0] bound_group_epoch,
    input wire [31:0] bound_source_base,
    input wire [31:0] bound_source_end,
    input wire scope_current_safe,
    input wire transport_hard_fault,
    input wire [1:0] lender_live,
    input wire [1:0][31:0] lender_epoch,
    input wire [1:0] lender_prepared,
    input wire [1:0] lender_loaned,
    input wire [1:0] lender_failed_held,
    input wire [1:0][1:0] lender_write_paid,
    input wire [1:0] lender_b_paid,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_tag,
    input wire [31:0] cmd_maintenance_tag,
    input wire cmd_slot,
    input wire [31:0] cmd_source_epoch,
    input wire [31:0] cmd_group_epoch,
    input wire [31:0] cmd_source_base,
    input wire [31:0] cmd_source_end,

    // A synchronous local storage update. Eligibility is independent of
    // the apply pulse; no request has been promised while permission is low.
    input wire lower_apply_allowed,
    output wire lower_apply,
    output wire lower_slot,
    output wire [31:0] lower_source_epoch,
    output wire [31:0] lower_group_epoch,
    output wire [31:0] lower_source_base,
    output wire [31:0] lower_source_end,
    input wire lower_result_valid,
    output wire lower_result_ready,
    input wire lower_result_slot,
    input wire [31:0] lower_result_source_epoch,
    input wire [31:0] lower_result_group_epoch,
    input wire [31:0] lower_result_source_base,
    input wire [31:0] lower_result_source_end,
    input wire [1:0] lower_result_before_prepared,
    input wire [1:0] lower_result_after_prepared,
    input wire [1:0] lower_result_status,

    output wire result_valid,
    input wire result_ready,
    output wire [31:0] result_tag,
    output wire [31:0] result_maintenance_tag,
    output wire result_slot,
    output wire [31:0] result_source_epoch,
    output wire [31:0] result_group_epoch,
    output wire [31:0] result_source_base,
    output wire [31:0] result_source_end,
    output wire [1:0] result_status,
    output wire [1:0] result_before_prepared,
    output wire [1:0] result_after_prepared,
    output wire [1:0] result_failed_held,
    output wire busy,
    output wire parked,
    output wire protocol_fault
);
    localparam [1:0] APPLIED_RETAINED = 2'd0, BAD_COMMAND = 2'd1, UNSAFE = 2'd2;
    localparam [32:0] LOW_HALF_END = 33'h08000_0000;

    typedef struct packed {
        logic slot;
        logic [31:0] source_epoch;
        logic [31:0] group_epoch;
        logic [31:0] source_base;
        logic [31:0] source_end;
    } identity_t;
    typedef struct packed {
        logic [1:0] live;
        logic [1:0][31:0] epoch;
        logic [1:0] prepared;
        logic [1:0] loaned;
        logic [1:0] failed_held;
        logic [1:0][1:0] write_paid;
        logic [1:0] b_paid;
    } lender_t;

    typedef enum logic [2:0] {WAIT_PROOF, WAIT_CMD, WAIT_APPLY, WAIT_LOWER,
                              HOLD_RESULT, TOMBSTONE, STOPPED} state_t;
    state_t state_q;
    identity_t owner_q, command_q;
    lender_t original_q;
    logic [31:0] proof_tag_q, command_tag_q, command_proof_tag_q;
    logic [1:0] status_q, after_q, failed_held_q;
    logic fault_q, parked_q, observed_change_q;

    wire identity_t scope = {bound_slot, bound_source_epoch, bound_group_epoch, bound_source_base, bound_source_end};
    wire identity_t prior = {maintenance_slot, maintenance_source_epoch, maintenance_group_epoch,
                             maintenance_source_base, maintenance_source_end};
    wire identity_t cmd = {cmd_slot, cmd_source_epoch, cmd_group_epoch, cmd_source_base, cmd_source_end};
    wire identity_t lower_receipt = {lower_result_slot, lower_result_source_epoch, lower_result_group_epoch,
                                     lower_result_source_base, lower_result_source_end};
    wire lender_t observed = {lender_live, lender_epoch, lender_prepared, lender_loaned, lender_failed_held,
                              lender_write_paid, lender_b_paid};
    wire [32:0] wide_end = {1'b0, bound_source_base} + 33'd128;
    wire window_exact = bound_source_base[6:0] == 0 && wide_end <= LOW_HALF_END
                      && bound_source_end == wide_end[31:0] && bound_source_epoch != 0 && bound_group_epoch != 0;
    wire wants_auth = maintenance_paid && maintenance_status == 3'd0;
    wire proof_exact = state_q == WAIT_PROOF && bound_scope_live && window_exact && prior == scope
                     && (&maintenance_progress) && lender_live[bound_slot]
                     && lender_epoch[bound_slot] == bound_source_epoch && lender_prepared[bound_slot]
                     && lender_loaned[bound_slot] && !lender_failed_held[bound_slot] && (&lender_write_paid[bound_slot]) && lender_b_paid[bound_slot];

    lender_t expected;
    always_comb begin
        expected = original_q;
        expected.prepared[owner_q.slot] = 1'b0;
        expected.loaned[owner_q.slot] = 1'b0;
        expected.failed_held[owner_q.slot] = 1'b1;
    end

    wire scope_exact = bound_scope_live && scope == owner_q;
    wire lender_old = observed == original_q;
    wire lender_changed = observed == expected;
    wire watched_pre = state_q == WAIT_CMD || state_q == WAIT_APPLY;
    wire watched_post = state_q == WAIT_LOWER;
    wire drift = (watched_pre && (!scope_exact || !lender_old))
              || (watched_post && (!scope_exact || (!lender_changed && (observed_change_q || !lender_old))));
    wire lower_result_exact = state_q == WAIT_LOWER && scope_exact && lender_changed
                             && lower_receipt == owner_q && lower_result_status == APPLIED_RETAINED
                             && lower_result_before_prepared == original_q.prepared
                             && lower_result_after_prepared == expected.prepared;
    wire protocol_now = (wants_auth && !proof_exact) || (lower_result_valid && !lower_result_exact);
    wire proof_book = !reset && wants_auth && proof_exact && !protocol_now && !transport_hard_fault;
    wire qualified_now = !reset && !fault_q && !protocol_now && !transport_hard_fault && !drift;
    wire command_exact = cmd == owner_q && cmd_maintenance_tag == proof_tag_q;

    assign cmd_ready = qualified_now && state_q == WAIT_CMD;
    wire cmd_paid = cmd_valid && cmd_ready;
    assign lower_apply = qualified_now && scope_current_safe && state_q == WAIT_APPLY && lower_apply_allowed;
    assign {lower_slot, lower_source_epoch, lower_group_epoch, lower_source_base, lower_source_end} = owner_q;
    assign lower_result_ready = qualified_now && scope_current_safe && lower_result_valid && lower_result_exact;
    wire lower_paid = lower_result_valid && lower_result_ready;

    assign result_valid = !reset && state_q == HOLD_RESULT;
    assign result_tag = result_valid ? command_tag_q : '0;
    assign result_maintenance_tag = result_valid ? command_proof_tag_q : '0;
    assign {result_slot, result_source_epoch, result_group_epoch, result_source_base, result_source_end}
        = result_valid ? command_q : '0;
    assign result_status = result_valid ? status_q : '0;
    assign result_before_prepared = result_valid ? original_q.prepared : '0;
    assign result_after_prepared = result_valid ? after_q : '0;
    assign result_failed_held = result_valid ? failed_held_q : '0;
    assign busy = !reset && state_q != WAIT_PROOF && state_q != TOMBSTONE && state_q != STOPPED;
    assign parked = !reset && parked_q;
    assign protocol_fault = !reset && fault_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= WAIT_PROOF;
            owner_q <= '0;
            command_q <= '0;
            original_q <= '0;
            proof_tag_q <= '0;
            command_tag_q <= '0;
            command_proof_tag_q <= '0;
            status_q <= '0;
            after_q <= '0;
            failed_held_q <= '0;
            fault_q <= 1'b0;
            parked_q <= 1'b0;
            observed_change_q <= 1'b0;
        end else begin
            if (protocol_now || drift)
                fault_q <= 1'b1;
            if (protocol_now || drift || transport_hard_fault)
                parked_q <= 1'b1;
            if (state_q == WAIT_LOWER && lender_changed)
                observed_change_q <= 1'b1;

            case (state_q)
                WAIT_PROOF: if (proof_book) begin
                    owner_q <= prior;
                    proof_tag_q <= maintenance_tag;
                    original_q <= observed;
                    state_q <= WAIT_CMD;
                end else if (protocol_now || transport_hard_fault)
                    state_q <= STOPPED;
                WAIT_CMD: if (cmd_paid) begin
                    command_q <= cmd;
                    command_tag_q <= cmd_tag;
                    command_proof_tag_q <= cmd_maintenance_tag;
                    if (!command_exact || !scope_current_safe) begin
                        status_q <= command_exact ? UNSAFE : BAD_COMMAND;
                        after_q <= original_q.prepared;
                        failed_held_q <= original_q.failed_held;
                        state_q <= HOLD_RESULT;
                    end else
                        state_q <= WAIT_APPLY;
                end else if (!qualified_now)
                    state_q <= STOPPED;
                WAIT_APPLY: if (lower_apply)
                    state_q <= WAIT_LOWER;
                else if (!qualified_now || !scope_current_safe) begin
                    status_q <= UNSAFE;
                    after_q <= lender_prepared;
                    failed_held_q <= lender_failed_held;
                    parked_q <= 1'b1;
                    state_q <= HOLD_RESULT;
                end
                WAIT_LOWER: if (lower_paid) begin
                    status_q <= APPLIED_RETAINED;
                    after_q <= lender_prepared;
                    failed_held_q <= lender_failed_held;
                    state_q <= HOLD_RESULT;
                end else if (!qualified_now || !scope_current_safe) begin
                    parked_q <= 1'b1;
                    state_q <= STOPPED;
                end
                HOLD_RESULT: if (result_ready)
                    state_q <= TOMBSTONE;
                TOMBSTONE, STOPPED: ;
                default: begin
                    fault_q <= 1'b1;
                    parked_q <= 1'b1;
                    state_q <= STOPPED;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        proof_book |-> maintenance_paid && maintenance_status == 0 && (&maintenance_progress));
    assert property (@(posedge clk) disable iff (reset)
        cmd_paid |-> (state_q == WAIT_CMD) && !proof_book);
    assert property (@(posedge clk) disable iff (reset)
        lower_apply |-> (state_q == WAIT_APPLY) && scope_exact && lender_old && lower_apply_allowed
                     && scope_current_safe && !lower_result_valid);
    assert property (@(posedge clk) disable iff (reset)
        lower_paid |-> (state_q == WAIT_LOWER) && !lower_apply && lower_result_exact);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && result_status == APPLIED_RETAINED
        |-> result_after_prepared == (result_before_prepared & ~(2'b01 << result_slot))
         && result_failed_held[result_slot]);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && !result_ready |=> result_valid
        && $stable({result_tag, result_maintenance_tag, result_slot, result_source_epoch, result_group_epoch,
                    result_source_base, result_source_end, result_status, result_before_prepared,
                    result_after_prepared, result_failed_held}));
`endif
endmodule
