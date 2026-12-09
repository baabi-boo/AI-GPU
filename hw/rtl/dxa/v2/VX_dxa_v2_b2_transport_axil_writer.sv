// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Original fixed QID0 writer: only setup kinds 0-3 and cold POST kinds 4-5.
// Keep the raw request on the shared owner so invalid offers still park it.
module VX_dxa_v2_b2_transport_axil_writer (
    input wire clk,
    input wire reset,

    input wire req_valid,
    output wire req_ready,
    input wire [2:0] req_kind,

    output wire taken,
    output wire [2:0] taken_kind,
    output wire result_valid,
    input wire result_ready,
    output wire [2:0] result_kind,
    output wire [1:0] result_bresp,

    output wire idle,
    output wire protocol_fault,
    VX_cp_axil_s_if.master axil
);
    wire taken_pair, taken_half_hi, result_pair, result_half_hi;
    wire [31:0] taken_scope_epoch, result_scope_epoch;
    wire [63:0] taken_scope_last, result_scope_last;

    VX_dxa_v2_b2_scoped_transport_axil_writer #(
        .ENABLE_WARM_FIXED_KINDS(1'b0)
    ) writer (
        .clk, .reset,
        .req_valid, .req_ready, .req_kind,
        .req_pair(1'b0), .req_half_hi(1'b0),
        .req_scope_epoch(32'd0),
        .req_scope_base(64'd0), .req_scope_first(64'd0), .req_scope_last(64'd0),
        .taken, .taken_kind, .taken_pair, .taken_half_hi,
        .taken_scope_epoch, .taken_scope_last,
        .result_valid, .result_ready, .result_kind, .result_bresp,
        .result_pair, .result_half_hi, .result_scope_epoch, .result_scope_last,
        .idle, .protocol_fault, .axil
    );

    `UNUSED_VAR ({taken_pair, taken_half_hi, taken_scope_epoch, taken_scope_last,
                  result_pair, result_half_hi, result_scope_epoch, result_scope_last})
endmodule
