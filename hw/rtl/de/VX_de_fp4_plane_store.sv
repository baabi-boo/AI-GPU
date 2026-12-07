// SPDX-License-Identifier: Apache-2.0
//
// Opt-in AF4S v1 weight load into private, separately placed MXFP4 planes.
// This is not a TCU/SoC integration or an extension of the legacy raw DE ABI.
// The caller may publish the staging planes only on a successful result.
module VX_de_fp4_plane_store #(
    parameter integer ADDR_BITS = 32,
    parameter integer MAX_BLOCKS = 1024
) (
    input  wire clk,
    input  wire reset,

    input  wire                 req_valid,
    output wire                 req_ready,
    input  wire [31:0]          req_input_bytes,
    input  wire [15:0]          req_blocks,
    input  wire [ADDR_BITS-1:0] req_weight_base,
    input  wire [ADDR_BITS-1:0] req_scale_base,

    input  wire       in_valid,
    output wire       in_ready,
    input  wire [7:0] in_data,

    // Separate, ordered staging sinks, each with one write in flight.
    // A completion attests to actual destination status, not just ingress.
    output wire                 weight_wr_valid,
    input  wire                 weight_wr_ready,
    output reg  [ADDR_BITS-1:0] weight_wr_addr,
    output reg  [127:0]         weight_wr_data,
    output wire [15:0]          weight_wr_index,
    output wire                 weight_wr_last,
    input  wire                 weight_cpl_valid,
    output wire                 weight_cpl_ready,
    input  wire                 weight_cpl_error,

    output wire                 scale_wr_valid,
    input  wire                 scale_wr_ready,
    output reg  [ADDR_BITS-1:0] scale_wr_addr,
    output reg  [7:0]           scale_wr_data,
    output wire [15:0]          scale_wr_index,
    output wire                 scale_wr_last,
    input  wire                 scale_cpl_valid,
    output wire                 scale_cpl_ready,
    input  wire                 scale_cpl_error,

    output wire        rsp_valid,
    input  wire        rsp_ready,
    output reg  [2:0] rsp_error,
    output wire [15:0] rsp_blocks,
    output wire [31:0] rsp_weight_bytes,
    output wire [31:0] rsp_scale_bytes
);
    localparam [2:0] OK = 0, STAGE_RANGE_ERROR = 4, STAGE_WRITE_ERROR = 5, STAGE_COUNT_ERROR = 6;
    // A 16-bit block count can require up to 2^20 - 16 weight bytes.
    // Keep a carry over both the largest count and the largest base.
    localparam integer BOUND_BITS = (ADDR_BITS > 20 ? ADDR_BITS : 20) + 1;
    localparam [BOUND_BITS-1:0] ADDRESS_LIMIT = BOUND_BITS'(1) << ADDR_BITS;
    wire [BOUND_BITS-1:0] weight_start = BOUND_BITS'(req_weight_base);
    wire [BOUND_BITS-1:0] scale_start = BOUND_BITS'(req_scale_base);
    wire [BOUND_BITS-1:0] weight_end = weight_start + (BOUND_BITS'(req_blocks) << 4);
    wire [BOUND_BITS-1:0] scale_end = scale_start + BOUND_BITS'(req_blocks);
    wire overlaps = weight_start < scale_end && scale_start < weight_end;
    wire valid_dest = req_weight_base[3:0] == 0 && weight_end <= ADDRESS_LIMIT
                   && scale_end <= ADDRESS_LIMIT && !overlaps;

    typedef enum logic [1:0] {IDLE, ACTIVE, RESPONSE} stage_t;
    stage_t stage;
    reg [ADDR_BITS-1:0] weight_base, scale_base;
    reg [15:0] frame_blocks, stored_blocks;
    reg [15:0] held_index;
    reg held_last, block_pending, weight_issued, scale_issued, weight_acked, scale_acked;
    reg decode_finished, write_failed;
    reg [2:0] decode_error;

    wire decoder_req_ready, decoder_in_ready;
    wire decoder_block_valid, decoder_block_ready, decoder_block_last;
    wire [15:0] decoder_block_index;
    wire [127:0] decoder_weights;
    wire [7:0] decoder_scale;
    wire decoder_rsp_valid, decoder_rsp_ready;
    wire [2:0] decoder_rsp_error;

    assign req_ready = !reset && stage == IDLE && decoder_req_ready;
    wire request_fire = req_valid && req_ready;
    assign in_ready = !reset && stage == ACTIVE && decoder_in_ready;
    assign decoder_block_ready = !reset && stage == ACTIVE && !block_pending && !decode_finished;
    assign decoder_rsp_ready = !reset && stage == ACTIVE && !decode_finished;
    wire take_block = decoder_block_valid && decoder_block_ready;
    wire take_decode_result = decoder_rsp_valid && decoder_rsp_ready;

    VX_de_fp4_sparse #(.MAX_BLOCKS(MAX_BLOCKS)) u_decoder (
        .clk, .reset, .req_valid(request_fire && valid_dest), .req_ready(decoder_req_ready),
        .req_input_bytes, .req_blocks, .in_valid, .in_ready(decoder_in_ready), .in_data,
        .block_valid(decoder_block_valid), .block_ready(decoder_block_ready),
        .block_weights(decoder_weights), .block_scale(decoder_scale),
        .block_index(decoder_block_index), .block_last(decoder_block_last),
        .rsp_valid(decoder_rsp_valid), .rsp_ready(decoder_rsp_ready), .rsp_error(decoder_rsp_error)
    );

    wire held_block = !reset && stage == ACTIVE && block_pending;
    assign weight_wr_valid = held_block && !weight_issued;
    assign scale_wr_valid = held_block && !scale_issued;
    assign weight_wr_index = held_index;
    assign scale_wr_index = held_index;
    assign weight_wr_last = weight_wr_valid && held_last;
    assign scale_wr_last = scale_wr_valid && held_last;
    wire weight_sent = weight_wr_valid && weight_wr_ready;
    wire scale_sent = scale_wr_valid && scale_wr_ready;
    // Also support the sink completing in its request-handshake cycle.
    assign weight_cpl_ready = held_block && !weight_acked && (weight_issued || weight_sent);
    assign scale_cpl_ready = held_block && !scale_acked && (scale_issued || scale_sent);
    wire weight_done = weight_cpl_valid && weight_cpl_ready;
    wire scale_done = scale_cpl_valid && scale_cpl_ready;
    wire pair_done = held_block && (weight_acked || weight_done) && (scale_acked || scale_done);
    wire write_error_now = (weight_done && weight_cpl_error) || (scale_done && scale_cpl_error);

    assign rsp_valid = !reset && stage == RESPONSE;
    wire publishable = rsp_valid && rsp_error == OK;
    assign rsp_blocks = publishable ? frame_blocks : 16'd0;
    assign rsp_weight_bytes = publishable ? (32'(frame_blocks) << 4) : 32'd0;
    assign rsp_scale_bytes = publishable ? 32'(frame_blocks) : 32'd0;

    always_ff @(posedge clk) begin
        if (reset) begin
            stage <= IDLE;
            weight_base <= '0;
            scale_base <= '0;
            frame_blocks <= '0;
            stored_blocks <= '0;
            block_pending <= 0;
            held_index <= '0;
            held_last <= 0;
            weight_issued <= 0;
            scale_issued <= 0;
            weight_acked <= 0;
            scale_acked <= 0;
            weight_wr_addr <= '0;
            scale_wr_addr <= '0;
            weight_wr_data <= '0;
            scale_wr_data <= '0;
            decode_finished <= 0;
            decode_error <= OK;
            write_failed <= 0;
            rsp_error <= OK;
        end else begin
            case (stage)
                IDLE: if (request_fire) begin
                    weight_base <= req_weight_base;
                    scale_base <= req_scale_base;
                    frame_blocks <= req_blocks;
                    stored_blocks <= 0;
                    decode_finished <= 0;
                    decode_error <= OK;
                    write_failed <= 0;
                    rsp_error <= valid_dest ? OK : STAGE_RANGE_ERROR;
                    stage <= valid_dest ? ACTIVE : RESPONSE;
                end
                ACTIVE: begin
                    if (take_block && !write_failed) begin
                        block_pending <= 1;
                        held_index <= decoder_block_index;
                        held_last <= decoder_block_last;
                        weight_issued <= 0;
                        scale_issued <= 0;
                        weight_acked <= 0;
                        scale_acked <= 0;
                        weight_wr_addr <= weight_base + (ADDR_BITS'(decoder_block_index) << 4);
                        scale_wr_addr <= scale_base + ADDR_BITS'(decoder_block_index);
                        weight_wr_data <= decoder_weights;
                        scale_wr_data <= decoder_scale;
                    end
                    if (weight_sent) weight_issued <= 1;
                    if (scale_sent) scale_issued <= 1;
                    if (weight_done) weight_acked <= 1;
                    if (scale_done) scale_acked <= 1;
                    if (write_error_now) write_failed <= 1;
                    if (pair_done) begin
                        block_pending <= 0;
                        if (!write_failed && !write_error_now) stored_blocks <= stored_blocks + 1'b1;
                    end
                    if (take_decode_result) begin
                        decode_finished <= 1;
                        decode_error <= decoder_rsp_error;
                    end
                    // An error does not revoke an offered write. Settle its
                    // pair and discard any later blocks, then report only
                    // after the decoder and both destinations are quiescent.
                    if (decode_finished && !block_pending) begin
                        if (decode_error != OK) rsp_error <= decode_error;
                        else if (write_failed) rsp_error <= STAGE_WRITE_ERROR;
                        else if (stored_blocks != frame_blocks) rsp_error <= STAGE_COUNT_ERROR;
                        else rsp_error <= OK;
                        stage <= RESPONSE;
                    end
                end
                RESPONSE: if (rsp_ready) stage <= IDLE;
                default: stage <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    initial assert (ADDR_BITS >= 5 && ADDR_BITS <= 64 && MAX_BLOCKS > 0 && MAX_BLOCKS <= 65535);
    assert property (@(posedge clk) disable iff (reset)
        weight_wr_valid && !weight_wr_ready |=> weight_wr_valid
        && $stable({weight_wr_addr, weight_wr_data, weight_wr_index, weight_wr_last}));
    assert property (@(posedge clk) disable iff (reset)
        scale_wr_valid && !scale_wr_ready |=> scale_wr_valid
        && $stable({scale_wr_addr, scale_wr_data, scale_wr_index, scale_wr_last}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid
        && $stable({rsp_error, rsp_blocks, rsp_weight_bytes, rsp_scale_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        take_block && !write_failed |-> decoder_block_index == stored_blocks);
    assert property (@(posedge clk) disable iff (reset)
        publishable |-> decode_finished && !block_pending && !write_failed && stored_blocks == frame_blocks);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> !req_ready && !in_ready && !weight_wr_valid && !scale_wr_valid
                              && !weight_cpl_ready && !scale_cpl_ready);
`endif
endmodule
