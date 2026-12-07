// SPDX-License-Identifier: Apache-2.0

// Opt-in import of one compressed native MXFP4 A beat. The physical beat
// is reserved privately for this owner until the downstream lease releases.
// An accepted preparation result means that the A beat was acknowledged
// and the joined lease was accepted, not that B or arithmetic completed.
module VX_de_zlib_mxfp4_a_import #(
    parameter integer CLIENT_TAG_BITS = 7,
    parameter logic [CLIENT_TAG_BITS-1:0] READ_TAG = CLIENT_TAG_BITS'(8'h50)
) (
    input  wire                       clk,
    input  wire                       reset,

    input  wire                       cmd_valid,
    output wire                       cmd_ready,
    input  wire [7:0]                 cmd_tag,
    input  wire [31:0]                cmd_a_source_base,
    input  wire [31:0]                cmd_a_source_window_base,
    input  wire [31:0]                cmd_a_source_window_end,
    input  wire [31:0]                cmd_a_input_bytes,
    input  wire [31:0]                cmd_a_dst_addr,
    input  wire [31:0]                cmd_b_window_base,
    input  wire [31:0]                cmd_b_window_end,
    input  wire [31:0]                cmd_b_source_base,
    input  wire [31:0]                cmd_b_input_bytes,
    input  wire [31:0]                cmd_b_weight_base,
    input  wire [31:0]                cmd_b_raw_scale_base,
    input  wire [31:0]                cmd_b_mx_base,

    // Ready is the common admission of the actual publisher, B reader and
    // reducer. Only this accepted edge launches their matching contexts.
    output wire                       launch_valid,
    input  wire                       launch_ready,
    output wire [7:0]                 launch_tag,
    output wire [30:0]                launch_a_base,
    output wire [15:0]                launch_n_columns,
    output wire [15:0]                launch_logical_k,
    output wire [30:0]                launch_b_source_base,
    output wire [31:0]                launch_b_input_bytes,
    output wire [30:0]                launch_b_weight_base,
    output wire [31:0]                launch_b_weight_capacity,
    output wire [30:0]                launch_b_raw_scale_base,
    output wire [31:0]                launch_b_raw_scale_capacity,
    output wire [30:0]                launch_b_mx_base,
    output wire [31:0]                launch_b_mx_capacity,

    // The caller drives fire only on the true joined downstream release.
    input  wire                       lease_release_fire,
    input  wire [7:0]                 lease_release_tag,
    output wire                       lease_release_allow,

    output wire                       prep_rsp_valid,
    input  wire                       prep_rsp_ready,
    output wire [7:0]                 prep_rsp_tag,
    output wire [2:0]                 prep_rsp_status,
    output wire                       prep_rsp_record_valid,
    output wire [2:0]                 prep_rsp_record_status,
    output wire                       prep_rsp_source_valid,
    output wire [2:0]                 prep_rsp_source_status,
    output wire [2:0]                 prep_rsp_zlib_status,
    output wire [2:0]                 prep_rsp_raw_error,
    output wire [31:0]                prep_rsp_source_transferred_bytes,
    output wire                       prep_rsp_source_corrected,
    output wire [6:0]                 prep_rsp_committed_bytes,
    output wire                       protocol_fault,

    // Two dedicated clients of the caller's same physical beat guard.
    // The real A reader still checks each row's native padding and status;
    // a zlib/result success alone is not evidence of valid A arithmetic.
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
    input  wire                       wr_rsp_error
);
    localparam [2:0] PREP_OK = 3'd0, BAD_LAYOUT = 3'd1, A_BAD_DST = 3'd2,
                     A_SOURCE_FAIL = 3'd3, A_WRITE_FAIL = 3'd4, A_PROTOCOL = 3'd5;
    localparam [2:0] RECORD_OK = 3'd0, RECORD_BAD_DST = 3'd1, RECORD_SOURCE_FAIL = 3'd2,
                     RECORD_WRITE_FAIL = 3'd3, RECORD_PROTOCOL = 3'd4;
    localparam [2:0] SOURCE_OK = 3'd0, SOURCE_BAD_LENGTH = 3'd1, SOURCE_BAD_SPAN = 3'd2,
                     SOURCE_DECODE_ERROR = 3'd5;
    localparam [2:0] ZLIB_RAW_ERROR = 3'd4, ZLIB_BAD_ADLER = 3'd5;
    localparam [6:0] A_BYTES = 7'd64;
    localparam [31:0] WEIGHT_BYTES = 32'd512, RAW_BYTES = 32'd32, MX_BYTES = 32'd128;
    localparam [33:0] APERTURE_END = 34'd2147483648;

    typedef enum logic [2:0] {
        IDLE, RECORD_OFFER, RECORD_WAIT, LEASE_OFFER, PREP_HELD, LEASE_LIVE, QUARANTINE
    } state_t;
    state_t state_q;

    // Widen before adding lengths and before rounding the B input end.
    // The full beat footprints of a 32-byte raw-scale write and of the
    // unaligned AF4S input matter, not just their live byte subranges.
    function automatic logic inside_span(
        input logic [33:0] lo, hi, window_lo, window_hi
    );
        return lo < hi && window_lo <= lo && hi <= window_hi;
    endfunction

    function automatic logic overlap(
        input logic [33:0] lo0, hi0, lo1, hi1
    );
        return lo0 < hi1 && lo1 < hi0;
    endfunction

    function automatic logic valid_window(input logic [33:0] lo, hi);
        return lo[5:0] == 0 && hi[5:0] == 0 && lo < hi && hi <= APERTURE_END;
    endfunction

    wire [33:0] a_src_window_lo = {2'b00, cmd_a_source_window_base};
    wire [33:0] a_src_window_hi = {2'b00, cmd_a_source_window_end};
    wire [33:0] a_src_lo = {2'b00, cmd_a_source_base};
    wire [33:0] a_src_hi = a_src_lo + {2'b00, cmd_a_input_bytes};
    wire [33:0] a_dst_lo = {2'b00, cmd_a_dst_addr};
    wire [33:0] a_dst_hi = a_dst_lo + 34'(A_BYTES);
    wire [33:0] b_window_lo = {2'b00, cmd_b_window_base};
    wire [33:0] b_window_hi = {2'b00, cmd_b_window_end};
    wire [33:0] b_frame_first = {2'b00, cmd_b_source_base[31:6], 6'b0};
    wire [33:0] b_frame_last = ({2'b00, cmd_b_source_base} + {2'b00, cmd_b_input_bytes} + 34'd63) & ~34'd63;
    wire [33:0] b_weight_lo = {2'b00, cmd_b_weight_base};
    wire [33:0] b_weight_hi = b_weight_lo + 34'(WEIGHT_BYTES);
    wire [33:0] b_raw_lo = {2'b00, cmd_b_raw_scale_base};
    wire [33:0] b_raw_reserved_hi = b_raw_lo + 34'd64;
    wire [33:0] b_mx_lo = {2'b00, cmd_b_mx_base};
    wire [33:0] b_mx_hi = b_mx_lo + 34'(MX_BYTES);

    wire b_spans_ok = cmd_b_input_bytes >= 32'd72 && cmd_b_input_bytes <= 32'd584
                   && b_weight_lo[5:0] == 0 && b_raw_lo[5:0] == 0 && b_mx_lo[5:0] == 0
                   && inside_span(b_frame_first, b_frame_last, b_window_lo, b_window_hi)
                   && inside_span(b_weight_lo, b_weight_hi, b_window_lo, b_window_hi)
                   && inside_span(b_raw_lo, b_raw_reserved_hi, b_window_lo, b_window_hi)
                   && inside_span(b_mx_lo, b_mx_hi, b_window_lo, b_window_hi)
                   && !overlap(b_frame_first, b_frame_last, b_weight_lo, b_weight_hi)
                   && !overlap(b_frame_first, b_frame_last, b_raw_lo, b_raw_reserved_hi)
                   && !overlap(b_frame_first, b_frame_last, b_mx_lo, b_mx_hi)
                   && !overlap(b_weight_lo, b_weight_hi, b_raw_lo, b_raw_reserved_hi)
                   && !overlap(b_weight_lo, b_weight_hi, b_mx_lo, b_mx_hi)
                   && !overlap(b_raw_lo, b_raw_reserved_hi, b_mx_lo, b_mx_hi);
    wire layout_ok = valid_window(a_src_window_lo, a_src_window_hi)
                  && cmd_a_input_bytes >= 32'd8
                  && inside_span(a_src_lo, a_src_hi, a_src_window_lo, a_src_window_hi)
                  && a_dst_lo[5:0] == 0 && a_dst_hi <= APERTURE_END
                  && valid_window(b_window_lo, b_window_hi) && b_spans_ok
                  && !overlap(a_src_window_lo, a_src_window_hi, a_dst_lo, a_dst_hi)
                  && !overlap(a_src_window_lo, a_src_window_hi, b_window_lo, b_window_hi)
                  && !overlap(a_dst_lo, a_dst_hi, b_window_lo, b_window_hi);

    logic [7:0] job_tag_q;
    logic [31:0] a_src_q, a_src_window_base_q, a_src_window_end_q, a_input_q, a_dst_end_q;
    logic [30:0] a_dst_q, b_src_q, b_weight_q, b_raw_q, b_mx_q;
    logic [31:0] b_input_q;

    logic [2:0] prep_status_q, record_status_q, source_status_q, zlib_status_q, raw_error_q;
    logic detail_valid_q, source_valid_q, source_corrected_q;
    logic [31:0] source_bytes_q;
    logic [6:0] committed_bytes_q;
    logic record_suspect_q, local_fault_q;

    assign cmd_ready = !reset && state_q == IDLE;
    wire cmd_fire = cmd_valid && cmd_ready;
    wire record_cmd_valid = !reset && state_q == RECORD_OFFER;
    wire record_cmd_ready;
    wire record_cmd_fire = record_cmd_valid && record_cmd_ready;
    wire record_rsp_valid, record_rsp_source_valid, record_rsp_source_corrected;
    wire [7:0] record_rsp_tag;
    wire [2:0] record_rsp_status, record_rsp_source_status, record_rsp_zlib_status, record_rsp_raw_error;
    wire [31:0] record_rsp_source_transferred_bytes;
    wire [6:0] record_rsp_committed_bytes;
    wire record_child_source_fault, record_child_store_fault;
    wire record_child_fault = record_child_source_fault || record_child_store_fault;

    wire record_rsp_ready = !reset && state_q == RECORD_WAIT;
    wire record_rsp_fire = record_rsp_valid && record_rsp_ready;
    wire record_owned = record_rsp_fire && record_rsp_tag == job_tag_q;
    wire record_foreign = record_rsp_fire && !record_owned;
    wire record_unexpected = !reset && record_rsp_valid && !record_rsp_ready;

    wire source_codec_clean = record_rsp_zlib_status == 0 && record_rsp_raw_error == 0;
    wire source_clean = record_rsp_source_valid && record_rsp_source_status == SOURCE_OK
                     && source_codec_clean && record_rsp_source_transferred_bytes == 32'(A_BYTES);
    wire source_absent = !record_rsp_source_valid && record_rsp_source_status == SOURCE_OK
                      && source_codec_clean && record_rsp_source_transferred_bytes == 0
                      && !record_rsp_source_corrected;
    wire source_preflight = record_rsp_source_status == SOURCE_BAD_LENGTH
                         || record_rsp_source_status == SOURCE_BAD_SPAN;
    wire source_diag_ok = record_rsp_source_status == SOURCE_DECODE_ERROR
                        ? (record_rsp_zlib_status != 0 && record_rsp_zlib_status <= ZLIB_BAD_ADLER
                        && ((record_rsp_zlib_status == ZLIB_RAW_ERROR) == (record_rsp_raw_error != 0)))
                        : source_codec_clean;
    wire source_failed = record_rsp_source_valid && record_rsp_source_status != SOURCE_OK
                      && record_rsp_source_status <= SOURCE_DECODE_ERROR && source_diag_ok
                      && record_rsp_source_transferred_bytes <= 32'(A_BYTES)
                      && (!source_preflight || record_rsp_source_transferred_bytes == 0)
                      && !record_rsp_source_corrected;
    wire record_shape_ok = (record_rsp_status == RECORD_OK && source_clean && record_rsp_committed_bytes == A_BYTES)
                        || (record_rsp_committed_bytes == 0
                         && ((record_rsp_status == RECORD_BAD_DST && source_absent)
                          || (record_rsp_status == RECORD_SOURCE_FAIL && source_failed)
                          || (record_rsp_status == RECORD_WRITE_FAIL && source_clean)));
    // Even a matching child protocol-failure code is untrusted. Do not
    // publish its optional source details or ordinary ownership credit.
    wire trusted_record = record_owned && record_rsp_status != RECORD_PROTOCOL
                       && record_shape_ok && !record_suspect_q && !record_child_fault;

    assign launch_valid = !reset && state_q == LEASE_OFFER;
    wire launch_fire = launch_valid && launch_ready;
    assign launch_tag = launch_valid ? job_tag_q : '0;
    assign launch_a_base = launch_valid ? a_dst_q : '0;
    assign launch_n_columns = 16'd16;
    assign launch_logical_k = 16'd64;
    assign launch_b_source_base = launch_valid ? b_src_q : '0;
    assign launch_b_input_bytes = launch_valid ? b_input_q : '0;
    assign launch_b_weight_base = launch_valid ? b_weight_q : '0;
    assign launch_b_weight_capacity = WEIGHT_BYTES;
    assign launch_b_raw_scale_base = launch_valid ? b_raw_q : '0;
    assign launch_b_raw_scale_capacity = RAW_BYTES;
    assign launch_b_mx_base = launch_valid ? b_mx_q : '0;
    assign launch_b_mx_capacity = MX_BYTES;

    assign lease_release_allow = !reset && state_q == LEASE_LIVE && lease_release_tag == job_tag_q;
    wire release_fire = lease_release_fire && lease_release_allow;
    wire wrong_release = !reset && lease_release_fire && !lease_release_allow;

    assign prep_rsp_valid = !reset && state_q == PREP_HELD;
    wire prep_rsp_fire = prep_rsp_valid && prep_rsp_ready;
    assign prep_rsp_tag = prep_rsp_valid ? job_tag_q : '0;
    assign prep_rsp_status = prep_rsp_valid ? prep_status_q : '0;
    assign prep_rsp_record_valid = prep_rsp_valid && detail_valid_q;
    assign prep_rsp_record_status = prep_rsp_record_valid ? record_status_q : '0;
    assign prep_rsp_source_valid = prep_rsp_record_valid && source_valid_q;
    assign prep_rsp_source_status = prep_rsp_source_valid ? source_status_q : '0;
    assign prep_rsp_zlib_status = prep_rsp_source_valid ? zlib_status_q : '0;
    assign prep_rsp_raw_error = prep_rsp_source_valid ? raw_error_q : '0;
    assign prep_rsp_source_transferred_bytes = prep_rsp_source_valid ? source_bytes_q : '0;
    assign prep_rsp_source_corrected = prep_rsp_source_valid && source_corrected_q;
    assign prep_rsp_committed_bytes = prep_rsp_record_valid ? committed_bytes_q : '0;
    assign protocol_fault = local_fault_q || record_child_fault;

    VX_de_zlib_guarded_record_commit #(.CLIENT_TAG_BITS(CLIENT_TAG_BITS), .READ_TAG(READ_TAG)) u_record (
        .clk, .reset,
        .cmd_valid(record_cmd_valid), .cmd_ready(record_cmd_ready), .cmd_tag(job_tag_q),
        .cmd_source_base(a_src_q), .cmd_source_window_base(a_src_window_base_q),
        .cmd_source_window_end(a_src_window_end_q), .cmd_input_bytes(a_input_q),
        .cmd_dst_addr({1'b0, a_dst_q}), .cmd_dst_window_base({1'b0, a_dst_q}), .cmd_dst_window_end(a_dst_end_q),
        .rd_req_valid, .rd_req_ready, .rd_req_op, .rd_req_beat, .rd_req_tag, .rd_req_data, .rd_req_strobe,
        .rd_rsp_valid, .rd_rsp_ready, .rd_rsp_op, .rd_rsp_tag, .rd_rsp_data, .rd_rsp_corrected, .rd_rsp_error,
        .wr_req_valid, .wr_req_ready, .wr_req_op, .wr_req_beat, .wr_req_tag, .wr_req_data, .wr_req_strobe,
        .wr_rsp_valid, .wr_rsp_ready, .wr_rsp_op, .wr_rsp_tag, .wr_rsp_data, .wr_rsp_corrected, .wr_rsp_error,
        .rsp_valid(record_rsp_valid), .rsp_ready(record_rsp_ready), .rsp_tag(record_rsp_tag),
        .rsp_status(record_rsp_status), .rsp_source_valid(record_rsp_source_valid),
        .rsp_source_status(record_rsp_source_status), .rsp_zlib_status(record_rsp_zlib_status),
        .rsp_raw_error(record_rsp_raw_error), .rsp_source_transferred_bytes(record_rsp_source_transferred_bytes),
        .rsp_source_corrected(record_rsp_source_corrected), .rsp_committed_bytes(record_rsp_committed_bytes),
        .source_protocol_fault(record_child_source_fault), .store_protocol_fault(record_child_store_fault)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            job_tag_q <= '0;
            {a_src_q, a_src_window_base_q, a_src_window_end_q, a_input_q, a_dst_end_q} <= '0;
            {a_dst_q, b_src_q, b_weight_q, b_raw_q, b_mx_q, b_input_q} <= '0;
            {prep_status_q, record_status_q, source_status_q, zlib_status_q, raw_error_q} <= '0;
            {detail_valid_q, source_valid_q, source_corrected_q, source_bytes_q, committed_bytes_q} <= '0;
            record_suspect_q <= 0;
            local_fault_q <= 0;
        end else begin
            if (record_foreign || record_unexpected || wrong_release || (record_owned && !trusted_record))
                local_fault_q <= 1;

            case (state_q)
                IDLE: if (cmd_fire) begin
                    job_tag_q <= cmd_tag;
                    record_suspect_q <= 0;
                    {record_status_q, source_status_q, zlib_status_q, raw_error_q} <= '0;
                    {detail_valid_q, source_valid_q, source_corrected_q, source_bytes_q, committed_bytes_q} <= '0;
                    if (record_child_fault || record_unexpected) begin
                        prep_status_q <= A_PROTOCOL;
                        state_q <= PREP_HELD;
                    end else if (!layout_ok) begin
                        prep_status_q <= BAD_LAYOUT;
                        state_q <= PREP_HELD;
                    end else begin
                        a_src_q <= cmd_a_source_base;
                        a_src_window_base_q <= cmd_a_source_window_base;
                        a_src_window_end_q <= cmd_a_source_window_end;
                        a_input_q <= cmd_a_input_bytes;
                        a_dst_q <= cmd_a_dst_addr[30:0];
                        a_dst_end_q <= a_dst_hi[31:0];
                        b_src_q <= cmd_b_source_base[30:0];
                        b_input_q <= cmd_b_input_bytes;
                        b_weight_q <= cmd_b_weight_base[30:0];
                        b_raw_q <= cmd_b_raw_scale_base[30:0];
                        b_mx_q <= cmd_b_mx_base[30:0];
                        prep_status_q <= PREP_OK;
                        state_q <= RECORD_OFFER;
                    end
                end
                RECORD_OFFER: begin
                    if (record_unexpected)
                        record_suspect_q <= 1;
                    if (record_cmd_fire)
                        state_q <= RECORD_WAIT;
                end
                RECORD_WAIT: begin
                    // A foreign return cannot pay the real child debt. A
                    // poisoned operation still waits for its owned terminal;
                    // if it never arrives the caller needs coordinated reset.
                    if (record_foreign)
                        record_suspect_q <= 1;
                    if (record_owned) begin
                        if (!trusted_record) begin
                            prep_status_q <= A_PROTOCOL;
                            state_q <= PREP_HELD;
                        end else begin
                            detail_valid_q <= 1;
                            record_status_q <= record_rsp_status;
                            source_valid_q <= record_rsp_source_valid;
                            source_status_q <= record_rsp_source_status;
                            zlib_status_q <= record_rsp_zlib_status;
                            raw_error_q <= record_rsp_raw_error;
                            source_bytes_q <= record_rsp_source_transferred_bytes;
                            source_corrected_q <= record_rsp_source_corrected;
                            committed_bytes_q <= record_rsp_committed_bytes;
                            if (record_rsp_status == RECORD_OK) begin
                                state_q <= LEASE_OFFER;
                            end else begin
                                case (record_rsp_status)
                                    RECORD_BAD_DST:     prep_status_q <= A_BAD_DST;
                                    RECORD_SOURCE_FAIL: prep_status_q <= A_SOURCE_FAIL;
                                    RECORD_WRITE_FAIL:  prep_status_q <= A_WRITE_FAIL;
                                    default:            prep_status_q <= A_PROTOCOL;
                                endcase
                                state_q <= PREP_HELD;
                            end
                        end
                    end
                end
                LEASE_OFFER: if (launch_fire)
                    state_q <= PREP_HELD;
                PREP_HELD: if (prep_rsp_fire)
                    state_q <= prep_status_q == PREP_OK ? LEASE_LIVE : IDLE;
                LEASE_LIVE: if (release_fire)
                    state_q <= IDLE;
                QUARANTINE: begin end
                default: begin
                    local_fault_q <= 1;
                    state_q <= QUARANTINE;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        launch_valid |-> detail_valid_q && record_status_q == RECORD_OK && committed_bytes_q == A_BYTES);
    assert property (@(posedge clk) disable iff (reset)
        launch_valid && !launch_ready |=> launch_valid
        && $stable({launch_tag, launch_a_base, launch_b_source_base, launch_b_input_bytes,
                    launch_b_weight_base, launch_b_raw_scale_base, launch_b_mx_base}));
    assert property (@(posedge clk) disable iff (reset)
        launch_fire |=> prep_rsp_valid && prep_rsp_status == PREP_OK);
    assert property (@(posedge clk) disable iff (reset)
        prep_rsp_valid && !prep_rsp_ready |=> prep_rsp_valid
        && $stable({prep_rsp_tag, prep_rsp_status, prep_rsp_record_valid, prep_rsp_record_status,
                    prep_rsp_source_valid, prep_rsp_source_status, prep_rsp_zlib_status, prep_rsp_raw_error,
                    prep_rsp_source_transferred_bytes, prep_rsp_source_corrected, prep_rsp_committed_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        prep_rsp_valid && prep_rsp_status != PREP_OK |-> prep_rsp_committed_bytes == 0);
    assert property (@(posedge clk) disable iff (reset)
        record_foreign |=> state_q == RECORD_WAIT && !launch_valid);
    assert property (@(posedge clk) disable iff (reset)
        state_q == LEASE_LIVE && !release_fire |=> state_q == LEASE_LIVE);
    assert property (@(posedge clk) disable iff (reset)
        release_fire |=> cmd_ready);
`endif
endmodule
