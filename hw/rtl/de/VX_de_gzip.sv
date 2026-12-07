// SPDX-License-Identifier: Apache-2.0
//
// Opt-in gzip envelope subset (RFC 1952 sections 2.1 and 2.3.1, Appendix 8):
// https://www.rfc-editor.org/rfc/rfc1952.html
// One exact member, method 8, fixed 10-byte header with FLG=0. Even FTEXT
// is not supported; MTIME, XFL and OS are inert. No member concatenation.
// The unchanged RFC 1951 engine owns DEFLATE parsing and history.
//
// Output bytes and LAST are provisional. Only the accepted OK result
// validates the whole member; this streaming leaf does not buffer or undo
// consumer writes. CRC-32 is not authentication. The source provides exactly
// the declared bytes, or coordinates reset if it cannot finish the member.
module VX_de_gzip (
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
    output logic [2:0] rsp_status,
    output logic [2:0] rsp_raw_error
);
    localparam [2:0] OK = 3'd0, BAD_LENGTH = 3'd1, BAD_HEADER = 3'd2,
                     UNSUPPORTED_FLAGS = 3'd3, RAW_ERROR = 3'd4,
                     BAD_CRC32 = 3'd5, BAD_ISIZE = 3'd6, BAD_OUTPUT = 3'd7;
    // Fixed header, at least a two-byte empty fixed block, and CRC32/ISIZE.
    localparam [31:0] TRAILER_BYTES = 32'd8, MIN_FRAME_BYTES = 32'd20;
    localparam [31:0] CRC32_POLY = 32'hedb88320;
    typedef enum logic [2:0] {
        S_IDLE, S_HEADER, S_ISSUE, S_STREAM, S_DRAIN, S_RESPONSE
    } state_t;
    state_t state_q;

    logic [31:0] frame_left_q, expected_out_q;
    logic [3:0] header_index_q;
    logic header_bad_q, header_unsupported_q;
    logic [63:0] trailer_q;
    logic [31:0] crc_q;
    logic [32:0] accepted_out_q;
    logic bad_output_q;

    wire header_bad_after = header_bad_q
        || (header_index_q == 4'd0 && in_data != 8'h1f)
        || (header_index_q == 4'd1 && in_data != 8'h8b)
        || (header_index_q == 4'd2 && in_data != 8'd8)
        || (header_index_q == 4'd3 && (|in_data[7:5]));
    wire header_unsupported_after = header_unsupported_q
        || (header_index_q == 4'd3 && (|in_data[4:0]));

    wire body_phase = state_q == S_STREAM && frame_left_q > TRAILER_BYTES;
    wire trailer_phase = state_q == S_STREAM && frame_left_q != 0 && frame_left_q <= TRAILER_BYTES;
    wire raw_req_valid = !reset && state_q == S_ISSUE;
    wire raw_req_ready, raw_in_ready, raw_rsp_valid;
    wire [2:0] raw_rsp_error;
    // The minimum length is checked before entering the header. At issue,
    // frame_left only includes the raw body and trailer, so this cannot wrap.
    wire [31:0] raw_req_input_bytes = raw_req_valid ? frame_left_q - TRAILER_BYTES : 32'd0;
    wire raw_in_valid = !reset && body_phase && in_valid;
    // The trailer sink is independent of the raw response and output READY.
    assign req_ready = !reset && state_q == S_IDLE;
    assign in_ready = !reset && frame_left_q != 0
        && (state_q == S_HEADER || state_q == S_DRAIN || trailer_phase || (body_phase && raw_in_ready));
    wire raw_rsp_ready = !reset && state_q == S_STREAM && frame_left_q == 0;
    assign rsp_valid = !reset && state_q == S_RESPONSE;

    wire req_fire = req_valid && req_ready;
    wire raw_req_fire = raw_req_valid && raw_req_ready;
    wire raw_in_fire = raw_in_valid && raw_in_ready;
    wire in_fire = raw_in_fire || (!body_phase && in_valid && in_ready);
    wire trailer_fire = in_fire && trailer_phase;
    wire out_fire = out_valid && out_ready;
    wire raw_rsp_fire = raw_rsp_valid && raw_rsp_ready;

    function automatic logic [31:0] crc32_byte(input logic [31:0] prior, input logic [7:0] byte_data);
        logic [31:0] remainder;
        remainder = prior ^ {24'b0, byte_data};
        for (integer bit_index = 0; bit_index < 8; ++bit_index)
            remainder = (remainder >> 1) ^ (remainder[0] ? CRC32_POLY : 32'd0);
        return remainder;
    endfunction

    // The declared output fits in 32 bits. Use a wider accumulator so an
    // unexpected extra byte never wraps into an apparently valid ISIZE.
    wire [32:0] accepted_after = (&accepted_out_q) ? accepted_out_q : accepted_out_q + 33'd1;
    wire [32:0] exact_expected = {1'b0, expected_out_q};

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
            frame_left_q <= '0;
            expected_out_q <= '0;
            header_index_q <= '0;
            header_bad_q <= 1'b0;
            header_unsupported_q <= 1'b0;
            trailer_q <= '0;
            crc_q <= '1;
            accepted_out_q <= '0;
            bad_output_q <= 1'b0;
            rsp_status <= OK;
            rsp_raw_error <= OK;
        end else begin
            if (in_fire)
                frame_left_q <= frame_left_q - 32'd1;
            // Eight little-endian bytes: CRC32 first, ISIZE second.
            if (trailer_fire)
                trailer_q <= {in_data, trailer_q[63:8]};
            if (out_fire) begin
                crc_q <= crc32_byte(crc_q, out_data);
                accepted_out_q <= accepted_after;
                if (accepted_after > exact_expected || out_last != (accepted_after == exact_expected))
                    bad_output_q <= 1'b1;
            end

            case (state_q)
                S_IDLE: if (req_fire) begin
                    frame_left_q <= req_input_bytes;
                    expected_out_q <= req_output_bytes;
                    header_index_q <= '0;
                    header_bad_q <= 1'b0;
                    header_unsupported_q <= 1'b0;
                    trailer_q <= '0;
                    crc_q <= '1;
                    accepted_out_q <= '0;
                    bad_output_q <= 1'b0;
                    rsp_raw_error <= OK;
                    if (req_input_bytes < MIN_FRAME_BYTES) begin
                        rsp_status <= BAD_LENGTH;
                        state_q <= req_input_bytes == 0 ? S_RESPONSE : S_DRAIN;
                    end else begin
                        rsp_status <= OK;
                        state_q <= S_HEADER;
                    end
                end
                S_HEADER: if (in_fire) begin
                    header_bad_q <= header_bad_after;
                    header_unsupported_q <= header_unsupported_after;
                    if (header_index_q == 4'd9) begin
                        if (header_bad_after) begin
                            rsp_status <= BAD_HEADER;
                            state_q <= S_DRAIN;
                        end else if (header_unsupported_after) begin
                            rsp_status <= UNSUPPORTED_FLAGS;
                            state_q <= S_DRAIN;
                        end else begin
                            state_q <= S_ISSUE;
                        end
                    end else begin
                        header_index_q <= header_index_q + 1'b1;
                    end
                end
                S_ISSUE: if (raw_req_fire)
                    state_q <= S_STREAM;
                S_STREAM: if (raw_rsp_fire) begin
                    // The raw engine drains the full body after errors and
                    // returns only after all its emitted output was accepted.
                    // Prefer that actual error over any footer mismatch.
                    rsp_raw_error <= raw_rsp_error;
                    if (raw_rsp_error != OK)
                        rsp_status <= RAW_ERROR;
                    else if (bad_output_q || accepted_out_q != exact_expected)
                        rsp_status <= BAD_OUTPUT;
                    else if (trailer_q[31:0] != ~crc_q)
                        rsp_status <= BAD_CRC32;
                    else if (trailer_q[63:32] != accepted_out_q[31:0])
                        rsp_status <= BAD_ISIZE;
                    else
                        rsp_status <= OK;
                    state_q <= S_RESPONSE;
                end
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
        raw_req_valid |-> raw_req_input_bytes >= 2 && !header_bad_q && !header_unsupported_q);
    assert property (@(posedge clk) disable iff (reset)
        !(raw_in_fire && trailer_fire));
    assert property (@(posedge clk) disable iff (reset)
        raw_rsp_fire |-> frame_left_q == 0 && !out_valid);
    assert property (@(posedge clk) disable iff (reset)
        out_valid && !out_ready |=> out_valid
        && $stable({out_data, out_last, crc_q, accepted_out_q}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> frame_left_q == 0);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status == OK |-> rsp_raw_error == OK && !bad_output_q
        && accepted_out_q == exact_expected && trailer_q[31:0] == ~crc_q
        && trailer_q[63:32] == accepted_out_q[31:0]);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable({rsp_status, rsp_raw_error}));
`endif
endmodule
