// SPDX-License-Identifier: Apache-2.0

// Raw LZ4 block and raw Snappy block parser. The container/DMA supplies the
// precise lengths. Each emitted operation is one literal or a bounded copy.
module VX_de_lz_parser (
    input  wire        clk,
    input  wire        reset,
    input  wire        start,
    input  wire        snappy,
    input  wire        step,
    input  wire [31:0] input_remaining,
    input  wire [31:0] output_remaining,
    input  wire        in_valid,
    output reg         in_ready,
    input  wire [7:0]  in_data,
    output reg         op_valid,
    input  wire        op_ready,
    output wire        op_copy,
    output wire [7:0]  op_literal,
    output wire [31:0] op_length,
    output wire [31:0] op_distance,
    output wire        done,
    output reg  [2:0]  error
);
    localparam [2:0] OK = 0, FORMAT = 1, SIZE = 2;
    typedef enum logic [4:0] {
        S_IDLE, S_DONE, S_LITERAL_BEGIN, S_LITERAL, S_COPY,
        L_TOKEN, L_LIT_EXT, L_LIT_END, L_OFF_LOW, L_OFF_HIGH, L_MATCH_EXT,
        N_SIZE, N_TAG, N_LIT_LENGTH, N_OFF
    } state_t;
    state_t state;

    reg is_snappy, matched;
    reg [31:0] length;
    reg [31:0] distance;
    reg [7:0]  lz4_match_base;
    reg [31:0] le_acc;
    reg [2:0]  bytes_left;
    reg [1:0]  le_index;
    reg [2:0]  var_index;

    wire in_fire = in_valid && in_ready;
    wire op_fire = op_valid && op_ready;
    wire [32:0] lz4_extend = {1'b0, length} + {25'b0, in_data};
    wire [31:0] le_value = le_acc | ({24'b0, in_data} << {le_index, 3'b0});
    wire [31:0] var_value = le_acc | ({25'b0, in_data[6:0]} << (7 * var_index));

    assign op_copy     = (state == S_COPY);
    assign op_literal  = in_data;
    assign op_length   = length;
    assign op_distance = distance;
    assign done        = (state == S_DONE);

    always_comb begin
        in_ready = 0;
        op_valid = 0;
        if (step) begin
            case (state)
                L_TOKEN, L_LIT_EXT, L_OFF_LOW, L_OFF_HIGH, L_MATCH_EXT,
                N_SIZE, N_TAG, N_LIT_LENGTH, N_OFF:
                    in_ready = input_remaining != 0;
                S_LITERAL: begin
                    in_ready = op_ready;
                    op_valid = in_valid;
                end
                // LZ4's last match must start at least 12 decoded bytes
                // before end-of-block. The exact decoded length is checked
                // again by the descriptor retirement logic.
                S_COPY: op_valid = is_snappy || output_remaining >= 12;
                default: begin end
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (reset || start) begin
            state          <= !start ? S_IDLE : (snappy ? N_SIZE : L_TOKEN);
            error          <= OK;
            is_snappy      <= snappy;
            matched        <= 0;
            length         <= 0;
            distance       <= 0;
            lz4_match_base <= 0;
            le_acc         <= 0;
            bytes_left     <= 0;
            le_index       <= 0;
            var_index      <= 0;
        end else if (step) begin
            if (state == S_LITERAL_BEGIN) begin
                if (length > input_remaining) begin
                    error <= FORMAT;
                    state <= S_DONE;
                end else if (length > output_remaining) begin
                    error <= SIZE;
                    state <= S_DONE;
                end else if (!is_snappy && matched && length == input_remaining && length < 5) begin
                    // The end-of-block sequence is literal-only, with at
                    // least five literals after any LZ4 match.
                    error <= FORMAT;
                    state <= S_DONE;
                end else if (length == 0) begin
                    state <= L_LIT_END;
                end else begin
                    state <= S_LITERAL;
                end
            end else if (state == S_LITERAL) begin
                if (op_fire) begin
                    length <= length - 1;
                    if (length == 1)
                        state <= is_snappy ? N_TAG : L_LIT_END;
                end
            end else if (state == L_LIT_END) begin
                state <= (input_remaining == 0) ? S_DONE : L_OFF_LOW;
            end else if (state == S_COPY) begin
                if (!is_snappy && output_remaining < 12) begin
                    error <= FORMAT;
                    state <= S_DONE;
                end else if (op_fire) begin
                    matched <= 1;
                    state <= is_snappy ? N_TAG : L_TOKEN;
                end
            end else if (state == N_TAG && input_remaining == 0) begin
                state <= S_DONE;
            end else if (state != S_IDLE && state != S_DONE && input_remaining == 0) begin
                error <= FORMAT;
                state <= S_DONE;
            end else if (in_fire) begin
                case (state)
                    L_TOKEN: begin
                        lz4_match_base <= {4'b0, in_data[3:0]} + 8'd4;
                        length <= {28'b0, in_data[7:4]};
                        state  <= (in_data[7:4] == 15) ? L_LIT_EXT : S_LITERAL_BEGIN;
                    end
                    L_LIT_EXT, L_MATCH_EXT: begin
                        if (lz4_extend[32]) begin
                            error <= SIZE;
                            state <= S_DONE;
                        end else begin
                            length <= lz4_extend[31:0];
                            if (in_data != 8'hff)
                                state <= (state == L_LIT_EXT) ? S_LITERAL_BEGIN : S_COPY;
                        end
                    end
                    L_OFF_LOW: begin
                        distance <= {24'b0, in_data};
                        state <= L_OFF_HIGH;
                    end
                    L_OFF_HIGH: begin
                        distance[15:8] <= in_data;
                        length <= {24'b0, lz4_match_base};
                        state <= (lz4_match_base == 19) ? L_MATCH_EXT : S_COPY;
                    end
                    N_SIZE: begin
                        // Five 7-bit groups can carry only a uint32. No
                        // continuation or high payload bits in group five.
                        if (var_index == 4 && (|in_data[7:4])) begin
                            error <= FORMAT;
                            state <= S_DONE;
                        end else if (!in_data[7]) begin
                            if (var_value != output_remaining) begin
                                error <= SIZE;
                                state <= S_DONE;
                            end else begin
                                state <= N_TAG;
                            end
                        end else begin
                            le_acc <= var_value;
                            var_index <= var_index + 1;
                        end
                    end
                    N_TAG: begin
                        le_acc <= 0;
                        le_index <= 0;
                        case (in_data[1:0])
                            2'd0: begin
                                if (in_data[7:2] < 60) begin
                                    length <= {26'b0, in_data[7:2]} + 1;
                                    state <= S_LITERAL_BEGIN;
                                end else begin
                                    bytes_left <= {1'b0, in_data[3:2]} + 1;
                                    state <= N_LIT_LENGTH;
                                end
                            end
                            2'd1: begin
                                length <= {29'b0, in_data[4:2]} + 4;
                                le_acc <= {21'b0, in_data[7:5], 8'b0};
                                bytes_left <= 1;
                                state <= N_OFF;
                            end
                            default: begin
                                length <= {26'b0, in_data[7:2]} + 1;
                                bytes_left <= (in_data[1:0] == 2'd2) ? 3'd2 : 3'd4;
                                state <= N_OFF;
                            end
                        endcase
                    end
                    N_LIT_LENGTH, N_OFF: begin
                        if (bytes_left == 1) begin
                            if (state == N_OFF) begin
                                distance <= le_value;
                                state <= S_COPY;
                            end else if (&le_value) begin
                                error <= SIZE;
                                state <= S_DONE;
                            end else begin
                                length <= le_value + 1;
                                state <= S_LITERAL_BEGIN;
                            end
                        end else begin
                            le_acc <= le_value;
                            le_index <= le_index + 1;
                            bytes_left <= bytes_left - 1;
                        end
                    end
                    default: begin end
                endcase
            end
        end
    end
endmodule
