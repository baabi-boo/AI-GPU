// SPDX-License-Identifier: Apache-2.0
//
// One verified gzip member to one native 64-byte record. The decoder's
// bytes are provisional and remain private until its actual OK terminal.
// Bind rd_* and wr_* to different exclusive clients of the same registered
// physical beat guard. Reset must be coordinated with that guard and its PHY.
// Finite tags do not distinguish an otherwise identical replay. There is
// no retry or rollback; an error makes no assertion about memory contents.
module VX_de_gzip_guarded_record_commit #(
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
    input  wire [31:0]                cmd_dst_addr,
    input  wire [31:0]                cmd_dst_window_base,
    input  wire [31:0]                cmd_dst_window_end,

    output wire                       rd_req_valid,
    input  wire                       rd_req_ready,
    output wire [1:0]                 rd_req_op,
    output wire [24:0]                rd_req_beat,
    output wire [CLIENT_TAG_BITS-1:0] rd_req_tag,
    output wire [511:0]               rd_req_data,
    output wire [63:0]                rd_req_strobe,
    input  wire                       rd_rsp_valid,
    output wire                       rd_rsp_ready,
    input  wire [1:0]                 rd_rsp_op,
    input  wire [CLIENT_TAG_BITS-1:0] rd_rsp_tag,
    input  wire [511:0]               rd_rsp_data,
    input  wire                       rd_rsp_corrected,
    input  wire                       rd_rsp_error,

    output wire                       wr_req_valid,
    input  wire                       wr_req_ready,
    output wire [1:0]                 wr_req_op,
    output wire [24:0]                wr_req_beat,
    output wire [CLIENT_TAG_BITS-1:0] wr_req_tag,
    output wire [511:0]               wr_req_data,
    output wire [63:0]                wr_req_strobe,
    input  wire                       wr_rsp_valid,
    output wire                       wr_rsp_ready,
    input  wire [1:0]                 wr_rsp_op,
    input  wire [CLIENT_TAG_BITS-1:0] wr_rsp_tag,
    input  wire [511:0]               wr_rsp_data,
    input  wire                       wr_rsp_corrected,
    input  wire                       wr_rsp_error,

    output wire                       rsp_valid,
    input  wire                       rsp_ready,
    output logic [7:0]                rsp_tag,
    output logic [2:0]                rsp_status,
    output logic                      rsp_gzip_valid,
    output logic [2:0]                rsp_gzip_status,
    output logic [2:0]                rsp_raw_error,
    output wire [6:0]                 rsp_staged_bytes,
    output wire [6:0]                 rsp_committed_bytes,
    output logic                      rsp_source_corrected,
    output logic                      source_protocol_fault,
    output logic                      store_protocol_fault
);
    localparam [1:0] GUARD_READ = 2'd0, GUARD_WRITE = 2'd1;
    localparam [2:0] OK = 3'd0, BAD_LENGTH = 3'd1, BAD_SOURCE_SPAN = 3'd2,
                     BAD_DST = 3'd3, GZIP_FAIL = 3'd4, READ_FAIL = 3'd5,
                     WRITE_FAIL = 3'd6, PROTOCOL_FAIL = 3'd7;
    localparam [2:0] GZIP_OK = 3'd0, GZIP_RAW_ERROR = 3'd4;
    localparam [32:0] APERTURE_END = 33'h0_8000_0000;
    localparam [6:0] RECORD_BYTES = 7'd64;
    localparam [31:0] MIN_FRAME_BYTES = 32'd20;

    typedef enum logic [2:0] {
        S_IDLE, S_START, S_RUN, S_ABORT_DRAIN, S_ABORT_RESET,
        S_WRITE_OFFER, S_WRITE_WAIT, S_HELD
    } state_t;
    state_t state_q;

    logic [31:0] source_base_q, input_bytes_q;
    logic [24:0] destination_beat_q;
    logic [511:0] staged_data_q;
    logic [6:0] staged_bytes_q;
    logic staged_last_q, attempt_poison_q, source_corrected_q;
    logic read_pending_q, read_poison_q;
    logic [CLIENT_TAG_BITS-1:0] next_write_tag_q, owned_write_tag_q;

    // Both grants are whole physical beats. Bounding each byte of the
    // unaligned source in the aligned grant also bounds every full-beat
    // fetch. Require the destination beat to miss the entire source grant,
    // not merely the selected compressed bytes. The binder owns exclusivity.
    function automatic logic valid_window(input logic [31:0] base_addr, end_addr);
        return base_addr[5:0] == 0 && end_addr[5:0] == 0
            && base_addr < end_addr && {1'b0, end_addr} <= APERTURE_END;
    endfunction

    wire [32:0] source_end = {1'b0, cmd_source_base} + {1'b0, cmd_input_bytes};
    wire [32:0] destination_end = {1'b0, cmd_dst_addr} + 33'd64;
    wire source_span_ok = valid_window(cmd_source_window_base, cmd_source_window_end)
                        && cmd_source_base >= cmd_source_window_base
                        && source_end <= {1'b0, cmd_source_window_end};
    wire destination_ok = valid_window(cmd_dst_window_base, cmd_dst_window_end)
                        && cmd_dst_addr[5:0] == 0 && cmd_dst_addr >= cmd_dst_window_base
                        && destination_end <= {1'b0, cmd_dst_window_end}
                        && (destination_end <= {1'b0, cmd_source_window_base}
                            || cmd_dst_addr >= cmd_source_window_end);

    wire source_active = !reset && state_q == S_RUN;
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

    // The bound guard produces a registered response strictly after
    // request admission. A reply on the issue edge is not an owed reply.
    // Discard foreign or malformed envelopes and poison an offered/owed
    // read, but keep the debt until a canonical match can reach the reader.
    assign rd_req_valid = source_active && hbm_req_valid && !read_pending_q;
    assign hbm_req_ready = source_active && rd_req_ready && !read_pending_q;
    assign rd_req_op = GUARD_READ;
    assign rd_req_data = '0;
    assign rd_req_strobe = '0;
    wire read_req_fire = rd_req_valid && rd_req_ready;
    wire read_identity = read_pending_q && rd_rsp_op == GUARD_READ && rd_rsp_tag == READ_TAG;
    // A failed READ from the real guard returns zero and no correction.
    wire read_payload_ok = !rd_rsp_error || (!rd_rsp_corrected && rd_rsp_data == 0);
    wire read_match = read_identity && read_payload_ok;
    assign rd_rsp_ready = !reset && (!read_match || hbm_rsp_ready);
    assign hbm_rsp_valid = !reset && rd_rsp_valid && read_match;
    wire read_echo_fire = rd_rsp_valid && rd_rsp_ready;
    wire read_terminal_fire = read_echo_fire && read_match;
    wire read_foreign = read_echo_fire && !read_identity;
    wire bad_read_terminal = read_echo_fire && read_identity && !read_payload_ok;
    wire read_untrusted = read_foreign || bad_read_terminal;
    wire hbm_rsp_error = rd_rsp_error || read_poison_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            read_pending_q <= 1'b0;
            read_poison_q <= 1'b0;
            source_protocol_fault <= 1'b0;
        end else begin
            if (read_untrusted)
                source_protocol_fault <= 1'b1;
            if (read_terminal_fire) begin
                read_pending_q <= 1'b0;
                read_poison_q <= 1'b0;
            end else begin
                if (read_req_fire)
                    read_pending_q <= 1'b1;
                if (read_untrusted && (rd_req_valid || read_pending_q))
                    read_poison_q <= 1'b1;
            end
        end
    end

    assign byte_req_ready = source_active && reader_req_ready;
    wire byte_rsp_fire = byte_rsp_valid && byte_rsp_ready;
    wire source_failure = source_active
                        && ((read_terminal_fire && hbm_rsp_error) || (byte_rsp_fire && byte_rsp_error));
    wire source_idle = !feed_active && !read_pending_q && reader_req_ready;

    wire gzip_req_valid = !reset && state_q == S_START;
    wire gzip_req_ready;
    wire gzip_req_fire = gzip_req_valid && gzip_req_ready;
    wire gzip_in_valid = source_active && feed_valid;
    wire gzip_in_ready;
    wire gzip_in_fire = gzip_in_valid && gzip_in_ready;
    wire gzip_out_valid, gzip_out_last;
    wire [7:0] gzip_out_data;
    // No caller backpressure exists on provisional bytes. On source error,
    // finish any already offered private byte, then only absorb residue.
    wire gzip_out_ready = !reset && (state_q == S_RUN || state_q == S_ABORT_DRAIN);
    wire source_out_fire = gzip_out_valid && gzip_out_ready;
    wire collect_fire = source_active && source_out_fire;
    wire stage_byte = collect_fire && staged_bytes_q < RECORD_BYTES;
    wire [6:0] staged_after = staged_bytes_q + (stage_byte ? 7'd1 : 7'd0);
    wire final_byte = stage_byte && staged_bytes_q == RECORD_BYTES - 7'd1;
    wire last_after = staged_last_q || (final_byte && gzip_out_last);
    wire bad_output = collect_fire && (!stage_byte || gzip_out_last != final_byte);

    wire gzip_rsp_valid;
    wire gzip_rsp_ready = source_active && !source_failure && source_idle && feed_bytes_left == 0;
    wire [2:0] gzip_rsp_status, gzip_raw_error;
    wire gzip_rsp_fire = gzip_rsp_valid && gzip_rsp_ready;
    wire exact_record = staged_after == RECORD_BYTES && last_after;
    wire bad_gzip_terminal = gzip_rsp_fire
                           && (((gzip_rsp_status == GZIP_RAW_ERROR) != (gzip_raw_error != 0))
                               || (gzip_rsp_status == GZIP_OK && !exact_record));

    // An accepted success originates one full-beat WRITE, never an RMW.
    // If a fault follows a presented request, preserve the offer and drain
    // its real debt without treating the destination as confirmed.
    assign wr_req_valid = !reset && state_q == S_WRITE_OFFER;
    assign wr_req_op = GUARD_WRITE;
    assign wr_req_beat = wr_req_valid ? destination_beat_q : '0;
    assign wr_req_tag = wr_req_valid ? next_write_tag_q : '0;
    assign wr_req_data = wr_req_valid ? staged_data_q : '0;
    assign wr_req_strobe = wr_req_valid ? '1 : '0;
    wire write_req_fire = wr_req_valid && wr_req_ready;
    assign wr_rsp_ready = !reset;
    wire write_echo_fire = wr_rsp_valid && wr_rsp_ready;
    wire write_identity = state_q == S_WRITE_WAIT && wr_rsp_op == GUARD_WRITE
                       && wr_rsp_tag == owned_write_tag_q;
    // Full writes return neither read data nor a corrected-old-data flag.
    wire write_payload_ok = !wr_rsp_corrected && wr_rsp_data == 0;
    wire write_owned_terminal = write_echo_fire && write_identity && write_payload_ok;
    wire write_foreign = write_echo_fire && !write_identity;
    wire bad_write_terminal = write_echo_fire && write_identity && !write_payload_ok;
    wire local_protocol = bad_output || bad_gzip_terminal || write_foreign || bad_write_terminal;
    wire protocol_now = local_protocol || read_untrusted;
    wire protocol_seen = attempt_poison_q || protocol_now;
    wire write_authorized = gzip_rsp_fire && gzip_rsp_status == GZIP_OK && gzip_raw_error == 0
                          && exact_record && !protocol_seen;
    wire write_confirms_record = write_owned_terminal && !wr_rsp_error && !protocol_seen;

    // Stage occupancy is diagnostic, not committed bytes or caller credit.
    assign cmd_ready = !reset && state_q == S_IDLE && source_idle;
    wire cmd_fire = cmd_valid && cmd_ready;
    assign rsp_valid = !reset && state_q == S_HELD;
    assign rsp_staged_bytes = rsp_valid ? staged_bytes_q : 7'd0;
    assign rsp_committed_bytes = rsp_valid && rsp_status == OK ? RECORD_BYTES : 7'd0;

    VX_dxa_v2_de_feed #(.ADDR_WIDTH(32)) u_feed (
        .clk, .reset(private_reset), .start(gzip_req_fire), .stop(1'b0),
        .base_addr(source_base_q), .input_bytes(input_bytes_q),
        .active(feed_active), .error(feed_error), .bytes_left(feed_bytes_left),
        .mem_req_valid(byte_req_valid), .mem_req_ready(byte_req_ready), .mem_req_addr(byte_req_addr),
        .mem_req_size(byte_req_size), .mem_rsp_valid(byte_rsp_valid), .mem_rsp_ready(byte_rsp_ready),
        .mem_rsp_data(byte_rsp_data), .mem_rsp_error(byte_rsp_error),
        .de_in_valid(feed_valid), .de_in_ready(source_active && gzip_in_ready), .de_in_data(feed_data)
    );

    VX_dxa_v2_hbm_read #(
        .ADDR_WIDTH(32), .HBM_ADDR_WIDTH(25), .HBM_DATA_BITS(512),
        .HBM_TAG_WIDTH(CLIENT_TAG_BITS), .READ_TAG(READ_TAG)
    ) u_hbm_read (
        .clk, .reset,
        .dxa_req_valid(source_active && byte_req_valid), .dxa_req_ready(reader_req_ready),
        .dxa_req_addr(byte_req_addr), .dxa_req_size(byte_req_size),
        .dxa_rsp_valid(byte_rsp_valid), .dxa_rsp_ready(byte_rsp_ready), .dxa_rsp_data(byte_rsp_data),
        .dxa_rsp_corrected(byte_rsp_corrected), .dxa_rsp_error(byte_rsp_error),
        .hbm_req_valid, .hbm_req_ready, .hbm_req_addr(rd_req_beat), .hbm_req_tag(rd_req_tag),
        .hbm_rsp_valid, .hbm_rsp_ready, .hbm_rsp_write(1'b0), .hbm_rsp_tag(rd_rsp_tag),
        .hbm_rsp_data(rd_rsp_data), .hbm_rsp_corrected(rd_rsp_corrected && !hbm_rsp_error),
        .hbm_rsp_error
    );

    VX_de_gzip u_gzip (
        .clk, .reset(private_reset),
        .req_valid(gzip_req_valid), .req_ready(gzip_req_ready),
        .req_input_bytes(input_bytes_q), .req_output_bytes(32'd64),
        .in_valid(gzip_in_valid), .in_ready(gzip_in_ready), .in_data(feed_data),
        .out_valid(gzip_out_valid), .out_ready(gzip_out_ready), .out_data(gzip_out_data),
        .out_last(gzip_out_last), .rsp_valid(gzip_rsp_valid), .rsp_ready(gzip_rsp_ready),
        .rsp_status(gzip_rsp_status), .rsp_raw_error(gzip_raw_error)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            rsp_tag <= '0;
            rsp_status <= OK;
            rsp_gzip_valid <= 1'b0;
            rsp_gzip_status <= '0;
            rsp_raw_error <= '0;
            rsp_source_corrected <= 1'b0;
            source_base_q <= '0;
            input_bytes_q <= '0;
            destination_beat_q <= '0;
            staged_data_q <= '0;
            staged_bytes_q <= '0;
            staged_last_q <= 1'b0;
            attempt_poison_q <= 1'b0;
            source_corrected_q <= 1'b0;
            next_write_tag_q <= '0;
            owned_write_tag_q <= '0;
            store_protocol_fault <= 1'b0;
        end else begin
            if (local_protocol)
                store_protocol_fault <= 1'b1;
            if (protocol_now && (state_q == S_START || state_q == S_RUN
                              || state_q == S_WRITE_OFFER || state_q == S_WRITE_WAIT))
                attempt_poison_q <= 1'b1;
            if (stage_byte) begin
                staged_data_q[{staged_bytes_q[5:0], 3'b000} +: 8] <= gzip_out_data;
                staged_bytes_q <= staged_after;
                staged_last_q <= last_after;
            end
            if (gzip_rsp_fire) begin
                rsp_gzip_valid <= 1'b1;
                rsp_gzip_status <= gzip_rsp_status;
                rsp_raw_error <= gzip_raw_error;
                rsp_source_corrected <= write_authorized && source_corrected_q;
            end

            case (state_q)
                S_IDLE: if (cmd_fire) begin
                    rsp_tag <= cmd_tag;
                    rsp_gzip_valid <= 1'b0;
                    rsp_gzip_status <= '0;
                    rsp_raw_error <= '0;
                    rsp_source_corrected <= 1'b0;
                    source_base_q <= cmd_source_base;
                    input_bytes_q <= cmd_input_bytes;
                    destination_beat_q <= cmd_dst_addr[30:6];
                    staged_data_q <= '0;
                    staged_bytes_q <= '0;
                    staged_last_q <= 1'b0;
                    attempt_poison_q <= protocol_now;
                    source_corrected_q <= 1'b0;
                    if (cmd_input_bytes < MIN_FRAME_BYTES) begin
                        rsp_status <= BAD_LENGTH;
                        state_q <= S_HELD;
                    end else if (!source_span_ok) begin
                        rsp_status <= BAD_SOURCE_SPAN;
                        state_q <= S_HELD;
                    end else if (!destination_ok) begin
                        rsp_status <= BAD_DST;
                        state_q <= S_HELD;
                    end else begin
                        rsp_status <= OK;
                        state_q <= S_START;
                    end
                end
                S_START: if (gzip_req_fire)
                    state_q <= S_RUN;
                S_RUN: begin
                    if (byte_rsp_fire && byte_rsp_corrected && !byte_rsp_error)
                        source_corrected_q <= 1'b1;
                    if (source_failure) begin
                        rsp_status <= protocol_seen ? PROTOCOL_FAIL : READ_FAIL;
                        state_q <= S_ABORT_DRAIN;
                    end else if (write_authorized) begin
                        state_q <= S_WRITE_OFFER;
                    end else if (gzip_rsp_fire) begin
                        rsp_status <= protocol_seen ? PROTOCOL_FAIL : GZIP_FAIL;
                        state_q <= S_HELD;
                    end
                end
                S_ABORT_DRAIN: begin
                    // Keep the real byte-response path live through the
                    // feeder's error edge. Neither shared guard nor reader
                    // is reset by this local cleanup of an incomplete frame.
                    if (source_idle && feed_error && !gzip_out_valid)
                        state_q <= S_ABORT_RESET;
                end
                S_ABORT_RESET: state_q <= S_HELD;
                S_WRITE_OFFER: if (write_req_fire) begin
                    owned_write_tag_q <= next_write_tag_q;
                    next_write_tag_q <= next_write_tag_q + CLIENT_TAG_BITS'(1);
                    state_q <= S_WRITE_WAIT;
                end
                S_WRITE_WAIT: if (write_owned_terminal) begin
                    rsp_status <= write_confirms_record ? OK : (protocol_seen ? PROTOCOL_FAIL : WRITE_FAIL);
                    state_q <= S_HELD;
                end
                S_HELD: if (rsp_ready)
                    state_q <= S_IDLE;
                default: state_q <= S_IDLE;
            endcase
        end
    end

`ifndef SYNTHESIS
    initial begin
        if (CLIENT_TAG_BITS != 7 && CLIENT_TAG_BITS != 8)
            $fatal(1, "VX_de_gzip_guarded_record_commit: expected a 7- or 8-bit guard client tag");
    end
`endif

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        rd_req_valid && !rd_req_ready |=> rd_req_valid
        && $stable({rd_req_op, rd_req_beat, rd_req_tag, rd_req_data, rd_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        read_untrusted && read_pending_q |=> read_pending_q && read_poison_q);
    assert property (@(posedge clk) disable iff (reset)
        read_terminal_fire |-> read_pending_q && hbm_rsp_ready);
    assert property (@(posedge clk) disable iff (reset)
        gzip_rsp_fire |-> !gzip_in_fire && !gzip_out_valid && source_idle);
    assert property (@(posedge clk) disable iff (reset)
        (state_q == S_ABORT_DRAIN || state_q == S_ABORT_RESET)
        |-> !rd_req_valid && !wr_req_valid && !gzip_req_valid && !gzip_in_valid);
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_ABORT_RESET |-> source_idle && feed_error && !gzip_out_valid);
    assert property (@(posedge clk) disable iff (reset)
        wr_req_valid |-> rsp_gzip_valid && rsp_gzip_status == GZIP_OK && rsp_raw_error == 0
        && staged_bytes_q == RECORD_BYTES && staged_last_q && (&wr_req_strobe) && source_idle);
    assert property (@(posedge clk) disable iff (reset)
        wr_req_valid && !wr_req_ready |=> wr_req_valid
        && $stable({wr_req_op, wr_req_beat, wr_req_tag, wr_req_data, wr_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_WRITE_WAIT && !write_owned_terminal |=> state_q == S_WRITE_WAIT
        && (!$past(write_foreign || bad_write_terminal) || attempt_poison_q));
    assert property (@(posedge clk) disable iff (reset)
        $rose(rsp_valid) && rsp_status == OK |-> $past(write_confirms_record));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid
        && $stable({rsp_tag, rsp_status, rsp_gzip_valid, rsp_gzip_status, rsp_raw_error,
                    rsp_staged_bytes, rsp_committed_bytes, rsp_source_corrected}));
`endif
endmodule
