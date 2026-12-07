// SPDX-License-Identifier: Apache-2.0

// A descriptor for one raw independently compressed block, with separate
// transactional byte ingress and egress. Bytes emitted before completion are
// tentative: only an OK response commits the decoded block.
module VX_de_top #(
    parameter integer HISTORY_BYTES = 65536
) (
    input  wire        clk,
    input  wire        reset,
    input  wire        req_valid,
    output wire        req_ready,
    input  wire [1:0]  req_codec,
    input  wire [31:0] req_input_bytes,
    input  wire [31:0] req_output_bytes,
    input  wire        in_valid,
    output wire        in_ready,
    input  wire [7:0]  in_data,
    output wire        out_valid,
    input  wire        out_ready,
    output reg  [7:0]  out_data,
    output wire        out_last,
    output wire        rsp_valid,
    input  wire        rsp_ready,
    output reg  [2:0]  rsp_error
);
    localparam [1:0] CODEC_SNAPPY = 1, CODEC_DEFLATE = 2;
    localparam [2:0] OK = 0, SIZE = 2, DISTANCE = 3, UNSUPPORTED = 4;
    localparam integer ADDR_W = $clog2(HISTORY_BYTES);
    typedef enum logic [1:0] {S_IDLE, S_PARSE, S_DRAIN, S_RESPONSE} state_t;
    state_t state;

