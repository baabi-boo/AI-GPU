// SPDX-License-Identifier: Apache-2.0
//
// One quarantined P106 snapshot, after a paid P121 execution-abort receipt.
// The two observation inputs are actual payment pulses from the mounted
// owners, never raw VALID or synthesized from a sticky error alone. The
// media pulse denotes the earlier matched, canonical failed c6 READ.
//
// The optional lower adapter must mutate only at VALID && READY && PERMIT.
// The offer is immutable once exposed; a lost live boundary revokes its
// permission, not the offer. Neither this authorization nor the result
// is a normal scope clear, lender release, rearm, erase or peer action.
module VX_dxa_source_snapshot_disposal_owner (
    input wire clk,
    input wire reset,
    output wire busy,
    output wire parked,
    output wire protocol_fault,

    input wire media_error_paid,
    input wire [25:0] media_error_beat,
    input wire abort_result_paid,
    input wire [31:0] abort_result_group_epoch,
    input wire [1:0][31:0] abort_result_member_seq,
    input wire [1:0] abort_result_status,

    // This is the actual retained scope, independent of dispose payload
    // and READY. scope_live survives invalidation of snapshot authority.
    input wire scope_live,
    input wire scope_slot,
    input wire [31:0] scope_source_epoch,
    input wire [31:0] scope_group_epoch,
    input wire [31:0] scope_source_base,
    input wire [31:0] scope_source_end,
    input wire [1:0][31:0] scope_member_seq,
    input wire [1:0] snapshot_valid_mask,
    // Wire to the independently checked old consumer/transport-idle and
    // exact quarantine boundary, not to ordinary healthy scope clear.
    input wire scope_disposal_safe,
    input wire transport_fault,

    output wire dispose_valid,
    input wire dispose_ready,
    output wire dispose_permit,
    output wire dispose_slot,
    output wire [31:0] dispose_source_epoch,
    output wire [31:0] dispose_group_epoch,
    output wire [31:0] dispose_source_base,
    output wire [31:0] dispose_source_end,

    input wire dispose_ack_valid,
    output wire dispose_ack_ready,
    input wire dispose_ack_slot,
    input wire [31:0] dispose_ack_source_epoch,
    input wire [31:0] dispose_ack_group_epoch,
    input wire [31:0] dispose_ack_source_base,
    input wire [31:0] dispose_ack_source_end,
    input wire [1:0] dispose_ack_before_mask,
    input wire [1:0] dispose_ack_after_mask,
    input wire [1:0] dispose_ack_status,

    output wire result_valid,
    input wire result_ready,
    output wire result_slot,
    output wire [31:0] result_source_epoch,
    output wire [31:0] result_group_epoch,
    output wire [31:0] result_source_base,
    output wire [31:0] result_source_end,
    output wire [1:0] result_before_mask,
    output wire [1:0] result_after_mask,
    output wire [1:0] result_status
);
    localparam logic [1:0] LOWER_SNAPSHOT = 2'b01, NO_SNAPSHOT = 2'b00;
    localparam logic [1:0] EXECUTION_ABORTED = 2'd0, SNAPSHOT_DISPOSED = 2'd0;
    localparam logic [32:0] LOW_HALF_END = 33'h08000_0000;

    typedef struct packed {
        logic slot;
        logic [31:0] source_epoch;
        logic [31:0] group_epoch;
        logic [31:0] source_base;
        logic [31:0] source_end;
    } snapshot_t;

    typedef struct packed {
        snapshot_t owner;
        logic [1:0] before_mask;
        logic [1:0] after_mask;
        logic [1:0] status;
    } receipt_t;

    typedef enum logic [2:0] {
        IDLE, WAIT_ABORT, WAIT_SAFE, OFFER, WAIT_ACK, HOLD_RESULT, TOMBSTONE, STOPPED
    } state_t;
    state_t state_q;
    snapshot_t owner_q;
    logic [1:0][31:0] member_seq_q;
    logic [1:0] before_mask_q, after_mask_q, status_q;
    logic parked_q, fault_q;

    wire snapshot_t scope_record = {
        scope_slot, scope_source_epoch, scope_group_epoch, scope_source_base, scope_source_end
    };
    wire snapshot_t ack_owner = {
        dispose_ack_slot, dispose_ack_source_epoch, dispose_ack_group_epoch,
        dispose_ack_source_base, dispose_ack_source_end
    };
    wire [32:0] expected_end = {1'b0, scope_source_base} + 33'd128;
    wire [25:0] expected_upper = scope_source_base[31:6] + 26'd1;
    wire scope_shape = scope_source_epoch != 0 && scope_group_epoch != 0
        && scope_member_seq[0] != 0 && scope_member_seq[1] != 0
        && scope_member_seq[0] != scope_member_seq[1]
        && scope_source_base[6:0] == 0 && expected_end <= LOW_HALF_END
        && scope_source_end == expected_end[31:0];
    wire scope_match = scope_live && scope_record == owner_q && scope_member_seq == member_seq_q;
    wire retained_phase = state_q == WAIT_ABORT || state_q == WAIT_SAFE || state_q == OFFER;
    wire lost_scope = (retained_phase || state_q == WAIT_ACK) && !scope_match;
    wire lost_lower = retained_phase && snapshot_valid_mask != LOWER_SNAPSHOT;
    wire lost_permit = state_q == OFFER && !scope_disposal_safe;

    // Observe only the original earlier upper failure against the still
    // valid lower prefix. Do not demand consumer-idle on that media edge:
    // the original error reply still has to drain before P121 can pay.
    wire media_exact = state_q == IDLE && scope_live && scope_shape
        && media_error_beat == expected_upper && snapshot_valid_mask == LOWER_SNAPSHOT;
    wire abort_exact = state_q == WAIT_ABORT && scope_match
        && abort_result_group_epoch == owner_q.group_epoch && abort_result_member_seq == member_seq_q;
    wire ack_exact = state_q == WAIT_ACK && scope_match && ack_owner == owner_q
        && dispose_ack_status == SNAPSHOT_DISPOSED
        && dispose_ack_before_mask == LOWER_SNAPSHOT && dispose_ack_after_mask == NO_SNAPSHOT
        && snapshot_valid_mask == NO_SNAPSHOT;

    // Foreign, early, duplicate, partial or synthetic proofs are never
    // spendable by a later matching record/update. A known nonzero P121
    // terminal is a refusal, not a new protocol fault or a disposal.
    wire bad_media = media_error_paid && !media_exact;
    wire bad_abort = abort_result_paid && !abort_exact;
    wire bad_ack = dispose_ack_valid && !ack_exact;
    wire unsafe_now = transport_fault || lost_scope || lost_lower || lost_permit
        || bad_media || bad_abort;
    wire fault_now = unsafe_now || bad_ack;
    wire gate = !reset && !parked_q && !fault_now;
    wire remember_media = gate && media_error_paid && media_exact;
    wire take_abort = gate && abort_result_paid && abort_exact;
    wire accept_abort = take_abort && abort_result_status == EXECUTION_ABORTED;
    wire refuse_abort = take_abort && !accept_abort;
    wire launch = gate && state_q == WAIT_SAFE && scope_disposal_safe;

    assign busy = !reset && state_q != IDLE && state_q != TOMBSTONE;
    assign parked = !reset && parked_q;
    assign protocol_fault = !reset && fault_q;

    assign dispose_valid = !reset && state_q == OFFER;
    assign dispose_permit = dispose_valid && gate && scope_disposal_safe;
    wire snapshot_t dispose_head = dispose_valid ? owner_q : '0;
    assign {dispose_slot, dispose_source_epoch, dispose_group_epoch, dispose_source_base, dispose_source_end}
        = dispose_head;
    wire dispose_take = dispose_valid && dispose_ready;
    wire dispose_issue = dispose_take && dispose_permit;
    wire unpermitted_take = dispose_take && !dispose_permit;

    // Lower ACK VALID is registered from actual invalidation, never a
    // combinational echo of this offer or of its READY. Also compare the
    // real published mask, not just the claimant's purported new mask.
    assign dispose_ack_ready = !reset && !parked_q && !unsafe_now && dispose_ack_valid && ack_exact;
    wire ack_take = dispose_ack_valid && dispose_ack_ready;

    assign result_valid = !reset && state_q == HOLD_RESULT;
    wire receipt_t result_head = result_valid
        ? receipt_t'({owner_q, before_mask_q, after_mask_q, status_q}) : '0;
    assign {result_slot, result_source_epoch, result_group_epoch, result_source_base, result_source_end,
        result_before_mask, result_after_mask, result_status} = result_head;
    wire result_take = result_valid && result_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            owner_q <= '0;
            member_seq_q <= '0;
            before_mask_q <= '0;
            after_mask_q <= '0;
            status_q <= '0;
            parked_q <= 1'b0;
            fault_q <= 1'b0;
        end else begin
            if (fault_now || unpermitted_take)
                fault_q <= 1'b1;
            if (fault_now || unpermitted_take || refuse_abort)
                parked_q <= 1'b1;

            case (state_q)
                IDLE: if (remember_media) begin
                    owner_q <= scope_record;
                    member_seq_q <= scope_member_seq;
                    state_q <= WAIT_ABORT;
                end else if (fault_now)
                    state_q <= STOPPED;
                WAIT_ABORT: if (accept_abort)
                    state_q <= WAIT_SAFE;
                else if (refuse_abort || fault_now)
                    state_q <= STOPPED;
                WAIT_SAFE: if (launch)
                    state_q <= OFFER;
                else if (fault_now)
                    state_q <= STOPPED;
                OFFER: if (dispose_take)
                    state_q <= dispose_issue ? WAIT_ACK : STOPPED;
                WAIT_ACK: if (ack_take) begin
                    before_mask_q <= dispose_ack_before_mask;
                    after_mask_q <= dispose_ack_after_mask;
                    status_q <= dispose_ack_status;
                    state_q <= HOLD_RESULT;
                end
                HOLD_RESULT: if (result_take)
                    state_q <= TOMBSTONE;
                // One failed retained scope per instance/reset. This
                // owner does not admit another or recover either lease.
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
    // Explicit one-step histories keep verification tied to authentic
    // accepted edges and do not depend on inferred $past sharing.
    logic check_media_q, check_abort_q, check_issue_q, check_ack_q;
    logic check_offer_hold_q, check_result_hold_q, check_fault_q, check_result_paid_q;
    snapshot_t check_owner_q, check_offer_q;
    receipt_t check_result_q, check_paid_ack_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            check_media_q <= 1'b0;
            check_abort_q <= 1'b0;
            check_issue_q <= 1'b0;
            check_ack_q <= 1'b0;
            check_offer_hold_q <= 1'b0;
            check_result_hold_q <= 1'b0;
            check_fault_q <= 1'b0;
            check_result_paid_q <= 1'b0;
            check_owner_q <= '0;
            check_offer_q <= '0;
            check_result_q <= '0;
            check_paid_ack_q <= '0;
        end else begin
            check_offer_hold_q <= dispose_valid && !dispose_ready;
            check_result_hold_q <= result_valid && !result_ready;
            check_fault_q <= fault_now || unpermitted_take;
            if (remember_media) begin
                assert (!check_media_q && !check_abort_q && !dispose_valid && !result_valid);
                check_media_q <= 1'b1;
                check_owner_q <= scope_record;
            end
            if (accept_abort) begin
                assert (check_media_q && !check_abort_q && !dispose_valid && !result_valid);
                assert (abort_result_group_epoch == check_owner_q.group_epoch);
                check_abort_q <= 1'b1;
            end
            if (dispose_valid && !dispose_ready)
                check_offer_q <= dispose_head;
            if (result_valid && !result_ready)
                check_result_q <= result_head;
            if (dispose_issue) begin
                assert (check_media_q && check_abort_q && !check_issue_q && !ack_take);
                assert (scope_match && scope_disposal_safe && snapshot_valid_mask == LOWER_SNAPSHOT);
                check_issue_q <= 1'b1;
            end
            if (ack_take) begin
                assert (check_issue_q && !check_ack_q && !dispose_take && !result_valid);
                assert (ack_owner == check_owner_q && snapshot_valid_mask == NO_SNAPSHOT);
                check_ack_q <= 1'b1;
                check_paid_ack_q <= {ack_owner, dispose_ack_before_mask, dispose_ack_after_mask, dispose_ack_status};
            end
            if (result_take)
                check_result_paid_q <= 1'b1;

            if (check_offer_hold_q)
                assert (dispose_valid && dispose_head == check_offer_q);
            if (check_result_hold_q)
                assert (result_valid && result_head == check_result_q);
            if (dispose_valid)
                assert (check_media_q && check_abort_q && dispose_head == check_owner_q && !result_valid);
            if (dispose_permit)
                assert (scope_match && scope_disposal_safe && snapshot_valid_mask == LOWER_SNAPSHOT && !parked);
            if (result_valid)
                assert (check_issue_q && check_ack_q && result_head == check_paid_ack_q
                    && result_before_mask == LOWER_SNAPSHOT && result_after_mask == NO_SNAPSHOT
                    && result_status == SNAPSHOT_DISPOSED);
            if (check_fault_q)
                assert (parked && protocol_fault && !dispose_permit && !dispose_ack_ready);
            if (check_result_paid_q)
                assert (!busy && !dispose_valid && !dispose_ack_ready && !result_valid);
        end
    end
`endif
endmodule
