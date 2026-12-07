// SPDX-License-Identifier: Apache-2.0
//
// Opt-in one-record materializer. The frozen guarded zlib source can emit
// provisional bytes, so stage one complete 64-byte record privately and
// expose no WRITE until that source's matching OK terminal is accepted.
// Bind rd_* and wr_* to distinct clients of the same physical beat guard.
// There is no retry, rollback, or independent reset of outstanding debt.
// The binder must flush source, guard, and PHY together on reset. A reused
// finite tag alone cannot distinguish an otherwise identical stale response.
module VX_de_zlib_guarded_record_commit #(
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
    output reg  [7:0]                 rsp_tag,
    output reg  [2:0]                 rsp_status,
    output reg                        rsp_source_valid,
    output reg  [2:0]                 rsp_source_status,
    output reg  [2:0]                 rsp_zlib_status,
    output reg  [2:0]                 rsp_raw_error,
    output reg  [31:0]                rsp_source_transferred_bytes,
    output reg                        rsp_source_corrected,
    output wire [6:0]                 rsp_committed_bytes,
    output wire                       source_protocol_fault,
    output reg                        store_protocol_fault
);
    localparam [2:0] OK = 3'd0, BAD_DST = 3'd1, SOURCE_FAIL = 3'd2,
                     WRITE_FAIL = 3'd3, PROTOCOL_FAIL = 3'd4;
    localparam [2:0] SRC_OK = 3'd0, SRC_BAD_LENGTH = 3'd1,
                     SRC_BAD_SPAN = 3'd2, SRC_DECODE_ERROR = 3'd5;
    localparam [2:0] ZLIB_RAW_ERROR = 3'd4, ZLIB_BAD_ADLER = 3'd5;
    localparam [1:0] GUARD_WRITE = 2'd1;
    localparam [32:0] APERTURE_END = 33'h0_8000_0000;
    localparam [6:0] RECORD_BYTES = 7'd64;

    typedef enum logic [2:0] {
        S_IDLE, S_SOURCE_OFFER, S_SOURCE_COLLECT, S_WRITE_OFFER, S_WRITE_WAIT, S_HELD
    } state_t;
    state_t state_q;

    reg [31:0] source_base_q, source_window_base_q, source_window_end_q, input_bytes_q;
    reg [24:0] destination_beat_q;
    reg [511:0] staged_data_q;
    reg [6:0] staged_bytes_q;
    reg staged_last_q, suspect_q;
    reg [CLIENT_TAG_BITS-1:0] next_write_tag_q, owned_write_tag_q;

    wire [32:0] destination_end = {1'b0, cmd_dst_addr} + 33'd64;
    wire destination_window_ok = cmd_dst_window_base[5:0] == 0 && cmd_dst_window_end[5:0] == 0
                              && cmd_dst_window_base < cmd_dst_window_end
                              && {1'b0, cmd_dst_window_end} <= APERTURE_END;
    // The full destination beat must not intersect any declared source beat,
    // even when the member uses only a small part of the source window.
    // An empty/reversed source window is instead diagnosed by the source;
    // that preflight accepts no physical reads and never authorizes a store.
    wire disjoint_source = cmd_source_window_base >= cmd_source_window_end
                        || destination_end <= {1'b0, cmd_source_window_base}
                        || cmd_dst_addr >= cmd_source_window_end;
    // Destination admission has priority; it never launches the source on a local reject.
    wire destination_ok = destination_window_ok && cmd_dst_addr[5:0] == 0
                       && cmd_dst_addr >= cmd_dst_window_base
                       && destination_end <= {1'b0, cmd_dst_window_end}
                       && destination_end <= APERTURE_END && disjoint_source;

    assign cmd_ready = !reset && state_q == S_IDLE;
    wire cmd_fire = cmd_valid && cmd_ready;

    wire source_cmd_valid = !reset && state_q == S_SOURCE_OFFER;
    wire source_cmd_ready;
    wire source_cmd_fire = source_cmd_valid && source_cmd_ready;
    wire source_out_valid, source_out_last;
    wire [7:0] source_out_data;
    // Accept and discard impossible excess output rather than deadlock the
    // source. The sticky attempt fault bars its terminal from authorizing.
    wire source_out_ready = !reset && state_q == S_SOURCE_COLLECT;
    wire source_out_fire = source_out_valid && source_out_ready;
    wire stage_byte = source_out_fire && staged_bytes_q < RECORD_BYTES;
    wire [6:0] staged_after = staged_bytes_q + (stage_byte ? 7'd1 : 7'd0);
    wire final_byte = stage_byte && staged_bytes_q == RECORD_BYTES - 7'd1;
    wire last_after = staged_last_q || (final_byte && source_out_last);
    wire bad_output = source_out_fire && (!stage_byte || source_out_last != final_byte);

    wire source_rsp_valid;
    wire source_rsp_ready = !reset && state_q == S_SOURCE_COLLECT;
    wire [7:0] source_rsp_tag;
    wire [2:0] source_rsp_status, source_rsp_zlib_status, source_rsp_raw_error;
    wire [31:0] source_rsp_transferred_bytes;
    wire source_rsp_source_corrected;
    wire source_rsp_fire = source_rsp_valid && source_rsp_ready;
    wire source_owned_terminal = source_rsp_fire && source_rsp_tag == rsp_tag;
    wire source_foreign = source_rsp_fire && !source_owned_terminal;
    wire source_preflight = source_rsp_status == SRC_BAD_LENGTH || source_rsp_status == SRC_BAD_SPAN;
    wire raw_diag_ok = source_rsp_status == SRC_DECODE_ERROR
                    ? (source_rsp_zlib_status != 0 && source_rsp_zlib_status <= ZLIB_BAD_ADLER
                       && ((source_rsp_raw_error != 0) == (source_rsp_zlib_status == ZLIB_RAW_ERROR)))
                    : (source_rsp_zlib_status == 0 && source_rsp_raw_error == 0);
    wire exact_record = staged_after == RECORD_BYTES && last_after;
    wire bad_source_terminal = source_owned_terminal
                            && (source_rsp_status > SRC_DECODE_ERROR || !raw_diag_ok
                                || source_rsp_transferred_bytes != {25'd0, staged_after}
                                || (source_rsp_status != SRC_OK && source_rsp_source_corrected)
                                || (source_preflight && staged_after != 0)
                                || (source_rsp_status == SRC_OK && !exact_record));

    // This is the guard's full-beat route, not a masked read/modify/write.
    // Ownership starts at actual request acceptance; it cannot be paid by an
    // unsolicited or same-edge pre-ownership response. The bound guard
    // produces its real reply only after a registered client admission.
    assign wr_req_valid = !reset && state_q == S_WRITE_OFFER;
    assign wr_req_op = GUARD_WRITE;
    assign wr_req_beat = wr_req_valid ? destination_beat_q : '0;
    assign wr_req_tag = wr_req_valid ? next_write_tag_q : '0;
    assign wr_req_data = wr_req_valid ? staged_data_q : '0;
    assign wr_req_strobe = wr_req_valid ? '1 : '0;
    wire write_req_fire = wr_req_valid && wr_req_ready;

    assign wr_rsp_ready = !reset;
    wire write_rsp_fire = wr_rsp_valid && wr_rsp_ready;
    wire write_owned_terminal = write_rsp_fire && state_q == S_WRITE_WAIT
                             && wr_rsp_tag == owned_write_tag_q && wr_rsp_op == GUARD_WRITE;
    wire write_foreign = write_rsp_fire && !write_owned_terminal;
    wire bad_write_terminal = write_owned_terminal && (wr_rsp_corrected || wr_rsp_data != 0);
    wire current_fault = bad_output || source_foreign || bad_source_terminal || write_foreign || bad_write_terminal;
    wire source_allows_write = source_owned_terminal && source_rsp_status == SRC_OK
                            && !suspect_q && !current_fault;
    wire write_confirms_record = write_owned_terminal && !wr_rsp_error && !bad_write_terminal && !suspect_q;

    assign rsp_valid = !reset && state_q == S_HELD;
    // A failed/poisoned WRITE may already have affected the destination;
    // this count is only acknowledged success, never a rollback certificate.
    assign rsp_committed_bytes = rsp_valid && rsp_status == OK ? RECORD_BYTES : 7'd0;

    VX_de_zlib_guarded_source #(.CLIENT_TAG_BITS(CLIENT_TAG_BITS), .READ_TAG(READ_TAG)) u_source (
        .clk, .reset,
        .cmd_valid(source_cmd_valid), .cmd_ready(source_cmd_ready), .cmd_tag(rsp_tag),
        .cmd_source_base(source_base_q), .cmd_source_window_base(source_window_base_q),
        .cmd_source_window_end(source_window_end_q), .cmd_input_bytes(input_bytes_q),
        .cmd_output_bytes(32'd64),
        .guard_req_valid(rd_req_valid), .guard_req_ready(rd_req_ready), .guard_req_op(rd_req_op),
        .guard_req_beat(rd_req_beat), .guard_req_tag(rd_req_tag), .guard_req_data(rd_req_data),
        .guard_req_strobe(rd_req_strobe),
        .guard_rsp_valid(rd_rsp_valid), .guard_rsp_ready(rd_rsp_ready), .guard_rsp_op(rd_rsp_op),
        .guard_rsp_tag(rd_rsp_tag), .guard_rsp_data(rd_rsp_data), .guard_rsp_corrected(rd_rsp_corrected),
        .guard_rsp_error(rd_rsp_error),
        .out_valid(source_out_valid), .out_ready(source_out_ready),
        .out_data(source_out_data), .out_last(source_out_last),
        .rsp_valid(source_rsp_valid), .rsp_ready(source_rsp_ready), .rsp_tag(source_rsp_tag),
        .rsp_status(source_rsp_status), .rsp_zlib_status(source_rsp_zlib_status), .rsp_raw_error(source_rsp_raw_error),
        .rsp_transferred_bytes(source_rsp_transferred_bytes), .rsp_source_corrected(source_rsp_source_corrected),
        .guard_protocol_fault(source_protocol_fault)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            rsp_tag <= '0;
            rsp_status <= '0;
            rsp_source_valid <= 0;
            rsp_source_status <= '0;
            rsp_zlib_status <= '0;
            rsp_raw_error <= '0;
            rsp_source_transferred_bytes <= '0;
            rsp_source_corrected <= 0;
            source_base_q <= '0;
            source_window_base_q <= '0;
            source_window_end_q <= '0;
            input_bytes_q <= '0;
            destination_beat_q <= '0;
            staged_data_q <= '0;
            staged_bytes_q <= '0;
            staged_last_q <= 0;
            suspect_q <= 0;
            next_write_tag_q <= '0;
            owned_write_tag_q <= '0;
            store_protocol_fault <= 0;
        end else begin
            if (current_fault) begin
                store_protocol_fault <= 1;
                if (state_q != S_IDLE && state_q != S_HELD)
                    suspect_q <= 1;
            end

            case (state_q)
                S_IDLE: if (cmd_fire) begin
                    rsp_tag <= cmd_tag;
                    rsp_status <= destination_ok ? OK : BAD_DST;
                    rsp_source_valid <= 0;
                    rsp_source_status <= '0;
                    rsp_zlib_status <= '0;
                    rsp_raw_error <= '0;
                    rsp_source_transferred_bytes <= '0;
                    rsp_source_corrected <= 0;
                    source_base_q <= cmd_source_base;
                    source_window_base_q <= cmd_source_window_base;
                    source_window_end_q <= cmd_source_window_end;
                    input_bytes_q <= cmd_input_bytes;
                    destination_beat_q <= cmd_dst_addr[30:6];
                    staged_data_q <= '0;
                    staged_bytes_q <= '0;
                    staged_last_q <= 0;
                    // A stray coincident with real admission belongs to
                    // this attempt for fail-closed purposes, not as an ACK.
                    suspect_q <= write_foreign;
                    state_q <= destination_ok ? S_SOURCE_OFFER : S_HELD;
                end
                S_SOURCE_OFFER: if (source_cmd_fire)
                    state_q <= S_SOURCE_COLLECT;
                S_SOURCE_COLLECT: begin
                    if (stage_byte) begin
                        staged_data_q[{staged_bytes_q[5:0], 3'b000} +: 8] <= source_out_data;
                        staged_bytes_q <= staged_after;
                        staged_last_q <= last_after;
                    end
                    // The real matching source still owes a terminal if a
                    // foreign tag was drained, even on a poisoned attempt.
                    if (source_owned_terminal) begin
                        rsp_source_valid <= 1;
                        rsp_source_status <= source_rsp_status;
                        rsp_zlib_status <= source_rsp_zlib_status;
                        rsp_raw_error <= source_rsp_raw_error;
                        rsp_source_transferred_bytes <= source_rsp_transferred_bytes;
                        rsp_source_corrected <= source_rsp_source_corrected;
                        if (source_allows_write) begin
                            state_q <= S_WRITE_OFFER;
                        end else begin
                            rsp_status <= (suspect_q || current_fault) ? PROTOCOL_FAIL : SOURCE_FAIL;
                            state_q <= S_HELD;
                        end
                    end
                end
                S_WRITE_OFFER: if (write_req_fire) begin
                    // Never retract a presented request on a late stray.
                    // Record the actual accepted tag and wait for its echo.
                    owned_write_tag_q <= next_write_tag_q;
                    next_write_tag_q <= next_write_tag_q + CLIENT_TAG_BITS'(1);
                    state_q <= S_WRITE_WAIT;
                end
                S_WRITE_WAIT: if (write_owned_terminal) begin
                    rsp_status <= write_confirms_record ? OK
                               : (suspect_q || bad_write_terminal) ? PROTOCOL_FAIL : WRITE_FAIL;
                    state_q <= S_HELD;
                end
                S_HELD: if (rsp_ready)
                    state_q <= S_IDLE;
                default: state_q <= S_IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        wr_req_valid |-> rsp_source_valid && rsp_source_status == SRC_OK
        && rsp_zlib_status == 0 && rsp_raw_error == 0 && rsp_source_transferred_bytes == 32'd64
        && staged_bytes_q == RECORD_BYTES && staged_last_q && (&wr_req_strobe));
    assert property (@(posedge clk) disable iff (reset)
        wr_req_valid && !wr_req_ready |=> wr_req_valid
        && $stable({wr_req_op, wr_req_beat, wr_req_tag, wr_req_data, wr_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_WRITE_WAIT && !write_owned_terminal |=> state_q == S_WRITE_WAIT);
    assert property (@(posedge clk) disable iff (reset)
        $rose(rsp_valid) && rsp_status == OK |-> $past(write_confirms_record));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
        $stable({rsp_tag, rsp_status, rsp_source_valid, rsp_source_status, rsp_zlib_status, rsp_raw_error,
                 rsp_source_transferred_bytes, rsp_source_corrected, rsp_committed_bytes}));
`endif
endmodule
