// SPDX-License-Identifier: Apache-2.0

// Passive proof path for a stock full-write commit. The caller must wire
// the serializer's real intake/defer state, the crossbar's real paid lane
// mask, and the existing physical full-write telemetry. This module never
// drives READY, grants, data, addresses, or commit.
module VX_tmem_full_write_origin #(
    parameter integer BANKS=32,
    parameter integer LANES=8,
    parameter integer TOKEN_WIDTH=8,
    localparam integer BANK_WIDTH=$clog2(BANKS)
) (
    input wire clk,
    input wire reset,
    input wire serializer_busy,
    input wire [LANES-1:0] request_valid,
    input wire [LANES-1:0] request_ready,
    input wire request_owner_valid,
    input wire [TOKEN_WIDTH-1:0] request_owner_token,

    input wire [LANES-1:0] grant_valid,
    input wire [LANES-1:0] crossbar_lane_accepted,
    input wire [LANES-1:0][BANK_WIDTH-1:0] grant_bank,
    input wire [LANES-1:0][7:0] grant_byte_enable,
    input wire [BANKS-1:0] full_write_commit_valid,
    output wire [BANKS-1:0] commit_owner_valid,
    output wire [BANKS-1:0][TOKEN_WIDTH-1:0] commit_owner_token,
    output wire [BANKS-1:0] commit_owner_conflict
);
    wire [LANES-1:0] grant_owner_valid;
    wire [LANES-1:0][TOKEN_WIDTH-1:0] grant_owner_token;
    VX_tmem_write_origin_serializer #(.LANES(LANES), .TOKEN_WIDTH(TOKEN_WIDTH)) u_provenance (
        .clk, .reset, .serializer_busy, .request_valid, .request_ready,
        .request_owner_valid, .request_owner_token, .grant_valid,
        .grant_owner_valid, .grant_owner_token
    );
    VX_tmem_full_write_origin_reduce #(.BANKS(BANKS), .LANES(LANES), .TOKEN_WIDTH(TOKEN_WIDTH)) u_commit (
        .reset, .commit_valid(full_write_commit_valid), .lane_accepted(crossbar_lane_accepted),
        .lane_bank(grant_bank), .lane_byte_enable(grant_byte_enable),
        .lane_stock_owner(grant_owner_valid), .lane_owner_token(grant_owner_token),
        .owner_valid(commit_owner_valid), .owner_token(commit_owner_token),
        .owner_conflict(commit_owner_conflict)
    );
endmodule
