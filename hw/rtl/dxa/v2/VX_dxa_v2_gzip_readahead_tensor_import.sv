// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Opt-in programmable tensor view of a verified gzip record: one 64-byte
// beat by default, or two full beats. Only the exact accepted successful
// store receipt grants the payload window, never a failed prefix or the
// larger writable window. P32 reads the separate live LE128 descriptor
// and proves the source and swizzled destination before P9 accepts.
//
// The trusted binder keeps its metadata immutable through fetch, and
// the record and selected bank endpoint assignments exclusive through
// accepted host retirement. lease_valid reports only local occupancy.
// This does not establish stock routing, global isolation, atomic
// storage, partial HBM tails, rollback, replay protection or a reset fence.
module VX_dxa_v2_gzip_readahead_tensor_import #(
    parameter integer ADDR_WIDTH = 48,
    parameter integer LMEM_ADDR_WIDTH = 18,
    parameter integer DIM_WIDTH = 16,
    parameter integer NUM_CTA = 8,
    parameter integer JOB_TAG_BITS = 8,
    parameter integer GUARD_TAG_BITS = 8,
    parameter integer LMEM_ENDPOINT_ROWS = 128,
    parameter integer DE_HISTORY_BYTES = 65536,
    parameter logic [GUARD_TAG_BITS-1:0] SOURCE_READ_TAG = GUARD_TAG_BITS'(8'hd0),
    parameter logic [GUARD_TAG_BITS-1:0] CTA_READ_TAG = GUARD_TAG_BITS'(8'hd1),
    parameter integer RECORD_BYTES = 64,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1,
    localparam integer RECORD_COUNT_BITS = (RECORD_BYTES == 128) ? 8 : 7
) (
    input wire                                     clk,
    input wire                                     reset,

    input  wire                                    cmd_valid,
    output wire                                    cmd_ready,
    input  wire   [JOB_TAG_BITS-1:0]               cmd_tag,
    input  wire   [ADDR_WIDTH-1:0]                 cmd_base,
    input  wire   [31:0]                           cmd_bytes,
    input  wire   [31:0]                           cmd_window_base,
    input  wire   [31:0]                           cmd_window_end,
    input  wire   [ADDR_WIDTH-1:0]                 cmd_dst_addr,
    input  wire   [31:0]                           cmd_dst_window_base,
    input  wire   [31:0]                           cmd_dst_window_end,
    input wire    [31:0]                           cmd_desc_addr,
    input wire    [31:0]                           cmd_desc_window_base,
    input wire    [31:0]                           cmd_desc_window_end,
    input wire    [LMEM_ADDR_WIDTH-1:0]            cmd_lmem_base,
    input wire    [COUNT_WIDTH-1:0]                cmd_lmem_window_base,
    input wire    [COUNT_WIDTH-1:0]                cmd_lmem_window_end,
    input wire    [NUM_CTA-1:0]                    cmd_cta_mask,
    input wire                                     fetch_terminal_allow,
    input wire                                     aggregate_terminal_allow,

    // Shared guard clients: compressed READs 0/1, record WRITE 2,
    // immutable descriptor READ 3 and actual tensor payload READ 4.
    output wire   [4:0]                            guard_req_valid,
    input  wire   [4:0]                            guard_req_ready,
    output wire   [4:0][1:0]                       guard_req_op,
    output wire   [4:0][24:0]                      guard_req_beat,
    output wire   [4:0][GUARD_TAG_BITS-1:0]        guard_req_tag,
    output wire   [4:0][511:0]                     guard_req_data,
    output wire   [4:0][63:0]                      guard_req_strobe,
    input  wire   [4:0]                            guard_rsp_valid,
    output wire   [4:0]                            guard_rsp_ready,
    input  wire   [4:0][1:0]                       guard_rsp_op,
    input  wire   [4:0][GUARD_TAG_BITS-1:0]        guard_rsp_tag,
    input  wire   [4:0][511:0]                     guard_rsp_data,
    input  wire   [4:0]                            guard_rsp_corrected,
    input  wire   [4:0]                            guard_rsp_error,

    VX_mem_bus_if.master dma_bus_if [NUM_CTA],
    output wire   [NUM_CTA-1:0]                    cta_valid,
    input  wire   [NUM_CTA-1:0]                    cta_ready,
    output wire   [NUM_CTA-1:0][JOB_TAG_BITS-1:0]  cta_tag,
    output wire   [NUM_CTA-1:0][1:0]               cta_outcome,
    output wire   [NUM_CTA-1:0][COUNT_WIDTH-1:0]   cta_bytes,

    output wire                                    rsp_valid,
    input wire                                     rsp_ready,
    output logic  [JOB_TAG_BITS-1:0]               rsp_tag,
    output logic  [2:0]                            rsp_status,
    output logic                                   rsp_store_valid,
    output logic  [2:0]                            rsp_store_status,
    output logic                                   rsp_verify_valid,
    output logic  [1:0]                            rsp_verify_status,
    output logic                                   rsp_source_valid,
    output logic  [1:0]                            rsp_source_status,
    output logic  [31:0]                           rsp_source_bytes,
    output logic                                   rsp_source_prefix_corrected,
    output logic                                   rsp_gzip_valid,
    output logic  [2:0]                            rsp_gzip_status,
    output logic  [2:0]                            rsp_raw_error,
    output logic  [RECORD_COUNT_BITS-1:0]           rsp_staged_bytes,
    output logic  [RECORD_COUNT_BITS-1:0]           rsp_committed_bytes,
    output logic                                   rsp_fetch_valid,
    output logic  [2:0]                            rsp_fetch_status,
    output logic  [1:0]                            rsp_fetch_meta_beats,
    output logic                                   rsp_fetch_corrected,
    output logic                                   rsp_agg_valid,
    output logic  [NUM_CTA-1:0]                    rsp_agg_cta_mask,
    output logic  [NUM_CTA-1:0]                    rsp_agg_notified_mask,
    output logic  [1:0]                            rsp_agg_outcome,
    output logic  [3:0]                            rsp_agg_status,
    output logic  [2:0]                            rsp_agg_codec_status,
    output logic  [NUM_CTA-1:0][COUNT_WIDTH-1:0]   rsp_agg_bytes,

    output wire                                    lease_valid,
    output wire   [JOB_TAG_BITS-1:0]               lease_tag,
    output logic  [ADDR_WIDTH-1:0]                 lease_intermediate_addr,
    output logic  [NUM_CTA-1:0]                    lease_cta_mask,
    output logic  [31:0]                           lease_desc_addr,
    output wire                                    lease_child_admitted,
    output wire   [1:0]                            source_guard_protocol_fault,
    output wire                                    source_protocol_fault,
    output wire                                    verify_protocol_fault,
    output wire                                    store_protocol_fault,
    output wire                                    fetch_protocol_fault,
    output wire                                    cta_guard_protocol_fault,
    output wire                                    cta_receiver_protocol_fault,
    output wire                                    cta_dispatch_protocol_fault,
    output wire                                    cta_hbm_corrected_pulse,
    output logic                                   import_protocol_fault
);

    wire store_cmd_ready, fetch_cmd_ready, cta_cmd_ready;
    wire store_rsp_valid;
    wire store_rsp_ready;
    wire [JOB_TAG_BITS-1:0] store_rsp_tag;
    wire [2:0] store_rsp_status;
    wire store_rsp_verify_valid;
    wire [1:0] store_rsp_verify_status;
    wire store_rsp_source_valid;
    wire [1:0] store_rsp_source_status;
    wire [31:0] store_rsp_source_bytes;
    wire store_rsp_source_prefix_corrected;
    wire store_rsp_gzip_valid;
    wire [2:0] store_rsp_gzip_status;
    wire [2:0] store_rsp_raw_error;
    wire [RECORD_COUNT_BITS-1:0] store_rsp_staged_bytes;
    wire [RECORD_COUNT_BITS-1:0] store_rsp_committed_bytes;

    wire fetch_rsp_valid, fetch_rsp_ready;
    wire [JOB_TAG_BITS-1:0] fetch_rsp_tag;
    wire [2:0] fetch_rsp_status;
    wire [1:0] fetch_rsp_meta_beats;
    wire fetch_rsp_corrected;

    wire dxa_cmd_valid, dxa_cmd_ready;
    wire [JOB_TAG_BITS-1:0] dxa_cmd_tag;
    wire [2:0] dxa_cmd_rank;
    wire [1:0] dxa_cmd_elem_log2;
    wire [ADDR_WIDTH-1:0] dxa_cmd_source_base;
    wire [LMEM_ADDR_WIDTH-1:0] dxa_cmd_lmem_base;
    wire [4:0][DIM_WIDTH-1:0] dxa_cmd_shape, dxa_cmd_extent;
    wire [4:0][DIM_WIDTH:0] dxa_cmd_origin;
    wire [4:0][ADDR_WIDTH-1:0] dxa_cmd_strides;
    wire [NUM_CTA-1:0] dxa_cmd_cta_mask;
    wire [COUNT_WIDTH-1:0] dxa_cmd_expected_bytes;
    wire [63:0] dxa_cmd_oob_fill;
    wire [1:0] dxa_cmd_swizzle;
    wire dxa_cmd_im2col;
    wire [DIM_WIDTH-1:0] dxa_cmd_batch;
    wire [1:0][DIM_WIDTH-1:0] dxa_cmd_step, dxa_cmd_dilation, dxa_cmd_pad;
    wire dxa_cmd_decompress;
    wire [1:0] dxa_cmd_codec;
    wire [31:0] dxa_cmd_input_bytes;

    wire agg_valid;
    wire agg_ready;
    wire [JOB_TAG_BITS-1:0] agg_tag;
    wire [NUM_CTA-1:0] agg_cta_mask;
    wire [NUM_CTA-1:0] agg_notified_mask;
    wire [1:0] agg_outcome;
    wire [3:0] agg_status;
    wire [2:0] agg_codec_status;
    wire [NUM_CTA-1:0][COUNT_WIDTH-1:0] agg_bytes;


    localparam integer HBM_WIDE = ADDR_WIDTH + 1;
    localparam integer LMEM_WIDE = COUNT_WIDTH + 1;
    localparam [HBM_WIDE-1:0] HBM_END = HBM_WIDE'(32'h80000000);
    localparam [LMEM_WIDE-1:0] LMEM_END = LMEM_WIDE'(LMEM_ENDPOINT_ROWS) << 5;
    localparam integer BEAT_BYTES = 64;
    localparam bit TWO_BEATS = RECORD_BYTES == 128;
    localparam bit RECORD_GEOMETRY_OK = RECORD_BYTES == BEAT_BYTES || TWO_BEATS;
    localparam [RECORD_COUNT_BITS-1:0] RECORD_LENGTH = RECORD_COUNT_BITS'(RECORD_BYTES);
    localparam [2:0] OK = 3'd0, BAD_CONTEXT = 3'd1, STORE_FAIL = 3'd2,
                     FETCH_FAIL = 3'd3, CTA_FAIL = 3'd4, PROTOCOL_FAIL = 3'd5;
    localparam [2:0] STORE_OK = 3'd0, STORE_WRITE_FAIL = 3'd3, STORE_PROTOCOL = 3'd4,
                     FETCH_ACCEPTED = 3'd0, FETCH_PROTOCOL = 3'd5, GZIP_OK = 3'd0;
    localparam [1:0] VERIFY_OK = 2'd0, SOURCE_OK = 2'd0, CTA_OK = 2'd0;

    typedef enum logic [2:0] {
        S_IDLE, S_STORE_OFFER, S_STORE_WAIT, S_FETCH_OFFER,
        S_TENSOR, S_HELD, S_QUARANTINE, S_STORE_CHECK
    } state_t;
    state_t state_q;

    logic [ADDR_WIDTH-1:0] base_q;
    logic [31:0] input_bytes_q, window_base_q, window_end_q, dst_window_base_q, dst_window_end_q;
    logic [31:0] desc_window_base_q, desc_window_end_q;
    logic [LMEM_ADDR_WIDTH-1:0] lmem_base_q;
    logic [COUNT_WIDTH-1:0] lmem_window_base_q, lmem_window_end_q, expected_bytes_q;
    logic child_admitted_q, suspect_q;

    // The entire trusted metadata grant must exclude every beat this
    // submission can write. The store independently checks the whole
    // destination against the writable grant and the entire source grant.
    wire [HBM_WIDE-1:0] submitted_record_begin = HBM_WIDE'(cmd_dst_addr);
    wire [HBM_WIDE-1:0] submitted_record_end = submitted_record_begin + HBM_WIDE'(RECORD_BYTES);
    wire [HBM_WIDE-1:0] submitted_descriptor_end = HBM_WIDE'(cmd_desc_addr) + HBM_WIDE'(128);
    wire descriptor_ok = cmd_desc_window_base[5:0] == 0 && cmd_desc_window_end[5:0] == 0
                      && cmd_desc_window_base < cmd_desc_window_end
                      && HBM_WIDE'(cmd_desc_window_end) <= HBM_END
                      && cmd_desc_addr[5:0] == 0 && cmd_desc_addr >= cmd_desc_window_base
                      && submitted_descriptor_end <= HBM_WIDE'(cmd_desc_window_end);
    wire record_ok = cmd_dst_addr[5:0] == 0 && submitted_record_end <= HBM_END
                  && (submitted_record_end <= HBM_WIDE'(cmd_desc_window_base)
                      || submitted_record_begin >= HBM_WIDE'(cmd_desc_window_end));

    // Before the store we can validate only the trusted local context.
    // The fetched element alignment, extent and rounded swizzle footprint
    // are proved by P32 and checked by the unchanged CTA engine.
    wire lmem_context_ok = (|cmd_cta_mask)
                        && COUNT_WIDTH'(cmd_lmem_base) >= cmd_lmem_window_base
                        && COUNT_WIDTH'(cmd_lmem_base) < cmd_lmem_window_end
                        && LMEM_WIDE'(cmd_lmem_window_end) <= LMEM_END;
    wire context_ok = descriptor_ok && record_ok && lmem_context_ok;

    assign lease_valid = !reset && state_q != S_IDLE;
    assign lease_tag = rsp_tag;
    assign lease_child_admitted = lease_valid && child_admitted_q;
    assign rsp_valid = !reset && state_q == S_HELD;
    wire rsp_fire = rsp_valid && rsp_ready;

    wire store_cmd_valid = !reset && state_q == S_STORE_OFFER;
    wire store_cmd_fire = store_cmd_valid && store_cmd_ready;
    wire store_rsp_owned = state_q == S_STORE_WAIT && store_rsp_tag == rsp_tag;
    assign store_rsp_ready = !reset && store_rsp_owned;
    wire store_rsp_fire = store_rsp_valid && store_rsp_ready;
    wire store_checked_record = store_rsp_verify_valid && store_rsp_verify_status == VERIFY_OK
                             && store_rsp_source_valid && store_rsp_source_status == SOURCE_OK
                             && store_rsp_source_bytes == input_bytes_q
                             && store_rsp_gzip_valid && store_rsp_gzip_status == GZIP_OK
                             && store_rsp_raw_error == 0 && store_rsp_staged_bytes == RECORD_LENGTH;
    wire store_success_shape = store_rsp_committed_bytes == RECORD_LENGTH && store_checked_record;
    // In the two-beat mode only a real WRITE-stage failure may retain the
    // exact previously paid lower beat. Its verified data is not a grant.
    wire store_failed_prefix_ok = store_rsp_committed_bytes == 0
                               || (TWO_BEATS && store_checked_record
                                   && store_rsp_committed_bytes == RECORD_COUNT_BITS'(BEAT_BYTES)
                                   && (store_rsp_status == STORE_WRITE_FAIL || store_rsp_status == STORE_PROTOCOL));
    wire bad_store_terminal = store_rsp_fire && ((store_rsp_status == STORE_OK)
                            ? !store_success_shape
                            : store_rsp_status > STORE_PROTOCOL || !store_failed_prefix_ok
                                || (TWO_BEATS && store_rsp_status == STORE_WRITE_FAIL && !store_checked_record));

    // The descriptor gets only the successful store's captured length in
    // the states it actually owns. Outside those states, the new mode's
    // interval has no payload authority, even after a paid lower prefix.
    // The widened preflight limit includes 0x80000000, which fits P32.
    wire [RECORD_COUNT_BITS-1:0] fetch_payload_bytes =
        (state_q == S_FETCH_OFFER || state_q == S_TENSOR) ? rsp_committed_bytes : '0;
    wire [31:0] paid_payload_end =
        32'(lease_intermediate_addr) + 32'(fetch_payload_bytes);
    wire [31:0] fetch_payload_window_base = 32'(lease_intermediate_addr);
    wire [31:0] fetch_payload_window_end = TWO_BEATS ? paid_payload_end
                                        : fetch_payload_window_base + 32'(RECORD_BYTES);
    wire fetch_cmd_valid = !reset && state_q == S_FETCH_OFFER;
    wire fetch_cmd_fire = fetch_cmd_valid && fetch_cmd_ready;
    wire fetch_rsp_owned = state_q == S_TENSOR && !rsp_fetch_valid && fetch_rsp_tag == rsp_tag;
    assign fetch_rsp_ready = !reset && fetch_rsp_owned && fetch_terminal_allow;
    wire fetch_rsp_fire = fetch_rsp_valid && fetch_rsp_ready;

    // Book aggregate debt only at the same edge as a real P32-to-P9
    // command acceptance. Neither the metadata reply nor its status
    // creates or pays that debt. An impossible private identity mismatch
    // stays fail-closed; this graph has no speculative cancellation.
    wire cta_cmd_owned = state_q == S_TENSOR && !child_admitted_q && !rsp_fetch_valid
                      && dxa_cmd_tag == rsp_tag && dxa_cmd_cta_mask == lease_cta_mask
                      && dxa_cmd_lmem_base == lmem_base_q;
    wire cta_cmd_valid = !reset && dxa_cmd_valid && cta_cmd_owned;
    assign dxa_cmd_ready = !reset && cta_cmd_ready && cta_cmd_owned;
    wire cta_cmd_fire = cta_cmd_valid && cta_cmd_ready;
    wire agg_owned = state_q == S_TENSOR && child_admitted_q && !rsp_agg_valid
                  && agg_tag == rsp_tag && agg_cta_mask == lease_cta_mask;
    assign agg_ready = !reset && agg_owned && aggregate_terminal_allow;
    wire agg_fire = agg_valid && agg_ready;

    wire [NUM_CTA-1:0] full_cta_bytes;
    for (genvar lane = 0; lane < NUM_CTA; ++lane) begin : g_agg_check
        assign full_cta_bytes[lane] = agg_bytes[lane]
            == (lease_cta_mask[lane] ? expected_bytes_q : COUNT_WIDTH'(0));
    end
    wire agg_success_shape = agg_status == 0 && agg_codec_status == 0
                          && agg_notified_mask == lease_cta_mask && (&full_cta_bytes);
    wire bad_fetch_terminal = fetch_rsp_fire
                           && (fetch_rsp_status > FETCH_PROTOCOL || fetch_rsp_meta_beats > 2'd2
                               || ((fetch_rsp_status == FETCH_ACCEPTED)
                                   ? (fetch_rsp_meta_beats != 2'd2 || !(child_admitted_q || cta_cmd_fire))
                                   : (fetch_rsp_corrected || child_admitted_q || cta_cmd_fire)));
    wire bad_agg_terminal = agg_fire && agg_outcome == CTA_OK && !agg_success_shape;
    // Registered child diagnostics veto fresh permission, not work
    // already offered to a child. A stale or malformed result cannot
    // replace the genuine receipt required by an existing obligation.
    wire child_protocol_fault = TWO_BEATS
        && ((|source_guard_protocol_fault) || source_protocol_fault || verify_protocol_fault
            || store_protocol_fault || fetch_protocol_fault || cta_guard_protocol_fault
            || cta_receiver_protocol_fault || cta_dispatch_protocol_fault);
    wire local_fault_now = child_protocol_fault || (store_rsp_valid && !store_rsp_owned)
                        || (fetch_rsp_valid && !fetch_rsp_owned)
                        || (dxa_cmd_valid && !cta_cmd_owned) || (agg_valid && !agg_owned)
                        || bad_store_terminal || bad_fetch_terminal || bad_agg_terminal
                        || (TWO_BEATS && store_rsp_fire && store_rsp_status == STORE_PROTOCOL);
    assign cmd_ready = !reset && RECORD_GEOMETRY_OK && state_q == S_IDLE
                    && (!TWO_BEATS || !(import_protocol_fault || local_fault_now));
    wire cmd_fire = cmd_valid && cmd_ready;
    wire store_committed_clean = store_rsp_fire && store_rsp_status == STORE_OK && store_success_shape
                              && !suspect_q && !local_fault_now;
    wire paid_store_authorizes_fetch = rsp_store_valid && rsp_store_status == STORE_OK
                                   && rsp_committed_bytes == RECORD_LENGTH;
    wire tensor_complete = rsp_fetch_valid && (!child_admitted_q || rsp_agg_valid);

    VX_de_gzip_readahead_store #(
        .ADDR_WIDTH(ADDR_WIDTH), .HBM_ADDR_WIDTH(25), .JOB_TAG_BITS(JOB_TAG_BITS),
        .GUARD_TAG_BITS(GUARD_TAG_BITS), .READ_TAG(SOURCE_READ_TAG), .RECORD_BYTES(RECORD_BYTES)
    ) u_store (
        .clk, .reset, .cmd_valid(store_cmd_valid), .cmd_ready(store_cmd_ready), .cmd_tag(rsp_tag),
        .cmd_base(base_q), .cmd_bytes(input_bytes_q), .cmd_window_base(window_base_q),
        .cmd_window_end(window_end_q), .cmd_dst_addr(lease_intermediate_addr),
        .cmd_dst_window_base(dst_window_base_q), .cmd_dst_window_end(dst_window_end_q),
        .rd_req_valid(guard_req_valid[1:0]), .rd_req_ready(guard_req_ready[1:0]),
        .rd_req_op(guard_req_op[1:0]), .rd_req_beat(guard_req_beat[1:0]), .rd_req_tag(guard_req_tag[1:0]),
        .rd_req_data(guard_req_data[1:0]), .rd_req_strobe(guard_req_strobe[1:0]),
        .rd_rsp_valid(guard_rsp_valid[1:0]), .rd_rsp_ready(guard_rsp_ready[1:0]),
        .rd_rsp_op(guard_rsp_op[1:0]), .rd_rsp_tag(guard_rsp_tag[1:0]), .rd_rsp_data(guard_rsp_data[1:0]),
        .rd_rsp_corrected(guard_rsp_corrected[1:0]), .rd_rsp_error(guard_rsp_error[1:0]),
        .wr_req_valid(guard_req_valid[2]), .wr_req_ready(guard_req_ready[2]), .wr_req_op(guard_req_op[2]),
        .wr_req_beat(guard_req_beat[2]), .wr_req_tag(guard_req_tag[2]), .wr_req_data(guard_req_data[2]),
        .wr_req_strobe(guard_req_strobe[2]), .wr_rsp_valid(guard_rsp_valid[2]),
        .wr_rsp_ready(guard_rsp_ready[2]), .wr_rsp_op(guard_rsp_op[2]), .wr_rsp_tag(guard_rsp_tag[2]),
        .wr_rsp_data(guard_rsp_data[2]), .wr_rsp_corrected(guard_rsp_corrected[2]),
        .wr_rsp_error(guard_rsp_error[2]), .rsp_valid(store_rsp_valid), .rsp_ready(store_rsp_ready),
        .rsp_tag(store_rsp_tag), .rsp_status(store_rsp_status), .rsp_verify_valid(store_rsp_verify_valid),
        .rsp_verify_status(store_rsp_verify_status), .rsp_source_valid(store_rsp_source_valid),
        .rsp_source_status(store_rsp_source_status), .rsp_source_bytes(store_rsp_source_bytes),
        .rsp_source_prefix_corrected(store_rsp_source_prefix_corrected),
        .rsp_gzip_valid(store_rsp_gzip_valid), .rsp_gzip_status(store_rsp_gzip_status),
        .rsp_raw_error(store_rsp_raw_error), .rsp_staged_bytes(store_rsp_staged_bytes),
        .rsp_committed_bytes(store_rsp_committed_bytes),
        .rd_guard_protocol_fault(source_guard_protocol_fault), .source_protocol_fault,
        .verify_protocol_fault, .store_protocol_fault
    );

    VX_dxa_v2_guarded_descriptor_fetch #(
        .ADDR_WIDTH(ADDR_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .DIM_WIDTH(DIM_WIDTH),
        .NUM_CTA(NUM_CTA), .TAG_WIDTH(JOB_TAG_BITS), .GUARD_TAG_WIDTH(GUARD_TAG_BITS),
        .LMEM_ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS)
    ) u_fetch (
        .clk, .reset, .fetch_valid(fetch_cmd_valid), .fetch_ready(fetch_cmd_ready), .fetch_tag(rsp_tag),
        .fetch_desc_addr(lease_desc_addr), .fetch_desc_window_base(desc_window_base_q),
        .fetch_desc_window_end(desc_window_end_q), .fetch_payload_window_base, .fetch_payload_window_end,
        .fetch_lmem_base(lmem_base_q), .fetch_lmem_window_base(lmem_window_base_q),
        .fetch_lmem_window_end(lmem_window_end_q), .fetch_cta_mask(lease_cta_mask), .fetch_rsp_valid, .fetch_rsp_ready,
        .fetch_rsp_tag, .fetch_rsp_status, .fetch_rsp_meta_beats, .fetch_rsp_corrected,
        .protocol_fault(fetch_protocol_fault), .dxa_cmd_valid, .dxa_cmd_ready, .dxa_cmd_tag, .dxa_cmd_rank,
        .dxa_cmd_elem_log2, .dxa_cmd_source_base, .dxa_cmd_lmem_base, .dxa_cmd_shape, .dxa_cmd_extent,
        .dxa_cmd_origin, .dxa_cmd_strides, .dxa_cmd_cta_mask, .dxa_cmd_expected_bytes, .dxa_cmd_oob_fill,
        .dxa_cmd_swizzle, .dxa_cmd_im2col, .dxa_cmd_batch, .dxa_cmd_step, .dxa_cmd_dilation, .dxa_cmd_pad,
        .dxa_cmd_decompress, .dxa_cmd_codec, .dxa_cmd_input_bytes, .guard_req_valid(guard_req_valid[3]),
        .guard_req_ready(guard_req_ready[3]), .guard_req_op(guard_req_op[3]),
        .guard_req_beat(guard_req_beat[3]), .guard_req_tag(guard_req_tag[3]),
        .guard_req_data(guard_req_data[3]), .guard_req_strobe(guard_req_strobe[3]),
        .guard_rsp_valid(guard_rsp_valid[3]), .guard_rsp_ready(guard_rsp_ready[3]),
        .guard_rsp_op(guard_rsp_op[3]), .guard_rsp_tag(guard_rsp_tag[3]),
        .guard_rsp_data(guard_rsp_data[3]), .guard_rsp_corrected(guard_rsp_corrected[3]),
        .guard_rsp_error(guard_rsp_error[3])
    );

    VX_dxa_v2_guarded_cta_service #(
        .ADDR_WIDTH(ADDR_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .DIM_WIDTH(DIM_WIDTH),
        .NUM_CTA(NUM_CTA), .TAG_WIDTH(JOB_TAG_BITS), .DE_HISTORY_BYTES(DE_HISTORY_BYTES),
        .HBM_ADDR_WIDTH(25), .HBM_DATA_BITS(512), .HBM_TAG_WIDTH(GUARD_TAG_BITS),
        .HBM_READ_TAG(CTA_READ_TAG), .LMEM_ROW_BYTES(32), .LMEM_ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS)
    ) u_cta (
        .clk, .reset, .cmd_valid(cta_cmd_valid), .cmd_ready(cta_cmd_ready), .cmd_tag(dxa_cmd_tag),
        .cmd_rank(dxa_cmd_rank), .cmd_elem_log2(dxa_cmd_elem_log2), .cmd_source_base(dxa_cmd_source_base),
        .cmd_lmem_base(dxa_cmd_lmem_base), .cmd_shape(dxa_cmd_shape), .cmd_extent(dxa_cmd_extent),
        .cmd_origin(dxa_cmd_origin), .cmd_strides(dxa_cmd_strides), .cmd_cta_mask(dxa_cmd_cta_mask),
        .cmd_expected_bytes(dxa_cmd_expected_bytes), .cmd_oob_fill(dxa_cmd_oob_fill),
        .cmd_swizzle(dxa_cmd_swizzle), .cmd_im2col(dxa_cmd_im2col), .cmd_batch(dxa_cmd_batch),
        .cmd_step(dxa_cmd_step), .cmd_dilation(dxa_cmd_dilation), .cmd_pad(dxa_cmd_pad),
        .cmd_decompress(dxa_cmd_decompress), .cmd_codec(dxa_cmd_codec),
        .cmd_input_bytes(dxa_cmd_input_bytes), .guard_req_valid(guard_req_valid[4]),
        .guard_req_ready(guard_req_ready[4]), .guard_req_op(guard_req_op[4]),
        .guard_req_beat(guard_req_beat[4]), .guard_req_tag(guard_req_tag[4]),
        .guard_req_data(guard_req_data[4]), .guard_req_strobe(guard_req_strobe[4]),
        .guard_rsp_valid(guard_rsp_valid[4]), .guard_rsp_ready(guard_rsp_ready[4]),
        .guard_rsp_op(guard_rsp_op[4]), .guard_rsp_tag(guard_rsp_tag[4]),
        .guard_rsp_data(guard_rsp_data[4]), .guard_rsp_corrected(guard_rsp_corrected[4]),
        .guard_rsp_error(guard_rsp_error[4]), .dma_bus_if, .cta_valid, .cta_ready, .cta_tag,
        .cta_outcome, .cta_bytes, .agg_valid, .agg_ready, .agg_tag, .agg_cta_mask, .agg_notified_mask,
        .agg_outcome, .agg_status, .agg_codec_status, .agg_bytes,
        .hbm_corrected_pulse(cta_hbm_corrected_pulse), .guard_protocol_fault(cta_guard_protocol_fault),
        .receiver_protocol_fault(cta_receiver_protocol_fault),
        .dispatch_protocol_fault(cta_dispatch_protocol_fault)
    );

    // Only actual owned terminal handshakes populate the receipt fields.
    // The fetch and aggregate may transfer in either order or together.
    always_ff @(posedge clk) begin
        if (reset || cmd_fire) begin
            {rsp_store_valid, rsp_store_status, rsp_verify_valid, rsp_verify_status,
             rsp_source_valid, rsp_source_status, rsp_source_bytes, rsp_source_prefix_corrected,
             rsp_gzip_valid, rsp_gzip_status, rsp_raw_error, rsp_staged_bytes, rsp_committed_bytes} <= '0;
            {rsp_fetch_valid, rsp_fetch_status, rsp_fetch_meta_beats, rsp_fetch_corrected} <= '0;
            {rsp_agg_valid, rsp_agg_cta_mask, rsp_agg_notified_mask, rsp_agg_outcome,
             rsp_agg_status, rsp_agg_codec_status, rsp_agg_bytes} <= '0;
        end else begin
            if (store_rsp_fire) begin
                rsp_store_valid <= 1'b1;
                rsp_store_status <= store_rsp_status;
                rsp_verify_valid <= store_rsp_verify_valid;
                rsp_verify_status <= store_rsp_verify_status;
                rsp_source_valid <= store_rsp_source_valid;
                rsp_source_status <= store_rsp_source_status;
                rsp_source_bytes <= store_rsp_source_bytes;
                rsp_source_prefix_corrected <= store_rsp_source_prefix_corrected;
                rsp_gzip_valid <= store_rsp_gzip_valid;
                rsp_gzip_status <= store_rsp_gzip_status;
                rsp_raw_error <= store_rsp_raw_error;
                rsp_staged_bytes <= store_rsp_staged_bytes;
                rsp_committed_bytes <= bad_store_terminal ? '0 : store_rsp_committed_bytes;
            end
            if (fetch_rsp_fire) begin
                rsp_fetch_valid <= 1'b1;
                rsp_fetch_status <= fetch_rsp_status;
                rsp_fetch_meta_beats <= fetch_rsp_meta_beats;
                rsp_fetch_corrected <= fetch_rsp_corrected;
            end
            if (agg_fire) begin
                rsp_agg_valid <= 1'b1;
                rsp_agg_cta_mask <= agg_cta_mask;
                rsp_agg_notified_mask <= agg_notified_mask;
                rsp_agg_outcome <= agg_outcome;
                rsp_agg_status <= agg_status;
                rsp_agg_codec_status <= agg_codec_status;
                rsp_agg_bytes <= agg_bytes;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            {base_q, input_bytes_q, window_base_q, window_end_q, dst_window_base_q, dst_window_end_q} <= '0;
            {lease_intermediate_addr, lease_desc_addr, lease_cta_mask, lmem_base_q,
             desc_window_base_q, desc_window_end_q, lmem_window_base_q, lmem_window_end_q} <= '0;
            {child_admitted_q, expected_bytes_q, suspect_q, import_protocol_fault} <= '0;
            rsp_tag <= '0;
            rsp_status <= OK;
        end else begin
            if (local_fault_now) begin
                import_protocol_fault <= 1'b1;
                if (state_q != S_IDLE && state_q != S_HELD)
                    suspect_q <= 1'b1;
            end
            case (state_q)
                S_IDLE: if (cmd_fire) begin
                    base_q <= cmd_base;
                    input_bytes_q <= cmd_bytes;
                    window_base_q <= cmd_window_base;
                    window_end_q <= cmd_window_end;
                    lease_intermediate_addr <= cmd_dst_addr;
                    dst_window_base_q <= cmd_dst_window_base;
                    dst_window_end_q <= cmd_dst_window_end;
                    lease_desc_addr <= cmd_desc_addr;
                    desc_window_base_q <= cmd_desc_window_base;
                    desc_window_end_q <= cmd_desc_window_end;
                    lmem_base_q <= cmd_lmem_base;
                    lmem_window_base_q <= cmd_lmem_window_base;
                    lmem_window_end_q <= cmd_lmem_window_end;
                    lease_cta_mask <= cmd_cta_mask;
                    child_admitted_q <= 1'b0;
                    expected_bytes_q <= '0;
                    suspect_q <= local_fault_now;
                    rsp_tag <= cmd_tag;
                    rsp_status <= context_ok ? OK : BAD_CONTEXT;
                    state_q <= context_ok ? S_STORE_OFFER : S_HELD;
                end
                S_STORE_OFFER: if (store_cmd_fire)
                    state_q <= S_STORE_WAIT;
                S_STORE_WAIT: if (store_rsp_fire) begin
                    if (store_committed_clean) begin
                        state_q <= TWO_BEATS ? S_STORE_CHECK : S_FETCH_OFFER;
                    end else begin
                        rsp_status <= (suspect_q || local_fault_now) ? PROTOCOL_FAIL : STORE_FAIL;
                        state_q <= S_HELD;
                    end
                end
                S_STORE_CHECK: begin
                    // Distinguish acceptance of the completed store from
                    // new permission. Observe any child fault registered
                    // on that edge before issuing a descriptor request.
                    if (!TWO_BEATS) begin
                        import_protocol_fault <= 1'b1;
                        state_q <= S_QUARANTINE;
                    end else if (!paid_store_authorizes_fetch || suspect_q || local_fault_now) begin
                        rsp_status <= PROTOCOL_FAIL;
                        import_protocol_fault <= 1'b1;
                        state_q <= S_HELD;
                    end else begin
                        state_q <= S_FETCH_OFFER;
                    end
                end
                S_FETCH_OFFER: if (fetch_cmd_fire)
                    state_q <= S_TENSOR;
                S_TENSOR: begin
                    if (cta_cmd_fire) begin
                        child_admitted_q <= 1'b1;
                        expected_bytes_q <= dxa_cmd_expected_bytes;
                    end
                    if (tensor_complete) begin
                        // An admitted tensor can deliver a different
                        // length or fail after issuing. The HBM receipt
                        // is independent of the committed counts per CTA.
                        rsp_status <= (suspect_q || local_fault_now) ? PROTOCOL_FAIL
                                    : rsp_fetch_status != FETCH_ACCEPTED ? FETCH_FAIL
                                    : rsp_agg_outcome != CTA_OK ? CTA_FAIL : OK;
                        state_q <= S_HELD;
                    end
                end
                S_HELD: if (rsp_fire)
                    state_q <= TWO_BEATS && (import_protocol_fault || local_fault_now)
                             ? S_QUARANTINE : S_IDLE;
                S_QUARANTINE: begin end
                default: begin
                    import_protocol_fault <= 1'b1;
                    state_q <= S_QUARANTINE;
                end
            endcase
        end
    end

