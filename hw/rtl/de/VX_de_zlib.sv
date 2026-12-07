// SPDX-License-Identifier: Apache-2.0
//
// Opt-in RFC 1950 zlib envelope for one exact, dictionary-free member with
// CINFO=7 (32 KiB). The unchanged raw DE engine owns RFC 1951 parsing and
// history. An output byte, including out_last, is provisional until OK.
module VX_de_zlib (
    input  wire        clk,
    input  wire        reset,

    input  wire        req_valid,
    output wire        req_ready,
    input  wire [31:0] req_input_bytes,
    input  wire [31:0] req_output_bytes,

    input  wire        in_valid,
    output wire        in_ready,
    input  wire [7:0]  in_data,

    output wire        out_valid,
    input  wire        out_ready,
    output wire [7:0]  out_data,
    output wire        out_last,

    output wire        rsp_valid,
    input  wire        rsp_ready,
    output reg  [2:0]  rsp_status,
    output reg  [2:0]  rsp_raw_error
);
    localparam [2:0] OK = 3'd0, BAD_LENGTH = 3'd1, BAD_HEADER = 3'd2,
                     UNSUPPORTED_HEADER = 3'd3, RAW_ERROR = 3'd4, BAD_ADLER = 3'd5;
    // Two header bytes, at least two raw bytes (an empty fixed block), then
    // four Adler-32 bytes. Only the declared member belongs to this job.
    localparam [31:0] TRAILER_BYTES = 32'd4, MIN_FRAME_BYTES = 32'd8;
    localparam [16:0] ADLER_MODULUS = 17'd65521;
    typedef enum logic [2:0] {
        S_IDLE, S_CMF, S_FLG, S_ISSUE, S_STREAM, S_DRAIN, S_RESPONSE
    } state_t;
    state_t state_q;
    reg [31:0] frame_left_q, expected_out_q;
    reg [7:0]  cmf_q;
    reg [31:0] trailer_q;
    reg [15:0] adler_s1_q, adler_s2_q;

    wire [15:0] header_be = {cmf_q, in_data};
    // 2^5 is 1 modulo 31, so the 16-bit header is divisible by 31
    // precisely when the sum of its base-32 digits (0..94) is.
    wire [6:0] header_sum = {2'b0, header_be[4:0]} + {2'b0, header_be[9:5]}
                          + {2'b0, header_be[14:10]} + {6'b0, header_be[15]};
    wire fcheck_ok = header_sum == 7'd0 || header_sum == 7'd31
                  || header_sum == 7'd62 || header_sum == 7'd93;
    wire header_ok = cmf_q[3:0] == 4'd8 && cmf_q[7:4] <= 4'd7 && fcheck_ok;
    // This fixed child cannot enforce a narrower runtime window, so an
    // otherwise valid smaller window is unsupported, not silently widened.
    wire header_supported = cmf_q[7:4] == 4'd7 && !in_data[5];

    wire body_phase = state_q == S_STREAM && frame_left_q > TRAILER_BYTES;
    wire trailer_phase = state_q == S_STREAM && frame_left_q <= TRAILER_BYTES;
    wire raw_req_valid = !reset && state_q == S_ISSUE;
    wire raw_req_ready, raw_in_ready, raw_rsp_valid;
    wire [2:0] raw_rsp_error;
    // The counter contains only the body and trailer when issuing the
    // child request. Entry requires the checked minimum frame length.
    wire [31:0] raw_req_input_bytes = raw_req_valid ? frame_left_q - TRAILER_BYTES : 32'd0;
    wire raw_in_valid = !reset && body_phase && in_valid;
    wire raw_rsp_ready = !reset && state_q == S_STREAM && frame_left_q == 0;

    assign req_ready = !reset && state_q == S_IDLE;
    assign in_ready = !reset && frame_left_q != 0
                   && (state_q == S_CMF || state_q == S_FLG || state_q == S_DRAIN
                    || trailer_phase || (body_phase && raw_in_ready));
    assign rsp_valid = !reset && state_q == S_RESPONSE;

    wire req_fire = req_valid && req_ready;
    wire in_fire = in_valid && in_ready;
    wire out_fire = out_valid && out_ready;
    wire raw_req_fire = raw_req_valid && raw_req_ready;
    wire raw_rsp_fire = raw_rsp_valid && raw_rsp_ready;

    function automatic [15:0] adler_reduce(input [16:0] sum);
        // Each add is strictly less than twice ADLER_MODULUS.
        adler_reduce = sum >= ADLER_MODULUS ? 16'(sum - ADLER_MODULUS) : 16'(sum);
    endfunction

    wire [15:0] next_adler_s1 = adler_reduce({1'b0, adler_s1_q} + {9'b0, out_data});
    wire [15:0] next_adler_s2 = adler_reduce({1'b0, adler_s2_q} + {1'b0, next_adler_s1});

    VX_de_top #(.HISTORY_BYTES(32768)) u_raw (
        .clk, .reset,
        .req_valid(raw_req_valid), .req_ready(raw_req_ready), .req_codec(2'd2),
        .req_input_bytes(raw_req_input_bytes), .req_output_bytes(expected_out_q),
        .in_valid(raw_in_valid), .in_ready(raw_in_ready), .in_data,
        .out_valid, .out_ready, .out_data, .out_last,
        .rsp_valid(raw_rsp_valid), .rsp_ready(raw_rsp_ready), .rsp_error(raw_rsp_error)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            frame_left_q <= 0;
            expected_out_q <= 0;
            cmf_q <= 0;
            trailer_q <= 0;
            adler_s1_q <= 16'd1;
            adler_s2_q <= 0;
            rsp_status <= OK;
            rsp_raw_error <= 0;
        end else begin
            if (in_fire) begin
                frame_left_q <= frame_left_q - 32'd1;
                if (trailer_phase)
                    trailer_q <= {trailer_q[23:0], in_data};
            end
            if (out_fire) begin
                adler_s1_q <= next_adler_s1;
                adler_s2_q <= next_adler_s2;
            end
            case (state_q)
                S_IDLE: if (req_fire) begin
                    frame_left_q <= req_input_bytes;
                    expected_out_q <= req_output_bytes;
                    trailer_q <= 0;
                    adler_s1_q <= 16'd1;
                    adler_s2_q <= 0;
                    rsp_raw_error <= 0;
                    if (req_input_bytes < MIN_FRAME_BYTES) begin
                        rsp_status <= BAD_LENGTH;
                        state_q <= req_input_bytes == 0 ? S_RESPONSE : S_DRAIN;
                    end else begin
                        rsp_status <= OK;
                        state_q <= S_CMF;
                    end
                end
                S_CMF: if (in_fire) begin
                    cmf_q <= in_data;
                    state_q <= S_FLG;
                end
                S_FLG: if (in_fire) begin
                    if (header_ok) begin
                        if (header_supported)
                            state_q <= S_ISSUE;
                        else begin
                            rsp_status <= UNSUPPORTED_HEADER;
                            state_q <= S_DRAIN;
                        end
                    end else begin
                        rsp_status <= BAD_HEADER;
                        state_q <= S_DRAIN;
                    end
                end
                S_ISSUE: if (raw_req_fire)
                    state_q <= S_STREAM;
                // The raw child drains its full declared body even on error.
                // Its result cannot retire until our trailer has also arrived.
                // It cannot have pending output on the response edge, so the
                // checksum comparison includes the final consumed byte.
                S_STREAM: if (raw_rsp_fire) begin
                    rsp_raw_error <= raw_rsp_error;
                    if (raw_rsp_error == OK) begin
                        if (trailer_q == {adler_s2_q, adler_s1_q})
                            rsp_status <= OK;
                        else
                            rsp_status <= BAD_ADLER;
                    end else begin
                        rsp_status <= RAW_ERROR;
                    end
                    state_q <= S_RESPONSE;
                end
                // Header/length rejection never opens the child. The caller
                // must still send remaining declared bytes, or reset both
                // ends together if it cannot complete the source transfer.
                S_DRAIN: if (in_fire && frame_left_q == 32'd1)
                    state_q <= S_RESPONSE;
                S_RESPONSE: if (rsp_ready)
                    state_q <= S_IDLE;
                default: state_q <= S_IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        raw_req_valid && !raw_req_ready |=> raw_req_valid
        && $stable({raw_req_input_bytes, expected_out_q}));
    assert property (@(posedge clk) disable iff (reset)
        raw_req_valid |-> frame_left_q >= 32'd6);
    assert property (@(posedge clk) disable iff (reset)
        raw_in_valid && raw_in_ready |-> in_fire && frame_left_q > TRAILER_BYTES);
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_DRAIN |-> !raw_req_valid && !raw_in_valid && !out_valid);
    assert property (@(posedge clk) disable iff (reset)
        raw_rsp_fire |-> frame_left_q == 0 && !out_valid);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> frame_left_q == 0 && !out_valid && !req_ready);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable({rsp_status, rsp_raw_error}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> ((rsp_status == RAW_ERROR) == (rsp_raw_error != 0)));
`endif
endmodule
