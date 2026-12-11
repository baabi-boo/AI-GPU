// SPDX-License-Identifier: Apache-2.0

// Sideband for the stock arbiter write register. The payload arbiter remains
// the only producer of grants and the only source of client READY.
module VX_tmem_write_arbiter_origin #(
    parameter integer LANES = 8,
    parameter integer TOKEN_WIDTH = 13
) (
    input wire clk, reset,
    input wire write_slot_free,
    input wire [LANES-1:0] store_valid, store_ready,
    input wire store_identity_valid,
    input wire [TOKEN_WIDTH-1:0] store_identity,
    input wire [LANES-1:0] registered_write_valid,
    input wire registered_write_is_mma,
    output wire origin_valid,
    output wire [TOKEN_WIDTH-1:0] origin_token
);
    logic valid_q;
    logic [TOKEN_WIDTH-1:0] token_q;

    // One complete, known ST wavefront is captured on the same edge as the
    // stock register. Unknown or partially accepted requests cannot mint it.
    wire take_store = (write_slot_free === 1'b1)
        && ((^store_valid) !== 1'bx) && ((|store_valid) === 1'b1)
        && ((store_valid & ~store_ready) === {LANES{1'b0}})
        && (store_identity_valid === 1'b1) && ((^store_identity) !== 1'bx);

    always_ff @(posedge clk) begin
        if (reset !== 1'b0) begin
            valid_q <= 1'b0;
            token_q <= '0;
        end else if (write_slot_free !== 1'b0) begin
            valid_q <= take_store;
            token_q <= take_store ? store_identity : '0;
        end
    end

    assign origin_valid = (reset === 1'b0) && valid_q
        && (((|registered_write_valid) === 1'b1) && ((^registered_write_valid) !== 1'bx))
        && (registered_write_is_mma === 1'b0);
    assign origin_token = origin_valid ? token_q : '0;
endmodule