`ifndef SYNTHESIS
    initial begin
        if (!RECORD_GEOMETRY_OK
            || ADDR_WIDTH < 32 || ADDR_WIDTH > 48 || LMEM_ADDR_WIDTH < 7 || LMEM_ADDR_WIDTH > 30
            || DIM_WIDTH < 1 || DIM_WIDTH > 16
            || (NUM_CTA != 1 && NUM_CTA != 3 && NUM_CTA != 8) || JOB_TAG_BITS < 1
            || (GUARD_TAG_BITS != 7 && GUARD_TAG_BITS != 8)
            || LMEM_ENDPOINT_ROWS < 2 || LMEM_ENDPOINT_ROWS > (1 << (LMEM_ADDR_WIDTH - 5)))
            $fatal(1, "VX_dxa_v2_gzip_readahead_tensor_import: unsupported guard or endpoint geometry");
    end
`endif

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        cmd_fire && !context_ok |=> rsp_valid && rsp_status == BAD_CONTEXT && !(|guard_req_valid));
    assert property (@(posedge clk) disable iff (reset)
        $rose(fetch_cmd_valid) |-> $past(TWO_BEATS
            ? (state_q == S_STORE_CHECK && paid_store_authorizes_fetch && !suspect_q && !local_fault_now)
            : store_committed_clean));
    assert property (@(posedge clk) disable iff (reset)
        (fetch_cmd_valid || guard_req_valid[3] || cta_cmd_valid || guard_req_valid[4])
        |-> paid_store_authorizes_fetch);
    assert property (@(posedge clk) disable iff (reset)
        fetch_cmd_valid |-> (HBM_WIDE'(lease_intermediate_addr) + HBM_WIDE'(RECORD_BYTES) <= HBM_END)
        && (HBM_WIDE'(fetch_payload_window_end) - HBM_WIDE'(fetch_payload_window_base) == HBM_WIDE'(RECORD_BYTES))
        && (HBM_WIDE'(fetch_payload_window_end) <= HBM_WIDE'(desc_window_base_q)
            || HBM_WIDE'(lease_intermediate_addr) >= HBM_WIDE'(desc_window_end_q)));
    assert property (@(posedge clk) disable iff (reset)
        cta_cmd_fire == (dxa_cmd_valid && dxa_cmd_ready));
    assert property (@(posedge clk) disable iff (reset)
        cta_cmd_valid && !cta_cmd_ready |=> cta_cmd_valid
        && $stable({dxa_cmd_tag, dxa_cmd_rank, dxa_cmd_elem_log2, dxa_cmd_source_base, dxa_cmd_lmem_base,
                    dxa_cmd_shape, dxa_cmd_extent, dxa_cmd_origin, dxa_cmd_strides, dxa_cmd_cta_mask,
                    dxa_cmd_expected_bytes, dxa_cmd_oob_fill, dxa_cmd_swizzle, dxa_cmd_im2col,
                    dxa_cmd_batch, dxa_cmd_step, dxa_cmd_dilation, dxa_cmd_pad,
                    dxa_cmd_decompress, dxa_cmd_codec, dxa_cmd_input_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(rsp_fetch_valid) |-> $past(fetch_rsp_fire));
    assert property (@(posedge clk) disable iff (reset)
        $rose(rsp_agg_valid) |-> $past(agg_fire));
    assert property (@(posedge clk) disable iff (reset)
        child_admitted_q && !rsp_agg_valid |-> !rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> lease_valid && !cmd_ready);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status == OK |-> rsp_store_valid && rsp_committed_bytes == RECORD_LENGTH
        && rsp_fetch_valid && rsp_fetch_status == FETCH_ACCEPTED && child_admitted_q
        && rsp_agg_valid && rsp_agg_outcome == CTA_OK);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable({
            rsp_tag, rsp_status, rsp_store_valid, rsp_store_status, rsp_verify_valid, rsp_verify_status,
            rsp_source_valid, rsp_source_status, rsp_source_bytes, rsp_source_prefix_corrected,
            rsp_gzip_valid, rsp_gzip_status, rsp_raw_error, rsp_staged_bytes, rsp_committed_bytes,
            rsp_fetch_valid, rsp_fetch_status, rsp_fetch_meta_beats, rsp_fetch_corrected,
            rsp_agg_valid, rsp_agg_cta_mask, rsp_agg_notified_mask, rsp_agg_outcome, rsp_agg_status,
            rsp_agg_codec_status, rsp_agg_bytes, lease_intermediate_addr, lease_desc_addr,
            lease_cta_mask, lease_child_admitted}));

    if (TWO_BEATS) begin : g_two_beat_assertions
        assert property (@(posedge clk) disable iff (reset)
            store_committed_clean |=> state_q == S_STORE_CHECK && paid_store_authorizes_fetch
                && !fetch_cmd_valid && !guard_req_valid[3] && !guard_req_valid[4]);
        assert property (@(posedge clk) disable iff (reset)
            fetch_cmd_valid |-> HBM_WIDE'(paid_payload_end) <= HBM_END
                && fetch_payload_bytes == RECORD_LENGTH
                && fetch_payload_window_end == 32'(paid_payload_end));
        assert property (@(posedge clk) disable iff (reset)
            fetch_cmd_valid && !fetch_cmd_ready |=> fetch_cmd_valid && $stable({
                rsp_tag, lease_desc_addr, desc_window_base_q, desc_window_end_q, fetch_payload_window_base,
                fetch_payload_window_end, lmem_base_q, lmem_window_base_q, lmem_window_end_q, lease_cta_mask}));
        assert property (@(posedge clk) disable iff (reset)
            store_rsp_fire && store_rsp_status != STORE_OK |=> rsp_valid
                && !fetch_cmd_valid && !cta_cmd_valid && !guard_req_valid[3] && !guard_req_valid[4]);
        assert property (@(posedge clk) disable iff (reset)
            store_rsp_fire && store_rsp_status == STORE_WRITE_FAIL && !bad_store_terminal
                && !suspect_q && !local_fault_now |=> rsp_valid && rsp_status == STORE_FAIL
                && rsp_committed_bytes == $past(store_rsp_committed_bytes));
        assert property (@(posedge clk) disable iff (reset)
            rsp_valid && rsp_committed_bytes == RECORD_COUNT_BITS'(BEAT_BYTES)
                |-> rsp_status != OK && !rsp_fetch_valid && !rsp_agg_valid && !lease_child_admitted
                && !fetch_cmd_valid && !cta_cmd_valid && !guard_req_valid[3] && !guard_req_valid[4]);
        assert property (@(posedge clk) disable iff (reset)
            import_protocol_fault |-> !cmd_ready);
    end
`endif
endmodule
