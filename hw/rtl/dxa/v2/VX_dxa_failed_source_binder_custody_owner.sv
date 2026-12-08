// SPDX-License-Identifier: Apache-2.0
//
// Authorize one transition of the actual old binder's custody class.
// No original lender, selector, group, execution or memory state is freed.
module VX_dxa_failed_source_binder_custody_owner (
    input wire clk,
    input wire reset,

    input wire prior_paid,
    input wire [31:0] prior_tag,
    input wire [31:0] prior_maintenance_tag,
    input wire prior_slot,
    input wire [31:0] prior_source_epoch,
    input wire [31:0] prior_group_epoch,
    input wire [31:0] prior_source_base,
    input wire [31:0] prior_source_end,
    input wire [1:0] prior_status,
    input wire [1:0] prior_before_prepared,
    input wire [1:0] prior_after_prepared,
    input wire [1:0] prior_failed_held,

    input wire scope_live,
    input wire scope_slot,
    input wire [31:0] scope_source_epoch,
    input wire [31:0] scope_group_epoch,
    input wire [31:0] scope_source_base,
    input wire [31:0] scope_source_end,
    input wire [1:0][31:0] scope_member_seq,
    input wire scope_current_safe,
    input wire hard_fault,

    input wire [1:0] lender_live,
    input wire [1:0][31:0] lender_epoch,
    input wire [1:0] lender_prepared,
    input wire [1:0] lender_loaned,
    input wire [1:0] lender_failed_held,
    input wire [1:0][1:0] lender_write_paid,
    input wire [1:0] lender_b_paid,
    input wire binder_active,
    input wire [31:0] binder_epoch,
    input wire binder_owned_failed,
    input wire binder_parked,
    input wire binder_failed_custody,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_tag,
    input wire [31:0] cmd_prior_tag,
    input wire [31:0] cmd_maintenance_tag,
    input wire cmd_slot,
    input wire [31:0] cmd_source_epoch,
    input wire [31:0] cmd_group_epoch,
    input wire [31:0] cmd_source_base,
    input wire [31:0] cmd_source_end,
    input wire [1:0][31:0] cmd_member_seq,

    input wire lower_ready,
    output wire lower_apply,
    output wire lower_slot,
    output wire [31:0] lower_source_epoch,
    output wire [31:0] lower_group_epoch,
    output wire [31:0] lower_source_base,
    output wire [31:0] lower_source_end,
    output wire [1:0][31:0] lower_member_seq,
    input wire ack_valid,
    output wire ack_ready,
    input wire ack_slot,
    input wire [31:0] ack_source_epoch,
    input wire [31:0] ack_group_epoch,
    input wire [31:0] ack_source_base,
    input wire [31:0] ack_source_end,
    input wire [1:0][31:0] ack_member_seq,
    input wire ack_before_parked,
    input wire ack_after_failed_custody,
    input wire [1:0] ack_status,

    output wire result_valid,
    input wire result_ready,
    output wire [31:0] result_tag,
    output wire [31:0] result_prior_tag,
    output wire [31:0] result_maintenance_tag,
    output wire result_slot,
    output wire [31:0] result_source_epoch,
    output wire [31:0] result_group_epoch,
    output wire [31:0] result_source_base,
    output wire [31:0] result_source_end,
    output wire [1:0][31:0] result_member_seq,
    output wire [1:0] result_status,
    output wire result_before_parked,
    output wire result_after_failed_custody,
    output wire fault,
    output wire busy,
    output wire stopped
);
    typedef struct packed {
        logic slot;
        logic [31:0] source_epoch;
        logic [31:0] group_epoch;
        logic [31:0] base;
        logic [31:0] limit;
        logic [1:0][31:0] member_seq;
    } source_t;
    typedef struct packed {
        logic [1:0] live;
        logic [1:0][31:0] epoch;
        logic [1:0] prepared;
        logic [1:0] loaned;
        logic [1:0] failed;
        logic [1:0][1:0] write_paid;
        logic [1:0] b_paid;
    } lender_t;
    typedef struct packed {
        logic [31:0] tag;
        logic [31:0] prior_tag;
        logic [31:0] maintenance_tag;
        source_t source;
    } command_t;
    typedef enum logic [2:0] {INERT, WAIT_CMD, WAIT_APPLY, WAIT_ACK, HOLD_RESULT, DONE, PARK} state_t;
    localparam logic [1:0] APPLIED = 2'd0, BAD_COMMAND = 2'd1, UNSAFE = 2'd2;
    localparam logic [32:0] LOW_HALF_END = 33'h08000_0000;

    state_t state_q;
    source_t owner_q;
    lender_t lender_q;
    command_t accepted_q;
    logic [31:0] prior_tag_q, maintenance_tag_q;
    logic [1:0] status_q;
    logic after_q, changed_q, fault_q;

    wire source_t now_scope = {scope_slot,scope_source_epoch,scope_group_epoch,
                                 scope_source_base,scope_source_end,scope_member_seq};
    // P125 reports the selected source and group, not both role sequences.
    // Those are taken only from the actual still-bound scope on payment.
    wire source_t prior_scope = {prior_slot,prior_source_epoch,prior_group_epoch,
                                   prior_source_base,prior_source_end,scope_member_seq};
    wire source_t ack_scope = {ack_slot,ack_source_epoch,ack_group_epoch,ack_source_base,ack_source_end,ack_member_seq};
    wire command_t cmd = {cmd_tag,cmd_prior_tag,cmd_maintenance_tag,cmd_slot,cmd_source_epoch,cmd_group_epoch,
                          cmd_source_base,cmd_source_end,cmd_member_seq};
    wire lender_t raw_lender = {lender_live,lender_epoch,lender_prepared,lender_loaned,lender_failed_held,
                                  lender_write_paid,lender_b_paid};
    wire [32:0] wide_end = {1'b0,scope_source_base} + 33'd128;
    wire window_ok = scope_source_base[6:0] == 0 && wide_end <= LOW_HALF_END
                  && scope_source_end == wide_end[31:0] && scope_source_epoch != 0 && scope_group_epoch != 0;
    wire [1:0] selected = scope_slot ? 2'b10 : 2'b01;
    wire old_binder = binder_parked && !binder_failed_custody;
    wire new_binder = !binder_parked && binder_failed_custody;
    wire good_prior = prior_paid && prior_status == APPLIED;
    wire can_book = state_q == INERT && scope_live && window_ok && prior_scope == now_scope
                 && binder_active && binder_epoch == scope_group_epoch && binder_owned_failed && old_binder
                 && lender_live[scope_slot] && lender_epoch[scope_slot] == scope_source_epoch
                 && !lender_loaned[scope_slot] && lender_failed_held[scope_slot]
                 && (&lender_write_paid[scope_slot]) && lender_b_paid[scope_slot]
                 && (|(prior_before_prepared & selected))
                 && prior_after_prepared == (prior_before_prepared & ~selected)
                 && prior_after_prepared == lender_prepared && prior_failed_held == lender_failed_held;
    wire retained = scope_live && now_scope == owner_q && raw_lender == lender_q
                 && binder_active && binder_epoch == owner_q.group_epoch && binder_owned_failed;
    wire pre = state_q == WAIT_CMD || state_q == WAIT_APPLY;
    wire post = state_q == WAIT_ACK;
    wire drift = (pre && (!retained || !old_binder))
              || (post && (!retained || (!new_binder && (changed_q || !old_binder))));
    wire ack_exact = post && retained && new_binder && ack_scope == owner_q
                  && ack_before_parked && ack_after_failed_custody && ack_status == APPLIED;
    wire error_now = (good_prior && !can_book) || (ack_valid && !ack_exact);
    wire prior_book = !reset && good_prior && can_book && !hard_fault && !error_now;
    wire alive = !reset && !fault_q && !hard_fault && !drift && !error_now;
    wire cmd_exact = cmd.source == owner_q && cmd.prior_tag == prior_tag_q
                  && cmd.maintenance_tag == maintenance_tag_q;
    assign cmd_ready = alive && state_q == WAIT_CMD;
    wire cmd_paid = cmd_valid && cmd_ready;
    assign lower_apply = alive && scope_current_safe && state_q == WAIT_APPLY && lower_ready;
    assign {lower_slot,lower_source_epoch,lower_group_epoch,lower_source_base,lower_source_end,
            lower_member_seq} = owner_q;
    assign ack_ready = alive && scope_current_safe && ack_valid && ack_exact;
    wire ack_paid = ack_valid && ack_ready;

    assign result_valid = !reset && state_q == HOLD_RESULT;
    assign {result_tag,result_prior_tag,result_maintenance_tag,result_slot,result_source_epoch,result_group_epoch,
            result_source_base,result_source_end,result_member_seq} = result_valid ? accepted_q : '0;
    assign result_status = result_valid ? status_q : '0;
    assign result_before_parked = result_valid;
    assign result_after_failed_custody = result_valid && after_q;
    assign fault = !reset && fault_q;
    assign busy = !reset && state_q != INERT && state_q != DONE && state_q != PARK;
    assign stopped = !reset && state_q == PARK;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= INERT;
            owner_q <= '0;
            lender_q <= '0;
            accepted_q <= '0;
            prior_tag_q <= '0;
            maintenance_tag_q <= '0;
            status_q <= '0;
            after_q <= 1'b0;
            changed_q <= 1'b0;
            fault_q <= 1'b0;
        end else begin
            if (error_now || drift)
                fault_q <= 1'b1;
            if (state_q == WAIT_ACK && new_binder)
                changed_q <= 1'b1;
            case (state_q)
                INERT: if (prior_book) begin
                    owner_q <= prior_scope;
                    lender_q <= raw_lender;
                    prior_tag_q <= prior_tag;
                    maintenance_tag_q <= prior_maintenance_tag;
                    state_q <= WAIT_CMD;
                end else if (error_now || hard_fault)
                    state_q <= PARK;
                WAIT_CMD: if (cmd_paid) begin
                    accepted_q <= cmd;
                    if (!cmd_exact || !scope_current_safe) begin
                        status_q <= cmd_exact ? UNSAFE : BAD_COMMAND;
                        state_q <= HOLD_RESULT;
                    end else
                        state_q <= WAIT_APPLY;
                end else if (!alive)
                    state_q <= PARK;
                WAIT_APPLY: if (lower_apply)
                    state_q <= WAIT_ACK;
                else if (!alive || !scope_current_safe) begin
                    status_q <= UNSAFE;
                    state_q <= HOLD_RESULT;
                end
                WAIT_ACK: if (ack_paid) begin
                    status_q <= APPLIED;
                    after_q <= 1'b1;
                    state_q <= HOLD_RESULT;
                end else if (!alive || !scope_current_safe)
                    state_q <= PARK;
                HOLD_RESULT: if (result_ready)
                    state_q <= DONE;
                DONE, PARK: ;
                default: begin
                    fault_q <= 1'b1;
                    state_q <= PARK;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        cmd_paid |-> !prior_book && state_q == WAIT_CMD);
    assert property (@(posedge clk) disable iff (reset)
        lower_apply |-> retained && old_binder && scope_current_safe && lower_ready && !ack_valid);
    assert property (@(posedge clk) disable iff (reset)
        ack_paid |-> new_binder && ack_exact && !lower_apply);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && result_status == APPLIED |-> result_after_failed_custody);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && !result_ready |=> result_valid && $stable({result_tag,result_prior_tag,result_maintenance_tag,
            result_slot,result_source_epoch,result_group_epoch,result_source_base,result_source_end,
            result_member_seq,result_status,result_before_parked,result_after_failed_custody}));
`endif
endmodule
