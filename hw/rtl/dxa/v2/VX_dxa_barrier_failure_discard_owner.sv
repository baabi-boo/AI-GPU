// SPDX-License-Identifier: Apache-2.0
//
// Optional one-role owner of a failed reserved-barrier discard. The upstream
// adapter must retain the actual accepted unsuccessful group/member result
// and the independently paid local seal, then present their bound record.
// A sampled seal without exact identity is not authorizing evidence.
//
// The lower adapter must inspect and operate on the real reserved slot.
// This owner has no TXBAR, wake, group retirement, or source-release path.
// Reset is coordinated. There is no retry after a lower refusal or rejected
// receipt and no exact replay protection after coordinated identity reset.
module VX_dxa_barrier_failure_discard_owner #(
    parameter integer BAR_ADDR_WIDTH = 4,
    parameter logic [1:0] ROLE_ID = 2'd0,
    parameter logic [BAR_ADDR_WIDTH-1:0] RESERVED_BAR_SLOT = '0
) (
    input wire clk,
    input wire reset,
    output wire configuration_ok,
    output wire busy,
    output wire parked,
    output wire protocol_fault,

    input wire failure_valid,
    output wire failure_ready,
    input wire [31:0] failure_group_epoch,
    input wire [1:0] failure_role,
    input wire [31:0] failure_member_seq,
    input wire [BAR_ADDR_WIDTH-1:0] failure_bar_slot,
    input wire failure_bar_phase,
    input wire failure_group_succeeded,
    input wire failure_member_projected,
    input wire [2:0] failure_member_kind,
    input wire [7:0] failure_member_status,
    input wire [31:0] failure_member_bytes,
    input wire failure_seal_valid,
    input wire [31:0] failure_seal_group_epoch,
    input wire [1:0] failure_seal_role,
    input wire [31:0] failure_seal_member_seq,

    output wire discard_valid,
    input wire discard_ready,
    output wire [31:0] discard_group_epoch,
    output wire [1:0] discard_role,
    output wire [31:0] discard_member_seq,
    output wire [BAR_ADDR_WIDTH-1:0] discard_bar_slot,
    output wire discard_bar_phase,

    input wire discard_ack_valid,
    output wire discard_ack_ready,
    input wire [31:0] discard_ack_group_epoch,
    input wire [1:0] discard_ack_role,
    input wire [31:0] discard_ack_member_seq,
    input wire [BAR_ADDR_WIDTH-1:0] discard_ack_bar_slot,
    input wire discard_ack_bar_phase,
    input wire [1:0] discard_ack_status,
    input wire discard_ack_state_write,
    input wire discard_ack_phase_unchanged,
    input wire discard_ack_wake,

    output wire result_valid,
    input wire result_ready,
    output wire [31:0] result_group_epoch,
    output wire [1:0] result_role,
    output wire [31:0] result_member_seq,
    output wire [BAR_ADDR_WIDTH-1:0] result_bar_slot,
    output wire result_bar_phase,
    output wire [31:0] result_member_bytes,
    output wire [1:0] result_status
);
    // This initial use accepts only the actual armed global-read failure
    // on one of the two physical multicast roles, not preflight or success.
    localparam logic [2:0] ROLE_TRANSFER = 3'd3;
    localparam logic [7:0] DXA_GMEM_ERROR = 8'h03;
    localparam logic [1:0] BAR_DISCARDED = 2'd0, BAR_NOT_DISCARDABLE = 2'd1;
    localparam logic [1:0] DISCARDED = 2'd0, BAD_FAILURE = 2'd1, BAD_SEAL = 2'd2, SLOT_REFUSED = 2'd3;

    typedef struct packed {
        logic [31:0] group_epoch;
        logic [1:0] role;
        logic [31:0] member_seq;
        logic [BAR_ADDR_WIDTH-1:0] bar_slot;
        logic bar_phase;
    } ticket_t;

    typedef enum logic [2:0] {IDLE, OFFER_DISCARD, WAIT_ACK, HOLD_RESULT, STOPPED} state_t;
    state_t state_q;
    ticket_t owner_q;
    logic [31:0] member_bytes_q, last_group_epoch_q, last_member_seq_q;
    logic [1:0] outcome_q;
    logic parked_q, protocol_fault_q;

    assign configuration_ok = BAR_ADDR_WIDTH >= 1 && BAR_ADDR_WIDTH <= 16
        && (ROLE_ID == 2'd0 || ROLE_ID == 2'd2);
    assign busy = !reset && state_q != IDLE;
    assign parked = !reset && parked_q;
    assign protocol_fault = !reset && protocol_fault_q;

    wire ticket_t failure_ticket =
        {failure_group_epoch, failure_role, failure_member_seq, failure_bar_slot, failure_bar_phase};
    wire ticket_t ack_ticket =
        {discard_ack_group_epoch, discard_ack_role, discard_ack_member_seq, discard_ack_bar_slot, discard_ack_bar_phase};

    // Advance the floors only when this module actually takes a qualified
    // ownership record. An unrelated malformed failure cannot burn them.
    wire failure_context_ok = failure_role == ROLE_ID && failure_bar_slot == RESERVED_BAR_SLOT
        && failure_group_epoch > last_group_epoch_q && failure_member_seq > last_member_seq_q
        && !failure_group_succeeded && failure_member_projected
        && failure_member_kind == ROLE_TRANSFER && failure_member_status == DXA_GMEM_ERROR;
    wire seal_exact = failure_seal_valid && failure_seal_group_epoch == failure_group_epoch
        && failure_seal_role == failure_role && failure_seal_member_seq == failure_member_seq;
    assign failure_ready = !reset && configuration_ok && state_q == IDLE && !parked_q && !discard_ack_valid;
    wire failure_fire = failure_valid && failure_ready;
    wire book = failure_fire && failure_context_ok && seal_exact;

    // The accepted ticket is held even if a malformed input appears later.
    // Do not qualify a previously visible lower offer by a new fault.
    assign discard_valid = !reset && state_q == OFFER_DISCARD;
    wire ticket_t discard_head = discard_valid ? owner_q : '0;
    assign {discard_group_epoch, discard_role, discard_member_seq, discard_bar_slot, discard_bar_phase} = discard_head;
    wire discard_fire = discard_valid && discard_ready;

    wire ack_applied = discard_ack_status == BAR_DISCARDED && discard_ack_state_write
        && discard_ack_phase_unchanged && !discard_ack_wake;
    wire ack_denied = discard_ack_status == BAR_NOT_DISCARDABLE && !discard_ack_state_write && !discard_ack_wake;
    // Only a real earlier accepted discard creates WAIT_ACK. The lower
    // phase field echoes the original ticket; phase_unchanged is a
    // separate observation of the actual selected slot on a discard.
    wire ack_match = state_q == WAIT_ACK && !parked_q && ack_ticket == owner_q && (ack_applied || ack_denied);
    assign discard_ack_ready = !reset && discard_ack_valid && ack_match;
    wire ack_fire = discard_ack_valid && discard_ack_ready;
    wire ack_refused = !reset && discard_ack_valid && !ack_match;

    assign result_valid = !reset && state_q == HOLD_RESULT;
    wire ticket_t result_head = result_valid ? owner_q : '0;
    assign {result_group_epoch, result_role, result_member_seq, result_bar_slot, result_bar_phase} = result_head;
    assign result_member_bytes = result_valid ? member_bytes_q : '0;
    assign result_status = result_valid ? outcome_q : '0;
    wire result_fire = result_valid && result_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            owner_q <= '0;
            member_bytes_q <= '0;
            last_group_epoch_q <= '0;
            last_member_seq_q <= '0;
            outcome_q <= BAD_FAILURE;
            parked_q <= 1'b0;
            protocol_fault_q <= 1'b0;
        end else begin
            // A false ACK does not spend the slot or become valid after
            // a later request acceptance. Already held records stay held.
            if (ack_refused) begin
                parked_q <= 1'b1;
                protocol_fault_q <= 1'b1;
            end

            case (state_q)
                IDLE: if (failure_fire) begin
                    owner_q <= failure_ticket;
                    member_bytes_q <= failure_member_bytes;
                    if (book) begin
                        last_group_epoch_q <= failure_group_epoch;
                        last_member_seq_q <= failure_member_seq;
                        state_q <= OFFER_DISCARD;
                    end else begin
                        outcome_q <= failure_context_ok ? BAD_SEAL : BAD_FAILURE;
                        state_q <= HOLD_RESULT;
                    end
                end
                OFFER_DISCARD: if (discard_fire)
                    state_q <= WAIT_ACK;
                WAIT_ACK: if (ack_fire) begin
                    outcome_q <= ack_applied ? DISCARDED : SLOT_REFUSED;
                    if (ack_denied)
                        parked_q <= 1'b1;
                    state_q <= HOLD_RESULT;
                end
                HOLD_RESULT: if (result_fire)
                    state_q <= IDLE;
                STOPPED: ;
                default: begin
                    state_q <= STOPPED;
                    parked_q <= 1'b1;
                    protocol_fault_q <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    localparam integer RESULT_WIDTH = $bits(ticket_t) + 32 + 2;
    wire [RESULT_WIDTH-1:0] result_record = {result_head, result_member_bytes, result_status};
    logic check_book_q, check_local_denial_q, check_offer_hold_q, check_result_hold_q;
    logic check_issued_q, check_paid_success_q, check_ack_q, check_ack_success_q, check_refused_q;
    ticket_t check_booked_q, check_offer_q;
    logic [RESULT_WIDTH-1:0] check_result_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            check_book_q <= 1'b0;
            check_local_denial_q <= 1'b0;
            check_offer_hold_q <= 1'b0;
            check_result_hold_q <= 1'b0;
            check_issued_q <= 1'b0;
            check_paid_success_q <= 1'b0;
            check_ack_q <= 1'b0;
            check_ack_success_q <= 1'b0;
            check_refused_q <= 1'b0;
            check_booked_q <= '0;
            check_offer_q <= '0;
            check_result_q <= '0;
        end else begin
            check_book_q <= book;
            check_local_denial_q <= failure_fire && !book;
            check_offer_hold_q <= discard_valid && !discard_ready;
            check_result_hold_q <= result_valid && !result_ready;
            check_ack_q <= ack_fire;
            check_ack_success_q <= ack_fire && ack_applied;
            check_refused_q <= ack_refused;
            if (failure_fire) begin
                check_issued_q <= 1'b0;
                check_paid_success_q <= 1'b0;
                check_booked_q <= failure_ticket;
            end
            if (discard_valid && !discard_ready)
                check_offer_q <= discard_head;
            if (result_valid && !result_ready)
                check_result_q <= result_record;
            if (discard_fire) begin
                assert (!check_issued_q && !ack_fire);
                check_issued_q <= 1'b1;
            end
            if (ack_fire) begin
                assert (check_issued_q && ack_ticket == check_booked_q && !discard_valid);
                if (ack_applied)
                    check_paid_success_q <= 1'b1;
            end

            if (check_book_q)
                assert (discard_valid && discard_head == check_booked_q && !result_valid);
            if (check_local_denial_q)
                assert (result_valid && result_head == check_booked_q && !discard_valid
                    && (result_status == BAD_FAILURE || result_status == BAD_SEAL));
            if (check_offer_hold_q)
                assert (discard_valid && discard_head == check_offer_q);
            if (check_result_hold_q)
                assert (result_valid && result_record == check_result_q);
            if (check_ack_q)
                assert (result_valid && result_status == (check_ack_success_q ? DISCARDED : SLOT_REFUSED));
            if (result_valid && result_status == DISCARDED)
                assert (check_paid_success_q && check_issued_q && result_head == check_booked_q);
            if (result_valid && result_status == SLOT_REFUSED)
                assert (parked && check_issued_q);
            if (check_refused_q)
                assert (parked && protocol_fault && !discard_ack_ready && !failure_ready);
            assert (!(failure_fire && (discard_fire || ack_fire || result_fire)));
        end
    end
`endif
endmodule
