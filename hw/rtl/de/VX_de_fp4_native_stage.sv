// SPDX-License-Identifier: Apache-2.0
//
// Opt-in AF4S HBM-source loader. Connect all three ports to separate
// clients of the same beat guard: 0 source, 1 weights, 2 scales. The
// endpoint produces private, canonical planes, not TCU metadata or an ISA.
module VX_de_fp4_native_stage #(
    parameter integer NATIVE_ADDR_BITS = 25,
    parameter integer NATIVE_DATA_BITS = 512,
    parameter integer CLIENT_TAG_BITS = 8,
    parameter integer MAX_BLOCKS = 1024,
    localparam integer BEAT_BYTES = NATIVE_DATA_BITS / 8,
    localparam integer BYTE_SHIFT = $clog2(BEAT_BYTES),
    localparam integer ADDR_BITS = NATIVE_ADDR_BITS + BYTE_SHIFT
) (
    input wire clk,
    input wire reset,

    input  wire                 cmd_valid,
    output wire                 cmd_ready,
    input  wire [ADDR_BITS-1:0] cmd_source_base,
    input  wire [31:0]          cmd_input_bytes,
    input  wire [15:0]          cmd_blocks,
    input  wire [ADDR_BITS-1:0] cmd_weight_base,
    input  wire [ADDR_BITS-1:0] cmd_scale_base,

    output wire        rsp_valid,
    input  wire        rsp_ready,
    output reg  [3:0]  rsp_error,
    output reg  [15:0] rsp_blocks,
    output reg  [31:0] rsp_weight_bytes,
    output reg  [31:0] rsp_scale_bytes,
    output wire        rsp_source_corrected,

    output wire [2:0]                 guard_req_valid,
    input  wire [2:0]                 guard_req_ready,
    output wire [1:0]                 guard_req_op [3],
    output wire [NATIVE_ADDR_BITS-1:0] guard_req_beat [3],
    output wire [CLIENT_TAG_BITS-1:0]  guard_req_tag [3],
    output wire [NATIVE_DATA_BITS-1:0] guard_req_data [3],
    output wire [BEAT_BYTES-1:0]       guard_req_strobe [3],
    input  wire [2:0]                 guard_rsp_valid,
    output wire [2:0]                 guard_rsp_ready,
    input  wire [1:0]                 guard_rsp_op [3],
    input  wire [CLIENT_TAG_BITS-1:0]  guard_rsp_tag [3],
    input  wire [NATIVE_DATA_BITS-1:0] guard_rsp_data [3],
    input  wire [2:0]                 guard_rsp_corrected,
    input  wire [2:0]                 guard_rsp_error
);
    localparam [1:0] GUARD_READ = 0, GUARD_WRITE = 1;
    localparam [3:0] OK = 0, BAD_DESCRIPTOR = 3, BAD_DESTINATION = 4, BAD_SOURCE = 7, SOURCE_ERROR = 8;
    localparam integer WIDE = (ADDR_BITS > 32 ? ADDR_BITS : 32) + 1;
    localparam [WIDE-1:0] APERTURE_END = WIDE'(1) << ADDR_BITS;
    wire [31:0] min_stream_bytes = 32'd8 + (32'(cmd_blocks) << 1);
    wire [31:0] max_stream_bytes = min_stream_bytes + (32'(cmd_blocks) << 4);
    wire [WIDE-1:0] source_first = WIDE'(cmd_source_base), source_end = source_first + WIDE'(cmd_input_bytes);
    wire [WIDE-1:0] weight_first = WIDE'(cmd_weight_base), weight_end = weight_first + (WIDE'(cmd_blocks) << 4);
    wire [WIDE-1:0] scale_first = WIDE'(cmd_scale_base), scale_end = scale_first + WIDE'(cmd_blocks);
    wire descriptor_ok = cmd_blocks != 0 && 32'(cmd_blocks) <= 32'(MAX_BLOCKS)
                      && cmd_input_bytes >= min_stream_bytes && cmd_input_bytes <= max_stream_bytes;
    wire destination_ok = cmd_weight_base[3:0] == 0 && weight_end <= APERTURE_END && scale_end <= APERTURE_END
                       && !(weight_first < scale_end && scale_first < weight_end);
    wire source_ok = source_end <= APERTURE_END && !(source_first < weight_end && weight_first < source_end)
                  && !(source_first < scale_end && scale_first < source_end);
    wire [3:0] preflight = !descriptor_ok ? BAD_DESCRIPTOR : !destination_ok ? BAD_DESTINATION
                         : !source_ok ? BAD_SOURCE : OK;

    typedef enum logic [1:0] {IDLE, RUN, ABORT, RESPONSE} state_t;
    state_t state;
    wire plane_req_ready, plane_input_ready, plane_rsp_valid, plane_rsp_ready;
    wire [2:0] plane_error;
    wire [15:0] plane_blocks;
    wire [31:0] plane_weight_bytes, plane_scale_bytes;
    wire feed_busy, feed_error, feed_valid;
    wire [7:0] feed_byte;
    wire [31:0] feed_remaining;
    wire byte_req_valid, byte_req_ready, byte_rsp_valid, byte_rsp_ready, byte_rsp_error, byte_rsp_corrected;
    wire [ADDR_BITS-1:0] byte_req_addr;
    wire [1:0] byte_req_size;
    wire [63:0] byte_rsp_data;
    wire [1:0] put_wr_valid, put_wr_ready, put_cpl_valid, put_cpl_ready, put_cpl_error, put_idle;
    wire [ADDR_BITS-1:0] weight_addr, scale_addr;
    wire [127:0] weight_data;
    wire [7:0] scale_data;
    wire [15:0] unused_weight_index, unused_scale_index;
    wire unused_weight_last, unused_scale_last;
    wire [1:0] unused_write_corrected = guard_rsp_corrected[2:1];
    wire [2*NATIVE_DATA_BITS-1:0] unused_write_reply_data = {guard_rsp_data[1], guard_rsp_data[2]};
    reg corrected_seen;

    assign cmd_ready = !reset && state == IDLE && plane_req_ready && !feed_busy && (&put_idle);
    wire command = cmd_valid && cmd_ready;
    wire launch = command && preflight == OK;
    wire stage_reset = reset || state == ABORT;
    assign plane_rsp_ready = !reset && state == RUN && !feed_error && !feed_busy;
    assign rsp_valid = !reset && state == RESPONSE;
    assign rsp_source_corrected = rsp_valid && rsp_error == OK && corrected_seen;

    VX_dxa_v2_de_feed #(.ADDR_WIDTH(ADDR_BITS)) u_feed (
        .clk, .reset, .start(launch), .stop(state == ABORT), .base_addr(cmd_source_base), .input_bytes(cmd_input_bytes),
        .active(feed_busy), .error(feed_error), .bytes_left(feed_remaining),
        .mem_req_valid(byte_req_valid), .mem_req_ready(byte_req_ready), .mem_req_addr(byte_req_addr),
        .mem_req_size(byte_req_size), .mem_rsp_valid(byte_rsp_valid), .mem_rsp_ready(byte_rsp_ready),
        .mem_rsp_data(byte_rsp_data), .mem_rsp_error(byte_rsp_error),
        .de_in_valid(feed_valid), .de_in_ready(plane_input_ready), .de_in_data(feed_byte)
    );

    assign guard_req_op[0] = GUARD_READ;
    assign guard_req_data[0] = '0;
    assign guard_req_strobe[0] = '0;
    VX_dxa_v2_hbm_read #(
        .ADDR_WIDTH(ADDR_BITS), .HBM_ADDR_WIDTH(NATIVE_ADDR_BITS),
        .HBM_DATA_BITS(NATIVE_DATA_BITS), .HBM_TAG_WIDTH(CLIENT_TAG_BITS)
    ) u_hbm_read (
        .clk, .reset, .dxa_req_valid(byte_req_valid), .dxa_req_ready(byte_req_ready), .dxa_req_addr(byte_req_addr),
        .dxa_req_size(byte_req_size), .dxa_rsp_valid(byte_rsp_valid), .dxa_rsp_ready(byte_rsp_ready),
        .dxa_rsp_data(byte_rsp_data), .dxa_rsp_corrected(byte_rsp_corrected), .dxa_rsp_error(byte_rsp_error),
        .hbm_req_valid(guard_req_valid[0]), .hbm_req_ready(guard_req_ready[0]),
        .hbm_req_addr(guard_req_beat[0]), .hbm_req_tag(guard_req_tag[0]),
        .hbm_rsp_valid(guard_rsp_valid[0]), .hbm_rsp_ready(guard_rsp_ready[0]),
        .hbm_rsp_write(guard_rsp_op[0] != GUARD_READ), .hbm_rsp_tag(guard_rsp_tag[0]),
        .hbm_rsp_data(guard_rsp_data[0]), .hbm_rsp_corrected(guard_rsp_corrected[0]), .hbm_rsp_error(guard_rsp_error[0])
    );

    VX_de_fp4_plane_store #(.ADDR_BITS(ADDR_BITS), .MAX_BLOCKS(MAX_BLOCKS)) u_stage (
        .clk, .reset(stage_reset), .req_valid(launch), .req_ready(plane_req_ready), .req_input_bytes(cmd_input_bytes),
        .req_blocks(cmd_blocks), .req_weight_base(cmd_weight_base), .req_scale_base(cmd_scale_base),
        .in_valid(feed_valid), .in_ready(plane_input_ready), .in_data(feed_byte),
        .weight_wr_valid(put_wr_valid[0]), .weight_wr_ready(put_wr_ready[0]), .weight_wr_addr(weight_addr),
        .weight_wr_data(weight_data), .weight_wr_index(unused_weight_index), .weight_wr_last(unused_weight_last),
        .weight_cpl_valid(put_cpl_valid[0]), .weight_cpl_ready(put_cpl_ready[0]), .weight_cpl_error(put_cpl_error[0]),
        .scale_wr_valid(put_wr_valid[1]), .scale_wr_ready(put_wr_ready[1]), .scale_wr_addr(scale_addr),
        .scale_wr_data(scale_data), .scale_wr_index(unused_scale_index), .scale_wr_last(unused_scale_last),
        .scale_cpl_valid(put_cpl_valid[1]), .scale_cpl_ready(put_cpl_ready[1]), .scale_cpl_error(put_cpl_error[1]),
        .rsp_valid(plane_rsp_valid), .rsp_ready(plane_rsp_ready), .rsp_error(plane_error),
        .rsp_blocks(plane_blocks), .rsp_weight_bytes(plane_weight_bytes), .rsp_scale_bytes(plane_scale_bytes)
    );

    for (genvar p = 0; p < 2; ++p) begin : g_put
        localparam integer PORT = p + 1;
        localparam integer PUT_BYTES = (p == 0 ? 16 : 1);
        localparam [BEAT_BYTES-1:0] MASK = {BEAT_BYTES{1'b1}} >> (BEAT_BYTES - PUT_BYTES);
        localparam [CLIENT_TAG_BITS-1:0] TAG = CLIENT_TAG_BITS'(PORT);
        typedef enum logic [1:0] {EMPTY, SEND, AWAIT, FINISHED} put_state_t;
        put_state_t put_state;
        wire [ADDR_BITS-1:0] addr = (p == 0 ? weight_addr : scale_addr);
        wire [127:0] data = (p == 0 ? weight_data : 128'(scale_data));
        reg [NATIVE_ADDR_BITS-1:0] beat;
        reg [NATIVE_DATA_BITS-1:0] payload;
        reg [BEAT_BYTES-1:0] mask;
        reg terminal_error, suspect;

        assign put_idle[p] = put_state == EMPTY;
        assign put_wr_ready[p] = !reset && state == RUN && !feed_error && put_idle[p];
        assign put_cpl_valid[p] = !reset && state == RUN && !feed_error && put_state == FINISHED;
        assign put_cpl_error[p] = terminal_error;
        assign guard_req_valid[PORT] = !reset && put_state == SEND;
        assign guard_req_op[PORT] = GUARD_WRITE;
        assign guard_req_beat[PORT] = beat;
        assign guard_req_tag[PORT] = TAG;
        assign guard_req_data[PORT] = payload;
        assign guard_req_strobe[PORT] = mask;
        assign guard_rsp_ready[PORT] = !reset && put_state == AWAIT;

        always_ff @(posedge clk) begin
            if (reset) begin
                put_state <= EMPTY;
                beat <= '0;
                payload <= '0;
                mask <= '0;
                terminal_error <= 0;
                suspect <= 0;
            end else begin
                case (put_state)
                    EMPTY: if (put_wr_valid[p] && put_wr_ready[p]) begin
                        beat <= NATIVE_ADDR_BITS'(addr >> BYTE_SHIFT);
                        payload <= NATIVE_DATA_BITS'(data) << {addr[BYTE_SHIFT-1:0], 3'b000};
                        mask <= MASK << addr[BYTE_SHIFT-1:0];
                        suspect <= 0;
                        put_state <= SEND;
                    end
                    SEND: if (guard_req_ready[PORT]) put_state <= AWAIT;
                    AWAIT: if (guard_rsp_valid[PORT]) begin
                        if (guard_rsp_tag[PORT] != TAG || guard_rsp_op[PORT] != GUARD_WRITE) begin
                            // A malformed echo does not settle a physical put.
                            suspect <= 1;
                        end else begin
                            terminal_error <= guard_rsp_error[PORT] || suspect;
                            put_state <= FINISHED;
                        end
                    end
                    FINISHED: if (state == ABORT || (put_cpl_valid[p] && put_cpl_ready[p])) put_state <= EMPTY;
                    default: put_state <= EMPTY;
                endcase
            end
        end

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            guard_req_valid[PORT] && !guard_req_ready[PORT] |=> guard_req_valid[PORT]
            && $stable({guard_req_op[PORT], guard_req_beat[PORT], guard_req_tag[PORT],
                        guard_req_data[PORT], guard_req_strobe[PORT]}));
        assert property (@(posedge clk) disable iff (reset)
            guard_req_valid[PORT] |-> $countones(guard_req_strobe[PORT]) == PUT_BYTES);
`endif
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            rsp_error <= OK;
            rsp_blocks <= 0;
            rsp_weight_bytes <= 0;
            rsp_scale_bytes <= 0;
            corrected_seen <= 0;
        end else begin
            case (state)
                IDLE: if (command) begin
                    rsp_error <= preflight;
                    rsp_blocks <= 0;
                    rsp_weight_bytes <= 0;
                    rsp_scale_bytes <= 0;
                    corrected_seen <= 0;
                    state <= launch ? RUN : RESPONSE;
                end
                RUN: begin
                    if (byte_rsp_valid && byte_rsp_ready && byte_rsp_corrected)
                        corrected_seen <= 1;
                    if (feed_error) begin
                        rsp_error <= SOURCE_ERROR;
                        state <= ABORT;
                    end else if (plane_rsp_valid && plane_rsp_ready) begin
                        rsp_error <= {1'b0, plane_error};
                        rsp_blocks <= plane_blocks;
                        rsp_weight_bytes <= plane_weight_bytes;
                        rsp_scale_bytes <= plane_scale_bytes;
                        state <= RESPONSE;
                    end
                end
                // The decoder may still need source bytes that cannot be
                // supplied. Reset just that stage while the independent put
                // machines hold/drain every already captured guard request.
                ABORT: if (!feed_busy && (&put_idle)) state <= RESPONSE;
                RESPONSE: if (rsp_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    initial assert (NATIVE_ADDR_BITS >= 1 && ADDR_BITS <= 64 && NATIVE_DATA_BITS >= 128
                    && NATIVE_DATA_BITS % 64 == 0 && (BEAT_BYTES & (BEAT_BYTES-1)) == 0
                    && CLIENT_TAG_BITS >= 2 && MAX_BLOCKS > 0 && MAX_BLOCKS <= 65535);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable({rsp_error, rsp_blocks, rsp_weight_bytes,
                                                        rsp_scale_bytes, rsp_source_corrected}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> !cmd_ready && (&put_idle) && !feed_busy && !(|guard_req_valid));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_error == OK |-> feed_remaining == 0 && rsp_blocks != 0);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_error != OK |-> {rsp_blocks, rsp_weight_bytes, rsp_scale_bytes} == 0);
`endif
endmodule
