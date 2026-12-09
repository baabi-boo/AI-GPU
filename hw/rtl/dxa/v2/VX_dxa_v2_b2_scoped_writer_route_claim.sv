// SPDX-License-Identifier: Apache-2.0

// Initial physical handoff from the fixed third POST path to the shared scoped
// path. Later publications and rearm on that same path are separate owners.
module VX_dxa_v2_b2_scoped_writer_route_claim (
    input  wire clk,
    input  wire reset,
    input  wire independent_fault,
    input  wire [7:0] generation_count,

    // Retained record of an accepted original activation, not a raw offer.
    input  wire activate_report_valid,
    input  wire activate_report_activated,
    input  wire [31:0] activate_report_from_epoch,
    input  wire [31:0] activate_report_to_epoch,

    // Live allocator and ledger identity for the new scope. Historical
    // activation alone is insufficient when the new scope is no longer live.
    input  wire current_live,
    input  wire current_identity,
    input  wire [31:0] current_epoch,
    input  wire [63:0] current_base,

    input  wire previous_valid,
    input  wire [31:0] previous_epoch,
    input  wire [63:0] previous_last,
    input  wire seal_valid,
    input  wire [31:0] seal_epoch,
    input  wire [63:0] seal_end,
    input  wire [63:0] retired_tail,

    input  wire warm_route,
    input  wire third_route,
    input  wire third_host_allow,
    input  wire [31:0] third_epoch,
    input  wire writer_idle,
    // {booked writer busy, raw taken, raw typed B, AXI AWVALID, WVALID, BVALID}
    input  wire [5:0] writer_pending,
    // {fixed warm/third busy, fixed warm/third request VALID, raw host VALID,
    //  dispatch debt}; no dependency on the prospective scoped route or grant.
    input  wire [5:0] old_pending,

    output logic scoped_route,
    output wire claim_fire
);
    function automatic bit known_epoch(input logic [31:0] epoch);
        return ((^epoch) === 1'b0) || ((^epoch) === 1'b1);
    endfunction

    wire known_prior_end = ((^previous_last) === 1'b0) || ((^previous_last) === 1'b1);
    wire matching_activation = (activate_report_valid === 1'b1)
        && (activate_report_activated === 1'b1)
        && (activate_report_from_epoch === previous_epoch)
        && (activate_report_to_epoch === current_epoch);

    wire matching_predecessor = (previous_valid === 1'b1) && (seal_valid === 1'b1)
        && known_epoch(previous_epoch) && known_epoch(current_epoch)
        && ((|previous_epoch) === 1'b1) && (current_epoch > previous_epoch)
        && (seal_epoch === previous_epoch) && (third_epoch === previous_epoch)
        && known_prior_end && ((|previous_last) === 1'b1)
        && (seal_end === previous_last) && (retired_tail === previous_last)
        && (current_base === previous_last);

    // New protected intake may already have taken. Only old paths and the
    // real writer must be quiet; neither queue emptiness nor new POST grant
    // is required to select the scoped path.
    assign claim_fire = (reset === 1'b0) && (scoped_route === 1'b0)
        && (independent_fault === 1'b0) && (generation_count === 8'd4)
        && matching_activation && matching_predecessor
        && (current_live === 1'b1) && (current_identity === 1'b1)
        && (warm_route === 1'b1) && (third_route === 1'b1) && (third_host_allow === 1'b1)
        && (writer_idle === 1'b1) && (writer_pending === 6'b0) && (old_pending === 6'b0);

    always_ff @(posedge clk) begin
        if (reset === 1'b1)
            scoped_route <= 1'b0;
        else if (claim_fire)
            scoped_route <= 1'b1;
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        claim_fire |=> (scoped_route === 1'b1));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        (scoped_route === 1'b0) && !claim_fire |=> (scoped_route === 1'b0));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        (scoped_route === 1'b1) |=> (scoped_route === 1'b1) && !claim_fire);
`endif
endmodule
