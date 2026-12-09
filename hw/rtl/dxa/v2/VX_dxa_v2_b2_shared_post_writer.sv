// SPDX-License-Identifier: Apache-2.0

// One shared warm QID0 AXI-Lite writer. Lanes 0 and 1 carry the fixed
// first-warm and third-generation words; lane 2 carries a scoped word.
// The caller owns route authorization and holds its selected request until
// book_fire. After booking, only the saved lane receives the old return.
module VX_dxa_v2_b2_shared_post_writer (
    input  wire clk,
    input  wire reset,
    input  wire [2:0] selected_lane,
    input  wire [2:0] req_valid,
    output wire [2:0] req_ready,
    input  wire [1:0][2:0] fixed_kind,
    input  wire req_half_hi,
    input  wire [31:0] req_scope_epoch,
    input  wire [63:0] req_scope_base, req_scope_first, req_scope_last,

    output wire [2:0] taken,
    output wire writer_taken,
    output wire [2:0] taken_kind,
    output wire taken_pair, taken_half_hi,
    output wire [31:0] taken_scope_epoch,
    output wire [63:0] taken_scope_last,

    output wire [2:0] result_valid,
    input  wire [2:0] result_ready,
    output wire writer_result_valid,
    output wire [2:0] result_kind,
    output wire result_pair, result_half_hi,
    output wire [31:0] result_scope_epoch,
    output wire [63:0] result_scope_last,
    output wire [1:0] result_bresp,

    output wire [2:0] debt_lane,
    output wire book_fire,
    output wire release_fire,
    output wire idle,
    output wire busy,
    output wire protocol_fault,
    VX_cp_axil_s_if.master axil
);
    wire request_allowed, writer_req_ready;
    wire lane_fault, writer_fault;
    // The debt owner admits only a known one-hot selector. Forward that
    // lane's VALID as-is so malformed offers still reach the writer.
    wire writer_req_valid = request_allowed
        ? (selected_lane[2] ? req_valid[2]
          : selected_lane[1] ? req_valid[1] : req_valid[0]) : 1'b0;
    wire [2:0] writer_req_kind = selected_lane[1] ? fixed_kind[1] : fixed_kind[0];
    assign req_ready = selected_lane & {3{request_allowed && writer_req_ready}};

    // The scalar echoes belong only to the lane marked by taken or
    // result_valid, never to a newly selected lane. No local policy may
    // consume the old B until that lane accepts its actual typed result.
    assign taken = debt_lane & {3{writer_taken}};
    assign result_valid = debt_lane & {3{writer_result_valid}};
    wire writer_result_ready = |(debt_lane & result_ready);

    VX_dxa_v2_b2_post_writer_debt_lane #(.LANES(3)) debt (
        .clk, .reset, .selected_lane,
        .writer_req_valid, .writer_req_ready, .writer_taken,
        .writer_result_valid, .writer_result_ready,
        .request_allowed, .debt_lane, .book_fire, .release_fire, .busy,
        .protocol_fault(lane_fault)
    );

    VX_dxa_v2_b2_scoped_transport_axil_writer #(
        .ENABLE_WARM_FIXED_KINDS(1'b1)
    ) writer (
        .clk, .reset,
        .req_valid(writer_req_valid), .req_ready(writer_req_ready),
        .req_kind(writer_req_kind), .req_pair(selected_lane[2]), .req_half_hi,
        .req_scope_epoch, .req_scope_base, .req_scope_first, .req_scope_last,
        .taken(writer_taken), .taken_kind, .taken_pair, .taken_half_hi,
        .taken_scope_epoch, .taken_scope_last,
        .result_valid(writer_result_valid), .result_ready(writer_result_ready),
        .result_kind, .result_pair, .result_half_hi, .result_scope_epoch,
        .result_scope_last, .result_bresp, .idle, .protocol_fault(writer_fault), .axil
    );

    assign protocol_fault = writer_fault || lane_fault;
endmodule
