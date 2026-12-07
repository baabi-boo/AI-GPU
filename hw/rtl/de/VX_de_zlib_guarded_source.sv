// SPDX-License-Identifier: Apache-2.0
//
// Opt-in guarded HBM source for the dictionary-free 32 KiB zlib envelope.
// One trusted physical window and one descriptor are owned through a held
// terminal. Output is provisional until OK; no writes or rollback are
// performed here. The sole source port belongs to the shared beat guard.
module VX_de_zlib_guarded_source #(
    parameter integer CLIENT_TAG_BITS = 8,
    parameter logic [CLIENT_TAG_BITS-1:0] READ_TAG = CLIENT_TAG_BITS'(8'hd0)
) (
    input  wire                       clk,
    input  wire                       reset,

    input  wire                       cmd_valid,
    output wire                       cmd_ready,
    input  wire [7:0]                 cmd_tag,
    input  wire [31:0]                cmd_source_base,
    input  wire [31:0]                cmd_source_window_base,
    input  wire [31:0]                cmd_source_window_end,
    input  wire [31:0]                cmd_input_bytes,
    input  wire [31:0]                cmd_output_bytes,

    output wire                       guard_req_valid,
    input  wire                       guard_req_ready,
    output wire [1:0]                 guard_req_op,
    output wire [24:0]                guard_req_beat,
    output wire [CLIENT_TAG_BITS-1:0] guard_req_tag,
    output wire [511:0]               guard_req_data,
    output wire [63:0]                guard_req_strobe,
    input  wire                       guard_rsp_valid,
    output wire                       guard_rsp_ready,
    input  wire [1:0]                 guard_rsp_op,
    input  wire [CLIENT_TAG_BITS-1:0] guard_rsp_tag,
    input  wire [511:0]               guard_rsp_data,
    input  wire                       guard_rsp_corrected,
    input  wire                       guard_rsp_error,

    output wire                       out_valid,
    input  wire                       out_ready,
    output wire [7:0]                 out_data,
    output wire                       out_last,

    output wire                       rsp_valid,
    input  wire                       rsp_ready,
    output reg  [7:0]                 rsp_tag,
    output reg  [2:0]                 rsp_status,
    output reg  [2:0]                 rsp_zlib_status,
    output reg  [2:0]                 rsp_raw_error,
    output reg  [31:0]                rsp_transferred_bytes,
    output wire                       rsp_source_corrected,
    output reg                        guard_protocol_fault
);
    localparam [1:0] GUARD_READ = 2'd0;
    localparam [2:0] OK = 3'd0, BAD_LENGTH = 3'd1, BAD_SPAN = 3'd2,
                     SOURCE_ERROR = 3'd3, SOURCE_PROTOCOL = 3'd4, DECODE_ERROR = 3'd5;
    typedef enum logic [2:0] {
        S_IDLE, S_ISSUE, S_ACTIVE, S_ABORT_WAIT, S_ABORT_RESET, S_RESPONSE
    } state_t;
    state_t state_q;

    reg [31:0] source_base_q, input_bytes_q, output_bytes_q;
    reg source_corrected_q, held_abort_output_r;
    reg read_pending_r, read_poison_r;

    // The trusted owner's entire physical read footprint must be permitted.
    // Whole-beat window bounds protect the full fetch even when the feeder
    // only exposes a few selected bytes near either end of the member.
    wire [32:0] source_end = {1'b0, cmd_source_base} + {1'b0, cmd_input_bytes};
    wire source_window_ok = cmd_source_window_base[5:0] == 0 && cmd_source_window_end[5:0] == 0
                         && cmd_source_window_base < cmd_source_window_end
                         && cmd_source_window_end <= 32'h8000_0000;
    wire source_span_ok = source_window_ok && cmd_source_base >= cmd_source_window_base
                       && source_end <= {1'b0, cmd_source_window_end};

    wire source_active = !reset && state_q == S_ACTIVE;
    wire private_reset = reset || state_q == S_ABORT_RESET;
    wire feed_active, feed_error, feed_valid;
    wire [31:0] feed_bytes_left;
    wire [7:0] feed_data;
    wire byte_req_valid, byte_req_ready, reader_req_ready;
    wire [31:0] byte_req_addr;
    wire [1:0] byte_req_size;
    wire byte_rsp_valid, byte_rsp_ready, byte_rsp_error, byte_rsp_corrected;
    wire [63:0] byte_rsp_data;
    wire hbm_req_valid, hbm_req_ready, hbm_rsp_valid, hbm_rsp_ready;

    // An accepted physical beat READ, not a valid offer, creates debt.
    // REQ_FIRST/REQ_NEXT in the byte reader cannot consume a reply on the
    // issue edge. Leave a correctly typed coincident echo at the sender
    // until the next cycle; guard request ready is independent of rsp ready.
    assign guard_req_valid = source_active && hbm_req_valid && !read_pending_r;
    assign hbm_req_ready = source_active && guard_req_ready && !read_pending_r;
    assign guard_req_op = GUARD_READ;
    assign guard_req_data = '0;
    assign guard_req_strobe = '0;
    wire guard_request_fire = guard_req_valid && guard_req_ready;
    wire reply_shape_ok = guard_rsp_op == GUARD_READ && guard_rsp_tag == READ_TAG;
    wire match_owed = read_pending_r && reply_shape_ok;
    wire hold_coincident_reply = guard_request_fire && reply_shape_ok;
    assign guard_rsp_ready = !reset && !hold_coincident_reply && (!match_owed || hbm_rsp_ready);
    assign hbm_rsp_valid = !reset && guard_rsp_valid && match_owed;
    wire guard_echo_fire = guard_rsp_valid && guard_rsp_ready;
    wire guard_response_fire = guard_echo_fire && match_owed;
    wire foreign_echo = guard_echo_fire && !match_owed;
    wire hbm_rsp_error = guard_rsp_error || read_poison_r;
    wire matched_source_failure = guard_response_fire && hbm_rsp_error;

    // An unowned echo is diagnostic only. A foreign echo during real
    // admission/debt poisons that read, but cannot provide bytes or clear it.
    // Coordinated reset must flush old guard replies; exact-tag replay and
    // retry/timeout recovery are outside this interface.
    always_ff @(posedge clk) begin
        if (reset) begin
            read_pending_r <= 0;
            read_poison_r <= 0;
            guard_protocol_fault <= 0;
        end else begin
            if (foreign_echo)
                guard_protocol_fault <= 1;
            if (guard_request_fire) begin
                read_pending_r <= 1;
                read_poison_r <= foreign_echo;
            end else if (guard_response_fire) begin
                read_pending_r <= 0;
                read_poison_r <= 0;
            end else if (read_pending_r && foreign_echo) begin
                read_poison_r <= 1;
            end
        end
    end

    assign byte_req_ready = source_active && reader_req_ready;
    wire byte_rsp_fire = byte_rsp_valid && byte_rsp_ready;
    // The byte error path also covers any local rejection by the fixed
    // byte reader. The earlier matched guard error fixes the output cut.
    wire source_failure = source_active && (matched_source_failure || (byte_rsp_fire && byte_rsp_error));

    wire zlib_req_valid = !reset && state_q == S_ISSUE;
    wire zlib_req_ready, zlib_in_ready, zlib_out_valid, zlib_out_last;
    wire [7:0] zlib_out_data;
    wire zlib_rsp_valid;
    wire [2:0] zlib_rsp_status, zlib_raw_error;
    wire source_idle = !feed_active && !read_pending_r && reader_req_ready;
    wire zlib_rsp_ready = source_active && !source_failure && source_idle && feed_bytes_left == 0;
    wire zlib_rsp_fire = zlib_rsp_valid && zlib_rsp_ready;
    wire feed_start = zlib_req_valid && zlib_req_ready;

    assign cmd_ready = !reset && state_q == S_IDLE && source_idle;
    wire cmd_fire = cmd_valid && cmd_ready;
    wire expose_output = !reset && (state_q == S_ACTIVE
                                 || (state_q == S_ABORT_WAIT && held_abort_output_r));
    assign out_valid = expose_output && zlib_out_valid;
    assign out_data = zlib_out_data;
    assign out_last = out_valid && zlib_out_last;
    wire out_fire = out_valid && out_ready;
    assign rsp_valid = !reset && state_q == S_RESPONSE;
    assign rsp_source_corrected = rsp_valid && rsp_status == OK && source_corrected_q;

    VX_dxa_v2_de_feed #(.ADDR_WIDTH(32)) u_feed (
        .clk, .reset(private_reset), .start(feed_start), .stop(1'b0),
        .base_addr(source_base_q), .input_bytes(input_bytes_q),
        .active(feed_active), .error(feed_error), .bytes_left(feed_bytes_left),
        .mem_req_valid(byte_req_valid), .mem_req_ready(byte_req_ready), .mem_req_addr(byte_req_addr),
        .mem_req_size(byte_req_size), .mem_rsp_valid(byte_rsp_valid), .mem_rsp_ready(byte_rsp_ready),
        .mem_rsp_data(byte_rsp_data), .mem_rsp_error(byte_rsp_error),
        .de_in_valid(feed_valid), .de_in_ready(source_active && zlib_in_ready), .de_in_data(feed_data)
    );

    VX_dxa_v2_hbm_read #(
        .ADDR_WIDTH(32), .HBM_ADDR_WIDTH(25), .HBM_DATA_BITS(512),
        .HBM_TAG_WIDTH(CLIENT_TAG_BITS), .READ_TAG(READ_TAG)
    ) u_hbm_read (
        .clk, .reset,
        .dxa_req_valid(source_active && byte_req_valid), .dxa_req_ready(reader_req_ready),
        .dxa_req_addr(byte_req_addr), .dxa_req_size(byte_req_size),
        .dxa_rsp_valid(byte_rsp_valid), .dxa_rsp_ready(byte_rsp_ready),
        .dxa_rsp_data(byte_rsp_data), .dxa_rsp_corrected(byte_rsp_corrected), .dxa_rsp_error(byte_rsp_error),
        .hbm_req_valid, .hbm_req_ready, .hbm_req_addr(guard_req_beat), .hbm_req_tag(guard_req_tag),
        .hbm_rsp_valid, .hbm_rsp_ready, .hbm_rsp_write(guard_rsp_op != GUARD_READ),
        .hbm_rsp_tag(guard_rsp_tag), .hbm_rsp_data(guard_rsp_data),
        .hbm_rsp_corrected(guard_rsp_corrected && !hbm_rsp_error), .hbm_rsp_error
    );

    VX_de_zlib u_zlib (
        .clk, .reset(private_reset),
        .req_valid(zlib_req_valid), .req_ready(zlib_req_ready),
        .req_input_bytes(input_bytes_q), .req_output_bytes(output_bytes_q),
        .in_valid(source_active && feed_valid), .in_ready(zlib_in_ready), .in_data(feed_data),
        .out_valid(zlib_out_valid), .out_ready(expose_output && out_ready),
        .out_data(zlib_out_data), .out_last(zlib_out_last),
        .rsp_valid(zlib_rsp_valid), .rsp_ready(zlib_rsp_ready),
        .rsp_status(zlib_rsp_status), .rsp_raw_error(zlib_raw_error)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            source_base_q <= 0;
            input_bytes_q <= 0;
            output_bytes_q <= 0;
            source_corrected_q <= 0;
            held_abort_output_r <= 0;
            rsp_tag <= 0;
            rsp_status <= OK;
            rsp_zlib_status <= 0;
            rsp_raw_error <= 0;
            rsp_transferred_bytes <= 0;
        end else begin
            if (out_fire)
                rsp_transferred_bytes <= rsp_transferred_bytes + 32'd1;
            case (state_q)
                S_IDLE: if (cmd_fire) begin
                    source_base_q <= cmd_source_base;
                    input_bytes_q <= cmd_input_bytes;
                    output_bytes_q <= cmd_output_bytes;
                    rsp_tag <= cmd_tag;
                    rsp_zlib_status <= 0;
                    rsp_raw_error <= 0;
                    rsp_transferred_bytes <= 0;
                    source_corrected_q <= 0;
                    held_abort_output_r <= 0;
                    // The feeder would issue even for zero input; do not
                    // start either child for an impossible short member.
                    if (cmd_input_bytes < 32'd8) begin
                        rsp_status <= BAD_LENGTH;
                        state_q <= S_RESPONSE;
                    end else if (source_span_ok) begin
                        rsp_status <= OK;
                        state_q <= S_ISSUE;
                    end else begin
                        rsp_status <= BAD_SPAN;
                        state_q <= S_RESPONSE;
                    end
                end
                S_ISSUE: if (feed_start)
                    state_q <= S_ACTIVE;
                S_ACTIVE: begin
                    if (byte_rsp_fire && byte_rsp_corrected && !byte_rsp_error)
                        source_corrected_q <= 1;
                    if (source_failure) begin
                        // Do not withdraw the currently offered beat, but
                        // never expose a later byte produced after failure.
                        held_abort_output_r <= out_valid && !out_ready;
                        rsp_status <= (matched_source_failure && read_poison_r)
                                    ? SOURCE_PROTOCOL : SOURCE_ERROR;
                        state_q <= S_ABORT_WAIT;
                    end else if (zlib_rsp_fire) begin
                        rsp_status <= zlib_rsp_status == 0 ? OK : DECODE_ERROR;
                        rsp_zlib_status <= zlib_rsp_status;
                        rsp_raw_error <= zlib_raw_error;
                        state_q <= S_RESPONSE;
                    end
                end
                S_ABORT_WAIT: begin
                    if (out_fire)
                        held_abort_output_r <= 0;
                    // The real byte error still travels through the existing
                    // reader to the feeder. Reset neither one while it owes
                    // a response or the exposed output tuple is still held.
                    if (source_idle && feed_error && (!held_abort_output_r || out_fire))
                        state_q <= S_ABORT_RESET;
                end
                // If the frame cannot be completed, reset the private
                // feeder/decoder after it is safe, never the reader/guard.
                S_ABORT_RESET: state_q <= S_RESPONSE;
                S_RESPONSE: if (rsp_ready)
                    state_q <= S_IDLE;
                default: state_q <= S_IDLE;
            endcase
        end
    end

`ifndef SYNTHESIS
    initial begin
        if (CLIENT_TAG_BITS != 7 && CLIENT_TAG_BITS != 8)
            $fatal(1, "VX_de_zlib_guarded_source: expected a 7- or 8-bit guard client tag");
    end
`endif

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid
        && $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        foreign_echo && read_pending_r |=> read_pending_r && read_poison_r);
    assert property (@(posedge clk) disable iff (reset)
        guard_response_fire |-> read_pending_r && hbm_rsp_ready);
    assert property (@(posedge clk) disable iff (reset)
        (state_q == S_ABORT_WAIT || state_q == S_ABORT_RESET) |-> !guard_req_valid);
    assert property (@(posedge clk) disable iff (reset)
        source_failure && !(out_valid && !out_ready) |=> !out_valid);
    assert property (@(posedge clk) disable iff (reset)
        out_valid && !out_ready |=> out_valid && $stable({out_data, out_last}));
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_ABORT_WAIT && out_fire |=> !out_valid);
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_ABORT_RESET |-> source_idle && feed_error && !out_valid);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> source_idle && !out_valid && !cmd_ready);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid
        && $stable({rsp_tag, rsp_status, rsp_zlib_status, rsp_raw_error,
                    rsp_transferred_bytes, rsp_source_corrected}));
`endif
endmodule
