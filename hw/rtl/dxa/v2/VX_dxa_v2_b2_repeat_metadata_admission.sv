// SPDX-License-Identifier: Apache-2.0

// One optional second warm rotation. Observe the actual old and successor
// payments, but do not drive either stock response READY or result VALID.
module VX_dxa_v2_b2_repeat_metadata_admission (
    input  wire clk,
    input  wire reset,
    input  wire independent_fault,

    input  wire first_activate_fire,
    input  wire [31:0] first_from_epoch,
    input  wire [31:0] first_to_epoch,
    input  wire [31:0] page_epoch,
    input  wire read_window_open,

    input  wire ledger_booked,
    input  wire [31:0] ledger_booked_epoch,
    input  wire [63:0] ledger_booked_base,
    input  wire [63:0] ledger_last_ticket,
    input  wire ledger_drained_now,
    input  wire ledger_sealed_valid,
    input  wire [31:0] ledger_sealed_epoch,
    input  wire [63:0] ledger_sealed_end_ticket,
    input  wire [63:0] staged_tail,
    input  wire [63:0] qualified_tail,
    input  wire [63:0] retired_tail,
    input  wire [1:0] slot_live,
    input  wire dispatch_owed,
    input  wire queue_busy,

    // Candidate identity can be visible before acceptance. Stale offers
    // merely lack permission; repeat_take must be the true joined edge.
    input  wire [31:0] repeat_from_epoch,
    input  wire [31:0] repeat_to_epoch,
    input  wire repeat_take,
    input  wire repeat_rsp_valid,
    input  wire repeat_rsp_ready,
    input  wire [31:0] repeat_rsp_from_epoch,
    input  wire [31:0] repeat_rsp_to_epoch,
    input  wire [3:0] repeat_rsp_status,
    input  wire [3:0] repeat_rsp_paid_mask,
    input  wire repeat_rsp_revoke_paid,
    input  wire repeat_rsp_install_paid,
    input  wire repeat_activate_fire,

    output wire first_activated,
    output wire repeat_admit,
    output wire repeat_owned,
    output wire repeat_activate_allowed,
    output wire repeat_released,
    output wire repeat_failed,
    output wire repeat_page_permit,
    output wire result_paid,
    output wire [3:0] result_status,
    output wire [3:0] result_paid_mask,
    output wire result_revoke_paid,
    output wire result_install_paid,
    output wire protocol_fault,
    output wire transport_fault
);
    localparam logic [63:0] FIRST_WARM_BASE = 64'd128;
    localparam logic [63:0] FIRST_WARM_END = 64'd256;
    localparam logic [63:0] REPEAT_END = 64'd384;

    typedef enum logic [2:0] {
        WAIT_FIRST, FIRST_PAID, REPEAT_OWED, RELEASED, FAILED
    } state_t;
    typedef struct packed {
        logic [3:0] status;
        logic [3:0] paid_mask;
        logic revoke_paid;
        logic install_paid;
    } outcome_t;

    state_t state_q;
    logic [31:0] old_epoch_q, new_epoch_q;
    outcome_t held_outcome_q, result_q;
    logic held_q, refused_q, protocol_q, transport_q;

    function automatic bit known(input logic reduced);
        return (reduced === 1'b0) || (reduced === 1'b1);
    endfunction
    function automatic bit outcome_shape(input outcome_t value);
        if (!known(^{value.paid_mask, value.revoke_paid, value.install_paid}))
            return 1'b0;
        if (!(value.paid_mask inside {4'h0, 4'h1, 4'h3, 4'h7, 4'hf}))
            return 1'b0;
        if ((!value.revoke_paid && ((value.paid_mask != 0) || value.install_paid))
            || (value.install_paid && (value.paid_mask != 4'hf)))
            return 1'b0;
        case (value.status)
            4'd0: return value.revoke_paid && value.install_paid;
            4'd1, 4'd3, 4'd4: return value.revoke_paid && !value.install_paid && (value.paid_mask != 4'hf);
            4'd5: return value.revoke_paid && !value.install_paid && (value.paid_mask == 4'hf);
            4'd6, 4'd7: return 1'b1;
            default: return 1'b0; // No repeated writer-grant install/denial.
        endcase
    endfunction

    wire live = (reset === 1'b0);
    wire open_known = (read_window_open === 1'b1);
    wire first_shape = (state_q === WAIT_FIRST) && open_known
        && known(^{first_from_epoch, first_to_epoch}) && (first_from_epoch != 32'd0)
        && (first_from_epoch === page_epoch) && (first_to_epoch > first_from_epoch);
    wire first_take = live && (first_activate_fire === 1'b1) && first_shape;
    wire first_bad = (first_activate_fire !== 1'b0)
        && ((first_activate_fire !== 1'b1) || !first_shape);

    wire old_identity = (page_epoch === old_epoch_q) && (ledger_booked === 1'b1)
        && (ledger_booked_epoch === old_epoch_q)
        && (ledger_booked_base === FIRST_WARM_BASE) && (ledger_last_ticket === FIRST_WARM_END)
        && (ledger_sealed_valid === 1'b1) && (ledger_sealed_epoch === old_epoch_q)
        && (ledger_sealed_end_ticket === FIRST_WARM_END)
        && (staged_tail === FIRST_WARM_END) && (qualified_tail === FIRST_WARM_END)
        && (retired_tail === FIRST_WARM_END) && (slot_live === 2'b00)
        && (dispatch_owed === 1'b0) && (queue_busy === 1'b0);
    wire predecessor_drained = old_identity && (ledger_drained_now === 1'b1);
    wire candidate_match = (repeat_from_epoch === old_epoch_q) && known(^repeat_to_epoch)
        && (repeat_to_epoch > old_epoch_q);
    wire successor_live = (page_epoch === new_epoch_q) && open_known
        && (ledger_booked === 1'b1) && (ledger_booked_epoch === new_epoch_q)
        && (ledger_booked_base === FIRST_WARM_END) && (ledger_last_ticket === REPEAT_END);

    // Check the held *original* receipt rather than replaying it from a
    // second producer. A wrong asserted head cannot become payable merely
    // by changing its fields. A later genuine payment remains observable.
    wire outcome_t reply = '{repeat_rsp_status, repeat_rsp_paid_mask,
                             repeat_rsp_revoke_paid, repeat_rsp_install_paid};
    wire reply_shape = repeat_owned && (repeat_rsp_from_epoch === old_epoch_q)
        && (repeat_rsp_to_epoch === new_epoch_q) && outcome_shape(reply)
        && (!held_q || (reply === held_outcome_q));
    wire reply_pay = (repeat_rsp_valid === 1'b1) && (repeat_rsp_ready === 1'b1)
        && reply_shape && !refused_q;
    wire reply_bad = (repeat_rsp_valid !== 1'b0)
        && ((repeat_rsp_valid !== 1'b1) || !known(repeat_rsp_ready) || !reply_shape);
    wire disappeared = held_q && (repeat_rsp_valid === 1'b0);
    wire wrong_context = (repeat_owned && !old_identity)
        || ((state_q === RELEASED) && !successor_live);
    wire protocol_now = first_bad || reply_bad || disappeared || wrong_context;
    wire transport_now = (independent_fault !== 1'b0)
        || (repeat_owned && (ledger_drained_now !== 1'b1));
    wire safe = !protocol_q && !transport_q && !protocol_now && !transport_now;

    // The inherited page_active falls combinationally on the accepted
    // rotate edge, so it is intentionally not an input to this gate.
    assign repeat_admit = live && (state_q === FIRST_PAID) && safe
        && candidate_match && predecessor_drained && open_known;
    wire book = (repeat_take === 1'b1) && repeat_admit;
    wire bad_take = (repeat_take !== 1'b0) && !book;

    // Does not depend on repeat_activate_fire. The real lifecycle can use
    // it to qualify its own accepted successful activation without a loop.
    assign repeat_activate_allowed = live && reply_pay && (reply.status === 4'd0)
        && predecessor_drained && open_known && safe && !bad_take;
    wire activate = (repeat_activate_fire === 1'b1) && repeat_activate_allowed;
    wire bad_activate = (repeat_activate_fire !== 1'b0) && !activate;

    assign first_activated = live && ((state_q === FIRST_PAID) || repeat_owned
                                   || repeat_released || repeat_failed);
    assign repeat_owned = live && (state_q === REPEAT_OWED);
    assign repeat_released = live && (state_q === RELEASED);
    assign repeat_failed = live && (state_q === FAILED);
    assign repeat_page_permit = repeat_released && successor_live && safe && !bad_take && !bad_activate;
    assign result_paid = repeat_released || repeat_failed;
    assign result_status = result_paid ? result_q.status : '0;
    assign result_paid_mask = result_paid ? result_q.paid_mask : '0;
    assign result_revoke_paid = result_paid && result_q.revoke_paid;
    assign result_install_paid = result_paid && result_q.install_paid;
    assign protocol_fault = live && protocol_q;
    assign transport_fault = live && transport_q;

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            state_q <= WAIT_FIRST;
            {old_epoch_q, new_epoch_q, held_outcome_q, result_q} <= '0;
            {held_q, refused_q, protocol_q, transport_q} <= '0;
        end else if (live) begin
            if (protocol_now || bad_take || bad_activate) protocol_q <= 1'b1;
            if (transport_now) transport_q <= 1'b1;
            if (repeat_rsp_valid === 1'b0) refused_q <= 1'b0;
            else if (reply_bad) refused_q <= 1'b1;

            case (state_q)
                WAIT_FIRST: if (first_take) begin
                    old_epoch_q <= first_to_epoch;
                    state_q <= FIRST_PAID;
                end
                FIRST_PAID: if (book) begin
                    new_epoch_q <= repeat_to_epoch;
                    state_q <= REPEAT_OWED;
                end
                REPEAT_OWED: begin
                    if ((repeat_rsp_valid === 1'b1) && reply_shape && !refused_q && !held_q) begin
                        held_q <= 1'b1;
                        held_outcome_q <= reply;
                    end
                    if (reply_pay) begin
                        held_q <= 1'b0;
                        result_q <= reply;
                        state_q <= activate ? RELEASED : FAILED;
                    end
                end
                RELEASED, FAILED: begin end
                default: begin
                    protocol_q <= 1'b1;
                    state_q <= WAIT_FIRST;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        book |=> repeat_owned && !repeat_admit && !result_paid
              && (new_epoch_q == $past(repeat_to_epoch)));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        repeat_owned && !reply_pay |=> repeat_owned && $stable({old_epoch_q, new_epoch_q}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        $rose(result_paid) |-> $past(reply_pay));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        $rose(repeat_released) |-> $past(activate && reply_pay));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        result_paid |=> result_paid
        && $stable({result_status, result_paid_mask, result_revoke_paid, result_install_paid}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        repeat_page_permit |-> repeat_released && successor_live && !repeat_admit);
`endif
endmodule