`ifndef SYNTHESIS
    initial begin
        if (HISTORY_BYTES < 2 || HISTORY_BYTES > 65536 ||
            (HISTORY_BYTES & (HISTORY_BYTES - 1)) != 0)
            $fatal(1, "VX_de_top: HISTORY_BYTES must be a power of two in [2, 65536]");
    end
`endif

    reg  [31:0] in_remaining, out_remaining, out_committed;
    reg  [31:0] copy_remaining;
    reg  [ADDR_W-1:0] wr_ptr, rd_ptr;
    reg  [7:0] history [0:HISTORY_BYTES-1];
    reg        data_pending;
    reg        use_deflate;
    wire       lz_in_ready, lz_op_valid, lz_copy, lz_done;
    wire [7:0] lz_literal;
    wire [31:0] lz_length, lz_distance;
    wire [2:0] lz_error;
    wire       df_in_ready, df_op_valid, df_copy, df_done;
    wire [7:0] df_literal;
    wire [31:0] df_length, df_distance;
    wire [2:0] df_error;
    wire       start = req_valid && req_ready;
    wire       parse_step = !reset && state == S_PARSE && !data_pending && copy_remaining == 0;
    wire       parse_in_ready;
    wire       op_valid, op_copy, parse_done;
    wire [7:0] op_literal;
    wire [31:0] op_length, op_distance;
    wire [2:0] parse_error;

    assign {parse_in_ready, op_valid, op_copy, parse_done, op_literal, op_length, op_distance, parse_error} =
        use_deflate
        ? {df_in_ready, df_op_valid, df_copy, df_done, df_literal, df_length, df_distance, df_error}
        : {lz_in_ready, lz_op_valid, lz_copy, lz_done, lz_literal, lz_length, lz_distance, lz_error};

    assign req_ready = !reset && state == S_IDLE;
    assign in_ready  = !reset && in_remaining != 0 &&
                       ((state == S_PARSE && parse_in_ready) || state == S_DRAIN);
    assign out_valid = !reset && data_pending;
    assign out_last  = out_valid && out_remaining == 1;
    assign rsp_valid = !reset && state == S_RESPONSE;

    wire in_fire = in_valid && in_ready;
    wire out_fire = out_valid && out_ready;
    wire copy_read = !reset && state == S_PARSE && !data_pending && copy_remaining != 0;
    wire op_fire = parse_step && op_valid;
    wire good_literal = op_fire && !op_copy && out_remaining != 0;
    wire copy_distance_valid = op_distance != 0 && op_distance <= 32'(HISTORY_BYTES)
                            && op_distance <= out_committed;

    VX_de_lz_parser u_lz (
        .clk, .reset, .start(start && req_codec <= CODEC_SNAPPY),
        .snappy(req_codec == CODEC_SNAPPY), .step(parse_step && !use_deflate),
        .input_remaining(in_remaining), .output_remaining(out_remaining),
        .in_valid(in_valid && in_remaining != 0), .in_ready(lz_in_ready), .in_data,
        .op_valid(lz_op_valid), .op_ready(parse_step), .op_copy(lz_copy), .op_literal(lz_literal),
        .op_length(lz_length), .op_distance(lz_distance), .done(lz_done), .error(lz_error)
    );

    VX_de_deflate_parser u_df (
        .clk, .reset, .start(start && req_codec == CODEC_DEFLATE),
        .step(parse_step && use_deflate),
        .input_remaining(in_remaining), .output_remaining(out_remaining),
        .in_valid(in_valid && in_remaining != 0), .in_ready(df_in_ready), .in_data,
        .op_valid(df_op_valid), .op_ready(parse_step), .op_copy(df_copy), .op_literal(df_literal),
        .op_length(df_length), .op_distance(df_distance), .done(df_done), .error(df_error)
    );

    // The output register doubles as the synchronous history read port.
    // Read and write never occur in the same cycle. History storage is not
    // reset: a validated distance can only address data committed by this job.
    always_ff @(posedge clk) begin
        if (out_fire)
            history[wr_ptr] <= out_data;
        if (copy_read)
            out_data <= history[rd_ptr];
        else if (good_literal)
            out_data <= op_literal;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state          <= S_IDLE;
            use_deflate    <= 0;
            in_remaining   <= 0;
            out_remaining  <= 0;
            out_committed  <= 0;
            rsp_error      <= OK;
            data_pending   <= 0;
            copy_remaining <= 0;
            rd_ptr         <= 0;
            wr_ptr         <= 0;
        end else begin
            if (in_fire)
                in_remaining <= in_remaining - 1;
            if (out_fire) begin
                out_remaining <= out_remaining - 1;
                out_committed <= out_committed + 1;
                wr_ptr        <= wr_ptr + 1;
                data_pending  <= 0;
            end

            case (state)
                S_IDLE: begin
                    if (start) begin
                        in_remaining   <= req_input_bytes;
                        out_remaining  <= req_output_bytes;
                        out_committed  <= 0;
                        wr_ptr         <= 0;
                        use_deflate    <= (req_codec == CODEC_DEFLATE);
                        rsp_error      <= (req_codec <= CODEC_DEFLATE) ? OK : UNSUPPORTED;
                        state          <= (req_codec <= CODEC_DEFLATE) ? S_PARSE : S_DRAIN;
                    end
                end
                S_PARSE: begin
                    if (copy_read) begin
                        rd_ptr         <= rd_ptr + 1;
                        copy_remaining <= copy_remaining - 1;
                        data_pending   <= 1;
                    end else if (op_fire) begin
                        if (op_copy && !copy_distance_valid) begin
                            rsp_error <= DISTANCE;
                            state <= S_DRAIN;
                        end else if ((op_copy && (op_length == 0 || op_length > out_remaining)) ||
                                     (!op_copy && out_remaining == 0)) begin
                            rsp_error <= SIZE;
                            state <= S_DRAIN;
                        end else if (op_copy) begin
                            rd_ptr <= wr_ptr - ADDR_W'(op_distance);
                            copy_remaining <= op_length;
                        end else begin
                            data_pending <= 1;
                        end
                    end else if (parse_step && parse_done) begin
                        if (parse_error != OK)
                            rsp_error <= parse_error;
                        else if (out_remaining != 0 || in_remaining != 0)
                            rsp_error <= SIZE;
                        state <= S_DRAIN;
                    end
                end
                S_DRAIN: begin
                    if (in_remaining == 0 || (in_fire && in_remaining == 1))
                        state <= S_RESPONSE;
                end
                S_RESPONSE: begin
                    if (rsp_ready)
                        state <= S_IDLE;
                end
                default: state <= S_IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    a_output_held: assert property (@(posedge clk) disable iff (reset)
        out_valid && !out_ready |=> out_valid && $stable({out_data, out_last}))
        else $error("DE output changed while stalled");
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable(rsp_error));
    assert property (@(posedge clk) disable iff (reset)
        out_valid |-> out_remaining != 0 && state == S_PARSE);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> in_remaining == 0 && !out_valid);
`endif
endmodule
