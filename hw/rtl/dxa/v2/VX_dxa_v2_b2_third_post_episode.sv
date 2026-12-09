// SPDX-License-Identifier: Apache-2.0

// Optional QID0 ownership transfer for the second warm metadata page.
// All observations come from the real P189 ledger / P190 lifecycle and the
// original split writer and POST owners. This block drives no lower AXI
// channel, cannot qualify the stock tail, and cannot retire an original job.
module VX_dxa_v2_b2_third_post_episode (
    input  wire clk,
    input  wire reset,
    input  wire independent_fault,

    input  wire first_post_host_allow,
    input  wire first_post_busy,
    input  wire warm_writer_idle,
    input  wire warm_writer_req_valid,
    input  wire warm_writer_taken,
    input  wire warm_writer_result_valid,

    input  wire third_activate_fire,
    input  wire [31:0] third_activate_from_epoch,
    input  wire [31:0] third_activate_to_epoch,
    input  wire page_active,
    input  wire [31:0] page_epoch,
    input  wire read_window_open,
    input  wire repeat_released,

    input  wire ledger_booked,
    input  wire [31:0] ledger_booked_epoch,
    input  wire [63:0] ledger_booked_base,
    input  wire [63:0] ledger_first_ticket,
    input  wire [63:0] ledger_last_ticket,
    input  wire ledger_drained_now,
    input  wire ledger_sealed_valid,
    input  wire [31:0] ledger_sealed_epoch,
    input  wire [63:0] ledger_sealed_end_ticket,
    input  wire [1:0] ledger_ingress_seen,
    input  wire [1:0][1:0] ledger_metadata_paid,
    input  wire [1:0] ledger_stage_seen,
    input  wire [1:0] ledger_ingest_paid,
    input  wire [1:0] ledger_host_paid,
    input  wire [1:0] ledger_retire_seen,

    input  wire [63:0] staged_tail,
    input  wire [63:0] qualified_tail,
    input  wire [63:0] retired_tail,
    input  wire [1:0] slot_live,
    input  wire dispatch_owed,
    input  wire raw_host_valid,

    input  wire [31:0] third_post_page_epoch,
    input  wire third_post_fire,
    input  wire third_post_rsp_valid,
    input  wire third_post_rsp_ready,
    input  wire [31:0] third_post_rsp_page_epoch,
    input  wire [3:0] third_post_rsp_status,
    input  wire [1:0] third_post_rsp_paid_mask,
    input  wire [1:0] third_post_rsp_lo_bresp,
    input  wire [1:0] third_post_rsp_hi_bresp,
    input  wire third_owner_host_allow,

    output wire third_route,
    output wire third_page_live,
    output wire third_post_admit,
    output wire third_host_allow,
    output wire [31:0] third_epoch,
    output wire protocol_fault
);
    localparam logic [63:0] WARM_BASE = 64'd128, WARM_FIRST = 64'd192,
        WARM_END = 64'd256, THIRD_FIRST = 64'd320, THIRD_END = 64'd384;
    localparam logic [3:0] OK = 4'd0, LO_B_ERROR = 4'd1, HI_B_ERROR = 4'd2,
        PROTOCOL = 4'd3, TRANSPORT = 4'd4;
    localparam logic [1:0] OKAY = 2'd0;

    typedef struct packed {
        logic [3:0] status;
        logic [1:0] mask, lo_bresp, hi_bresp;
    } report_t;

    logic prior_q, route_q;
    logic [31:0] prior_epoch_q, epoch_q;
    logic post_q, terminal_q, good_report_q, host_allow_q;
    logic held_q, protocol_q, fault_q;
    report_t held_report_q;

    function automatic bit known(input logic reduction);
        return (reduction === 1'b0) || (reduction === 1'b1);
    endfunction

    function automatic bit report_shape(input report_t report);
        if (!known(^{report.mask, report.lo_bresp, report.hi_bresp}))
            return 1'b0;
        case (report.status)
            OK: return (report.mask === 2'b11) && (report.lo_bresp === OKAY)
                && (report.hi_bresp === OKAY);
            LO_B_ERROR: return (report.mask === 2'b01) && (report.lo_bresp !== OKAY)
                && (report.hi_bresp === OKAY);
            HI_B_ERROR: return (report.mask === 2'b11) && (report.lo_bresp === OKAY)
                && (report.hi_bresp !== OKAY);
            PROTOCOL, TRANSPORT: begin
                case (report.mask)
                    2'b00: return (report.lo_bresp === OKAY) && (report.hi_bresp === OKAY);
                    2'b01: return (report.hi_bresp === OKAY);
                    2'b11: return (report.lo_bresp === OKAY);
                    default: return 1'b0;
                endcase
            end
            default: return 1'b0;
        endcase
    endfunction

    wire live = reset === 1'b0;
    wire safe = (independent_fault === 1'b0) && !protocol_q && !fault_q;
    wire quiet_head = (dispatch_owed === 1'b0) && (raw_host_valid === 1'b0);
    wire old_writer_done = (first_post_host_allow === 1'b1) && (first_post_busy === 1'b0)
        && (warm_writer_idle === 1'b1) && (warm_writer_req_valid === 1'b0)
        && (warm_writer_taken === 1'b0) && (warm_writer_result_valid === 1'b0);
    wire prior_boundary = old_writer_done && quiet_head && known(^page_epoch) && (page_epoch != 32'd0)
        && (ledger_booked === 1'b1) && (ledger_booked_epoch === page_epoch)
        && (ledger_booked_base === WARM_BASE) && (ledger_first_ticket === WARM_FIRST)
        && (ledger_last_ticket === WARM_END) && (ledger_host_paid === 2'b11)
        && (ledger_retire_seen === 2'b11) && (ledger_sealed_valid === 1'b1)
        && (ledger_sealed_epoch === page_epoch) && (ledger_sealed_end_ticket === WARM_END)
        && (staged_tail === WARM_END) && (qualified_tail === WARM_END)
        && (retired_tail === WARM_END) && (slot_live === 2'b00);

    // drained_now only qualifies register updates, never the new POST
    // admission or the original host READY.
    wire sample_prior = !prior_q && !route_q && safe && prior_boundary
        && (ledger_drained_now === 1'b1) && (page_active === 1'b1)
        && (read_window_open === 1'b1);
    wire activation_shape = !route_q && prior_q && prior_boundary && (read_window_open === 1'b1)
        && (ledger_drained_now === 1'b1)
        && (third_activate_from_epoch === prior_epoch_q) && (page_epoch === prior_epoch_q)
        && known(^third_activate_to_epoch) && (third_activate_to_epoch > prior_epoch_q);
    wire activate = (third_activate_fire === 1'b1) && activation_shape && safe;
    wire activation_bad = (third_activate_fire !== 1'b0)
        && ((third_activate_fire !== 1'b1) || !activation_shape);

    assign third_route = live && route_q;
    assign third_epoch = third_route ? epoch_q : '0;
    assign third_page_live = third_route && (repeat_released === 1'b1)
        && (page_active === 1'b1) && (page_epoch === epoch_q) && (read_window_open === 1'b1)
        && (ledger_booked === 1'b1) && (ledger_booked_epoch === epoch_q)
        && (ledger_booked_base === WARM_END) && (ledger_first_ticket === THIRD_FIRST)
        && (ledger_last_ticket === THIRD_END);

    wire slots_staged = (staged_tail === THIRD_END) && (retired_tail === WARM_END)
        && (slot_live === 2'b11);
    wire intake_paid = (ledger_ingress_seen === 2'b11) && (ledger_metadata_paid === {2'd2,2'd2})
        && (ledger_stage_seen === 2'b11) && (ledger_ingest_paid === 2'b11);

    // After accepted HI, 320 may launch while stock B or the upper POST
    // report is still held. Quiet-head / writer-idle are not lifetime checks.
    assign third_post_admit = live && safe && third_page_live && !post_q && slots_staged
        && (qualified_tail === WARM_END) && intake_paid && quiet_head
        && (warm_writer_idle === 1'b1) && (third_post_page_epoch === epoch_q)
        && (third_post_rsp_valid === 1'b0) && (third_owner_host_allow === 1'b0);
    wire post_take = (third_post_fire === 1'b1) && third_post_admit;
    wire post_bad = (third_post_fire !== 1'b0) && !post_take;

    // The parameterized P187 owner remains the sole authority for the
    // actual AW/W join and B payments. Observe its original response, never
    // acknowledge or reproduce it. Only a later earned owner grant counts.
    wire report_t reply = '{third_post_rsp_status, third_post_rsp_paid_mask,
                            third_post_rsp_lo_bresp, third_post_rsp_hi_bresp};
    wire reply_match = third_route && post_q && !terminal_q
        && (third_post_rsp_page_epoch === epoch_q) && report_shape(reply)
        && (!held_q || (reply === held_report_q));
    wire reply_valid = (third_post_rsp_valid === 1'b1);
    wire reply_take = reply_valid && reply_match && (third_post_rsp_ready === 1'b1);
    wire reply_bad = ((third_post_rsp_valid !== 1'b0)
                      && (!reply_valid || !reply_match || !known(third_post_rsp_ready)))
        || (held_q && !reply_valid);
    wire paid_qualification = slots_staged && (qualified_tail === THIRD_END);
    wire scope_lost = post_q && !host_allow_q && !third_page_live;
    wire qualification_bad = reply_take && (reply.status === OK) && !paid_qualification;
    wire owner_grant = (third_owner_host_allow === 1'b1) && good_report_q;
    wire grant_bad = (third_owner_host_allow !== 1'b0) && !owner_grant;
    wire protocol_now = activation_bad || post_bad || reply_bad || qualification_bad || grant_bad;
    wire grant_book = !host_allow_q && owner_grant && third_page_live && paid_qualification
        && safe && !protocol_now;

    // Historical permission is only for the two already-owned third-page
    // jobs. It cannot open a new page or revoke any prior generation's route.
    assign third_host_allow = live && host_allow_q;
    assign protocol_fault = live && protocol_q;

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            {prior_q, route_q, prior_epoch_q, epoch_q} <= '0;
            {post_q, terminal_q, good_report_q, host_allow_q} <= '0;
            {held_q, protocol_q, fault_q, held_report_q} <= '0;
        end else if (live) begin
            if (protocol_now) protocol_q <= 1'b1;
            if ((independent_fault !== 1'b0) || scope_lost) fault_q <= 1'b1;
            if (sample_prior) begin
                prior_q <= 1'b1;
                prior_epoch_q <= page_epoch;
            end
            if (activate && !protocol_now) begin
                route_q <= 1'b1;
                epoch_q <= third_activate_to_epoch;
            end
            if (post_take) post_q <= 1'b1;
            if (reply_take) begin
                terminal_q <= 1'b1;
                good_report_q <= (reply.status === OK) && paid_qualification;
                held_q <= 1'b0;
            end else if (reply_valid && reply_match && !held_q) begin
                held_q <= 1'b1;
                held_report_q <= reply;
            end
            if (grant_book) host_allow_q <= 1'b1;
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        $rose(third_route) |-> $past(activate && !protocol_now));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        third_route |=> third_route && $stable(third_epoch));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        third_post_admit |-> third_page_live && !post_q && !third_host_allow);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        $rose(third_host_allow) |-> $past(grant_book));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        third_host_allow |=> third_host_allow);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        protocol_fault |=> protocol_fault);
`endif
endmodule
