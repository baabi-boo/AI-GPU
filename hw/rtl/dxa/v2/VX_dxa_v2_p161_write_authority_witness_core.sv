// SPDX-License-Identifier: Apache-2.0

// Passive one-job observation of the existing P161 public authorization.
// This module cannot drive the P161 READY path or authorize a media access.
// It exports a qualified witness only while the original real grant is live.
module VX_dxa_v2_p161_write_authority_witness_core #(
    parameter integer HBM_ADDR_WIDTH = 25,
    parameter logic [7:0] P161_AUTH_TAG = 8'h9d,
    parameter bit ALLOW_VERIFIED_CLOSE = 1'b0
) (
    input  wire clk,
    input  wire reset,
    input  wire independent_fault,
    input  wire p161_auth_fire,
    input  wire [31:0] p161_auth_epoch,
    input  wire [63:0] p161_auth_base,
    input  wire [63:0] p161_auth_end,
    input  wire p161_auth_report_fire,
    input  wire [31:0] p161_auth_report_epoch,
    input  wire [7:0] p161_auth_report_tag,
    input  wire [1:0] p161_auth_report_status,
    input  wire p161_auth_report_cfg_paid,
    input  wire [1:0] p161_auth_report_cfg_status,
    input  wire p161_grant_live,
    output wire witnessed_grant_live,
    output wire [31:0] witnessed_grant_epoch,
    output wire [63:0] witnessed_grant_base,
    output wire [63:0] witnessed_grant_end,
    output wire protocol_fault,
    input  wire actual_close_cfg_pay,
    input  wire [31:0] actual_close_epoch,
    input  wire [63:0] actual_close_base, actual_close_end,
    output wire write_close_seen
);
    localparam logic [1:0] AUTH_OK = 2'd0, WINDOW_INSTALLED = 2'd0;
    localparam logic [64:0] APERTURE_END = 65'd1 << (HBM_ADDR_WIDTH + 6);
    if (HBM_ADDR_WIDTH < 1 || HBM_ADDR_WIDTH > 25) begin : g_invalid_hbm_aperture
        initial $fatal(1, "P161 witness supports only the exact nonwrapping stock beat geometry");
    end

    typedef enum logic [1:0] {IDLE, AWAIT_REPORT, QUALIFIED, DENIED} state_t;
    state_t state_q;
    logic [31:0] epoch_q;
    logic [63:0] base_q, end_q;
    logic good_geometry_q, seen_live_q, fault_q, close_seen_q;
    wire enabled = reset === 1'b0;
    wire command_fire = p161_auth_fire === 1'b1;
    wire report_fire = p161_auth_report_fire === 1'b1;
    wire scope_live = p161_grant_live === 1'b1;
    wire [64:0] widened_end = {1'b0,p161_auth_base} + 65'd64;
    // Reduction preserves rejection of any unknown bit in simulated pins
    // without a simulator-only system task in the production frontend.
    function automatic bit known(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction
    wire command_known = known(^{p161_auth_epoch,p161_auth_base,p161_auth_end});
    wire command_geometry = command_known && (p161_auth_base[5:0] === 6'd0)
        && (widened_end <= APERTURE_END) && (widened_end === {1'b0,p161_auth_end});
    wire report_for_booking = state_q == AWAIT_REPORT && !command_fire
        && (p161_auth_report_tag === P161_AUTH_TAG) && (p161_auth_report_epoch === epoch_q);
    wire report_clean = report_for_booking && good_geometry_q && (p161_auth_report_status === AUTH_OK)
        && (p161_auth_report_cfg_paid === 1'b1) && (p161_auth_report_cfg_status === WINDOW_INSTALLED);
    wire report_fault = report_fire && (!report_for_booking || !known(^p161_auth_report_status)
        || ((p161_auth_report_status === AUTH_OK) && !report_clean));
    wire early_live = scope_live && (state_q != QUALIFIED);
    // The optional input witnesses the exact paid stock cfg response.
    // An accepted command, pending VALID, or early loss is not close evidence.
    wire accepted_close = ALLOW_VERIFIED_CLOSE && (actual_close_cfg_pay === 1'b1)
        && state_q == QUALIFIED && seen_live_q && !close_seen_q
        && (actual_close_epoch === epoch_q)
        && (actual_close_base === base_q) && (actual_close_end === end_q);
    wire unexpected_close = ALLOW_VERIFIED_CLOSE && (actual_close_cfg_pay !== 1'b0)
        && !accepted_close;
    wire premature_drop = seen_live_q && !scope_live && !close_seen_q;
    wire reopened_after_close = close_seen_q && scope_live;
    wire fault_now = (independent_fault !== 1'b0) || !known(^{p161_auth_fire,p161_auth_report_fire,p161_grant_live})
        || (command_fire && (!command_known || state_q != IDLE)) || report_fault || early_live
        || premature_drop || unexpected_close || reopened_after_close;
    wire exposed = enabled && state_q == QUALIFIED && scope_live && !close_seen_q && !fault_q && !fault_now;

    assign witnessed_grant_live = exposed;
    assign witnessed_grant_epoch = exposed ? epoch_q : '0;
    assign witnessed_grant_base = exposed ? base_q : '0;
    assign witnessed_grant_end = exposed ? end_q : '0;
    assign protocol_fault = enabled && (fault_q || fault_now);
    assign write_close_seen = enabled && close_seen_q;

    always_ff @(posedge clk) begin
        if (!enabled) begin
            state_q <= IDLE;
            epoch_q <= '0;
            base_q <= '0;
            end_q <= '0;
            good_geometry_q <= 1'b0;
            seen_live_q <= 1'b0;
            fault_q <= 1'b0;
            close_seen_q <= 1'b0;
        end else begin
            if (accepted_close)
                close_seen_q <= 1'b1;
            if (fault_now)
                fault_q <= 1'b1;
            if (exposed)
                seen_live_q <= 1'b1;
            if (command_fire && state_q == IDLE && !fault_q && !fault_now) begin
                state_q <= AWAIT_REPORT;
                epoch_q <= p161_auth_epoch;
                base_q <= p161_auth_base;
                end_q <= p161_auth_end;
                good_geometry_q <= command_geometry;
            end else if (report_fire && state_q == AWAIT_REPORT) begin
                state_q <= (report_clean && !fault_q && !fault_now) ? QUALIFIED : DENIED;
            end
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (!enabled)
        witnessed_grant_live |-> (state_q == QUALIFIED) && scope_live
            && {1'b0,witnessed_grant_end} == ({1'b0,witnessed_grant_base} + 65'd64)
            && {1'b0,witnessed_grant_end} <= APERTURE_END);
    assert property (@(posedge clk) disable iff (!enabled)
        $rose(state_q == QUALIFIED) |-> $past(report_fire && report_clean && !fault_now && !fault_q));
    assert property (@(posedge clk) disable iff (!enabled)
        protocol_fault |-> !witnessed_grant_live);
    assert property (@(posedge clk) disable iff (!enabled)
        accepted_close |=> write_close_seen);
    assert property (@(posedge clk) disable iff (!enabled)
        write_close_seen |-> !witnessed_grant_live);
`endif
endmodule
