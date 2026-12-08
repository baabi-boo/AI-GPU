// SPDX-License-Identifier: Apache-2.0
//
// Optional abort-settlement owner for one stock role pair. The upstream
// adapter retains the actual accepted failed group and authoritative local
// seal bindings. Each discard terminal is independently paid by the exact
// P120 owner: status zero already proves a real state-only write, unchanged
// phase and no wake. This block cannot synthesize that evidence.
//
// The downstream adapter must consume the single abort offer only at an
// atomic both-endpoint edge and only with abort_permit. Losing permission
// after exposing VALID fences that exact offer without withdrawing it.
// An aborted-execution receipt is not normal retirement, source release,
// reopen or proof that any partially written LMEM is reusable.
module VX_dxa_stock_abort_retire_owner #(
    parameter integer BAR_ADDR_WIDTH = 4,
    parameter logic [1:0][BAR_ADDR_WIDTH-1:0] RESERVED_BAR_SLOT = '0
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
    input wire [1:0][31:0] failure_member_seq,
    input wire [1:0][BAR_ADDR_WIDTH-1:0] failure_bar_slot,
    input wire [1:0] failure_bar_phase,
    input wire failure_group_succeeded,
    input wire [1:0] failure_member_projected,
    input wire [1:0][2:0] failure_member_kind,
    input wire [1:0][7:0] failure_member_status,
    input wire [1:0][31:0] failure_member_bytes,

    input wire [1:0] discard_result_valid,
    output wire [1:0] discard_result_ready,
    input wire [1:0][31:0] discard_result_group_epoch,
    input wire [1:0][1:0] discard_result_role,
    input wire [1:0][31:0] discard_result_member_seq,
    input wire [1:0][BAR_ADDR_WIDTH-1:0] discard_result_bar_slot,
    input wire [1:0] discard_result_bar_phase,
    input wire [1:0][31:0] discard_result_member_bytes,
    input wire [1:0][1:0] discard_result_status,

    input wire [1:0] endpoint_safe,
    input wire [1:0][31:0] endpoint_group_epoch,
    input wire [1:0][31:0] endpoint_member_seq,
    input wire [1:0][BAR_ADDR_WIDTH-1:0] endpoint_bar_slot,
    input wire [1:0] endpoint_bar_phase,
    input wire transport_fault,

    output wire abort_valid,
    input wire abort_ready,
    output wire abort_permit,
    output wire [31:0] abort_group_epoch,
    output wire [1:0][31:0] abort_member_seq,
    output wire [1:0][BAR_ADDR_WIDTH-1:0] abort_bar_slot,
    output wire [1:0] abort_bar_phase,
    output wire [2:0] abort_role_mask,

    input wire abort_ack_valid,
    output wire abort_ack_ready,
    input wire [31:0] abort_ack_group_epoch,
    input wire [1:0][31:0] abort_ack_member_seq,
    input wire [1:0][BAR_ADDR_WIDTH-1:0] abort_ack_bar_slot,
    input wire [1:0] abort_ack_bar_phase,
    input wire [2:0] abort_ack_applied_mask,
    input wire [1:0] abort_ack_status,
    input wire abort_ack_no_legacy_effects,

    output wire result_valid,
    input wire result_ready,
    output wire [31:0] result_group_epoch,
    output wire [1:0][31:0] result_member_seq,
    output wire [1:0][BAR_ADDR_WIDTH-1:0] result_bar_slot,
    output wire [1:0] result_bar_phase,
    output wire [1:0][31:0] result_member_bytes,
    output wire [1:0] result_status
);
    localparam logic [2:0] ROLE_TRANSFER = 3'd3, SELECTED = 3'b101;
    localparam logic [7:0] DXA_GMEM_ERROR = 8'h03;
    localparam logic [1:0] P120_DISCARDED = 2'd0;
    localparam logic [1:0] ACK_ABORTED = 2'd0, ACK_REFUSED = 2'd1;
    localparam logic [1:0] ABORTED_EXECUTION = 2'd0, BAD_GROUP = 2'd1,
        DISCARD_REFUSED = 2'd2, ENDPOINT_REFUSED = 2'd3;

    typedef struct packed {
        logic [31:0] group_epoch;
        logic [1:0][31:0] member_seq;
        logic [1:0][BAR_ADDR_WIDTH-1:0] bar_slot;
        logic [1:0] bar_phase;
    } ticket_t;

    typedef enum logic [2:0] {IDLE, COLLECT, OFFER_ABORT, WAIT_ACK, HOLD_RESULT, STOPPED} state_t;
    state_t state_q;
    ticket_t owner_q;
    logic [1:0][31:0] member_bytes_q, last_member_seq_q;
    logic [31:0] last_epoch_q;
    logic [1:0] discard_paid_q, discard_ok_q, status_q;
    logic protocol_fault_q, parked_q;

    assign configuration_ok = BAR_ADDR_WIDTH >= 1 && BAR_ADDR_WIDTH <= 16;
    assign busy = !reset && state_q != IDLE;
    assign parked = !reset && parked_q;
    assign protocol_fault = !reset && protocol_fault_q;
    wire ticket_t failure_ticket = {failure_group_epoch, failure_member_seq, failure_bar_slot, failure_bar_phase};
    wire ticket_t ack_ticket = {abort_ack_group_epoch, abort_ack_member_seq, abort_ack_bar_slot, abort_ack_bar_phase};

    // Each group and each private member sequence has a strict nonzero
    // floor across successful bookings. A rejected input doesn't burn it.
    // Wrap/replay across coordinated reset is outside the bound contract.
    wire group_ok = !failure_group_succeeded && (&failure_member_projected)
        && failure_member_kind == {2{ROLE_TRANSFER}} && failure_member_status == {2{DXA_GMEM_ERROR}}
        && failure_group_epoch > last_epoch_q && failure_bar_slot == RESERVED_BAR_SLOT
        && failure_member_seq[0] > last_member_seq_q[0] && failure_member_seq[1] > last_member_seq_q[1]
        && failure_member_seq[0] != failure_member_seq[1];
    assign failure_ready = !reset && configuration_ok && state_q == IDLE && !parked_q
        && !transport_fault && !(|discard_result_valid) && !abort_ack_valid;
    wire failure_fire = failure_valid && failure_ready;
    wire book = failure_fire && group_ok;

    wire [1:0] endpoint_exact;
    wire endpoint_identity_fault = (state_q == COLLECT || state_q == OFFER_ABORT)
        && (|(endpoint_safe & ~endpoint_exact));
    wire endpoints_live = &(endpoint_safe & endpoint_exact);
    wire fence_lost = state_q == OFFER_ABORT && !endpoints_live;
    wire live_fault = transport_fault || endpoint_identity_fault || fence_lost;

    wire [1:0] discard_bad, discard_take, discard_success, discard_denial;
    for (genvar r = 0; r < 2; ++r) begin : g_role
        localparam logic [1:0] PHYSICAL_ROLE = 2'(2*r);
        assign endpoint_exact[r] = endpoint_group_epoch[r] == owner_q.group_epoch
            && endpoint_member_seq[r] == owner_q.member_seq[r]
            && endpoint_bar_slot[r] == owner_q.bar_slot[r] && endpoint_bar_phase[r] == owner_q.bar_phase[r];
        wire discard_exact = state_q == COLLECT && !discard_paid_q[r]
            && discard_result_group_epoch[r] == owner_q.group_epoch && discard_result_role[r] == PHYSICAL_ROLE
            && discard_result_member_seq[r] == owner_q.member_seq[r]
            && discard_result_bar_slot[r] == owner_q.bar_slot[r]
            && discard_result_bar_phase[r] == owner_q.bar_phase[r]
            && discard_result_member_bytes[r] == member_bytes_q[r];
        assign discard_bad[r] = !reset && discard_result_valid[r] && !discard_exact;
        assign discard_result_ready[r] = !reset && !parked_q && !live_fault
            && discard_result_valid[r] && discard_exact;
        assign discard_take[r] = discard_result_valid[r] && discard_result_ready[r];
        assign discard_success[r] = discard_take[r] && discard_result_status[r] == P120_DISCARDED;
        assign discard_denial[r] = discard_take[r] && discard_result_status[r] != P120_DISCARDED;
    end

    // The ACK is a later, independent transaction. A partial effect,
    // ordinary release/wake, or foreign ticket cannot settle this scope.
    wire ack_aborted = abort_ack_status == ACK_ABORTED
        && abort_ack_applied_mask == SELECTED && abort_ack_no_legacy_effects;
    wire ack_denied = abort_ack_status == ACK_REFUSED
        && abort_ack_applied_mask == '0 && abort_ack_no_legacy_effects;
    wire ack_match = state_q == WAIT_ACK && !parked_q && !live_fault && !(|discard_bad)
        && ack_ticket == owner_q && (ack_aborted || ack_denied);
    assign abort_ack_ready = !reset && abort_ack_valid && ack_match;
    wire ack_fire = abort_ack_valid && abort_ack_ready;
    wire ack_bad = !reset && abort_ack_valid && !ack_match;
    wire fault_now = live_fault || (|discard_bad) || ack_bad;

    // Only earlier paid receipts from both roles and real current seals
    // can book an offer. Permission can drop, but the offer cannot.
    wire launch = state_q == COLLECT && !parked_q && !fault_now && (&discard_ok_q) && endpoints_live;
    assign abort_valid = !reset && state_q == OFFER_ABORT;
    assign abort_permit = abort_valid && !parked_q && !fault_now && endpoints_live;
    wire ticket_t abort_head = abort_valid ? owner_q : '0;
    assign {abort_group_epoch, abort_member_seq, abort_bar_slot, abort_bar_phase} = abort_head;
    assign abort_role_mask = abort_valid ? SELECTED : '0;
    wire abort_fire = abort_valid && abort_ready;
    wire abort_issue = abort_fire && abort_permit;
    wire unauthorized_fire = abort_fire && !abort_permit;

    assign result_valid = !reset && state_q == HOLD_RESULT;
    wire ticket_t result_head = result_valid ? owner_q : '0;
    assign {result_group_epoch, result_member_seq, result_bar_slot, result_bar_phase} = result_head;
    assign result_member_bytes = result_valid ? member_bytes_q : '0;
    assign result_status = result_valid ? status_q : '0;
    wire result_fire = result_valid && result_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            owner_q <= '0;
            member_bytes_q <= '0;
            last_member_seq_q <= '0;
            last_epoch_q <= '0;
            discard_paid_q <= '0;
            discard_ok_q <= '0;
            status_q <= BAD_GROUP;
            protocol_fault_q <= 1'b0;
            parked_q <= 1'b0;
        end else begin
            if (fault_now || unauthorized_fire) begin
                protocol_fault_q <= 1'b1;
                parked_q <= 1'b1;
            end
            if (failure_fire) begin
                discard_paid_q <= '0;
                discard_ok_q <= '0;
            end else begin
                discard_paid_q <= discard_paid_q | discard_take;
                discard_ok_q <= discard_ok_q | discard_success;
            end

            case (state_q)
                IDLE: if (failure_fire) begin
                    owner_q <= failure_ticket;
                    member_bytes_q <= failure_member_bytes;
                    if (book) begin
                        last_epoch_q <= failure_group_epoch;
                        last_member_seq_q <= failure_member_seq;
                        state_q <= COLLECT;
                    end else begin
                        status_q <= BAD_GROUP;
                        state_q <= HOLD_RESULT;
                    end
                end
                COLLECT: begin
                    if (|discard_denial) begin
                        status_q <= DISCARD_REFUSED;
                        parked_q <= 1'b1;
                        state_q <= HOLD_RESULT;
                    end else if (launch) begin
                        state_q <= OFFER_ABORT;
                    end
                end
                OFFER_ABORT: if (abort_fire)
                    state_q <= abort_issue ? WAIT_ACK : STOPPED;
                WAIT_ACK: if (ack_fire) begin
                    status_q <= ack_aborted ? ABORTED_EXECUTION : ENDPOINT_REFUSED;
                    if (ack_denied)
                        parked_q <= 1'b1;
                    state_q <= HOLD_RESULT;
                end
                HOLD_RESULT: if (result_fire)
                    state_q <= IDLE;
                STOPPED: ;
                default: begin
                    state_q <= STOPPED;
                    protocol_fault_q <= 1'b1;
                    parked_q <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    localparam integer RESULT_WIDTH = $bits(ticket_t) + 64 + 2;
    wire [RESULT_WIDTH-1:0] result_head_full = {result_head, result_member_bytes, result_status};
    logic check_abort_hold_q, check_result_hold_q, check_book_q, check_bad_group_q;
    logic check_issue_q, check_ack_q, check_ack_success_q, check_fence_q;
    logic [1:0] check_paid_discard_q;
    ticket_t check_ticket_q, check_abort_q;
    logic [RESULT_WIDTH-1:0] check_result_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            check_abort_hold_q <= 1'b0;
            check_result_hold_q <= 1'b0;
            check_book_q <= 1'b0;
            check_bad_group_q <= 1'b0;
            check_issue_q <= 1'b0;
            check_ack_q <= 1'b0;
            check_ack_success_q <= 1'b0;
            check_fence_q <= 1'b0;
            check_paid_discard_q <= '0;
            check_ticket_q <= '0;
            check_abort_q <= '0;
            check_result_q <= '0;
        end else begin
            check_abort_hold_q <= abort_valid && !abort_ready;
            check_result_hold_q <= result_valid && !result_ready;
            check_book_q <= book;
            check_bad_group_q <= failure_fire && !book;
            check_ack_q <= ack_fire;
            check_fence_q <= fault_now || unauthorized_fire;
            if (failure_fire) begin
                check_ticket_q <= failure_ticket;
                check_paid_discard_q <= '0;
                check_issue_q <= 1'b0;
                check_ack_success_q <= 1'b0;
            end else begin
                check_paid_discard_q <= check_paid_discard_q | discard_success;
            end
            if (abort_valid && !abort_ready)
                check_abort_q <= abort_head;
            if (result_valid && !result_ready)
                check_result_q <= result_head_full;
            if (abort_issue) begin
                assert (!check_issue_q && (&check_paid_discard_q) && endpoints_live && !ack_fire);
                check_issue_q <= 1'b1;
            end
            if (ack_fire) begin
                assert (check_issue_q && ack_ticket == check_ticket_q && !abort_issue);
                check_ack_success_q <= ack_aborted;
            end

            if (check_abort_hold_q)
                assert (abort_valid && abort_head == check_abort_q && abort_role_mask == SELECTED);
            if (check_result_hold_q)
                assert (result_valid && result_head_full == check_result_q);
            if (check_book_q)
                assert (state_q == COLLECT && owner_q == check_ticket_q && !abort_valid && !result_valid);
            if (check_bad_group_q)
                assert (result_valid && result_status == BAD_GROUP && result_head == check_ticket_q && !abort_valid);
            if (abort_valid)
                assert ((&check_paid_discard_q) && abort_head == check_ticket_q && !failure_ready && !result_valid);
            if (check_ack_q)
                assert (result_valid && result_status == (check_ack_success_q ? ABORTED_EXECUTION : ENDPOINT_REFUSED));
            if (result_valid && result_status == ABORTED_EXECUTION)
                assert (check_issue_q && check_ack_success_q && result_head == check_ticket_q);
            if (result_valid && (result_status == DISCARD_REFUSED || result_status == ENDPOINT_REFUSED))
                assert (parked && !abort_valid);
            if (check_fence_q)
                assert (parked && protocol_fault && !abort_permit && !abort_ack_ready && !failure_ready);
            assert (!(failure_fire && ((|discard_take) || abort_fire || ack_fire || result_fire)));
        end
    end
`endif
endmodule
