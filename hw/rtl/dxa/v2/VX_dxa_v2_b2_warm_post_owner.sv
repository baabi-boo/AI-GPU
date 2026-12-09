// SPDX-License-Identifier: Apache-2.0

// Fixed-kind compatibility for the original trusted warm and third routes.
// The scoped owner is the only POST state machine; this module translates
// the legacy kind interface without changing when any old debt is paid.
module VX_dxa_v2_b2_warm_post_owner #(
    parameter logic [63:0] OLD_TAIL  = 64'd128,
    parameter logic [63:0] WARM_TAIL = 64'd256,
    parameter logic [2:0]  POST_LO   = 3'd6
) (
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
    localparam logic [2:0] POST_HI = 3'd5;
    localparam bit LEGACY_GEOMETRY =
        ((OLD_TAIL === 64'd128) && (WARM_TAIL === 64'd256) && (POST_LO === 3'd6)) ||
        ((OLD_TAIL === 64'd256) && (WARM_TAIL === 64'd384) && (POST_LO === 3'd7));
    if (!LEGACY_GEOMETRY) begin : g_bad_episode
        initial $fatal(1, "unsupported protected POST geometry");
    end

    // A legacy kind does not carry an epoch. Echo the one booked by the
    // original upper acceptance, even if the live page subsequently drifts.
    logic [31:0] booked_epoch_q;
    always_ff @(posedge clk) begin
        if (reset === 1'b1)
            booked_epoch_q <= '0;
        else if (post_ready && (post_valid === 1'b1))
            booked_epoch_q <= post_page_epoch;
    end

    wire req_half_hi;
    wire taken_hi = writer_taken_kind === POST_HI;
    wire taken_pair = taken_hi || (writer_taken_kind === POST_LO);
    wire result_hi = writer_result_kind === POST_HI;
    wire result_pair = result_hi || (writer_result_kind === POST_LO);
    assign writer_req_kind = writer_req_valid ? (req_half_hi ? POST_HI : POST_LO) : '0;

    wire unused_scope_armed, unused_scope_fresh_allowed, unused_rearm_fire;
    wire [31:0] unused_writer_req_epoch, unused_granted_epoch;
    wire [63:0] unused_writer_req_base, unused_writer_req_first, unused_writer_req_last;
    wire [63:0] unused_post_rsp_base, unused_post_rsp_last;
    wire [63:0] unused_granted_base, unused_granted_first, unused_granted_last;

    // The legacy caller still owns checked intake and exclusive routing.
    // Preserve raw VALID, including a foreign kind, for the old debt checks.
    VX_dxa_v2_b2_scoped_post_owner owner (
        .clk, .reset, .independent_fault,
        .page_active, .page_epoch, .scope_checked(1'b1), .scope_live(1'b1), .lower_route_quiet(1'b1),
        .arm_required(1'b0), .rearm_eligible(1'b0), .scope_armed(unused_scope_armed),
        .scope_fresh_allowed(unused_scope_fresh_allowed), .rearm_fire(unused_rearm_fire),
        .scope_base(OLD_TAIL), .scope_first(OLD_TAIL + 64'd64), .scope_last(WARM_TAIL),
        .staged_tail, .qualified_tail, .retired_tail, .slot_live,
        .post_valid, .post_ready, .post_page_epoch, .post_expected_end(WARM_TAIL),
        .writer_req_valid, .writer_req_ready, .writer_req_half_hi(req_half_hi),
        .writer_req_epoch(unused_writer_req_epoch), .writer_req_base(unused_writer_req_base),
        .writer_req_first(unused_writer_req_first), .writer_req_last(unused_writer_req_last),
        .writer_taken, .writer_taken_pair(taken_pair), .writer_taken_half_hi(taken_hi),
        .writer_taken_epoch(booked_epoch_q), .writer_taken_last(WARM_TAIL),
        .writer_result_valid, .writer_result_ready, .writer_result_pair(result_pair),
        .writer_result_half_hi(result_hi), .writer_result_epoch(booked_epoch_q),
        .writer_result_last(WARM_TAIL), .writer_result_bresp,
        .post_rsp_valid, .post_rsp_ready, .post_rsp_page_epoch,
        .post_rsp_base(unused_post_rsp_base), .post_rsp_last(unused_post_rsp_last),
        .post_rsp_status, .post_rsp_paid_mask, .post_rsp_lo_bresp, .post_rsp_hi_bresp,
        .warm_host_allow, .granted_epoch(unused_granted_epoch), .granted_base(unused_granted_base),
        .granted_first(unused_granted_first), .granted_last(unused_granted_last),
        .busy, .parked, .protocol_fault
    );
endmodule
