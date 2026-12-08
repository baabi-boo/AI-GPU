// SPDX-License-Identifier: Apache-2.0
//
// Optional removal of one retained audit authorization after a paid P122
// snapshot-disposal terminal. This consumes neither the P111 audit record
// nor its source allocation. P111's expected later media quarantine is
// not a hard fault; the mount must prove the real live/debt/hard boundary.
//
// The lower mutation uses VALID && READY && PERMIT. VALID, identity and
// scope stay irrevocable after the offer; a lost permit fences that offer
// until reset. The receipt only reports an actual old audit mask change,
// not data erasure, loan release, media repair or fresh-source eligibility.
module VX_dxa_failed_source_audit_revoke_owner (
    input wire clk,
    input wire reset,
    output wire busy,
    output wire parked,
    output wire protocol_fault,

    // The real previous owner's paid edge; this block never drives its READY.
    input wire disposal_result_paid,
    input wire disposal_result_slot,
    input wire [31:0] disposal_result_source_epoch,
    input wire [31:0] disposal_result_group_epoch,
    input wire [31:0] disposal_result_source_base,
    input wire [31:0] disposal_result_source_end,
    input wire [1:0] disposal_result_before_mask,
    input wire [1:0] disposal_result_after_mask,
    input wire [1:0] disposal_result_status,

    input wire scope_live,
    input wire scope_slot,
    input wire [31:0] scope_source_epoch,
    input wire [31:0] scope_group_epoch,
    input wire [31:0] scope_source_base,
    input wire [31:0] scope_source_end,
    input wire snapshot_disposed,
    input wire [1:0] snapshot_valid_mask,
    // Independently checked consumer, audit and transport quiescence;
    // do not include a dependency on this request's READY or ACK.
    input wire scope_revoke_safe,
    input wire transport_fault,

    // The raw retained record and actual approval state, not qualified_epoch
    // (which deliberately goes to zero with eligibility in the legacy ABI).
    input wire [1:0] audit_record_live,
    input wire [1:0][31:0] audit_record_epoch,
    input wire [1:0] audit_qualified,
    input wire [1:0] audit_revoked,

    output wire revoke_valid,
    input wire revoke_ready,
    output wire revoke_permit,
    output wire revoke_slot,
    output wire [31:0] revoke_source_epoch,
    output wire [31:0] revoke_group_epoch,
    output wire [31:0] revoke_source_base,
    output wire [31:0] revoke_source_end,

    input wire revoke_ack_valid,
    output wire revoke_ack_ready,
    input wire revoke_ack_slot,
    input wire [31:0] revoke_ack_source_epoch,
    input wire [31:0] revoke_ack_group_epoch,
    input wire [31:0] revoke_ack_source_base,
    input wire [31:0] revoke_ack_source_end,
    input wire [1:0] revoke_ack_before_mask,
    input wire [1:0] revoke_ack_after_mask,
    input wire [1:0] revoke_ack_status,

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
    localparam logic [32:0] LOW_HALF_END = 33'h08000_0000;
    localparam logic [1:0] DISPOSED = 2'd0, REVOKED = 2'd0;
    localparam logic [1:0] LOWER_SNAPSHOT = 2'b01, NO_SNAPSHOT = 2'b00;

    typedef struct packed {
        logic slot;
        logic [31:0] source_epoch;
        logic [31:0] group_epoch;
        logic [31:0] source_base;
        logic [31:0] source_end;
    } source_t;

    typedef struct packed {
        logic [1:0] live;
        logic [1:0][31:0] epoch;
        logic [1:0] qualified;
        logic [1:0] revoked;
    } audit_t;

    typedef struct packed {
        source_t source;
        logic [1:0] before_mask;
        logic [1:0] after_mask;
        logic [1:0] status;
    } receipt_t;

    typedef enum logic [2:0] {IDLE, PENDING, OFFER, WAIT_ACK, HOLD_RESULT, TOMBSTONE, STOPPED} state_t;
    state_t state_q;
    source_t owner_q;
    audit_t original_audit_q;
    receipt_t receipt_q;
    logic fault_q, changed_q;

    wire source_t observed_scope = {
        scope_slot, scope_source_epoch, scope_group_epoch, scope_source_base, scope_source_end
    };
    wire source_t disposed_source = {
        disposal_result_slot, disposal_result_source_epoch, disposal_result_group_epoch,
        disposal_result_source_base, disposal_result_source_end
    };
    wire receipt_t ack = {
        revoke_ack_slot, revoke_ack_source_epoch, revoke_ack_group_epoch, revoke_ack_source_base,
        revoke_ack_source_end, revoke_ack_before_mask, revoke_ack_after_mask, revoke_ack_status
    };
    wire audit_t observed_audit = {audit_record_live, audit_record_epoch, audit_qualified, audit_revoked};
    wire [1:0] selected = owner_q.slot ? 2'b10 : 2'b01;
    wire audit_t expected_audit = {
        original_audit_q.live, original_audit_q.epoch,
        original_audit_q.qualified & ~selected, original_audit_q.revoked | selected
    };
    wire audit_still_old = observed_audit == original_audit_q;
    wire audit_now_revoked = observed_audit == expected_audit;
    wire [32:0] expected_end = {1'b0, scope_source_base} + 33'd128;
    wire window_ok = scope_source_epoch != 0 && scope_group_epoch != 0
        && scope_source_base[6:0] == 0 && expected_end <= LOW_HALF_END
        && scope_source_end == expected_end[31:0];
    wire snapshot_gone = scope_live && snapshot_disposed && snapshot_valid_mask == NO_SNAPSHOT;

    wire book_exact = state_q == IDLE && snapshot_gone && window_ok
        && disposed_source == observed_scope && disposal_result_status == DISPOSED
        && disposal_result_before_mask == LOWER_SNAPSHOT && disposal_result_after_mask == NO_SNAPSHOT
        && audit_record_live[scope_slot] && audit_record_epoch[scope_slot] == scope_source_epoch
        && audit_qualified[scope_slot] && !audit_revoked[scope_slot];
    wire still_owned = snapshot_gone && observed_scope == owner_q;
    wire before_issue = state_q == PENDING || state_q == OFFER;
    wire after_issue = state_q == WAIT_ACK;
    // An ACK cannot spend a shadow or caller-provided mask. The real audit
    // may still be old while a lower response is owed. Once the real new
    // record appears, reverting it cannot be credited as completion.
    wire audit_drift = (before_issue && !audit_still_old)
        || (after_issue && !audit_now_revoked && (changed_q || !audit_still_old));
    wire bad_disposal = disposal_result_paid && !book_exact;
    wire unsafe_now = transport_fault || bad_disposal || audit_drift
        || ((before_issue || after_issue) && !still_owned)
        || ((state_q == OFFER || after_issue) && !scope_revoke_safe);
    wire ack_exact = after_issue && still_owned && audit_now_revoked
        && ack.source == owner_q && ack.status == REVOKED
        && ack.before_mask == original_audit_q.qualified && ack.after_mask == expected_audit.qualified;
    wire fault_now = unsafe_now || (revoke_ack_valid && !ack_exact);
    wire fence_ok = !reset && !fault_q && !fault_now;
    wire book = fence_ok && disposal_result_paid && book_exact;
    wire launch = fence_ok && state_q == PENDING && scope_revoke_safe;

    assign busy = !reset && state_q != IDLE && state_q != TOMBSTONE;
    assign parked = !reset && fault_q;
    assign protocol_fault = parked;

    assign revoke_valid = !reset && state_q == OFFER;
    assign revoke_permit = revoke_valid && fence_ok && scope_revoke_safe;
    wire source_t revoke_head = revoke_valid ? owner_q : '0;
    assign {revoke_slot, revoke_source_epoch, revoke_group_epoch, revoke_source_base, revoke_source_end} = revoke_head;
    wire offer_paid = revoke_valid && revoke_ready;
    wire issued = offer_paid && revoke_permit;
    wire bad_take = offer_paid && !revoke_permit;

    assign revoke_ack_ready = !reset && !fault_q && !unsafe_now && revoke_ack_valid && ack_exact;
    wire ack_paid = revoke_ack_valid && revoke_ack_ready;
    assign result_valid = !reset && state_q == HOLD_RESULT;
    wire receipt_t result_head = result_valid ? receipt_q : '0;
    assign {result_slot, result_source_epoch, result_group_epoch, result_source_base, result_source_end,
            result_before_mask, result_after_mask, result_status} = result_head;
    wire result_paid = result_valid && result_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            owner_q <= '0;
            original_audit_q <= '0;
            receipt_q <= '0;
            fault_q <= 1'b0;
            changed_q <= 1'b0;
        end else begin
            if (fault_now || bad_take)
                fault_q <= 1'b1;
            if (after_issue && audit_now_revoked)
                changed_q <= 1'b1;

            case (state_q)
                IDLE: if (book) begin
                    owner_q <= disposed_source;
                    original_audit_q <= observed_audit;
                    state_q <= PENDING;
                end else if (fault_now)
                    state_q <= STOPPED;
                PENDING: if (launch)
                    state_q <= OFFER;
                else if (fault_now)
                    state_q <= STOPPED;
                OFFER: if (offer_paid)
                    state_q <= issued ? WAIT_ACK : STOPPED;
                WAIT_ACK: if (ack_paid) begin
                    receipt_q <= ack;
                    state_q <= HOLD_RESULT;
                end
                HOLD_RESULT: if (result_paid)
                    state_q <= TOMBSTONE;
                // A failed scope is a single use, not a new ownership epoch.
                TOMBSTONE, STOPPED: ;
                default: begin
                    state_q <= STOPPED;
                    fault_q <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    logic check_book_q, check_issued_q, check_ack_q, check_paid_q;
    logic check_offer_hold_q, check_result_hold_q, check_fault_q;
    source_t check_owner_q, check_offer_q;
    audit_t check_prior_q;
    receipt_t check_ack_record_q, check_result_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            check_book_q <= 1'b0;
            check_issued_q <= 1'b0;
            check_ack_q <= 1'b0;
            check_paid_q <= 1'b0;
            check_offer_hold_q <= 1'b0;
            check_result_hold_q <= 1'b0;
            check_fault_q <= 1'b0;
            check_owner_q <= '0;
            check_offer_q <= '0;
            check_prior_q <= '0;
            check_ack_record_q <= '0;
            check_result_q <= '0;
        end else begin
            check_offer_hold_q <= revoke_valid && !revoke_ready;
            check_result_hold_q <= result_valid && !result_ready;
            check_fault_q <= fault_now || bad_take;
            if (book) begin
                assert (!check_book_q && !revoke_valid && !result_valid && disposal_result_paid && snapshot_gone);
                check_book_q <= 1'b1;
                check_owner_q <= disposed_source;
                check_prior_q <= observed_audit;
            end
            if (revoke_valid && !revoke_ready)
                check_offer_q <= revoke_head;
            if (result_valid && !result_ready)
                check_result_q <= result_head;
            if (issued) begin
                assert (check_book_q && !check_issued_q && !ack_paid && revoke_head == check_owner_q);
                assert (observed_audit == check_prior_q && still_owned && scope_revoke_safe);
                check_issued_q <= 1'b1;
            end
            if (ack_paid) begin
                assert (check_issued_q && !check_ack_q && !offer_paid && ack.source == check_owner_q);
                assert (observed_audit.live == check_prior_q.live && observed_audit.epoch == check_prior_q.epoch);
                assert (observed_audit.qualified == (check_prior_q.qualified & ~selected)
                    && observed_audit.revoked == (check_prior_q.revoked | selected));
                check_ack_q <= 1'b1;
                check_ack_record_q <= ack;
            end
            if (result_paid)
                check_paid_q <= 1'b1;

            if (check_offer_hold_q)
                assert (revoke_valid && revoke_head == check_offer_q);
            if (check_result_hold_q)
                assert (result_valid && result_head == check_result_q);
            if (revoke_valid)
                assert (check_book_q && revoke_head == check_owner_q && !result_valid);
            if (result_valid)
                assert (check_ack_q && result_head == check_ack_record_q && result_status == REVOKED);
            if (check_fault_q)
                assert (parked && protocol_fault && !revoke_permit && !revoke_ack_ready);
            if (check_paid_q)
                assert (!busy && !revoke_valid && !result_valid && !revoke_ack_ready);
        end
    end
`endif
endmodule
