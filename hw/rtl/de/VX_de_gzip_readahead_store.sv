// SPDX-License-Identifier: Apache-2.0
//
// Opt-in read-ahead gzip record commit: one 64-byte beat by default, or
// exactly two full beats. The verifier owns the checked record until its
// successful transfer admits the lower WRITE and, in the two-beat mode,
// captures the upper beat. Only the exact clean lower ACK authorizes the
// upper WRITE. Only exact clean terminals increase acknowledged credit.
//
// The caller owns exclusive source and destination allocations and binds
// both source ports and the writer to distinct clients of the same guard.
// Reset is coordinated with the verifier, guard and native/PHY. Finite
// tags do not identify identical replays. A failed attempt conserves an
// already acknowledged prefix, not a memory snapshot or rollback. This
// is not a partial-strobe, retry or atomic two-beat publication path.
module VX_de_gzip_readahead_store #(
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
    input  wire [ADDR_WIDTH-1:0]                    cmd_dst_addr,
    input  wire [WINDOW_BITS-1:0]                  cmd_dst_window_base,
    input  wire [WINDOW_BITS-1:0]                  cmd_dst_window_end,

    output wire [1:0]                               rd_req_valid,
    input  wire [1:0]                               rd_req_ready,
    output wire [1:0][1:0]                          rd_req_op,
    output wire [1:0][HBM_ADDR_WIDTH-1:0]            rd_req_beat,
    output wire [1:0][GUARD_TAG_BITS-1:0]           rd_req_tag,
    output wire [1:0][511:0]                        rd_req_data,
    output wire [1:0][63:0]                         rd_req_strobe,
    input  wire [1:0]                               rd_rsp_valid,
    output wire [1:0]                               rd_rsp_ready,
    input  wire [1:0][1:0]                          rd_rsp_op,
    input  wire [1:0][GUARD_TAG_BITS-1:0]           rd_rsp_tag,
    input  wire [1:0][511:0]                        rd_rsp_data,
    input  wire [1:0]                               rd_rsp_corrected,
    input  wire [1:0]                               rd_rsp_error,

    output wire                                     wr_req_valid,
    input  wire                                     wr_req_ready,
    output wire [1:0]                               wr_req_op,
    output wire [HBM_ADDR_WIDTH-1:0]                wr_req_beat,
    output wire [GUARD_TAG_BITS-1:0]                wr_req_tag,
    output wire [511:0]                             wr_req_data,
    output wire [63:0]                              wr_req_strobe,
    input  wire                                     wr_rsp_valid,
    output wire                                     wr_rsp_ready,
    input  wire [1:0]                               wr_rsp_op,
    input  wire [GUARD_TAG_BITS-1:0]                wr_rsp_tag,
    input  wire [511:0]                             wr_rsp_data,
    input  wire                                     wr_rsp_corrected,
    input  wire                                     wr_rsp_error,

    output wire                                     rsp_valid,
    input  wire                                     rsp_ready,
    output logic [JOB_TAG_BITS-1:0]                 rsp_tag,
    output logic [2:0]                              rsp_status,
    output logic                                    rsp_verify_valid,
    output logic [1:0]                              rsp_verify_status,
    output logic                                    rsp_source_valid,
    output logic [1:0]                              rsp_source_status,
    output logic [31:0]                             rsp_source_bytes,
    output logic                                    rsp_source_prefix_corrected,
    output logic                                    rsp_gzip_valid,
    output logic [2:0]                              rsp_gzip_status,
    output logic [2:0]                              rsp_raw_error,
    output logic [RECORD_COUNT_BITS-1:0]             rsp_staged_bytes,
    output wire [RECORD_COUNT_BITS-1:0]              rsp_committed_bytes,

    output wire [1:0]                               rd_guard_protocol_fault,
    output wire                                     source_protocol_fault,
    output wire                                     verify_protocol_fault,
    output logic                                    store_protocol_fault
);
    localparam [2:0] OK = 3'd0, BAD_SCOPE = 3'd1, RECORD_FAIL = 3'd2,
                     WRITE_FAIL = 3'd3, PROTOCOL_FAIL = 3'd4;
    localparam [1:0] VERIFY_OK = 2'd0, SOURCE_OK = 2'd0, GUARD_WRITE = 2'd1;
    localparam [2:0] GZIP_OK = 3'd0;
    localparam integer BEAT_BYTES = 64;
    localparam bit TWO_BEATS = RECORD_BYTES == 128;
    localparam bit RECORD_GEOMETRY_OK = RECORD_BYTES == BEAT_BYTES || TWO_BEATS;
    localparam [RECORD_COUNT_BITS-1:0] RECORD_LENGTH = RECORD_COUNT_BITS'(RECORD_BYTES);
    localparam integer APERTURE_BITS = (ADDR_WIDTH < HBM_ADDR_WIDTH + 6) ? ADDR_WIDTH : HBM_ADDR_WIDTH + 6;
    localparam integer WIDE_BITS = ((ADDR_WIDTH > WINDOW_BITS) ? ADDR_WIDTH : WINDOW_BITS) + 1;
    localparam [WIDE_BITS-1:0] APERTURE_END = WIDE_BITS'(1) << APERTURE_BITS;

    if (!RECORD_GEOMETRY_OK) begin : g_bad_record_geometry
        initial $fatal(1, "VX_de_gzip_readahead_store: RECORD_BYTES must be 64 or 128");
    end

    typedef enum logic [2:0] {
        S_IDLE, S_VERIFY_OFFER, S_VERIFY_WAIT, S_WRITE_OFFER,
        S_WRITE_WAIT, S_HELD, S_QUARANTINE, S_UPPER_OFFER
    } state_t;
    state_t state_q;

    logic [ADDR_WIDTH-1:0] base_q;
    logic [31:0] input_bytes_q;
    logic [WINDOW_BITS-1:0] source_window_base_q, source_window_end_q;
    logic [HBM_ADDR_WIDTH-1:0] dst_beat_q;
    logic [GUARD_TAG_BITS-1:0] next_write_tag_q, owned_write_tag_q;
    logic suspect_q;

    function automatic logic valid_grant(input logic [WINDOW_BITS-1:0] base_addr, end_addr);
        return base_addr[5:0] == 0 && end_addr[5:0] == 0 && base_addr < end_addr
            && WIDE_BITS'(end_addr) <= APERTURE_END;
    endfunction

    wire [WIDE_BITS-1:0] dst_start = WIDE_BITS'(cmd_dst_addr);
    wire [WIDE_BITS-1:0] dst_end = dst_start + WIDE_BITS'(RECORD_BYTES);
    // Prove disjointness from the entire trusted source grant, not just
    // the compressed bytes of this job. The verifier still owns the
    // requested compressed subrange, member and integrity checks.
    wire scope_ok = valid_grant(cmd_window_base, cmd_window_end)
                 && valid_grant(cmd_dst_window_base, cmd_dst_window_end)
                 && cmd_dst_addr[5:0] == 0
                 && dst_start >= WIDE_BITS'(cmd_dst_window_base)
                 && dst_end <= WIDE_BITS'(cmd_dst_window_end)
                 && (dst_end <= WIDE_BITS'(cmd_window_base) || dst_start >= WIDE_BITS'(cmd_window_end));

    wire verify_cmd_valid = !reset && state_q == S_VERIFY_OFFER;
    wire verify_cmd_ready;
    wire verify_cmd_fire = verify_cmd_valid && verify_cmd_ready;
    wire verify_rsp_valid, verify_rsp_ready;
    wire [JOB_TAG_BITS-1:0] verify_rsp_tag;
    wire [1:0] verify_rsp_status, verify_rsp_source_status;
    wire [RECORD_WIDTH-1:0] verify_rsp_record;
    wire verify_rsp_source_valid, verify_rsp_source_prefix_corrected;
    wire [31:0] verify_rsp_source_bytes;
    wire verify_rsp_gzip_valid;
    wire [2:0] verify_rsp_gzip_status, verify_rsp_raw_error;
    wire [RECORD_COUNT_BITS-1:0] verify_rsp_staged_bytes;
    wire verify_rsp_fire = verify_rsp_valid && verify_rsp_ready;
    wire verify_rsp_owned = (state_q == S_VERIFY_WAIT || state_q == S_WRITE_OFFER)
                         && verify_rsp_tag == rsp_tag;
    wire verify_foreign = verify_rsp_valid && !verify_rsp_owned;
    wire verify_good_shape = verify_rsp_source_valid && verify_rsp_source_status == SOURCE_OK
                          && verify_rsp_source_bytes == input_bytes_q
                          && verify_rsp_gzip_valid && verify_rsp_gzip_status == GZIP_OK
                          && verify_rsp_raw_error == 0 && verify_rsp_staged_bytes == RECORD_LENGTH;
    wire bad_verify_payload = verify_rsp_status == VERIFY_OK ? !verify_good_shape : verify_rsp_record != 0;

    // The source diagnostics are independently sticky. In the new mode
    // they prevent new permissions, but cannot retract a held offer.
    wire upstream_fault = TWO_BEATS
                        && ((|rd_guard_protocol_fault) || source_protocol_fault || verify_protocol_fault);
    assign cmd_ready = !reset && RECORD_GEOMETRY_OK && state_q == S_IDLE
                    && (!TWO_BEATS || !(upstream_fault || store_protocol_fault || wr_rsp_valid || verify_rsp_valid));
    wire cmd_fire = cmd_valid && cmd_ready;

    // Lower: borrow from the held verified result and take it only on the
    // common request edge. Upper: offer solely from private captured data
    // after the accepted lower terminal. Neither offer is fault-retractable.
    wire lower_write_valid = !reset && state_q == S_WRITE_OFFER && verify_rsp_valid && verify_rsp_owned;
    wire upper_write_valid = !reset && TWO_BEATS && state_q == S_UPPER_OFFER;
    wire [511:0] held_upper_record;
    wire owed_upper;
    wire [RECORD_COUNT_BITS-1:0] acknowledged_prefix;

    assign wr_req_valid = lower_write_valid || upper_write_valid;
    assign wr_req_op = GUARD_WRITE;
    assign wr_req_beat = wr_req_valid ? dst_beat_q + HBM_ADDR_WIDTH'(upper_write_valid) : '0;
    assign wr_req_tag = wr_req_valid ? next_write_tag_q : '0;
    assign wr_req_data = lower_write_valid ? verify_rsp_record[511:0]
                       : upper_write_valid ? held_upper_record : '0;
    assign wr_req_strobe = wr_req_valid ? '1 : '0;
    wire lower_write_fire = lower_write_valid && wr_req_ready;
    wire write_req_fire = lower_write_fire || (upper_write_valid && wr_req_ready);

    assign wr_rsp_ready = !reset;
    wire write_echo_fire = wr_rsp_valid && wr_rsp_ready;
    wire write_identity = state_q == S_WRITE_WAIT && wr_rsp_op == GUARD_WRITE
                       && wr_rsp_tag == owned_write_tag_q;
    // A canonical full-beat WRITE result contains neither read data nor
    // an old-data correction flag, including on a genuine media error.
    wire write_payload_ok = !wr_rsp_corrected && wr_rsp_data == 0;
    wire write_owned_terminal = write_echo_fire && write_identity && write_payload_ok;
    wire write_foreign = write_echo_fire && !write_owned_terminal;
    wire current_fault = upstream_fault || verify_foreign || write_foreign || (verify_rsp_fire && bad_verify_payload);
    wire verify_allows_write = verify_rsp_status == VERIFY_OK && verify_good_shape
                            && !suspect_q && !write_foreign && !upstream_fault;
    wire verify_qualified = verify_rsp_valid && verify_rsp_owned && verify_allows_write;
    // A rejected verifier result doesn't require destination credit.
    // A qualified one is paid only by the actual joint lower WRITE admission.
    assign verify_rsp_ready = !reset && verify_rsp_owned
                           && ((state_q == S_VERIFY_WAIT && !verify_allows_write)
                               || (state_q == S_WRITE_OFFER && wr_req_ready));
    wire write_confirms_beat = write_owned_terminal && !wr_rsp_error && !suspect_q && !current_fault;
    wire write_confirms_record = write_confirms_beat && (!TWO_BEATS || owed_upper);

    if (TWO_BEATS) begin : g_upper
        logic [511:0] upper_record_q;
        logic upper_owed_q;
        logic [RECORD_COUNT_BITS-1:0] prefix_q;

        assign held_upper_record = upper_record_q;
        assign owed_upper = upper_owed_q;
        assign acknowledged_prefix = prefix_q;
        always_ff @(posedge clk) begin
            if (reset || cmd_fire) begin
                upper_record_q <= '0;
                upper_owed_q <= 1'b0;
                prefix_q <= '0;
            end else begin
                if (lower_write_fire)
                    upper_record_q <= verify_rsp_record[RECORD_WIDTH-1 -: 512];
                if (write_req_fire)
                    upper_owed_q <= upper_write_valid;
                else if (write_owned_terminal)
                    upper_owed_q <= 1'b0;
                if (write_confirms_beat)
                    prefix_q <= upper_owed_q ? RECORD_LENGTH : RECORD_COUNT_BITS'(BEAT_BYTES);
            end
        end
    end else begin : g_single
        assign held_upper_record = '0;
        assign owed_upper = 1'b0;
        assign acknowledged_prefix = rsp_status == OK ? RECORD_LENGTH : '0;
    end

    assign rsp_valid = !reset && state_q == S_HELD;
    assign rsp_committed_bytes = rsp_valid ? acknowledged_prefix : '0;
    wire rsp_fire = rsp_valid && rsp_ready;

    wire [55:0] unused_source_feed_audit;
    VX_de_gzip_readahead_record #(
        .ADDR_WIDTH(ADDR_WIDTH), .HBM_ADDR_WIDTH(HBM_ADDR_WIDTH), .JOB_TAG_BITS(JOB_TAG_BITS),
        .GUARD_TAG_BITS(GUARD_TAG_BITS), .READ_TAG(READ_TAG), .RECORD_BYTES(RECORD_BYTES)
    ) u_verify (
        .source_feed_audit(unused_source_feed_audit),
        .clk, .reset,
        .cmd_valid(verify_cmd_valid), .cmd_ready(verify_cmd_ready), .cmd_tag(rsp_tag),
        .cmd_base(base_q), .cmd_bytes(input_bytes_q), .cmd_window_base(source_window_base_q),
        .cmd_window_end(source_window_end_q), .source_terminal_allow(1'b1), .gzip_terminal_allow(1'b1),
        .rsp_valid(verify_rsp_valid), .rsp_ready(verify_rsp_ready), .rsp_tag(verify_rsp_tag),
        .rsp_status(verify_rsp_status), .rsp_record(verify_rsp_record), .rsp_source_valid(verify_rsp_source_valid),
        .rsp_source_status(verify_rsp_source_status), .rsp_source_bytes(verify_rsp_source_bytes),
        .rsp_source_prefix_corrected(verify_rsp_source_prefix_corrected), .rsp_gzip_valid(verify_rsp_gzip_valid),
        .rsp_gzip_status(verify_rsp_gzip_status), .rsp_raw_error(verify_rsp_raw_error),
        .rsp_staged_bytes(verify_rsp_staged_bytes),
        .guard_req_valid(rd_req_valid), .guard_req_ready(rd_req_ready), .guard_req_op(rd_req_op),
        .guard_req_beat(rd_req_beat), .guard_req_tag(rd_req_tag), .guard_req_data(rd_req_data),
        .guard_req_strobe(rd_req_strobe), .guard_rsp_valid(rd_rsp_valid), .guard_rsp_ready(rd_rsp_ready),
        .guard_rsp_op(rd_rsp_op), .guard_rsp_tag(rd_rsp_tag), .guard_rsp_data(rd_rsp_data),
        .guard_rsp_corrected(rd_rsp_corrected), .guard_rsp_error(rd_rsp_error),
        .guard_protocol_fault(rd_guard_protocol_fault), .source_protocol_fault, .protocol_fault(verify_protocol_fault)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            {base_q, input_bytes_q, source_window_base_q, source_window_end_q, dst_beat_q} <= '0;
            {next_write_tag_q, owned_write_tag_q} <= '0;
            suspect_q <= 1'b0;
            rsp_tag <= '0;
            rsp_status <= OK;
            rsp_verify_valid <= 1'b0;
            rsp_verify_status <= '0;
            rsp_source_valid <= 1'b0;
            rsp_source_status <= '0;
            rsp_source_bytes <= '0;
            rsp_source_prefix_corrected <= 1'b0;
            rsp_gzip_valid <= 1'b0;
            rsp_gzip_status <= '0;
            rsp_raw_error <= '0;
            rsp_staged_bytes <= '0;
            store_protocol_fault <= 1'b0;
        end else begin
            if (current_fault) begin
                store_protocol_fault <= 1'b1;
                if (state_q != S_IDLE && state_q != S_HELD)
                    suspect_q <= 1'b1;
            end
            if (verify_rsp_fire) begin
                rsp_verify_valid <= 1'b1;
                rsp_verify_status <= verify_rsp_status;
                rsp_source_valid <= verify_rsp_source_valid;
                rsp_source_status <= verify_rsp_source_status;
                rsp_source_bytes <= verify_rsp_source_bytes;
                rsp_source_prefix_corrected <= verify_rsp_source_prefix_corrected;
                rsp_gzip_valid <= verify_rsp_gzip_valid;
                rsp_gzip_status <= verify_rsp_gzip_status;
                rsp_raw_error <= verify_rsp_raw_error;
                rsp_staged_bytes <= verify_rsp_staged_bytes;
            end

            case (state_q)
                S_IDLE: if (cmd_fire) begin
                    rsp_tag <= cmd_tag;
                    rsp_status <= scope_ok ? OK : BAD_SCOPE;
                    rsp_verify_valid <= 1'b0;
                    rsp_verify_status <= '0;
                    rsp_source_valid <= 1'b0;
                    rsp_source_status <= '0;
                    rsp_source_bytes <= '0;
                    rsp_source_prefix_corrected <= 1'b0;
                    rsp_gzip_valid <= 1'b0;
                    rsp_gzip_status <= '0;
                    rsp_raw_error <= '0;
                    rsp_staged_bytes <= '0;
                    base_q <= cmd_base;
                    input_bytes_q <= cmd_bytes;
                    source_window_base_q <= cmd_window_base;
                    source_window_end_q <= cmd_window_end;
                    dst_beat_q <= HBM_ADDR_WIDTH'(cmd_dst_addr >> 6);
                    suspect_q <= current_fault;
                    state_q <= scope_ok ? S_VERIFY_OFFER : S_HELD;
                end else if (TWO_BEATS && current_fault) begin
                    state_q <= S_QUARANTINE;
                end
                S_VERIFY_OFFER: if (verify_cmd_fire)
                    state_q <= S_VERIFY_WAIT;
                S_VERIFY_WAIT: begin
                    if (verify_rsp_fire) begin
                        rsp_status <= (suspect_q || current_fault) ? PROTOCOL_FAIL : RECORD_FAIL;
                        state_q <= S_HELD;
                    end else if (verify_qualified) begin
                        // This is a held qualified offer, not acceptance.
                        state_q <= S_WRITE_OFFER;
                    end
                end
                S_WRITE_OFFER, S_UPPER_OFFER: if (write_req_fire) begin
                    owned_write_tag_q <= next_write_tag_q;
                    next_write_tag_q <= next_write_tag_q + GUARD_TAG_BITS'(1);
                    state_q <= S_WRITE_WAIT;
                end
                S_WRITE_WAIT: if (write_owned_terminal) begin
                    if (TWO_BEATS && write_confirms_beat && !owed_upper) begin
                        state_q <= S_UPPER_OFFER;
                    end else begin
                        rsp_status <= write_confirms_record ? OK
                                    : (suspect_q || current_fault) ? PROTOCOL_FAIL : WRITE_FAIL;
                        state_q <= S_HELD;
                    end
                end
                S_HELD: if (rsp_fire)
                    state_q <= TWO_BEATS && (store_protocol_fault || current_fault) ? S_QUARANTINE : S_IDLE;
                S_QUARANTINE: begin end
                default: begin
                    state_q <= S_QUARANTINE;
                    store_protocol_fault <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        cmd_fire && !scope_ok |=> rsp_valid && rsp_status == BAD_SCOPE && !verify_cmd_valid && !wr_req_valid);
    assert property (@(posedge clk) disable iff (reset)
        $rose(lower_write_valid) |-> $past(verify_qualified && !verify_rsp_fire));
    assert property (@(posedge clk) disable iff (reset)
        lower_write_valid |-> verify_rsp_valid && verify_rsp_owned && verify_rsp_status == VERIFY_OK
        && verify_good_shape && (&wr_req_strobe));
    assert property (@(posedge clk) disable iff (reset)
        lower_write_fire == (verify_rsp_fire && state_q == S_WRITE_OFFER));
    assert property (@(posedge clk) disable iff (reset)
        wr_req_valid && !wr_req_ready |=> wr_req_valid
        && $stable({wr_req_op, wr_req_beat, wr_req_tag, wr_req_data, wr_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_WRITE_WAIT && !write_owned_terminal |=> state_q == S_WRITE_WAIT);
    assert property (@(posedge clk) disable iff (reset)
        $rose(rsp_valid) && rsp_status == OK |-> $past(write_confirms_record));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
        $stable({rsp_tag, rsp_status, rsp_verify_valid, rsp_verify_status, rsp_source_valid,
                 rsp_source_status, rsp_source_bytes, rsp_source_prefix_corrected, rsp_gzip_valid,
                 rsp_gzip_status, rsp_raw_error, rsp_staged_bytes, rsp_committed_bytes}));

    if (TWO_BEATS) begin : g_two_beat_assertions
        assert property (@(posedge clk) disable iff (reset)
            lower_write_fire |=> state_q == S_WRITE_WAIT && !owed_upper
                && owned_write_tag_q == $past(wr_req_tag)
                && held_upper_record == $past(verify_rsp_record[RECORD_WIDTH-1 -: 512]));
        assert property (@(posedge clk) disable iff (reset)
            $rose(upper_write_valid) |-> $past(write_confirms_beat && !owed_upper));
        assert property (@(posedge clk) disable iff (reset)
            upper_write_valid |-> rsp_verify_valid && rsp_verify_status == VERIFY_OK
                && rsp_staged_bytes == RECORD_LENGTH && acknowledged_prefix == RECORD_COUNT_BITS'(BEAT_BYTES)
                && wr_req_beat == dst_beat_q + HBM_ADDR_WIDTH'(1)
                && !verify_rsp_ready && (&wr_req_strobe));
        assert property (@(posedge clk) disable iff (reset)
            upper_write_valid && write_req_fire |=> state_q == S_WRITE_WAIT && owed_upper
                && owned_write_tag_q == $past(wr_req_tag));
        assert property (@(posedge clk) disable iff (reset)
            !cmd_fire && !write_confirms_beat |=> $stable(acknowledged_prefix));
        assert property (@(posedge clk) disable iff (reset)
            write_confirms_beat |=> acknowledged_prefix
                == ($past(owed_upper) ? RECORD_LENGTH : RECORD_COUNT_BITS'(BEAT_BYTES)));
        assert property (@(posedge clk) disable iff (reset)
            write_owned_terminal && wr_rsp_error && !suspect_q && !current_fault |=> rsp_valid
                && rsp_status == WRITE_FAIL
                && rsp_committed_bytes == ($past(owed_upper) ? RECORD_COUNT_BITS'(BEAT_BYTES) : '0));
        assert property (@(posedge clk) disable iff (reset)
            rsp_valid && rsp_status == OK |-> rsp_committed_bytes == RECORD_LENGTH);
        assert property (@(posedge clk) disable iff (reset)
            rsp_valid && rsp_status != OK |-> rsp_committed_bytes == 0
                || rsp_committed_bytes == RECORD_COUNT_BITS'(BEAT_BYTES));
        assert property (@(posedge clk) disable iff (reset)
            store_protocol_fault |-> !cmd_ready);
    end
`endif
endmodule
