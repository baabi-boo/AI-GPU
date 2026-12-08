// SPDX-License-Identifier: Apache-2.0
//
// Only an actually paid binder custody receipt can authorize a later,
// independently accepted change in the existing selected route owner.
module VX_dxa_failed_source_route_custody_owner (
    input  wire clk,
    input  wire reset,
    input  wire binder_receipt_paid,
    input  wire [1:0] binder_receipt_status,
    input  wire binder_receipt_before_parked,
    input  wire binder_receipt_after_failed,
    input  wire [95:0] binder_receipt_tags, // newest binder, lender, maintenance
    input  wire [192:0] binder_receipt_identity, // slot, source/group, base/end, sequences
    input  wire [256:0] actual_scope, // the same identity followed by metadata base/end
    input  wire [77:0] actual_lenders, // both live/epoch/prepared/loaned/failed/write paid/B paid
    input  wire binder_and_stock_retained,
    input  wire selector_failed,
    input  wire current_safe,
    input  wire hard_fault,

    input  wire cmd_valid,
    output wire cmd_ready,
    input  wire [31:0] cmd_tag,
    input  wire [95:0] cmd_prior_tags,
    input  wire [256:0] cmd_scope,

    input  wire lower_ready,
    output wire lower_apply,
    output wire [256:0] lower_scope,
    input  wire ack_valid,
    output wire ack_ready,
    input  wire [256:0] ack_scope,
    input  wire ack_before_live,
    input  wire ack_after_failed,
    input  wire [1:0] ack_status,

    output wire result_valid,
    input  wire result_ready,
    output wire [31:0] result_tag,
    output wire [95:0] result_prior_tags,
    output wire [256:0] result_scope,
    output wire [1:0] result_status,
    output wire result_before_live,
    output wire result_after_failed,
    output wire fault,
    output wire busy,
    output wire stopped
);
    typedef struct packed {
        logic selected;
        logic [31:0] source_epoch, group_epoch;
        logic [31:0] source_base, source_end;
        logic [1:0][31:0] seq;
    } identity_t;
    typedef struct packed {
        identity_t identity;
        logic [31:0] metadata_base, metadata_end;
    } scope_t;
    typedef struct packed {
        logic [1:0] live;
        logic [1:0][31:0] epoch;
        logic [1:0] prepared, loaned, failed;
        logic [1:0][1:0] write_paid;
        logic [1:0] b_paid;
    } lenders_t;
    typedef struct packed {
        logic [31:0] tag;
        logic [95:0] prior_tags;
        scope_t scope;
    } command_t;
    typedef enum logic [2:0] {WAIT_PRIOR, WAIT_CMD, OFFER, OBSERVE, HOLD, COMPLETE, STOP} state_t;

    localparam logic [1:0] APPLIED = 2'd0, BAD_COMMAND = 2'd1, UNSAFE = 2'd2;
    state_t state_q;
    scope_t scope_q;
    lenders_t lenders_q;
    command_t result_q;
    logic [95:0] prior_tags_q;
    logic [1:0] status_q;
    logic seen_failed_q, fault_q;

    wire scope_t scope_now = actual_scope;
    wire lenders_t lenders_now = actual_lenders;
    wire command_t command = {cmd_tag, cmd_prior_tags, cmd_scope};
    wire slot = scope_now.identity.selected;
    wire exact_lender = lenders_now.live[slot] &&
        lenders_now.epoch[slot] == scope_now.identity.source_epoch &&
        !lenders_now.prepared[slot] && !lenders_now.loaned[slot] && lenders_now.failed[slot] &&
        (&lenders_now.write_paid[slot]) && lenders_now.b_paid[slot];
    // Source and metadata geometry belong to the existing actual selector.
    // The predecessor certifies only the old selector's source identity.
    wire paid_success = binder_receipt_paid && binder_receipt_status == APPLIED;
    wire may_book = state_q == WAIT_PRIOR && !selector_failed && binder_and_stock_retained &&
        exact_lender && binder_receipt_before_parked && binder_receipt_after_failed &&
        binder_receipt_identity == scope_now.identity;
    wire retained = binder_and_stock_retained && scope_now == scope_q && actual_lenders == lenders_q;
    wire active_before = state_q == WAIT_CMD || state_q == OFFER;
    wire observing = state_q == OBSERVE;
    wire bad_state = (active_before && (!retained || selector_failed)) ||
        (observing && (!retained || (seen_failed_q && !selector_failed)));
    wire ack_exact = observing && retained && selector_failed && seen_failed_q &&
        ack_scope == scope_q && ack_before_live && ack_after_failed && ack_status == APPLIED;
    wire unexpected = (paid_success && !may_book) || (ack_valid && !ack_exact);
    wire alive = !reset && !hard_fault && !fault_q && !bad_state && !unexpected;
    wire prior_book = alive && paid_success && may_book;
    wire exact_command = command.scope == scope_q && command.prior_tags == prior_tags_q;
    assign cmd_ready = alive && state_q == WAIT_CMD;
    wire cmd_paid = cmd_valid && cmd_ready;
    assign lower_scope = scope_q;
    assign lower_apply = alive && current_safe && state_q == OFFER && lower_ready;
    assign ack_ready = alive && current_safe && ack_exact && ack_valid;
    wire ack_paid = ack_ready && ack_valid;

    assign result_valid = !reset && state_q == HOLD;
    assign {result_tag, result_prior_tags, result_scope} = result_valid ? result_q : '0;
    assign result_status = result_valid ? status_q : '0;
    assign result_before_live = result_valid && status_q == APPLIED;
    assign result_after_failed = result_before_live;
    assign fault = !reset && (fault_q || unexpected || bad_state);
    assign busy = !reset && (active_before || observing || state_q == HOLD);
    assign stopped = !reset && state_q == STOP;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= WAIT_PRIOR;
            scope_q <= '0;
            lenders_q <= '0;
            result_q <= '0;
            prior_tags_q <= '0;
            status_q <= '0;
            seen_failed_q <= 1'b0;
            fault_q <= 1'b0;
        end else begin
            if (unexpected || bad_state)
                fault_q <= 1'b1;
            if (observing && selector_failed)
                seen_failed_q <= 1'b1;
            case (state_q)
                WAIT_PRIOR: if (prior_book) begin
                    prior_tags_q <= binder_receipt_tags;
                    scope_q <= scope_now;
                    lenders_q <= actual_lenders;
                    state_q <= WAIT_CMD;
                end else if (!alive)
                    state_q <= STOP;
                WAIT_CMD: if (cmd_paid) begin
                    result_q <= command;
                    if (!exact_command || !current_safe) begin
                        status_q <= exact_command ? UNSAFE : BAD_COMMAND;
                        state_q <= HOLD;
                    end else
                        state_q <= OFFER;
                end else if (!alive)
                    state_q <= STOP;
                OFFER: if (lower_apply)
                    state_q <= OBSERVE;
                else if (!alive || !current_safe) begin
                    status_q <= UNSAFE;
                    state_q <= HOLD;
                end
                OBSERVE: if (ack_paid) begin
                    status_q <= APPLIED;
                    state_q <= HOLD;
                end else if (!alive || !current_safe)
                    state_q <= STOP;
                HOLD: if (result_ready)
                    state_q <= COMPLETE;
                COMPLETE, STOP: ;
                default: begin
                    fault_q <= 1'b1;
                    state_q <= STOP;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        cmd_paid |-> !prior_book && state_q == WAIT_CMD);
    assert property (@(posedge clk) disable iff (reset)
        lower_apply |-> retained && !selector_failed && !ack_valid && lower_ready);
    assert property (@(posedge clk) disable iff (reset)
        ack_paid |-> ack_exact && !lower_apply);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && !result_ready |=> result_valid && $stable({result_q, status_q}));
`endif
endmodule
