// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Opt-in contiguous, nonempty zlib frame -> checked CTA-local DMA rows.
// No raw codec selector: the published guarded zlib source owns all media
// requests and envelope validation. Accepted decoded bytes are provisional
// until the genuine source result AND all real bank commits are known.
module VX_dxa_v2_zlib_cta_service #(
    parameter integer NUM_CTA = 8,
    parameter integer LMEM_ADDR_WIDTH = 18,
    parameter integer LMEM_ENDPOINT_ROWS = 128,
    parameter integer HBM_TAG_WIDTH = 8,
    parameter logic [HBM_TAG_WIDTH-1:0] HBM_READ_TAG = HBM_TAG_WIDTH'(8'hd0),
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    input  wire                                          clk,
    input  wire                                          reset,

    input  wire                                          cmd_valid,
    output wire                                          cmd_ready,
    input  wire  [7:0]                                   cmd_tag,
    input  wire  [NUM_CTA-1:0]                           cmd_cta_mask,
    input  wire  [31:0]                                  cmd_source_base,
    input  wire  [31:0]                                  cmd_source_window_base,
    input  wire  [31:0]                                  cmd_source_window_end,
    input  wire  [31:0]                                  cmd_input_bytes,
    input  wire  [LMEM_ADDR_WIDTH-1:0]                   cmd_lmem_base,
    input  wire  [COUNT_WIDTH-1:0]                       cmd_output_bytes,

    // Each full physical beat read is bounded by the unchanged source's
    // trusted aligned window. Bind a dedicated, genuinely typed guard client.
    output wire                                          guard_req_valid,
    input  wire                                          guard_req_ready,
    output wire  [1:0]                                   guard_req_op,
    output wire  [24:0]                                  guard_req_beat,
    output wire  [HBM_TAG_WIDTH-1:0]                     guard_req_tag,
    output wire  [511:0]                                 guard_req_data,
    output wire  [63:0]                                  guard_req_strobe,
    input  wire                                          guard_rsp_valid,
    output wire                                          guard_rsp_ready,
    input  wire  [1:0]                                   guard_rsp_op,
    input  wire  [HBM_TAG_WIDTH-1:0]                     guard_rsp_tag,
    input  wire  [511:0]                                 guard_rsp_data,
    input  wire                                          guard_rsp_corrected,
    input  wire                                          guard_rsp_error,

    // Each physical CTA must bind directly to the stock DMA-enabled LMEM:
    // its write acceptance is the actual bank grant, with no bus reply.
    // Keep the exclusive mapping and no conflicting writers for this job.
    VX_mem_bus_if.master dma_bus_if [NUM_CTA],

    output wire  [NUM_CTA-1:0]                           cta_valid,
    input  wire  [NUM_CTA-1:0]                           cta_ready,
    output wire  [NUM_CTA-1:0][7:0]                      cta_tag,
    output wire  [NUM_CTA-1:0][1:0]                      cta_outcome,
    output wire  [NUM_CTA-1:0][COUNT_WIDTH-1:0]          cta_bytes,
    output wire                                          agg_valid,
    input  wire                                          agg_ready,
    output wire  [7:0]                                   agg_tag,
    output wire  [NUM_CTA-1:0]                           agg_cta_mask,
    output wire  [NUM_CTA-1:0]                           agg_notified_mask,
    output wire  [1:0]                                   agg_outcome,
    output wire  [3:0]                                   agg_status,
    output wire  [2:0]                                   agg_codec_status,
    output wire  [NUM_CTA-1:0][COUNT_WIDTH-1:0]          agg_bytes,

    // These supplement (not replace) the typed aggregate. Source fields
    // report a genuine matched source terminal, even if the sink failed.
    // Accepted source bytes can include discarded data; agg_bytes are only
    // real committed bytes at the corresponding CTA. All sidebands are
    // zero when there is no source record, including local destination reject.
    output wire                                          agg_source_valid,
    output wire  [2:0]                                   agg_source_status,
    output wire  [2:0]                                   agg_zlib_status,
    output wire  [2:0]                                   agg_raw_error,
    output wire  [31:0]                                  agg_source_transferred_bytes,
    output wire                                          agg_source_corrected,

    output wire                                          guard_protocol_fault,
    output wire                                          receiver_protocol_fault,
    output wire                                          dispatch_protocol_fault,
    output logic                                         store_protocol_fault
);
    localparam integer GEOM_WIDTH = LMEM_ADDR_WIDTH + 2;
    localparam integer CTA_WIDTH = NUM_CTA > 1 ? $clog2(NUM_CTA) : 1;
    localparam integer ROW_ADDR_WIDTH = LMEM_ADDR_WIDTH - 5;
    localparam [GEOM_WIDTH-1:0] LMEM_BYTES = GEOM_WIDTH'(LMEM_ENDPOINT_ROWS) << 5;
    localparam [1:0] GUARD_READ = 2'd0;
    localparam [2:0] SRC_OK = 3'd0, SRC_BAD_LENGTH = 3'd1, SRC_BAD_SPAN = 3'd2,
                     SRC_MEDIA_ERROR = 3'd3, SRC_PROTOCOL_ERROR = 3'd4, SRC_DECODE_ERROR = 3'd5;
    localparam [2:0] ZLIB_RAW_ERROR = 3'd4, ZLIB_BAD_ADLER = 3'd5;
    localparam [3:0] OK = 4'd0, BAD_DESC = 4'd1, GMEM_ERROR = 4'd3,
                     LMEM_ERROR = 4'd4, DE_ERROR = 4'd5, DE_LENGTH = 4'd6;

    if ((NUM_CTA != 1 && NUM_CTA != 3 && NUM_CTA != 8)
        || LMEM_ADDR_WIDTH < 7 || LMEM_ADDR_WIDTH > 30
        || LMEM_ENDPOINT_ROWS < 2 || LMEM_ENDPOINT_ROWS > (1 << ROW_ADDR_WIDTH)
        || (LMEM_ENDPOINT_ROWS & (LMEM_ENDPOINT_ROWS - 1)) != 0
        || (HBM_TAG_WIDTH != 7 && HBM_TAG_WIDTH != 8)) begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_zlib_cta_service: unsupported direct CTA endpoint geometry");
    end

    typedef enum logic [2:0] {S_IDLE, S_ISSUE, S_ACTIVE, S_DONE, S_DELIVER} state_t;
    typedef enum logic [1:0] {R_COLLECT, R_PICK, R_OFFER, R_COMMIT} row_state_t;
    state_t state_r;
    row_state_t row_state_r;

    logic [7:0] job_tag_r;
    logic [NUM_CTA-1:0] job_mask_r;
    logic [COUNT_WIDTH-1:0] job_bytes_r;
    logic [31:0] source_base_r, source_window_base_r, source_window_end_r, source_input_bytes_r;

    logic [COUNT_WIDTH-1:0] cursor_r;
    logic [31:0] received_bytes_r;
    logic provisional_last_r;
    logic [NUM_CTA-1:0][COUNT_WIDTH-1:0] committed_r;
    logic [ROW_ADDR_WIDTH-1:0] row_addr_r;
    logic [255:0] row_data_r;
    logic [31:0] row_strb_r;
    logic [5:0] row_bytes_r;
    logic [NUM_CTA-1:0] row_pending_r;
    logic [CTA_WIDTH-1:0] row_cta_r;

    logic read_started_r, armed_r, sink_error_r, length_fault_r;
    logic source_record_r;
    logic [2:0] source_status_r, zlib_status_r, raw_error_r;
    logic [31:0] source_transferred_r;
    logic source_corrected_r;

    wire receiver_launch_ready, dispatch_launch_ready;
    assign cmd_ready = !reset && state_r == S_IDLE && receiver_launch_ready && dispatch_launch_ready;
    wire launch_fire = cmd_valid && cmd_ready;
    wire [GEOM_WIDTH-1:0] dst_end = GEOM_WIDTH'(cmd_lmem_base) + GEOM_WIDTH'(cmd_output_bytes);
    wire dst_ok = (|cmd_cta_mask) && cmd_output_bytes != 0 && dst_end <= LMEM_BYTES;

    wire source_cmd_valid = !reset && state_r == S_ISSUE;
    wire source_cmd_ready;
    wire source_cmd_fire = source_cmd_valid && source_cmd_ready;
    wire source_out_valid, source_out_ready, source_out_last;
    wire [7:0] source_out_data;
    wire source_out_fire = source_out_valid && source_out_ready;
    wire source_rsp_valid;
    wire source_rsp_ready = !reset && state_r == S_ACTIVE && !source_record_r;
    wire [7:0] source_rsp_tag;
    wire [2:0] source_rsp_status, source_rsp_zlib_status, source_rsp_raw_error;
    wire [31:0] source_rsp_transferred_bytes;
    wire source_rsp_source_corrected;
    wire source_rsp_fire = source_rsp_valid && source_rsp_ready;
    wire source_taken = source_rsp_fire && source_rsp_tag == job_tag_r;
    wire wrong_source_tag = source_rsp_fire && !source_taken;

    // The first actual guarded READ, not source command ingress or an
    // asserted offer, creates the only expectation for this descriptor.
    // A source length/window preflight makes no READ and has no recipients.
    wire guard_read_fire = guard_req_valid && guard_req_ready && guard_req_op == GUARD_READ;
    wire expect_valid = !reset && state_r == S_ACTIVE && read_started_r && !armed_r;
    wire expect_ready;
    wire expect_fire = expect_valid && expect_ready;
    wire [7:0] expect_tag = job_tag_r;
    wire [NUM_CTA-1:0] expect_cta_mask = job_mask_r;
    wire [COUNT_WIDTH-1:0] expect_bytes = job_bytes_r;

    wire row_req_valid = !reset && state_r == S_ACTIVE && row_state_r == R_OFFER;
    wire row_req_ready;
    wire [CTA_WIDTH-1:0] row_req_id = row_cta_r;
    wire [ROW_ADDR_WIDTH-1:0] row_req_row = row_addr_r;
    wire [31:0] row_req_strb = row_strb_r;
    wire [255:0] row_req_data = row_data_r;
    wire row_req_fire = row_req_valid && row_req_ready;

    wire row_commit_valid, row_commit_error;
    wire [CTA_WIDTH-1:0] row_commit_id;
    wire row_commit_ready = !reset && state_r == S_ACTIVE && row_state_r == R_COMMIT;
    wire row_commit_fire = row_commit_valid && row_commit_ready;
    wire matched_commit = row_commit_fire && row_commit_id == row_cta_r;
    wire wrong_commit = row_commit_fire && !matched_commit;
    wire sink_failure_now = matched_commit && row_commit_error;
    wire [NUM_CTA-1:0] after_commit = row_pending_r & ~(NUM_CTA'(1) << row_cta_r);

    logic [CTA_WIDTH-1:0] selected_cta;
    logic found_cta;
    always_comb begin
        selected_cta = '0;
        found_cta = 0;
        for (integer c = 0; c < NUM_CTA; ++c) begin
            if (!found_cta && row_pending_r[c]) begin
                selected_cta = CTA_WIDTH'(c);
                found_cta = 1;
            end
        end
    end

    wire [31:0] expected_bytes = 32'(job_bytes_r);
    wire [31:0] observed_bytes = received_bytes_r + 32'(source_out_fire);
    wire [4:0] row_byte = cursor_r[4:0];
    wire source_failed = source_record_r && source_status_r != SRC_OK;
    wire discard_mode = sink_error_r || length_fault_r || source_failed;
    assign source_out_ready = !reset && state_r == S_ACTIVE && !source_record_r
                           && (discard_mode || (armed_r && row_state_r == R_COLLECT));

    // Never silently accept an early/late last in the stream we write.
    // The closed source's transferred count is independently cross-checked.
    // Failure prefixes need not have a last; a clean source terminal must.
    wire bad_output = source_out_fire && !discard_mode
                   && (received_bytes_r >= expected_bytes || GEOM_WIDTH'(cursor_r) >= LMEM_BYTES
                       || source_out_last != (observed_bytes == expected_bytes));
    wire source_preflight = source_rsp_status == SRC_BAD_LENGTH || source_rsp_status == SRC_BAD_SPAN;
    wire source_diag_exact = source_rsp_status == SRC_DECODE_ERROR
        ? (source_rsp_zlib_status != 0 && source_rsp_zlib_status <= ZLIB_BAD_ADLER
           && ((source_rsp_raw_error != 0) == (source_rsp_zlib_status == ZLIB_RAW_ERROR)))
        : (source_rsp_zlib_status == 0 && source_rsp_raw_error == 0);
    wire bad_source_result = source_taken
        && (source_rsp_status > SRC_DECODE_ERROR || !source_diag_exact
            || (source_rsp_status != SRC_OK && source_rsp_source_corrected)
            || source_rsp_transferred_bytes != observed_bytes
            || (source_preflight && (read_started_r || guard_read_fire || observed_bytes != 0))
            || (!source_preflight && !read_started_r)
            || (source_rsp_status == SRC_OK && !sink_error_r && !length_fault_r && !sink_failure_now
                && (observed_bytes != expected_bytes || !provisional_last_r)));
    // Use the actual owned source terminal, not a naked lower-level guard
    // error (which could be unrelated or still draining at the source).
    wire new_source_error = source_taken && source_rsp_status != SRC_OK;
    wire new_protocol_fault = wrong_source_tag || wrong_commit || bad_output || bad_source_result;
    wire stop_new_rows = discard_mode || sink_failure_now || new_source_error || new_protocol_fault;
    wire write_drained = row_state_r == R_COLLECT && row_bytes_r == 0 && row_pending_r == 0;

    wire [NUM_CTA-1:0] counts_complete;
    for (genvar c = 0; c < NUM_CTA; ++c) begin : g_written_count
        assign counts_complete[c] = committed_r[c] == (job_mask_r[c] ? job_bytes_r : '0);
    end

    logic [3:0] done_status;
    logic [2:0] done_codec_status;
    wire done_valid = !reset && state_r == S_DONE;
    wire done_ready;
    wire done_fire = done_valid && done_ready;
    wire [7:0] done_tag = job_tag_r;
    wire [NUM_CTA-1:0] done_cta_mask = job_mask_r;
    wire [NUM_CTA-1:0][COUNT_WIDTH-1:0] done_bytes = committed_r;

    wire retire_valid, retire_ready;
    wire [7:0] retire_tag;
    wire [NUM_CTA-1:0] retire_cta_mask;
    wire [1:0] retire_outcome;
    wire [3:0] retire_status;
    wire [2:0] retire_codec_status;
    wire [NUM_CTA-1:0][COUNT_WIDTH-1:0] retire_bytes;
    wire retire_fire = retire_valid && retire_ready;
    wire agg_fire = agg_valid && agg_ready;

    assign agg_source_valid = agg_valid && source_record_r;
    assign agg_source_status = agg_source_valid ? source_status_r : 3'd0;
    assign agg_zlib_status = agg_source_valid ? zlib_status_r : 3'd0;
    assign agg_raw_error = agg_source_valid ? raw_error_r : 3'd0;
    assign agg_source_transferred_bytes = agg_source_valid ? source_transferred_r : 32'd0;
    assign agg_source_corrected = agg_source_valid && source_corrected_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r <= S_IDLE;
            row_state_r <= R_COLLECT;
            job_tag_r <= '0;
            job_mask_r <= '0;
            job_bytes_r <= '0;
            source_base_r <= '0;
            source_window_base_r <= '0;
            source_window_end_r <= '0;
            source_input_bytes_r <= '0;
            cursor_r <= '0;
            received_bytes_r <= '0;
            provisional_last_r <= 0;
            committed_r <= '0;
            row_addr_r <= '0;
            row_data_r <= '0;
            row_strb_r <= '0;
            row_bytes_r <= '0;
            row_pending_r <= '0;
            row_cta_r <= '0;
            read_started_r <= 0;
            armed_r <= 0;
            sink_error_r <= 0;
            length_fault_r <= 0;
            source_record_r <= 0;
            source_status_r <= '0;
            zlib_status_r <= '0;
            raw_error_r <= '0;
            source_transferred_r <= '0;
            source_corrected_r <= 0;
            done_status <= OK;
            done_codec_status <= '0;
            store_protocol_fault <= 0;
        end else if (launch_fire) begin
            job_tag_r <= cmd_tag;
            job_mask_r <= cmd_cta_mask;
            job_bytes_r <= cmd_output_bytes;
            source_base_r <= cmd_source_base;
            source_window_base_r <= cmd_source_window_base;
            source_window_end_r <= cmd_source_window_end;
            source_input_bytes_r <= cmd_input_bytes;
            cursor_r <= COUNT_WIDTH'(cmd_lmem_base);
            received_bytes_r <= '0;
            provisional_last_r <= 0;
            committed_r <= '0;
            row_state_r <= R_COLLECT;
            {row_data_r, row_strb_r, row_bytes_r, row_pending_r} <= '0;
            read_started_r <= 0;
            armed_r <= 0;
            sink_error_r <= 0;
            length_fault_r <= 0;
            source_record_r <= 0;
            source_status_r <= '0;
            zlib_status_r <= '0;
            raw_error_r <= '0;
            source_transferred_r <= '0;
            source_corrected_r <= 0;
            done_status <= dst_ok ? OK : BAD_DESC;
            done_codec_status <= '0;
            state_r <= dst_ok ? S_ISSUE : S_DONE;
        end else begin
            case (state_r)
                S_IDLE: ;
                S_ISSUE: if (source_cmd_fire)
                    state_r <= S_ACTIVE;
                S_ACTIVE: begin
                    if (guard_read_fire)
                        read_started_r <= 1;
                    if (expect_fire)
                        armed_r <= 1;
                    if (source_out_fire)
                        received_bytes_r <= observed_bytes;
                    if (sink_failure_now)
                        sink_error_r <= 1;
                    if (new_protocol_fault) begin
                        length_fault_r <= 1;
                        store_protocol_fault <= 1;
                    end
                    if (source_taken) begin
                        source_record_r <= 1;
                        source_status_r <= source_rsp_status;
                        zlib_status_r <= source_rsp_zlib_status;
                        raw_error_r <= source_rsp_raw_error;
                        source_transferred_r <= source_rsp_transferred_bytes;
                        source_corrected_r <= source_rsp_source_corrected;
                    end

                    case (row_state_r)
                        R_COLLECT: begin
                            if (stop_new_rows) begin
                                // No recipient has been offered this chunk.
                                {row_data_r, row_strb_r, row_bytes_r, row_pending_r} <= '0;
                            end else if (source_out_fire) begin
                                if (row_bytes_r == 0)
                                    row_addr_r <= cursor_r[LMEM_ADDR_WIDTH-1:5];
                                row_data_r[8 * row_byte +: 8] <= source_out_data;
                                row_strb_r[row_byte] <= 1;
                                row_bytes_r <= row_bytes_r + 6'd1;
                                cursor_r <= cursor_r + COUNT_WIDTH'(1);
                                if (source_out_last)
                                    provisional_last_r <= 1;
                                if (row_byte == 5'd31 || source_out_last) begin
                                    row_pending_r <= job_mask_r;
                                    row_state_r <= R_PICK;
                                end
                            end
                        end
                        R_PICK: begin
                            if (stop_new_rows || !found_cta) begin
                                {row_data_r, row_strb_r, row_bytes_r, row_pending_r} <= '0;
                                row_state_r <= R_COLLECT;
                            end else begin
                                row_cta_r <= selected_cta;
                                row_state_r <= R_OFFER;
                            end
                        end
                        // Once valid was offered, even a simultaneous
                        // source failure cannot withdraw it. Finish that
                        // request and its own real commit before retiring.
                        R_OFFER: if (row_req_fire)
                            row_state_r <= R_COMMIT;
                        R_COMMIT: if (matched_commit) begin
                            if (!row_commit_error)
                                committed_r[row_cta_r] <= committed_r[row_cta_r] + COUNT_WIDTH'(row_bytes_r);
                            if (stop_new_rows || after_commit == 0) begin
                                {row_data_r, row_strb_r, row_bytes_r, row_pending_r} <= '0;
                                row_state_r <= R_COLLECT;
                            end else begin
                                row_pending_r <= after_commit;
                                row_state_r <= R_PICK;
                            end
                        end
                        default: row_state_r <= R_COLLECT;
                    endcase

                    // Join independent terminal facts. On an erroneous
                    // sink, source_out_ready switches to discard/drain so
                    // the source can finish its real outstanding READs; do
                    // not reset/cancel it. No malformed response can settle
                    // either owned debt. Those internal off-contract cases
                    // can require coordinated reset if the real echo is lost.
                    if (source_record_r && write_drained && armed_r == read_started_r) begin
                        if (length_fault_r) begin
                            done_status <= DE_LENGTH;
                        end else if (sink_error_r) begin
                            done_status <= LMEM_ERROR;
                        end else begin
                            case (source_status_r)
                                SRC_OK: begin
                                    if (armed_r && provisional_last_r && received_bytes_r == expected_bytes
                                        && (&counts_complete)) begin
                                        done_status <= OK;
                                    end else begin
                                        done_status <= DE_LENGTH;
                                        store_protocol_fault <= 1;
                                    end
                                end
                                SRC_BAD_LENGTH, SRC_BAD_SPAN: done_status <= BAD_DESC;
                                SRC_MEDIA_ERROR, SRC_PROTOCOL_ERROR: done_status <= GMEM_ERROR;
                                SRC_DECODE_ERROR: begin
                                    done_status <= DE_ERROR;
                                    done_codec_status <= zlib_status_r;
                                end
                                default: begin
                                    done_status <= DE_LENGTH;
                                    store_protocol_fault <= 1;
                                end
                            endcase
                        end
                        state_r <= S_DONE;
                    end
                end
                S_DONE: if (done_fire)
                    state_r <= S_DELIVER;
                S_DELIVER: if (agg_fire)
                    state_r <= S_IDLE;
                default: state_r <= S_IDLE;
            endcase
        end
    end

    VX_de_zlib_guarded_source #(
        .CLIENT_TAG_BITS(HBM_TAG_WIDTH), .READ_TAG(HBM_READ_TAG)
    ) u_source (
        .clk, .reset,
        .cmd_valid(source_cmd_valid), .cmd_ready(source_cmd_ready), .cmd_tag(job_tag_r),
        .cmd_source_base(source_base_r), .cmd_source_window_base(source_window_base_r),
        .cmd_source_window_end(source_window_end_r), .cmd_input_bytes(source_input_bytes_r),
        .cmd_output_bytes(expected_bytes),
        .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat, .guard_req_tag, .guard_req_data, .guard_req_strobe,
        .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op, .guard_rsp_tag,
        .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error,
        .out_valid(source_out_valid), .out_ready(source_out_ready), .out_data(source_out_data), .out_last(source_out_last),
        .rsp_valid(source_rsp_valid), .rsp_ready(source_rsp_ready), .rsp_tag(source_rsp_tag),
        .rsp_status(source_rsp_status), .rsp_zlib_status(source_rsp_zlib_status), .rsp_raw_error(source_rsp_raw_error),
        .rsp_transferred_bytes(source_rsp_transferred_bytes), .rsp_source_corrected(source_rsp_source_corrected),
        .guard_protocol_fault
    );

    VX_dxa_v2_cta_lmem_bridge #(
        .NUM_CTA(NUM_CTA), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .ROW_BYTES(32), .ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS)
    ) u_lmem_bridge (
        .clk, .reset, .cta_req_valid(row_req_valid), .cta_req_ready(row_req_ready),
        .cta_req_id(row_req_id), .cta_req_row(row_req_row), .cta_req_strb(row_req_strb), .cta_req_data(row_req_data),
        .cta_commit_valid(row_commit_valid), .cta_commit_ready(row_commit_ready),
        .cta_commit_id(row_commit_id), .cta_commit_error(row_commit_error), .dma_bus_if
    );

    VX_dxa_v2_completion_receiver #(
        .NUM_CTA(NUM_CTA), .TAG_WIDTH(8), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH)
    ) u_receiver (
        .clk, .reset, .launch_ready(receiver_launch_ready), .launch_fire, .launch_tag(cmd_tag),
        .launch_cta_mask(cmd_cta_mask), .launch_expected_bytes(cmd_output_bytes),
        .expect_valid, .expect_ready, .expect_tag, .expect_cta_mask, .expect_bytes,
        .done_valid, .done_ready, .done_tag, .done_cta_mask, .done_status, .done_codec_status, .done_bytes,
        .retire_valid, .retire_ready, .retire_outcome, .retire_tag, .retire_cta_mask,
        .retire_status, .retire_codec_status, .retire_bytes, .protocol_fault(receiver_protocol_fault)
    );

    VX_dxa_v2_cta_completion_dispatch #(
        .NUM_CTA(NUM_CTA), .TAG_WIDTH(8), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH)
    ) u_dispatch (
        .clk, .reset, .launch_ready(dispatch_launch_ready), .launch_fire, .launch_tag(cmd_tag),
        .launch_cta_mask(cmd_cta_mask), .launch_expected_bytes(cmd_output_bytes),
        .expect_fire, .expect_tag, .expect_cta_mask, .expect_bytes,
        .retire_valid, .retire_ready, .retire_tag, .retire_cta_mask, .retire_outcome,
        .retire_status, .retire_codec_status, .retire_bytes,
        .cta_valid, .cta_ready, .cta_tag, .cta_outcome, .cta_bytes,
        .agg_valid, .agg_ready, .agg_tag, .agg_cta_mask, .agg_notified_mask,
        .agg_outcome, .agg_status, .agg_codec_status, .agg_bytes, .protocol_fault(dispatch_protocol_fault)
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        guard_read_fire && !read_started_r |=> expect_valid);
    assert property (@(posedge clk) disable iff (reset)
        expect_fire |-> !done_valid && !armed_r && read_started_r);
    assert property (@(posedge clk) disable iff (reset)
        row_req_valid && !row_req_ready |=> row_req_valid
        && $stable({row_req_id, row_req_row, row_req_strb, row_req_data}));
    assert property (@(posedge clk) disable iff (reset)
        row_req_valid |-> armed_r && row_pending_r[row_req_id] && row_req_strb != 0
        && (row_bytes_r == 6'($countones(row_req_strb))));
    assert property (@(posedge clk) disable iff (reset)
        row_state_r != R_OFFER && stop_new_rows |=> !row_req_valid);
    assert property (@(posedge clk) disable iff (reset)
        done_valid |-> write_drained && (armed_r == read_started_r)
        && (source_record_r || (done_status == BAD_DESC && !read_started_r)));
    assert property (@(posedge clk) disable iff (reset)
        done_valid && done_status == OK |-> source_record_r && source_status_r == SRC_OK
        && armed_r && provisional_last_r && (&counts_complete));
    assert property (@(posedge clk) disable iff (reset)
        (retire_fire || agg_valid || (|cta_valid)) |-> !cmd_ready);
    assert property (@(posedge clk) disable iff (reset)
        agg_valid && !agg_ready |=> agg_valid && $stable({agg_source_valid, agg_source_status,
        agg_zlib_status, agg_raw_error, agg_source_transferred_bytes, agg_source_corrected}));
`else
    `UNUSED_VAR (retire_fire)
`endif
endmodule
