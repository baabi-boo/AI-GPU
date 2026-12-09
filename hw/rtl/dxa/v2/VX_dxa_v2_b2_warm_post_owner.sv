// SPDX-License-Identifier: Apache-2.0

// One trusted warm QID0 doorbell after the real paid P186 page activation.
// The binder owns exact warm ingest membership and exclusive control routing.
// Only the fixed split writer drives AW/W/B; this owner cannot change tail or
// retire any slot. A committed HI may qualify the queue before its B is paid.
module VX_dxa_v2_b2_warm_post_owner (
    input  wire clk,
    input  wire reset,
    input  wire independent_fault,

    input  wire page_active,
    input  wire [31:0] page_epoch,
    input  wire [63:0] staged_tail,
    input  wire [63:0] qualified_tail,
    input  wire [63:0] retired_tail,
    input  wire [1:0] slot_live,

    input  wire post_valid,
    output wire post_ready,
    input  wire [31:0] post_page_epoch,

    output wire writer_req_valid,
    input  wire writer_req_ready,
    output wire [2:0] writer_req_kind,
    input  wire writer_taken,
    input  wire [2:0] writer_taken_kind,
    input  wire writer_result_valid,
    output wire writer_result_ready,
    input  wire [2:0] writer_result_kind,
    input  wire [1:0] writer_result_bresp,

    output wire post_rsp_valid,
    input  wire post_rsp_ready,
    output wire [31:0] post_rsp_page_epoch,
    output wire [3:0] post_rsp_status,
    output wire [1:0] post_rsp_paid_mask,
    output wire [1:0] post_rsp_lo_bresp,
    output wire [1:0] post_rsp_hi_bresp,
    output wire warm_host_allow,
    output wire busy,
    output wire parked,
    output wire protocol_fault
);
    localparam logic [63:0] OLD_TAIL = 64'd128, WARM_TAIL = 64'd256;
    localparam logic [2:0] POST_LO = 3'd6, POST_HI = 3'd5;
    localparam logic [1:0] OKAY = 2'd0;
    localparam logic [3:0] OK = 4'd0, LO_B_ERROR = 4'd1, HI_B_ERROR = 4'd2,
        PROTOCOL = 4'd3, TRANSPORT = 4'd4;

    typedef enum logic [3:0] {
        IDLE, PREPARE, OFFER, WAIT_TAKEN, WAIT_B, CHECK, REPORT, DONE, PARK
    } state_t;
    state_t state_q;
    logic [31:0] epoch_q;
    logic high_q, hi_taken_q, host_allow_q;
    logic [1:0] paid_mask_q, lo_bresp_q, hi_bresp_q;
    logic [3:0] status_q;
    logic taken_refused_q, b_refused_q, protocol_q, transport_q;

    function automatic bit known(input logic v);
        return (v === 1'b0) || (v === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire report = state_q === REPORT;
    wire owns_post = (state_q === PREPARE) || (state_q === OFFER) || (state_q === WAIT_TAKEN)
        || (state_q === WAIT_B) || (state_q === CHECK) || report;
    wire [2:0] kind = high_q ? POST_HI : POST_LO;
    wire base_frontiers = (staged_tail === WARM_TAIL) && (retired_tail === OLD_TAIL)
        && (slot_live === 2'b11);
    wire old_qualified = qualified_tail === OLD_TAIL;
    wire warm_qualified = qualified_tail === WARM_TAIL;
    wire page_live = page_active === 1'b1;
    wire qual_ok = old_qualified || (hi_taken_q && warm_qualified);
    wire eligible_epoch = page_live && known(^post_page_epoch) && post_page_epoch != 32'd0
        && (post_page_epoch === page_epoch);

    // A booking alone opens neither a taken receipt nor a B. The split
    // writer's real registered AW/W join (taken) must precede its real B.
    // Once exposed, the lower offer is kept through a subsequent stop/fault.
    assign writer_req_valid = live && (state_q === OFFER);
    assign writer_req_kind = writer_req_valid ? kind : '0;
    wire req_take = writer_req_valid && (writer_req_ready === 1'b1);
    wire taken_owned = (state_q === WAIT_TAKEN) && (writer_taken_kind === kind);
    wire taken_bad = (writer_taken !== 1'b0) && ((writer_taken !== 1'b1) || !taken_owned);
    wire halves_paid = live && taken_owned && !taken_refused_q && (writer_taken === 1'b1);
    wire result_owned = (state_q === WAIT_B) && (writer_result_kind === kind)
        && known(^writer_result_bresp);
    assign writer_result_ready = live && result_owned && !b_refused_q;
    wire result_pay = writer_result_ready && (writer_result_valid === 1'b1);
    wire result_bad = (writer_result_valid !== 1'b0)
        && ((writer_result_valid !== 1'b1) || !result_owned);

    // A qualified 256 is legal only once actual HI halves are known paid;
    // it need not wait for the B. The checked receipt still needs the old
    // staged slots and the real new qualification after the HI B payment.
    wire bad_context = owns_post && (!base_frontiers || !qual_ok
        || (page_live && (page_epoch !== epoch_q)));
    wire missing_qualification = ((state_q === CHECK) || (report && (status_q === OK)))
        && !warm_qualified;
    wire protocol_now = taken_bad || result_bad || bad_context || missing_qualification;
    wire transport_now = (independent_fault !== 1'b0) || (owns_post && !page_live);
    wire protocol_active = protocol_q || protocol_now;
    wire fault_active = protocol_active || transport_q || transport_now;
    wire [3:0] local_failure = protocol_active ? PROTOCOL : TRANSPORT;

    assign post_ready = live && (state_q === IDLE) && eligible_epoch
        && base_frontiers && old_qualified && !fault_active;
    wire post_take = post_ready && (post_valid === 1'b1);

    assign post_rsp_valid = live && report;
    assign post_rsp_page_epoch = post_rsp_valid ? epoch_q : '0;
    assign post_rsp_status = post_rsp_valid ? status_q : '0;
    assign post_rsp_paid_mask = post_rsp_valid ? paid_mask_q : '0;
    assign post_rsp_lo_bresp = post_rsp_valid ? lo_bresp_q : '0;
    assign post_rsp_hi_bresp = post_rsp_valid ? hi_bresp_q : '0;
    wire report_pay = post_rsp_valid && (post_rsp_ready === 1'b1);
    wire allow_book = report_pay && (status_q === OK) && (paid_mask_q === 2'b11)
        && (lo_bresp_q === OKAY) && (hi_bresp_q === OKAY) && warm_qualified && !fault_active;
    // This is earned permission only for the already admitted warm pair's
    // exact original reports. It does not authorize a new job or prove slot
    // reuse. Later faults cannot retract an already earned reporting route.
    assign warm_host_allow = live && host_allow_q;
    assign busy = live && owns_post;
    assign parked = live && ((state_q === PARK) || fault_active || (report && (status_q !== OK)));
    assign protocol_fault = live && protocol_q;

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            state_q <= IDLE;
            {epoch_q, high_q, hi_taken_q, host_allow_q} <= '0;
            {paid_mask_q, lo_bresp_q, hi_bresp_q, status_q} <= '0;
            {taken_refused_q, b_refused_q, protocol_q, transport_q} <= '0;
        end else if (live) begin
            if (writer_taken === 1'b0) taken_refused_q <= 1'b0;
            else if (taken_bad) taken_refused_q <= 1'b1;
            if (writer_result_valid === 1'b0) b_refused_q <= 1'b0;
            else if (result_bad) b_refused_q <= 1'b1;
            if (protocol_now) protocol_q <= 1'b1;
            if (transport_now) transport_q <= 1'b1;

            case (state_q)
                IDLE: begin
                    if (fault_active) state_q <= PARK;
                    else if (post_take) begin
                        epoch_q <= post_page_epoch;
                        state_q <= PREPARE;
                    end
                end
                PREPARE: begin
                    if (fault_active) begin
                        status_q <= local_failure;
                        state_q <= REPORT;
                    end else state_q <= OFFER;
                end
                OFFER: if (req_take) state_q <= WAIT_TAKEN;
                WAIT_TAKEN: if (halves_paid) begin
                    if (high_q) hi_taken_q <= 1'b1;
                    state_q <= WAIT_B;
                end
                WAIT_B: if (result_pay) begin
                    if (high_q) hi_bresp_q <= writer_result_bresp;
                    else lo_bresp_q <= writer_result_bresp;
                    paid_mask_q[high_q] <= 1'b1;
                    if (fault_active) begin
                        status_q <= local_failure;
                        state_q <= REPORT;
                    end else if (writer_result_bresp !== OKAY) begin
                        status_q <= high_q ? HI_B_ERROR : LO_B_ERROR;
                        state_q <= REPORT;
                    end else if (high_q) state_q <= CHECK;
                    else begin
                        high_q <= 1'b1;
                        state_q <= PREPARE;
                    end
                end
                CHECK: begin
                    status_q <= fault_active ? local_failure : OK;
                    state_q <= REPORT;
                end
                REPORT: if (report_pay) begin
                    if (allow_book) begin
                        host_allow_q <= 1'b1;
                        state_q <= DONE;
                    end else state_q <= PARK;
                end
                DONE: if (fault_active) state_q <= PARK;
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
        post_take |-> !writer_req_valid && !post_rsp_valid && !warm_host_allow);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        $rose(writer_req_valid) |-> $past(state_q === PREPARE && !fault_active));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        writer_req_valid && !req_take |=> writer_req_valid && $stable(writer_req_kind));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        writer_req_valid && (writer_req_kind == POST_HI) |-> paid_mask_q == 2'b01
        && lo_bresp_q == OKAY);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        req_take || halves_paid |-> !result_pay);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        !(result_pay) |=> $stable({paid_mask_q,lo_bresp_q,hi_bresp_q}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        post_rsp_valid && !report_pay |=> post_rsp_valid
        && $stable({post_rsp_page_epoch,post_rsp_status,post_rsp_paid_mask,
                    post_rsp_lo_bresp,post_rsp_hi_bresp}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        $rose(warm_host_allow) |-> $past(allow_book));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        warm_host_allow |=> warm_host_allow);
`endif
endmodule
