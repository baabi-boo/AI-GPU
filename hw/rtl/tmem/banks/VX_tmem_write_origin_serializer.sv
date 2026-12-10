// SPDX-License-Identifier: Apache-2.0

// Passive metadata companion to the stock conflict serializer. All lanes
// in an incoming writer wavefront came from one registered arbiter grant.
// Preserve that identity while any deferred bank lane belongs to it; a
// newly offered but backpressured wavefront cannot relabel old writes.
module VX_tmem_write_origin_serializer #(
    parameter integer LANES=8,
    parameter integer TOKEN_WIDTH=8
) (
    input wire clk,
    input wire reset,
    input wire serializer_busy,
    input wire [LANES-1:0] request_valid,
    input wire [LANES-1:0] request_ready,
    input wire request_owner_valid,
    input wire [TOKEN_WIDTH-1:0] request_owner_token,
    input wire [LANES-1:0] grant_valid,
    output logic [LANES-1:0] grant_owner_valid,
    output logic [LANES-1:0][TOKEN_WIDTH-1:0] grant_owner_token
);
    logic stored_owner_q;
    logic [TOKEN_WIDTH-1:0] stored_token_q;
    wire live = reset === 1'b0;
    wire fresh = serializer_busy === 1'b0;
    wire deferred = serializer_busy === 1'b1;
    wire capture = live && fresh && (|request_valid === 1'b1)
        && ((request_valid & ~request_ready) === {LANES{1'b0}})
        && ((^request_valid) !== 1'bx);
    wire fresh_owner = (request_owner_valid === 1'b1)
        && ((^request_owner_token) !== 1'bx);
    wire active_owner = deferred ? stored_owner_q : (capture && fresh_owner);
    wire [TOKEN_WIDTH-1:0] active_token = deferred ? stored_token_q : request_owner_token;
    always_ff @(posedge clk) begin
        if (reset !== 1'b0) begin
            stored_owner_q <= 1'b0;
            stored_token_q <= '0;
        end else if (!deferred) begin
            // Only a known deferred wavefront can preserve provenance.
            // Stock intake can see a real lane amid ambiguous peers, or
            // enter its fresh procedural branch on an unknown busy signal.
            // Either ambiguity discards prior metadata rather than tagging
            // the new physical data with the previous writer's token.
            stored_owner_q <= capture && fresh_owner;
            stored_token_q <= capture && fresh_owner ? request_owner_token : '0;
        end
    end
    always_comb begin
        grant_owner_valid='0;
        grant_owner_token='0;
        if (live && active_owner) begin
            for (int lane=0; lane<LANES; ++lane) begin
                if (grant_valid[lane] === 1'b1) begin
                    grant_owner_valid[lane]=1'b1;
                    grant_owner_token[lane]=active_token;
                end
            end
        end
    end
`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        deferred |=> $stable({stored_owner_q,stored_token_q}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        !deferred && !(capture && fresh_owner) |=>
            stored_owner_q===1'b0 && stored_token_q==='0);
`endif
endmodule
