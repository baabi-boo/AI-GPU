// SPDX-License-Identifier: Apache-2.0

// Prospective range ownership for one exclusive two-slot metadata aperture.
// The stock lifecycle still owns every revoke, seed, activation and reply.
// The existing ledger still certifies actual checked jobs and retirements.
module VX_dxa_v2_b2_generation_window_allocator #(
    parameter logic [63:0] META_BASE = 64'h8000,
    parameter logic [63:0] INITIAL_TICKET_BASE = 64'd0,
    parameter int unsigned MAX_GENERATIONS = 3
) (
    input  wire clk,
    input  wire reset,
    input  wire independent_fault,
    input  wire old_routes_quiet,
    input  wire page_active,
    input  wire read_window_open,
    input  wire [31:0] page_epoch,

    input  wire cold_activate_fire,
    input  wire cold_rsp_valid,
    input  wire cold_rsp_ready,
    input  wire [31:0] cold_rsp_epoch,
    input  wire [3:0] cold_rsp_status,
    input  wire [3:0] cold_rsp_paid_mask,
    input  wire cold_rsp_write_cfg_paid,
    input  wire cold_rsp_read_cfg_paid,

    input  wire ledger_booked,
    input  wire [31:0] ledger_booked_epoch,
    input  wire [63:0] ledger_booked_base,
    input  wire [63:0] ledger_first_ticket,
    input  wire [63:0] ledger_last_ticket,
    input  wire ledger_drained_now,
    input  wire ledger_sealed_valid,
    input  wire [31:0] ledger_sealed_epoch,
    input  wire [63:0] ledger_sealed_end_ticket,
    input  wire [1:0] ledger_host_paid,
    input  wire [1:0] ledger_retire_seen,

    input  wire [63:0] staged_tail,
    input  wire [63:0] qualified_tail,
    input  wire [63:0] retired_tail,
    input  wire [1:0] slot_live,
    input  wire dispatch_owed,
    input  wire queue_busy,

    input  wire request_valid,
    output wire request_ready,
    input  wire [31:0] request_from_epoch,
    input  wire [31:0] request_to_epoch,
    input  wire [63:0] request_prior_end,
    input  wire [63:0] request_meta_base,
    input  wire [63:0] request_meta_end,

    output wire rotate_valid,
    input  wire rotate_ready,
    output wire [31:0] rotate_from_epoch,
    output wire [31:0] rotate_to_epoch,

    input  wire rotate_rsp_valid,
    input  wire rotate_rsp_ready,
    input  wire [31:0] rotate_rsp_from_epoch,
    input  wire [31:0] rotate_rsp_to_epoch,
    input  wire [3:0] rotate_rsp_status,
    input  wire [3:0] rotate_rsp_paid_mask,
    input  wire rotate_rsp_revoke_paid,
    input  wire rotate_rsp_install_paid,
    input  wire rotate_activate_fire,

    output wire current_valid,
    output wire current_live,
    output wire [31:0] current_epoch,
    output wire [63:0] current_base,
    output wire [63:0] current_first,
    output wire [63:0] current_last,
    output wire [7:0] generation_count,

    output wire prospective_valid,
    output wire [31:0] prospective_from_epoch,
    output wire [31:0] prospective_to_epoch,
    output wire [63:0] prospective_base,
    output wire [63:0] prospective_first,
    output wire [63:0] prospective_last,

    output wire previous_valid,
    output wire [31:0] previous_epoch,
    output wire [63:0] previous_base,
    output wire [63:0] previous_last,

    output wire last_report_valid,
    output wire [31:0] last_report_from_epoch,
    output wire [31:0] last_report_to_epoch,
    output wire [3:0] last_report_status,
    output wire [3:0] last_report_paid_mask,
    output wire last_report_revoke_paid,
    output wire last_report_install_paid,
    output wire last_report_activated,

    input  wire [31:0] stage_query_epoch,
    input  wire [63:0] stage_query_ticket,
    output wire stage_query_allowed,
    output wire protocol_fault,
    output wire transport_fault
);
    localparam logic [64:0] META_END = {1'b0, META_BASE} + 65'd256;
    localparam logic [64:0] COLD_FIRST = {1'b0, INITIAL_TICKET_BASE} + 65'd64;
    localparam logic [64:0] COLD_LAST = {1'b0, INITIAL_TICKET_BASE} + 65'd128;
    localparam bit CONFIG_OK = (META_BASE[6:0] === 7'd0)
        && ((META_END <= 65'h8000_0000) === 1'b1)
        && (INITIAL_TICKET_BASE[6:0] === 7'd0)
        && (COLD_FIRST[64] === 1'b0) && (COLD_LAST[64] === 1'b0)
        && (MAX_GENERATIONS > 0) && (MAX_GENERATIONS <= 255);
    if (!CONFIG_OK) begin : g_invalid
        initial $fatal(1, "invalid bounded DXA generation window configuration");
    end

    typedef enum logic [2:0] { GENESIS, ACTIVE, OFFERED, OWED, PARK } state_t;
    typedef struct packed {
        logic [31:0] epoch;
        logic [63:0] base, first_ticket, last_ticket;
    } window_t;
    typedef struct packed {
        logic [3:0] status, mask;
        logic revoke_paid, install_paid;
    } report_t;

    state_t state_q;
    window_t current_q, offered_q;
    report_t held_q, last_q;
    logic [31:0] previous_epoch_q;
    logic [63:0] previous_base_q, previous_last_q;
    logic [7:0] count_q;
    logic drain_age_q, previous_q, last_seen_q, last_activated_q;
    logic [31:0] last_from_q, last_to_q;
    logic held_seen_q, declined_head_q, protocol_q, transport_q;

    function automatic bit known(input logic reduction);
        return (reduction === 1'b0) || (reduction === 1'b1);
    endfunction
    function automatic bit prefix(input logic [3:0] value);
        return (value === 4'h0) || (value === 4'h1) || (value === 4'h3)
            || (value === 4'h7) || (value === 4'hf);
    endfunction
    function automatic bit warm_report_shape(input report_t value);
        if (!prefix(value.mask) || !known(^{value.revoke_paid, value.install_paid}) ||
            (!value.revoke_paid && ((value.mask != 0) || value.install_paid)) ||
            (value.install_paid && (value.mask != 4'hf)))
            return 1'b0;
        case (value.status)
            4'd0: return value.revoke_paid && value.install_paid;
            4'd1, 4'd3, 4'd4: return value.revoke_paid && !value.install_paid && (value.mask != 4'hf);
            4'd5: return value.revoke_paid && !value.install_paid && (value.mask == 4'hf);
            4'd6, 4'd7: return 1'b1;
            default: return 1'b0;
        endcase
    endfunction

    wire live = CONFIG_OK && (reset === 1'b0);
    wire open_known = (read_window_open === 1'b1);
    wire safe = (independent_fault === 1'b0) && !protocol_q && !transport_q;
    wire active = (state_q === ACTIVE);
    wire genesis = (state_q === GENESIS);
    wire offer = (state_q === OFFERED);
    wire owe = (state_q === OWED);
    wire in_transition = offer || owe;
    wire empty_queue = (slot_live === 2'b00) && (dispatch_owed === 1'b0) && (queue_busy === 1'b0);
    // Original report VALID comes from registered lower state. An unowned
    // head must veto fresh intake on this edge, before a diagnostic sticks.
    wire original_reports_idle = (cold_rsp_valid === 1'b0) && (rotate_rsp_valid === 1'b0);
    wire current_identity = (page_epoch === current_q.epoch) && (ledger_booked === 1'b1)
        && (ledger_booked_epoch === current_q.epoch) && (ledger_booked_base === current_q.base)
        && (ledger_first_ticket === current_q.first_ticket) && (ledger_last_ticket === current_q.last_ticket);
    wire previous_boundary = current_identity && empty_queue && (staged_tail === current_q.last_ticket)
        && (qualified_tail === current_q.last_ticket) && (retired_tail === current_q.last_ticket)
        && (ledger_sealed_valid === 1'b1) && (ledger_sealed_epoch === current_q.epoch)
        && (ledger_sealed_end_ticket === current_q.last_ticket) && (ledger_host_paid === 2'b11)
        && (ledger_retire_seen === 2'b11) && (old_routes_quiet === 1'b1);

    assign current_valid = live && (count_q != 0);
    assign current_live = current_valid && active && safe && current_identity && original_reports_idle
        && (page_active === 1'b1) && open_known;
    assign current_epoch = current_valid ? current_q.epoch : '0;
    assign current_base = current_valid ? current_q.base : '0;
    assign current_first = current_valid ? current_q.first_ticket : '0;
    assign current_last = current_valid ? current_q.last_ticket : '0;
    assign generation_count = live ? count_q : '0;
    assign stage_query_allowed = current_live && (stage_query_epoch === current_q.epoch)
        && (((staged_tail === current_q.base) && (stage_query_ticket === current_q.first_ticket))
            || ((staged_tail === current_q.first_ticket) && (stage_query_ticket === current_q.last_ticket)));

    // This observe-only cold cut must be a paid original report and a
    // genuine lifecycle activation, never a raw OK or open-reader level.
    wire cold_visible = (cold_rsp_valid === 1'b1);
    wire cold_pay = cold_visible && (cold_rsp_ready === 1'b1);
    wire cold_identity = genesis && known(^cold_rsp_epoch) && (cold_rsp_epoch != 0)
        && known(^{cold_rsp_status, cold_rsp_write_cfg_paid, cold_rsp_read_cfg_paid})
        && (cold_rsp_status <= 4'd7) && prefix(cold_rsp_paid_mask)
        && (!cold_rsp_read_cfg_paid || (cold_rsp_write_cfg_paid && (cold_rsp_paid_mask === 4'hf)))
        && (cold_rsp_write_cfg_paid || (cold_rsp_paid_mask === 4'h0));
    wire cold_success = cold_pay && cold_identity && (cold_rsp_status === 4'd0)
        && (cold_rsp_paid_mask === 4'hf) && (cold_rsp_write_cfg_paid === 1'b1)
        && (cold_rsp_read_cfg_paid === 1'b1) && open_known && (ledger_booked === 1'b0)
        && empty_queue && (staged_tail === INITIAL_TICKET_BASE) && (qualified_tail === INITIAL_TICKET_BASE)
        && (retired_tail === INITIAL_TICKET_BASE);
    wire cold_take = (cold_activate_fire === 1'b1) && cold_success;
    wire cold_bad = ((cold_rsp_valid !== 1'b0) && (!cold_visible || !cold_identity || !known(cold_rsp_ready)))
        || ((cold_activate_fire !== 1'b0) && !cold_take);

    // These are end tickets, not media addresses. Reject the complete
    // pair if either addition carries, even when the first one still fits.
    wire [64:0] next_first = {1'b0,current_q.last_ticket} + 65'd64;
    wire [64:0] next_last = {1'b0,current_q.last_ticket} + 65'd128;
    wire candidate = (request_from_epoch === current_q.epoch) && known(^request_to_epoch)
        && (request_to_epoch > current_q.epoch) && (request_prior_end === current_q.last_ticket)
        && (current_q.last_ticket[6:0] === 7'd0) && !next_first[64] && !next_last[64]
        && (request_meta_base === META_BASE) && (request_meta_end === META_END[63:0]);

    // The original ledger's live drain can depend on actual accepted
    // ingress and retire. Use it only as a register qualifier. Independent
    // current raw old-debt/identity checks veto stale sampled authority.
    wire sample_drain = current_live && previous_boundary && (ledger_drained_now === 1'b1);
    wire reply_paths_idle = original_reports_idle && (rotate_activate_fire === 1'b0)
        && (cold_activate_fire === 1'b0);
    assign request_ready = current_live && drain_age_q && previous_boundary && candidate && reply_paths_idle
        && (count_q < 8'(MAX_GENERATIONS));
    wire book = request_ready && (request_valid === 1'b1);

    // After booking, the original rotate offer cannot be retracted,
    // including on a fault or when the lifecycle drops page_active.
    assign rotate_valid = live && offer;
    assign rotate_from_epoch = rotate_valid ? current_q.epoch : '0;
    assign rotate_to_epoch = rotate_valid ? offered_q.epoch : '0;
    wire rotate_take = rotate_valid && (rotate_ready === 1'b1);
    assign prospective_valid = live && in_transition;
    assign prospective_from_epoch = prospective_valid ? current_q.epoch : '0;
    assign prospective_to_epoch = prospective_valid ? offered_q.epoch : '0;
    assign prospective_base = prospective_valid ? offered_q.base : '0;
    assign prospective_first = prospective_valid ? offered_q.first_ticket : '0;
    assign prospective_last = prospective_valid ? offered_q.last_ticket : '0;
    assign previous_valid = live && previous_q;
    assign previous_epoch = previous_valid ? previous_epoch_q : '0;
    assign previous_base = previous_valid ? previous_base_q : '0;
    assign previous_last = previous_valid ? previous_last_q : '0;

    // Preserve the original paid record independently of local permission.
    // No READY is supplied here, and an early/foreign head cannot later be
    // credited merely by changing fields without a sampled low.
    wire report_t reply = '{rotate_rsp_status, rotate_rsp_paid_mask,
                            rotate_rsp_revoke_paid, rotate_rsp_install_paid};
    wire reply_visible = (rotate_rsp_valid === 1'b1);
    wire reply_match = owe && (rotate_rsp_from_epoch === current_q.epoch)
        && (rotate_rsp_to_epoch === offered_q.epoch) && warm_report_shape(reply)
        && (!held_seen_q || (reply === held_q));
    wire reply_good_head = reply_visible && reply_match && !declined_head_q && known(rotate_rsp_ready);
    wire reply_pay = reply_good_head && (rotate_rsp_ready === 1'b1);
    wire reply_bad = ((rotate_rsp_valid !== 1'b0) && !reply_good_head)
        || (held_seen_q && !reply_visible);
    wire activated = (rotate_activate_fire === 1'b1) && reply_pay
        && (reply.status === 4'd0) && open_known;
    wire activation_bad = (rotate_activate_fire !== 1'b0) && !activated;
    wire protocol_now = cold_bad || reply_bad || activation_bad ||
        (rotate_valid && !known(rotate_ready)) ||
        ((request_valid !== 1'b0) && (request_valid !== 1'b1));
    // The old-route witness covers only old AR/R, dispatch/host and
    // completion/control debt, never the new owned seed/config traffic.
    wire transport_now = (independent_fault !== 1'b0) || (in_transition && !previous_boundary)
        || (activated && (ledger_drained_now !== 1'b1));
    wire activate = activated && safe && !protocol_now && !transport_now;
    assign last_report_valid = live && last_seen_q;
    assign last_report_from_epoch = last_report_valid ? last_from_q : '0;
    assign last_report_to_epoch = last_report_valid ? last_to_q : '0;
    assign last_report_status = last_report_valid ? last_q.status : '0;
    assign last_report_paid_mask = last_report_valid ? last_q.mask : '0;
    assign last_report_revoke_paid = last_report_valid && last_q.revoke_paid;
    assign last_report_install_paid = last_report_valid && last_q.install_paid;
    // This records the original actually accepted stock activation pulse.
    // A later/local veto can still keep this allocator's current scope shut.
    assign last_report_activated = last_report_valid && last_activated_q;
    assign protocol_fault = live && protocol_q;
    assign transport_fault = live && transport_q;

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            state_q <= GENESIS;
            {current_q, offered_q, count_q, drain_age_q} <= '0;
            {previous_q, previous_epoch_q, previous_base_q, previous_last_q} <= '0;
            {last_seen_q, last_q, last_from_q, last_to_q, last_activated_q} <= '0;
            {held_q, held_seen_q, declined_head_q, protocol_q, transport_q} <= '0;
        end else if (live) begin
            drain_age_q <= sample_drain && !book;
            if (protocol_now) protocol_q <= 1'b1;
            if (transport_now) transport_q <= 1'b1;

            if (rotate_rsp_valid === 1'b0) begin
                held_seen_q <= 1'b0;
                declined_head_q <= 1'b0;
            end else if (reply_bad) declined_head_q <= 1'b1;
            else if (reply_pay) held_seen_q <= 1'b0;
            else if (reply_good_head && !held_seen_q) begin
                held_seen_q <= 1'b1;
                held_q <= reply;
            end

            // Faults close fresh scope but do not drop a booked offer or
            // stop observing the original actually paid owed result.
            case (state_q)
                GENESIS: if (cold_pay) begin
                    if (cold_take && safe && !protocol_now) begin
                        current_q <= '{cold_rsp_epoch, INITIAL_TICKET_BASE, COLD_FIRST[63:0], COLD_LAST[63:0]};
                        count_q <= 8'd1;
                        state_q <= ACTIVE;
                    end else state_q <= PARK;
                end
                ACTIVE: if (book) begin
                    offered_q <= '{request_to_epoch, current_q.last_ticket, next_first[63:0], next_last[63:0]};
                    previous_q <= 1'b1;
                    previous_epoch_q <= current_q.epoch;
                    previous_base_q <= current_q.base;
                    previous_last_q <= current_q.last_ticket;
                    state_q <= OFFERED;
                end
                OFFERED: if (rotate_take) state_q <= OWED;
                OWED: if (reply_pay) begin
                    last_seen_q <= 1'b1;
                    last_q <= reply;
                    last_from_q <= current_q.epoch;
                    last_to_q <= offered_q.epoch;
                    last_activated_q <= activated;
                    if (activate) begin
                        current_q <= offered_q;
                        count_q <= count_q + 8'd1;
                        state_q <= ACTIVE;
                    end else state_q <= PARK;
                end
                PARK: begin end
                default: begin
                    protocol_q <= 1'b1;
                    state_q <= PARK;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        book |-> !rotate_valid && !rotate_take && !reply_pay && previous_boundary && drain_age_q);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        rotate_valid && !rotate_take |=> rotate_valid && $stable({rotate_from_epoch,rotate_to_epoch}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        prospective_valid && !reply_pay |=> prospective_valid && $stable({
            prospective_from_epoch,prospective_to_epoch,prospective_base,prospective_first,prospective_last}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        !activate && !cold_take |=> $stable({current_valid,current_epoch,current_base,current_first,current_last,generation_count}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        activate |-> reply_pay && prospective_valid && !stage_query_allowed);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        !reply_pay |=> $stable({last_report_valid,last_report_from_epoch,last_report_to_epoch,
            last_report_status,last_report_paid_mask,last_report_revoke_paid,last_report_install_paid,last_report_activated}));
`endif
endmodule
