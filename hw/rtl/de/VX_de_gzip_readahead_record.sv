// SPDX-License-Identifier: Apache-2.0
//
// One verified 64-byte (default) or 128-byte gzip record from the real read-ahead source.
// The source and codec each own a real request and terminal. The only
// public record is a held OK result after both have actually completed.
// There is no write path, provisional consumer output, or undo claim.
//
// The caller holds the trusted source window and the two exclusive guard
// clients through retirement. Global reset is coordinated with that guard
// and PHY. Cleanup of a truncated codec never resets the feeder or guard.
module VX_de_gzip_readahead_record #(
    parameter integer ADDR_WIDTH = 48,
    parameter integer HBM_ADDR_WIDTH = 25,
    parameter integer JOB_TAG_BITS = 8,
    parameter integer GUARD_TAG_BITS = 8,
    parameter logic [GUARD_TAG_BITS-1:0] READ_TAG = GUARD_TAG_BITS'(8'hd0),
    parameter integer RECORD_BYTES = 64,
    localparam integer WINDOW_BITS = HBM_ADDR_WIDTH + 7,
    localparam integer RECORD_WIDTH = RECORD_BYTES == 128 ? 1024 : 512,
    localparam integer RECORD_COUNT_BITS = $clog2(RECORD_WIDTH / 8 + 1)
) (
    input  wire                                     clk,
    input  wire                                     reset,

    input  wire                                     cmd_valid,
    output wire                                     cmd_ready,
    input  wire [JOB_TAG_BITS-1:0]                  cmd_tag,
    input  wire [ADDR_WIDTH-1:0]                    cmd_base,
    input  wire [31:0]                              cmd_bytes,
    input  wire [WINDOW_BITS-1:0]                  cmd_window_base,
    input  wire [WINDOW_BITS-1:0]                  cmd_window_end,

    // Independent capacity permits for the real child terminals.
    // Tie high unless the trusted binder needs to hold a receipt.
    input  wire                                     source_terminal_allow,
    input  wire                                     gzip_terminal_allow,

    output wire                                     rsp_valid,
    input  wire                                     rsp_ready,
    output logic [JOB_TAG_BITS-1:0]                 rsp_tag,
    output logic [1:0]                              rsp_status,
    output wire [RECORD_WIDTH-1:0]                   rsp_record,
    output logic                                    rsp_source_valid,
    output logic [1:0]                              rsp_source_status,
    output logic [31:0]                             rsp_source_bytes,
    output logic                                    rsp_source_prefix_corrected,
    output logic                                    rsp_gzip_valid,
    output logic [2:0]                              rsp_gzip_status,
    output logic [2:0]                              rsp_raw_error,
    output wire [RECORD_COUNT_BITS-1:0]              rsp_staged_bytes,

    output wire [1:0]                               guard_req_valid,
    input  wire [1:0]                               guard_req_ready,
    output wire [1:0][1:0]                          guard_req_op,
    output wire [1:0][HBM_ADDR_WIDTH-1:0]            guard_req_beat,
    output wire [1:0][GUARD_TAG_BITS-1:0]           guard_req_tag,
    output wire [1:0][511:0]                        guard_req_data,
    output wire [1:0][63:0]                         guard_req_strobe,
    input  wire [1:0]                               guard_rsp_valid,
    output wire [1:0]                               guard_rsp_ready,
    input  wire [1:0][1:0]                          guard_rsp_op,
    input  wire [1:0][GUARD_TAG_BITS-1:0]           guard_rsp_tag,
    input  wire [1:0][511:0]                        guard_rsp_data,
    input  wire [1:0]                               guard_rsp_corrected,
    input  wire [1:0]                               guard_rsp_error,
    output wire [1:0]                               guard_protocol_fault,
    output wire                                     source_protocol_fault,
    output logic                                    protocol_fault,
    // Raw feeder observation only, never used by the producer to authorize work.
    output wire [55:0] source_feed_audit
);
    localparam [1:0] OK = 2'd0, SOURCE_FAIL = 2'd1, GZIP_FAIL = 2'd2, PROTOCOL_FAIL = 2'd3;
    localparam [1:0] SOURCE_OK = 2'd0, SOURCE_BAD_SPAN = 2'd1, SOURCE_READ_ERROR = 2'd2;
    localparam [2:0] GZIP_OK = 3'd0, GZIP_RAW_ERROR = 3'd4;
    localparam bit RECORD_GEOMETRY_OK = (RECORD_BYTES == 64 || RECORD_BYTES == 128);
    localparam [RECORD_COUNT_BITS-1:0] RECORD_LENGTH = RECORD_COUNT_BITS'(RECORD_BYTES);

    if (!RECORD_GEOMETRY_OK) begin : g_bad_record_geometry
        initial $fatal(1, "VX_de_gzip_readahead_record: RECORD_BYTES must be 64 or 128");
    end

    typedef enum logic [2:0] {
        S_IDLE, S_RUN, S_ABORT_DRAIN, S_ABORT_RESET, S_HELD, S_QUARANTINE
    } state_t;
    state_t state_q;

    logic [31:0] input_bytes_q;
    logic [32:0] source_bytes_q;
    logic source_last_q, source_discarded_q, attempt_bad_q;
    logic source_paid_q, gzip_paid_q;
    logic [RECORD_WIDTH-1:0] staged_data_q;
    logic [RECORD_COUNT_BITS-1:0] staged_bytes_q;
    logic staged_last_q;

    wire feed_cmd_ready, gzip_req_ready;
    wire open_for_launch = !reset && RECORD_GEOMETRY_OK && state_q == S_IDLE;
    wire feed_cmd_valid = open_for_launch && cmd_valid && gzip_req_ready;
    wire gzip_req_valid = open_for_launch && cmd_valid && feed_cmd_ready;
    assign cmd_ready = open_for_launch && feed_cmd_ready && gzip_req_ready;
    wire cmd_fire = cmd_valid && cmd_ready;
    wire feed_cmd_fire = feed_cmd_valid && feed_cmd_ready;
    wire gzip_req_fire = gzip_req_valid && gzip_req_ready;

    wire run = !reset && state_q == S_RUN;
    wire abort_drain = !reset && state_q == S_ABORT_DRAIN;
    wire private_codec_reset = reset || state_q == S_ABORT_RESET;

    wire feed_out_valid, feed_out_last;
    wire [7:0] feed_out_data;
    wire gzip_in_ready, gzip_rsp_valid;
    wire codec_input_closed = gzip_paid_q || gzip_rsp_valid;
    // The frozen gzip drains all declared input even on a bad header.
    // If a codec terminal is already offered, drain any remaining feeder
    // output privately without feeding a codec that is closing its job.
    wire gzip_in_valid = run && !codec_input_closed && feed_out_valid;
    wire feed_out_ready = run && (codec_input_closed || gzip_in_ready);
    wire feed_out_fire = feed_out_valid && feed_out_ready;
    wire gzip_in_fire = gzip_in_valid && gzip_in_ready;

    wire [32:0] wanted_input = {1'b0, input_bytes_q};
    wire [32:0] source_after = source_bytes_q + 33'(feed_out_fire && !(&source_bytes_q));
    wire last_source_byte = source_after == wanted_input;
    wire source_last_after = source_last_q || (feed_out_fire && last_source_byte && feed_out_last);
    wire source_discarded_after = source_discarded_q || (feed_out_fire && !gzip_in_fire);
    wire bad_feed_byte = feed_out_fire && (source_after > wanted_input || feed_out_last != last_source_byte);
    wire codec_frame_fed = source_bytes_q == wanted_input && !source_discarded_q;

    wire gzip_out_valid, gzip_out_last;
    wire [7:0] gzip_out_data;
    wire gzip_out_ready = run || abort_drain;
    wire gzip_out_fire = gzip_out_valid && gzip_out_ready;
    wire collect_fire = run && !gzip_paid_q && gzip_out_fire;
    wire stage_byte = collect_fire && staged_bytes_q < RECORD_LENGTH;
    wire [RECORD_COUNT_BITS-1:0] staged_after = staged_bytes_q + RECORD_COUNT_BITS'(stage_byte);
    wire last_record_byte = stage_byte && staged_after == RECORD_LENGTH;
    wire staged_last_after = staged_last_q || (last_record_byte && gzip_out_last);
    wire exact_record_after = staged_after == RECORD_LENGTH && staged_last_after;
    wire bad_codec_byte = (collect_fire && (!stage_byte || gzip_out_last != last_record_byte))
                        || (run && gzip_paid_q && gzip_out_valid);

    wire feed_rsp_valid;
    wire [JOB_TAG_BITS-1:0] feed_rsp_tag;
    wire [1:0] feed_rsp_status;
    wire [31:0] feed_rsp_bytes;
    wire feed_rsp_prefix_corrected;
    wire feed_response_owned = run && !source_paid_q && feed_rsp_tag == rsp_tag;
    wire feed_rsp_ready = feed_response_owned && source_terminal_allow;
    wire feed_rsp_fire = feed_rsp_valid && feed_rsp_ready;
    wire [1:0] gzip_reader_busy;
    assign source_feed_audit = {gzip_reader_busy,feed_out_fire, feed_out_fire && feed_out_last,
        feed_out_fire ? feed_out_data : 8'b0, feed_rsp_fire, feed_rsp_fire ?
        {8'(feed_rsp_tag),feed_rsp_status,feed_rsp_bytes,feed_rsp_prefix_corrected} : 43'b0};
    wire source_shape_ok = source_after == {1'b0, feed_rsp_bytes}
                        && (feed_rsp_bytes != 0 || !feed_rsp_prefix_corrected)
                        && ((feed_rsp_status == SOURCE_OK && feed_rsp_bytes == input_bytes_q
                             && source_last_after == (input_bytes_q != 0))
                            || (feed_rsp_status == SOURCE_BAD_SPAN && feed_rsp_bytes == 0 && !source_last_after)
                            || (feed_rsp_status == SOURCE_READ_ERROR && feed_rsp_bytes < input_bytes_q
                                && !source_last_after));
    wire bad_feed_terminal = feed_rsp_fire && !source_shape_ok;

    wire [2:0] gzip_rsp_status, gzip_raw_error;
    wire gzip_response_owned = (run || abort_drain) && !gzip_paid_q;
    wire gzip_rsp_ready = gzip_response_owned && gzip_terminal_allow;
    wire gzip_rsp_fire = gzip_rsp_valid && gzip_rsp_ready;
    wire bad_codec_terminal = gzip_rsp_fire
                           && (((gzip_rsp_status == GZIP_RAW_ERROR) != (gzip_raw_error != 0))
                               || (gzip_rsp_status == GZIP_OK && !exact_record_after));
    wire unowned_terminal = (feed_rsp_valid && !feed_response_owned)
                         || (gzip_rsp_valid && !gzip_response_owned);
    wire attempt_bad_now = bad_feed_byte || bad_codec_byte || bad_feed_terminal || bad_codec_terminal;

    assign rsp_valid = !reset && state_q == S_HELD;
    assign rsp_record = rsp_valid && rsp_status == OK ? staged_data_q : '0;
    assign rsp_staged_bytes = rsp_valid ? staged_bytes_q : '0;
    wire rsp_fire = rsp_valid && rsp_ready;

    VX_dxa_v2_hbm_two_slot_frame_feed #(
        .ADDR_WIDTH(ADDR_WIDTH), .HBM_ADDR_WIDTH(HBM_ADDR_WIDTH), .JOB_TAG_BITS(JOB_TAG_BITS),
        .GUARD_TAG_BITS(GUARD_TAG_BITS), .READ_TAG(READ_TAG)
    ) u_feed (
        .reader_slot_busy(gzip_reader_busy),
        .clk, .reset,
        .cmd_valid(feed_cmd_valid), .cmd_ready(feed_cmd_ready), .cmd_tag, .cmd_base, .cmd_bytes,
        .cmd_window_base, .cmd_window_end,
        .out_valid(feed_out_valid), .out_ready(feed_out_ready), .out_data(feed_out_data), .out_last(feed_out_last),
        .rsp_valid(feed_rsp_valid), .rsp_ready(feed_rsp_ready), .rsp_tag(feed_rsp_tag),
        .rsp_status(feed_rsp_status), .rsp_bytes(feed_rsp_bytes), .rsp_prefix_corrected(feed_rsp_prefix_corrected),
        .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat, .guard_req_tag,
        .guard_req_data, .guard_req_strobe, .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op,
        .guard_rsp_tag, .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error,
        .guard_protocol_fault, .protocol_fault(source_protocol_fault)
    );

    VX_de_gzip u_gzip (
        .clk, .reset(private_codec_reset),
        .req_valid(gzip_req_valid), .req_ready(gzip_req_ready),
        .req_input_bytes(cmd_bytes), .req_output_bytes(32'(RECORD_BYTES)),
        .in_valid(gzip_in_valid), .in_ready(gzip_in_ready), .in_data(feed_out_data),
        .out_valid(gzip_out_valid), .out_ready(gzip_out_ready), .out_data(gzip_out_data), .out_last(gzip_out_last),
        .rsp_valid(gzip_rsp_valid), .rsp_ready(gzip_rsp_ready), .rsp_status(gzip_rsp_status),
        .rsp_raw_error(gzip_raw_error)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            input_bytes_q <= '0;
            source_bytes_q <= '0;
            source_last_q <= 1'b0;
            source_discarded_q <= 1'b0;
            attempt_bad_q <= 1'b0;
            source_paid_q <= 1'b0;
            gzip_paid_q <= 1'b0;
            staged_data_q <= '0;
            staged_bytes_q <= '0;
            staged_last_q <= 1'b0;
            rsp_tag <= '0;
            rsp_status <= OK;
            rsp_source_valid <= 1'b0;
            rsp_source_status <= '0;
            rsp_source_bytes <= '0;
            rsp_source_prefix_corrected <= 1'b0;
            rsp_gzip_valid <= 1'b0;
            rsp_gzip_status <= '0;
            rsp_raw_error <= '0;
            protocol_fault <= 1'b0;
        end else begin
            if (attempt_bad_now || unowned_terminal)
                protocol_fault <= 1'b1;
            if (attempt_bad_now)
                attempt_bad_q <= 1'b1;
            if (feed_out_fire) begin
                source_bytes_q <= source_after;
                source_last_q <= source_last_after;
                source_discarded_q <= source_discarded_after;
            end
            if (stage_byte) begin
                staged_data_q[{staged_bytes_q[RECORD_COUNT_BITS-2:0], 3'b000} +: 8] <= gzip_out_data;
                staged_bytes_q <= staged_after;
                staged_last_q <= staged_last_after;
            end
            if (feed_rsp_fire) begin
                source_paid_q <= 1'b1;
                rsp_source_valid <= 1'b1;
                rsp_source_status <= feed_rsp_status;
                rsp_source_bytes <= feed_rsp_bytes;
                rsp_source_prefix_corrected <= feed_rsp_prefix_corrected;
            end
            if (gzip_rsp_fire) begin
                gzip_paid_q <= 1'b1;
                rsp_gzip_valid <= 1'b1;
                rsp_gzip_status <= gzip_rsp_status;
                rsp_raw_error <= gzip_raw_error;
            end

            case (state_q)
                S_IDLE: if (cmd_fire) begin
                    input_bytes_q <= cmd_bytes;
                    source_bytes_q <= '0;
                    source_last_q <= 1'b0;
                    source_discarded_q <= 1'b0;
                    attempt_bad_q <= 1'b0;
                    source_paid_q <= 1'b0;
                    gzip_paid_q <= 1'b0;
                    staged_data_q <= '0;
                    staged_bytes_q <= '0;
                    staged_last_q <= 1'b0;
                    rsp_tag <= cmd_tag;
                    rsp_status <= OK;
                    rsp_source_valid <= 1'b0;
                    rsp_source_status <= '0;
                    rsp_source_bytes <= '0;
                    rsp_source_prefix_corrected <= 1'b0;
                    rsp_gzip_valid <= 1'b0;
                    rsp_gzip_status <= '0;
                    rsp_raw_error <= '0;
                    state_q <= S_RUN;
                end
                S_RUN: begin
                    if (feed_rsp_fire && (bad_feed_terminal || feed_rsp_status != SOURCE_OK)) begin
                        // Only the actual feeder terminal proves its older
                        // prefix and all genuinely accepted younger reads
                        // are gone. A truthful source error has precedence.
                        rsp_status <= bad_feed_terminal ? PROTOCOL_FAIL : SOURCE_FAIL;
                        state_q <= S_ABORT_DRAIN;
                    end else if (unowned_terminal) begin
                        state_q <= S_QUARANTINE;
                    end else if (source_paid_q && gzip_paid_q) begin
                        if (attempt_bad_q || attempt_bad_now) begin
                            rsp_status <= PROTOCOL_FAIL;
                        end else if (rsp_gzip_status != GZIP_OK) begin
                            rsp_status <= GZIP_FAIL;
                        end else if (codec_frame_fed && exact_record_after) begin
                            rsp_status <= OK;
                        end else begin
                            rsp_status <= PROTOCOL_FAIL;
                            protocol_fault <= 1'b1;
                        end
                        state_q <= S_HELD;
                    end
                end
                S_ABORT_DRAIN: begin
                    // Accept any real already-offered gzip terminal, subject
                    // to its own permit. For a truncated frame no terminal
                    // is required; do not turn missing input into a result.
                    if (!gzip_out_valid && (gzip_paid_q || (!gzip_rsp_valid && !codec_frame_fed)))
                        state_q <= S_ABORT_RESET;
                end
                S_ABORT_RESET: state_q <= S_HELD;
                S_HELD: if (rsp_fire)
                    state_q <= S_IDLE;
                S_QUARANTINE: begin end
                default: begin
                    protocol_fault <= 1'b1;
                    state_q <= S_QUARANTINE;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        (cmd_fire == feed_cmd_fire) && (cmd_fire == gzip_req_fire));
    assert property (@(posedge clk) disable iff (reset)
        gzip_in_fire |-> feed_out_fire && !codec_input_closed);
    assert property (@(posedge clk) disable iff (reset)
        feed_out_fire && !gzip_in_fire |-> codec_input_closed);
    assert property (@(posedge clk) disable iff (reset)
        $rose(rsp_source_valid) |-> $past(feed_rsp_fire));
    assert property (@(posedge clk) disable iff (reset)
        $rose(rsp_gzip_valid) |-> $past(gzip_rsp_fire));
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_ABORT_RESET |-> source_paid_q && !feed_out_valid
        && $past(abort_drain && !gzip_out_valid && (gzip_paid_q || (!gzip_rsp_valid && !codec_frame_fed))));
    assert property (@(posedge clk) disable iff (reset)
        (!rsp_valid || rsp_status != OK) |-> rsp_record == 0);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> rsp_source_valid && !cmd_ready);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status == OK |-> rsp_source_status == SOURCE_OK
        && rsp_gzip_valid && rsp_gzip_status == GZIP_OK && rsp_raw_error == 0
        && staged_bytes_q == RECORD_LENGTH && staged_last_q && codec_frame_fed);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
        $stable({rsp_tag, rsp_status, rsp_record, rsp_source_valid, rsp_source_status, rsp_source_bytes,
                 rsp_source_prefix_corrected, rsp_gzip_valid, rsp_gzip_status, rsp_raw_error, rsp_staged_bytes}));
`endif
endmodule
