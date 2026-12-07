// SPDX-License-Identifier: Apache-2.0
//
// Independent AF4S v1 decoder for project-native, losslessly encoded MXFP4
// weight blocks. It preserves every E2M1 nibble and opaque UE8M0 scale byte.
// It does not own a published VX_de_top selector and is not NVIDIA Bitcomp.
// See FP4_SPARSE_V1.md for the exact frame format and consumer contract.
module VX_de_fp4_sparse #(
    parameter integer MAX_BLOCKS = 1024
) (
    input  wire         clk,
    input  wire         reset,
    input  wire         req_valid,
    output wire         req_ready,
    input  wire [31:0]  req_input_bytes,
    input  wire [15:0]  req_blocks,

    input  wire         in_valid,
    output wire         in_ready,
    input  wire [7:0]   in_data,

    output wire         block_valid,
    input  wire         block_ready,
    output reg  [127:0] block_weights,
    output reg  [7:0]   block_scale,
    output reg  [15:0]  block_index,
    output wire         block_last,

    output wire         rsp_valid,
    input  wire         rsp_ready,
    output reg  [2:0]   rsp_error
);
    localparam [2:0] OK = 0, BAD_STREAM = 1, SIZE_MISMATCH = 2, BAD_DESCRIPTOR = 3;
    localparam [1:0] RAW = 0, SPARSE = 1, ZERO = 2;
    typedef enum logic [3:0] {
        IDLE, HEADER, MODE, SCALE, READ_RAW, READ_BITMAP, EXPAND, EMIT, DRAIN, RESPONSE
    } state_t;
    state_t state;

    reg [31:0] input_remaining;
    reg [15:0] blocks_expected;
    reg [2:0]  header_index;
    reg [7:0]  count_low;
    reg [1:0]  mode;
    reg [3:0]  raw_index;
    reg [1:0]  bitmap_index;
    reg [31:0] bitmap;
    reg [5:0]  literals_left;
    reg [4:0]  weight_index;
    reg [7:0]  pending_values;
    reg [1:0]  pending_nibbles;

    wire [31:0] requested_blocks = {16'b0, req_blocks};
    wire [31:0] min_size = 32'd8 + (requested_blocks << 1);
    wire [31:0] max_size = min_size + (requested_blocks << 4);
    wire descriptor_ok = req_blocks != 0 && requested_blocks <= 32'(MAX_BLOCKS) &&
                         req_input_bytes >= min_size && req_input_bytes <= max_size;

    function automatic [7:0] header_byte(input [2:0] pos);
        case (pos)
            0: header_byte = 8'h41;  // A
            1: header_byte = 8'h46;  // F
            2: header_byte = 8'h34;  // 4
            3: header_byte = 8'h53;  // S
            4: header_byte = 8'd1;   // format version
            default: header_byte = 8'd0; // reserved header flags
        endcase
    endfunction

    function automatic [3:0] popcount8(input [7:0] value);
        reg [3:0] count;
        begin
            count = 0;
            for (integer i = 0; i < 8; ++i)
                count = count + {3'b0, value[i]};
            popcount8 = count;
        end
    endfunction

    wire [5:0] updated_literal_count = literals_left + {2'b0, popcount8(in_data)};
    wire sparse_needs_byte = state == EXPAND && bitmap[weight_index] && pending_nibbles == 0;
    wire parse_needs_byte = state == HEADER || state == MODE || state == SCALE ||
                            state == READ_RAW || state == READ_BITMAP || sparse_needs_byte;
    wire input_fire = in_valid && in_ready;
    wire final_block = block_index + 16'd1 == blocks_expected;

    assign req_ready = !reset && state == IDLE;
    assign in_ready = !reset && input_remaining != 0 && (parse_needs_byte || state == DRAIN);
    assign block_valid = !reset && state == EMIT;
    assign block_last = block_valid && final_block;
    assign rsp_valid = !reset && state == RESPONSE;

    always_ff @(posedge clk) begin
        if (reset) begin
            state           <= IDLE;
            input_remaining <= 0;
            blocks_expected <= 0;
            header_index    <= 0;
            count_low       <= 0;
            mode            <= RAW;
            raw_index       <= 0;
            bitmap_index    <= 0;
            bitmap          <= 0;
            literals_left   <= 0;
            weight_index    <= 0;
            pending_values  <= 0;
            pending_nibbles <= 0;
            block_weights   <= 0;
            block_scale     <= 0;
            block_index     <= 0;
            rsp_error       <= OK;
        end else begin
            if (input_fire)
                input_remaining <= input_remaining - 1'b1;

            if (parse_needs_byte && input_remaining == 0) begin
                rsp_error <= BAD_STREAM;
                state <= DRAIN;
            end else begin
                case (state)
                    IDLE: if (req_valid && req_ready) begin
                        blocks_expected <= req_blocks;
                        input_remaining <= descriptor_ok ? req_input_bytes : 32'd0;
                        header_index <= 0;
                        block_index <= 0;
                        rsp_error <= descriptor_ok ? OK : BAD_DESCRIPTOR;
                        state <= descriptor_ok ? HEADER : RESPONSE;
                    end
                    HEADER: if (input_fire) begin
                        if (header_index < 6 && in_data != header_byte(header_index)) begin
                            rsp_error <= BAD_STREAM;
                            state <= DRAIN;
                        end else if (header_index == 7) begin
                            if ({in_data, count_low} != blocks_expected) begin
                                rsp_error <= SIZE_MISMATCH;
                                state <= DRAIN;
                            end else begin
                                state <= MODE;
                            end
                        end else begin
                            if (header_index == 6)
                                count_low <= in_data;
                            header_index <= header_index + 1'b1;
                        end
                    end
                    MODE: if (input_fire) begin
                        if (in_data > {6'd0, ZERO}) begin
                            rsp_error <= BAD_STREAM;
                            state <= DRAIN;
                        end else begin
                            mode <= in_data[1:0];
                            state <= SCALE;
                        end
                    end
                    SCALE: if (input_fire) begin
                        block_scale <= in_data;
                        block_weights <= 0;
                        case (mode)
                            RAW: begin
                                raw_index <= 0;
                                state <= READ_RAW;
                            end
                            SPARSE: begin
                                bitmap_index <= 0;
                                literals_left <= 0;
                                state <= READ_BITMAP;
                            end
                            default: state <= EMIT;
                        endcase
                    end
                    READ_RAW: if (input_fire) begin
                        block_weights[8*raw_index +: 8] <= in_data;
                        if (raw_index == 15)
                            state <= EMIT;
                        else
                            raw_index <= raw_index + 1'b1;
                    end
                    READ_BITMAP: if (input_fire) begin
                        bitmap[8*bitmap_index +: 8] <= in_data;
                        literals_left <= updated_literal_count;
                        if (bitmap_index == 3) begin
                            // A zero mask uses the dedicated zero mode. This
                            // maximum ensures a sparse record is smaller
                            // than its raw replacement even with byte padding.
                            if (updated_literal_count == 0 || updated_literal_count > 22) begin
                                rsp_error <= BAD_STREAM;
                                state <= DRAIN;
                            end else begin
                                weight_index <= 0;
                                pending_nibbles <= 0;
                                state <= EXPAND;
                            end
                        end else begin
                            bitmap_index <= bitmap_index + 1'b1;
                        end
                    end
                    EXPAND: begin
                        if (!bitmap[weight_index]) begin
                            if (weight_index == 31) state <= EMIT;
                            else weight_index <= weight_index + 1'b1;
                        end else if (pending_nibbles == 0) begin
                            if (input_fire) begin
                                // For the final odd nibble, unused high bits
                                // are padding, not another logical weight.
                                if (literals_left == 1 && in_data[7:4] != 0) begin
                                    rsp_error <= BAD_STREAM;
                                    state <= DRAIN;
                                end else begin
                                    pending_values <= in_data;
                                    pending_nibbles <= literals_left == 1 ? 2'd1 : 2'd2;
                                end
                            end
                        end else if (pending_values[3:0] == 0) begin
                            rsp_error <= BAD_STREAM;
                            state <= DRAIN;
                        end else begin
                            block_weights[4*weight_index +: 4] <= pending_values[3:0];
                            pending_values <= {4'b0, pending_values[7:4]};
                            pending_nibbles <= pending_nibbles - 1'b1;
                            literals_left <= literals_left - 1'b1;
                            if (weight_index == 31) state <= EMIT;
                            else weight_index <= weight_index + 1'b1;
                        end
                    end
                    EMIT: if (block_ready) begin
                        if (final_block) begin
                            if (input_remaining != 0) begin
                                rsp_error <= SIZE_MISMATCH;
                                state <= DRAIN;
                            end else begin
                                state <= RESPONSE;
                            end
                        end else begin
                            block_index <= block_index + 1'b1;
                            state <= MODE;
                        end
                    end
                    DRAIN: if (input_remaining == 0 || (input_fire && input_remaining == 1))
                        state <= RESPONSE;
                    RESPONSE: if (rsp_ready) state <= IDLE;
                    default: state <= IDLE;
                endcase
            end
        end
    end

`ifdef ASSERTIONS
    initial assert (MAX_BLOCKS > 0 && MAX_BLOCKS <= 65535)
        else $fatal(1, "AF4S MAX_BLOCKS must fit a nonzero frame count");
    assert property (@(posedge clk) disable iff (reset)
        block_valid && !block_ready |=> block_valid &&
        $stable({block_weights, block_scale, block_index, block_last}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable(rsp_error));
    assert property (@(posedge clk) disable iff (reset)
        state == EXPAND && bitmap[weight_index] |-> literals_left != 0);
    assert property (@(posedge clk) disable iff (reset)
        block_valid |-> block_index < blocks_expected && !in_ready && !rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> input_remaining == 0 && !req_ready && !in_ready);
`endif
endmodule
