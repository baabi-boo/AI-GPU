// SPDX-License-Identifier: Apache-2.0
//
// Detach collector validity for one already-paid failure. This owner owns
// neither endpoint tombstone nor any route, lender, selector, or stock lease.
module VX_dxa_failed_pair_receipt_detach_owner (
    input  wire clk,
    input  wire reset,
    input  wire prior_paid,
    input  wire [1:0] prior_status,
    input  wire prior_before_live,
    input  wire prior_after_failed,
    input  wire [127:0] prior_tags, // route, binder, lender, maintenance
    input  wire [256:0] prior_scope,
    input  wire [256:0] actual_scope,
    input  wire [77:0] actual_lenders,
    input  wire [1:0] endpoint_tombstones,
    input  wire host_paid,
    input  wire inner_response_pending,
    input  wire native_and_members_withdrawn,
    input  wire source_collected,
    input  wire route_and_group_retained,
    input  wire [2:0] collector_mask,
    input  wire collector_detached,
    input  wire current_safe,
    input  wire hard_fault,

    input  wire cmd_valid,
    output wire cmd_ready,
    input  wire [31:0] cmd_tag,
    input  wire [127:0] cmd_prior_tags,
    input  wire [256:0] cmd_scope,

    input  wire pair_ready,
    output wire pair_apply,
    output wire [226:0] pair_scope,
    input  wire ack_valid,
    output wire ack_ready,
    input  wire [226:0] ack_pair_scope, // epoch, both seqs, role mask, both windows
    input  wire [2:0] ack_before_mask,
    input  wire [2:0] ack_after_mask,
    input  wire [1:0] ack_status,

    output wire result_valid,
    input  wire result_ready,
    output wire [31:0] result_tag,
    output wire [127:0] result_prior_tags,
    output wire [256:0] result_scope,
    output wire [1:0] result_status,
    output wire [2:0] result_before_mask,
    output wire [2:0] result_after_mask,
    output wire fault,
    output wire busy,
    output wire stopped
);
    typedef struct packed {
        logic slot;
        logic [31:0] source_epoch, group_epoch, source_base, source_end;
        logic [1:0][31:0] member_seq;
        logic [31:0] metadata_base, metadata_end;
    } scope_t;
    typedef struct packed {
        logic [31:0] tag;
        logic [127:0] prior_tags;
        scope_t scope;
    } command_t;
    typedef enum logic [2:0] {UNBOOKED, NEED_COMMAND, OFFER, OBSERVE, HOLD, INERT, STOP} state_t;
    localparam logic [1:0] APPLIED = 0, BAD_COMMAND = 1, UNSAFE = 2;
    localparam logic [2:0] SELECTED_ROLES = 3'b101;

    state_t state_q;
    scope_t scope_q;
    logic [77:0] lenders_q;
    logic [127:0] tags_q;
    command_t result_q;
    logic [1:0] status_q;
    logic observed_empty_q, fault_q;

    wire command_t cmd = {cmd_tag, cmd_prior_tags, cmd_scope};
    wire [226:0] local_tuple = {scope_q.group_epoch, scope_q.member_seq, SELECTED_ROLES,
                               scope_q.source_base, scope_q.source_end,
                               scope_q.metadata_base, scope_q.metadata_end};
    wire still_paid_and_held = route_and_group_retained && (&endpoint_tombstones)
                          && host_paid && !inner_response_pending && native_and_members_withdrawn
                          && source_collected;
    wire old_owned = !collector_detached && (&collector_mask);
    wire did_detach = collector_detached && collector_mask == 0;
    wire good_prior = prior_paid && prior_status == APPLIED;
    wire can_book = state_q == UNBOOKED && still_paid_and_held && old_owned
                 && prior_before_live && prior_after_failed && prior_scope == actual_scope;
    wire exact_held = still_paid_and_held && actual_scope == scope_q && actual_lenders == lenders_q;
    wire before_edge = state_q == NEED_COMMAND || state_q == OFFER;
    wire after_edge = state_q == OBSERVE;
    wire scope_lost = (before_edge && (!exact_held || !old_owned)) ||
                  (after_edge && (!exact_held || (!did_detach && (observed_empty_q || !old_owned))));
    wire exact_ack = after_edge && exact_held && did_detach && observed_empty_q
                  && ack_pair_scope == local_tuple && (&ack_before_mask) && ack_after_mask == 0
                  && ack_status == APPLIED;
    wire unexpected = (good_prior && !can_book) || (ack_valid && !exact_ack);
    wire live = !reset && !hard_fault && !fault_q && !unexpected && !scope_lost;
    wire prior_book = live && good_prior && can_book;
    wire cmd_exact = cmd.scope == scope_q && cmd.prior_tags == tags_q;
    assign cmd_ready = live && state_q == NEED_COMMAND;
    wire cmd_pay = cmd_valid && cmd_ready;
    assign pair_apply = live && current_safe && state_q == OFFER && pair_ready;
    assign pair_scope = local_tuple;
    assign ack_ready = live && current_safe && ack_valid && exact_ack;

    assign result_valid = !reset && state_q == HOLD;
    assign {result_tag, result_prior_tags, result_scope} = result_valid ? result_q : '0;
    assign result_status = result_valid ? status_q : '0;
    assign result_before_mask = result_valid && status_q == APPLIED ? 3'b111 : 3'b000;
    assign result_after_mask = 0;
    assign fault = !reset && fault_q;
    assign busy = !reset && (before_edge || after_edge || state_q == HOLD);
    assign stopped = !reset && state_q == STOP;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= UNBOOKED;
            scope_q <= '0;
            lenders_q <= '0;
            tags_q <= '0;
            result_q <= '0;
            status_q <= '0;
            observed_empty_q <= 1'b0;
            fault_q <= 1'b0;
        end else begin
            if (unexpected || scope_lost)
                fault_q <= 1'b1;
            if (after_edge && did_detach)
                observed_empty_q <= 1'b1;
            case (state_q)
                UNBOOKED: if (prior_book) begin
                    scope_q <= actual_scope;
                    lenders_q <= actual_lenders;
                    tags_q <= prior_tags;
                    state_q <= NEED_COMMAND;
                end else if (!live)
                    state_q <= STOP;
                NEED_COMMAND: if (cmd_pay) begin
                    result_q <= cmd;
                    if (!cmd_exact || !current_safe) begin
                        status_q <= cmd_exact ? UNSAFE : BAD_COMMAND;
                        state_q <= HOLD;
                    end else
                        state_q <= OFFER;
                end else if (!live)
                    state_q <= STOP;
                OFFER: if (pair_apply)
                    state_q <= OBSERVE;
                else if (!live || !current_safe) begin
                    status_q <= UNSAFE;
                    state_q <= HOLD;
                end
                OBSERVE: if (ack_ready) begin
                    status_q <= APPLIED;
                    state_q <= HOLD;
                end else if (!live || !current_safe)
                    state_q <= STOP;
                HOLD: if (result_ready)
                    state_q <= INERT;
                INERT, STOP: ;
                default: begin
                    fault_q <= 1'b1;
                    state_q <= STOP;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset) cmd_pay |-> !prior_book);
    assert property (@(posedge clk) disable iff (reset)
        pair_apply |-> exact_held && old_owned && pair_ready && !ack_valid);
    assert property (@(posedge clk) disable iff (reset)
        ack_ready |-> exact_ack && did_detach && !pair_apply);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && !result_ready |=> result_valid && $stable({result_q, status_q}));
`endif
endmodule
