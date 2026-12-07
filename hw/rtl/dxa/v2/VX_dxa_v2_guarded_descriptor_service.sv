// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// One opt-in trusted LE128 submission through the existing P33 publisher,
// P32 fetcher and guarded CTA service. The actual P32-to-CTA handshake is
// the only source of child ownership. A publication receipt, including
// any diagnostic, cannot pay the independently owed CTA aggregate.
//
// The caller retains the exclusive 128-byte metadata allocation, payload
// grant and assigned DMA endpoints while the lease is live. This top admits
// only one local submission; it does not arbitrate external allocations or
// writers. Reset is coordinated with the guard, DMA and endpoint consumers.
// Counts describe the real reports, not rollback, persistence or replay
// protection. There is no forced drain or completion deadline. No stock
// command, queue or barrier is enabled.
module VX_dxa_v2_guarded_descriptor_service #(
    parameter integer ADDR_WIDTH = 48,
    parameter integer LMEM_ADDR_WIDTH = 18,
    parameter integer DIM_WIDTH = 16,
    parameter integer NUM_CTA = 8,
    parameter integer TAG_WIDTH = 8,
    parameter integer GUARD_TAG_WIDTH = 8,
    parameter integer LMEM_ENDPOINT_ROWS = 128,
    parameter integer DE_HISTORY_BYTES = 65536,
    parameter logic [GUARD_TAG_WIDTH-1:0] PAYLOAD_READ_TAG = GUARD_TAG_WIDTH'(8'hd0),
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    input wire                                      clk,
    input wire                                      reset,

    input wire                                      publish_valid,
    output wire                                     publish_ready,
    input wire    [TAG_WIDTH-1:0]                   publish_tag,
    input wire    [31:0]                            publish_desc_addr,
    input wire    [31:0]                            publish_desc_window_base,
    input wire    [31:0]                            publish_desc_window_end,
    input wire    [31:0]                            publish_payload_window_base,
    input wire    [31:0]                            publish_payload_window_end,
    input wire    [LMEM_ADDR_WIDTH-1:0]             publish_lmem_base,
    input wire    [COUNT_WIDTH-1:0]                 publish_lmem_window_base,
    input wire    [COUNT_WIDTH-1:0]                 publish_lmem_window_end,
    input wire    [NUM_CTA-1:0]                     publish_cta_mask,
    input wire    [2:0]                             publish_rank,
    input wire    [1:0]                             publish_elem_log2,
    input wire    [ADDR_WIDTH-1:0]                  publish_source_base,
    input wire    [4:0][DIM_WIDTH-1:0]              publish_shape,
    input wire    [4:0][DIM_WIDTH-1:0]              publish_extent,
    input wire    [4:0][DIM_WIDTH:0]                publish_origin,
    input wire    [4:0][ADDR_WIDTH-1:0]             publish_strides,
    input wire    [COUNT_WIDTH-1:0]                 publish_expected_bytes,
    input wire    [63:0]                            publish_oob_fill,
    input wire    [1:0]                             publish_swizzle,
    input wire                                      publish_im2col,
    input wire    [DIM_WIDTH-1:0]                   publish_batch,
    input wire    [1:0][DIM_WIDTH-1:0]              publish_step,
    input wire    [1:0][DIM_WIDTH-1:0]              publish_dilation,
    input wire    [1:0][DIM_WIDTH-1:0]              publish_pad,
    input wire                                      publish_decompress,
    input wire    [1:0]                             publish_codec,
    input wire    [31:0]                            publish_input_bytes,

    // A permit is acceptance capacity, not a second result consumer.
    // Tie high unless the trusted binder specifically needs to delay that
    // private terminal. Neither permit controls per-CTA notifications.
    input wire                                      publish_terminal_allow,
    input wire                                      aggregate_terminal_allow,

    // Three distinct clients of one unchanged 25-bit, 512-bit beat guard.
    output wire                                     publish_guard_req_valid,
    input wire                                      publish_guard_req_ready,
    output wire   [1:0]                             publish_guard_req_op,
    output wire   [24:0]                            publish_guard_req_beat,
    output wire   [GUARD_TAG_WIDTH-1:0]             publish_guard_req_tag,
    output wire   [511:0]                           publish_guard_req_data,
    output wire   [63:0]                            publish_guard_req_strobe,
    input wire                                      publish_guard_rsp_valid,
    output wire                                     publish_guard_rsp_ready,
    input wire    [1:0]                             publish_guard_rsp_op,
    input wire    [GUARD_TAG_WIDTH-1:0]             publish_guard_rsp_tag,
    input wire    [511:0]                           publish_guard_rsp_data,
    input wire                                      publish_guard_rsp_corrected,
    input wire                                      publish_guard_rsp_error,

    output wire                                     fetch_guard_req_valid,
    input wire                                      fetch_guard_req_ready,
    output wire   [1:0]                             fetch_guard_req_op,
    output wire   [24:0]                            fetch_guard_req_beat,
    output wire   [GUARD_TAG_WIDTH-1:0]             fetch_guard_req_tag,
    output wire   [511:0]                           fetch_guard_req_data,
    output wire   [63:0]                            fetch_guard_req_strobe,
    input wire                                      fetch_guard_rsp_valid,
    output wire                                     fetch_guard_rsp_ready,
    input wire    [1:0]                             fetch_guard_rsp_op,
    input wire    [GUARD_TAG_WIDTH-1:0]             fetch_guard_rsp_tag,
    input wire    [511:0]                           fetch_guard_rsp_data,
    input wire                                      fetch_guard_rsp_corrected,
    input wire                                      fetch_guard_rsp_error,

    output wire                                     payload_guard_req_valid,
    input wire                                      payload_guard_req_ready,
    output wire   [1:0]                             payload_guard_req_op,
    output wire   [24:0]                            payload_guard_req_beat,
    output wire   [GUARD_TAG_WIDTH-1:0]             payload_guard_req_tag,
    output wire   [511:0]                           payload_guard_req_data,
    output wire   [63:0]                            payload_guard_req_strobe,
    input wire                                      payload_guard_rsp_valid,
    output wire                                     payload_guard_rsp_ready,
    input wire    [1:0]                             payload_guard_rsp_op,
    input wire    [GUARD_TAG_WIDTH-1:0]             payload_guard_rsp_tag,
    input wire    [511:0]                           payload_guard_rsp_data,
    input wire                                      payload_guard_rsp_corrected,
    input wire                                      payload_guard_rsp_error,

    // Exclusive stock DMA endpoint per local CTA, with real write commits.
    VX_mem_bus_if.master dma_bus_if [NUM_CTA],
    output wire   [NUM_CTA-1:0]                     cta_valid,
    input wire    [NUM_CTA-1:0]                     cta_ready,
    output wire   [NUM_CTA-1:0][TAG_WIDTH-1:0]      cta_tag,
    output wire   [NUM_CTA-1:0][1:0]                cta_outcome,
    output wire   [NUM_CTA-1:0][COUNT_WIDTH-1:0]    cta_bytes,

    // Augment the typed publisher receipt with the actual child aggregate.
    // If no child command was accepted, rsp_child_valid and all agg fields
    // are zero. The fields are not inferred from the publisher status.
    output wire                                     rsp_valid,
    input wire                                      rsp_ready,
    output wire   [TAG_WIDTH-1:0]                   rsp_tag,
    output logic  [2:0]                             rsp_publish_status,
    output logic  [7:0]                             rsp_publish_committed_bytes,
    output logic                                    rsp_fetch_valid,
    output logic  [2:0]                             rsp_fetch_status,
    output logic  [1:0]                             rsp_fetch_meta_beats,
    output logic                                    rsp_fetch_corrected,
    output logic                                    rsp_child_valid,
    output logic  [NUM_CTA-1:0]                     rsp_agg_cta_mask,
    output logic  [NUM_CTA-1:0]                     rsp_agg_notified_mask,
    output logic  [1:0]                             rsp_agg_outcome,
    output logic  [3:0]                             rsp_agg_status,
    output logic  [2:0]                             rsp_agg_codec_status,
    output logic  [NUM_CTA-1:0][COUNT_WIDTH-1:0]    rsp_agg_bytes,
    output logic                                    rsp_lease_protocol_fault,

    // Lease scope, captured only on the common real publisher acceptance.
    output wire                                     lease_valid,
    output logic  [TAG_WIDTH-1:0]                   lease_tag,
    output logic  [31:0]                            lease_desc_addr,
    output logic  [31:0]                            lease_payload_window_base,
    output logic  [31:0]                            lease_payload_window_end,
    output logic  [LMEM_ADDR_WIDTH-1:0]             lease_lmem_base,
    output logic  [COUNT_WIDTH-1:0]                 lease_lmem_window_base,
    output logic  [COUNT_WIDTH-1:0]                 lease_lmem_window_end,
    output logic  [NUM_CTA-1:0]                     lease_cta_mask,
    output wire                                     lease_child_admitted,
    output logic                                    lease_protocol_fault,

    output wire                                     publish_protocol_fault,
    output wire                                     fetch_protocol_fault,
    output wire                                     payload_guard_protocol_fault,
    output wire                                     receiver_protocol_fault,
    output wire                                     dispatch_protocol_fault,
    output wire                                     payload_hbm_corrected_pulse
);

    wire publish_inner_valid, publish_inner_ready, cta_cmd_valid, cta_cmd_ready;
    wire publish_rsp_valid;
    wire publish_rsp_ready;
    wire [TAG_WIDTH-1:0] publish_rsp_tag;
    wire [2:0] publish_rsp_status;
    wire [7:0] publish_rsp_committed_bytes;
    wire publish_rsp_fetch_valid;
    wire [2:0] publish_rsp_fetch_status;
    wire [1:0] publish_rsp_fetch_meta_beats;
    wire publish_rsp_fetch_corrected;
    wire fetch_valid;
    wire fetch_ready;
    wire [TAG_WIDTH-1:0] fetch_tag;
    wire [31:0] fetch_desc_addr;
    wire [31:0] fetch_desc_window_base;
    wire [31:0] fetch_desc_window_end;
    wire [31:0] fetch_payload_window_base;
    wire [31:0] fetch_payload_window_end;
    wire [LMEM_ADDR_WIDTH-1:0] fetch_lmem_base;
    wire [COUNT_WIDTH-1:0] fetch_lmem_window_base;
    wire [COUNT_WIDTH-1:0] fetch_lmem_window_end;
    wire [NUM_CTA-1:0] fetch_cta_mask;
    wire fetch_rsp_valid;
    wire fetch_rsp_ready;
    wire [TAG_WIDTH-1:0] fetch_rsp_tag;
    wire [2:0] fetch_rsp_status;
    wire [1:0] fetch_rsp_meta_beats;
    wire fetch_rsp_corrected;

    wire dxa_cmd_valid;
    wire dxa_cmd_ready;
    wire [TAG_WIDTH-1:0] dxa_cmd_tag;
    wire [2:0] dxa_cmd_rank;
    wire [1:0] dxa_cmd_elem_log2;
    wire [ADDR_WIDTH-1:0] dxa_cmd_source_base;
    wire [LMEM_ADDR_WIDTH-1:0] dxa_cmd_lmem_base;
    wire [4:0][DIM_WIDTH-1:0] dxa_cmd_shape;
    wire [4:0][DIM_WIDTH-1:0] dxa_cmd_extent;
    wire [4:0][DIM_WIDTH:0] dxa_cmd_origin;
    wire [4:0][ADDR_WIDTH-1:0] dxa_cmd_strides;
    wire [NUM_CTA-1:0] dxa_cmd_cta_mask;
    wire [COUNT_WIDTH-1:0] dxa_cmd_expected_bytes;
    wire [63:0] dxa_cmd_oob_fill;
    wire [1:0] dxa_cmd_swizzle;
    wire dxa_cmd_im2col;
    wire [DIM_WIDTH-1:0] dxa_cmd_batch;
    wire [1:0][DIM_WIDTH-1:0] dxa_cmd_step;
    wire [1:0][DIM_WIDTH-1:0] dxa_cmd_dilation;
    wire [1:0][DIM_WIDTH-1:0] dxa_cmd_pad;
    wire dxa_cmd_decompress;
    wire [1:0] dxa_cmd_codec;
    wire [31:0] dxa_cmd_input_bytes;

    wire agg_valid;
    wire agg_ready;
    wire [TAG_WIDTH-1:0] agg_tag;
    wire [NUM_CTA-1:0] agg_cta_mask;
    wire [NUM_CTA-1:0] agg_notified_mask;
    wire [1:0] agg_outcome;
    wire [3:0] agg_status;
    wire [2:0] agg_codec_status;
    wire [NUM_CTA-1:0][COUNT_WIDTH-1:0] agg_bytes;


    localparam [2:0] FETCH_ACCEPTED = 3'd0;
    logic lease_live_q, child_admitted_q, publication_paid_q, aggregate_paid_q, result_held_q;
    logic attempt_fault_q;

    assign lease_valid = !reset && lease_live_q;
    assign lease_child_admitted = lease_valid && child_admitted_q;
    assign rsp_valid = !reset && result_held_q;
    assign rsp_tag = lease_tag;
    wire rsp_fire = rsp_valid && rsp_ready;

    // Symmetric admission gating: the publisher sees exactly the public
    // submission edge, and cannot refill while the host receipt is held.
    wire submission_open = !reset && !lease_live_q;
    assign publish_inner_valid = submission_open && publish_valid;
    assign publish_ready = submission_open && publish_inner_ready;
    wire publish_fire = publish_valid && publish_ready;

    // Bind the fetched command to the immutable accepted grant. These bits
    // are not supplied by an external observer or reconstructed from status.
    wire child_offer_owned = lease_live_q && !child_admitted_q && !publication_paid_q && !result_held_q
                           && dxa_cmd_tag == lease_tag && dxa_cmd_lmem_base == lease_lmem_base
                           && dxa_cmd_cta_mask == lease_cta_mask;
    assign cta_cmd_valid = !reset && dxa_cmd_valid && child_offer_owned;
    assign dxa_cmd_ready = !reset && cta_cmd_ready && child_offer_owned;
    wire dxa_cmd_fire = dxa_cmd_valid && dxa_cmd_ready;

    // These are the genuine child READYs, not parallel observations from
    // synthetic receipts. Mismatched private offers are diagnosed and cannot
    // close a debt; the exclusive registered children produce truthful tags.
    wire publication_owned = lease_live_q && !publication_paid_q && !result_held_q
                           && publish_rsp_tag == lease_tag;
    wire aggregate_owned = lease_live_q && child_admitted_q && !aggregate_paid_q && !result_held_q
                         && agg_tag == lease_tag && agg_cta_mask == lease_cta_mask;
    assign publish_rsp_ready = !reset && publication_owned && publish_terminal_allow;
    assign agg_ready = !reset && aggregate_owned && aggregate_terminal_allow;
    wire publish_rsp_fire = publish_rsp_valid && publish_rsp_ready;
    wire agg_fire = agg_valid && agg_ready;
    wire child_is_booked = child_admitted_q || dxa_cmd_fire;
    wire publisher_reports_accept = publish_rsp_fetch_valid && publish_rsp_fetch_status == FETCH_ACCEPTED;
    wire lease_fault_now = (dxa_cmd_valid && !child_offer_owned)
                        || (publish_rsp_valid && !publication_owned)
                        || (agg_valid && !aggregate_owned)
                        || (publish_rsp_fire && (publisher_reports_accept != child_is_booked));

    // Phase completion follows independent actual handshakes, in either
    // order. Publication status is not part of the retirement condition.
    wire complete_now = (publication_paid_q || publish_rsp_fire)
                      && (!child_is_booked || aggregate_paid_q || agg_fire);


    VX_dxa_v2_guarded_descriptor_publish #(
        .ADDR_WIDTH(ADDR_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .DIM_WIDTH(DIM_WIDTH),
        .NUM_CTA(NUM_CTA), .TAG_WIDTH(TAG_WIDTH), .GUARD_TAG_WIDTH(GUARD_TAG_WIDTH),
        .LMEM_ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS)
    ) u_publish (
        .clk, .reset, .publish_valid(publish_inner_valid), .publish_ready(publish_inner_ready), .publish_tag,
        .publish_desc_addr, .publish_desc_window_base, .publish_desc_window_end,
        .publish_payload_window_base, .publish_payload_window_end, .publish_lmem_base,
        .publish_lmem_window_base, .publish_lmem_window_end, .publish_cta_mask, .publish_rank,
        .publish_elem_log2, .publish_source_base, .publish_shape, .publish_extent, .publish_origin,
        .publish_strides, .publish_expected_bytes, .publish_oob_fill, .publish_swizzle, .publish_im2col,
        .publish_batch, .publish_step, .publish_dilation, .publish_pad, .publish_decompress, .publish_codec,
        .publish_input_bytes, .publish_rsp_valid, .publish_rsp_ready, .publish_rsp_tag, .publish_rsp_status,
        .publish_rsp_committed_bytes, .publish_rsp_fetch_valid, .publish_rsp_fetch_status,
        .publish_rsp_fetch_meta_beats, .publish_rsp_fetch_corrected, .protocol_fault(publish_protocol_fault),
        .fetch_valid, .fetch_ready, .fetch_tag, .fetch_desc_addr, .fetch_desc_window_base,
        .fetch_desc_window_end, .fetch_payload_window_base, .fetch_payload_window_end, .fetch_lmem_base,
        .fetch_lmem_window_base, .fetch_lmem_window_end, .fetch_cta_mask, .fetch_rsp_valid, .fetch_rsp_ready,
        .fetch_rsp_tag, .fetch_rsp_status, .fetch_rsp_meta_beats, .fetch_rsp_corrected,
        .guard_req_valid(publish_guard_req_valid), .guard_req_ready(publish_guard_req_ready),
        .guard_req_op(publish_guard_req_op), .guard_req_beat(publish_guard_req_beat),
        .guard_req_tag(publish_guard_req_tag), .guard_req_data(publish_guard_req_data),
        .guard_req_strobe(publish_guard_req_strobe), .guard_rsp_valid(publish_guard_rsp_valid),
        .guard_rsp_ready(publish_guard_rsp_ready), .guard_rsp_op(publish_guard_rsp_op),
        .guard_rsp_tag(publish_guard_rsp_tag), .guard_rsp_data(publish_guard_rsp_data),
        .guard_rsp_corrected(publish_guard_rsp_corrected), .guard_rsp_error(publish_guard_rsp_error)
    );

    VX_dxa_v2_guarded_descriptor_fetch #(
        .ADDR_WIDTH(ADDR_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .DIM_WIDTH(DIM_WIDTH),
        .NUM_CTA(NUM_CTA), .TAG_WIDTH(TAG_WIDTH), .GUARD_TAG_WIDTH(GUARD_TAG_WIDTH),
        .LMEM_ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS)
    ) u_fetch (
        .clk, .reset, .fetch_valid, .fetch_ready, .fetch_tag, .fetch_desc_addr, .fetch_desc_window_base,
        .fetch_desc_window_end, .fetch_payload_window_base, .fetch_payload_window_end, .fetch_lmem_base,
        .fetch_lmem_window_base, .fetch_lmem_window_end, .fetch_cta_mask, .fetch_rsp_valid, .fetch_rsp_ready,
        .fetch_rsp_tag, .fetch_rsp_status, .fetch_rsp_meta_beats, .fetch_rsp_corrected,
        .protocol_fault(fetch_protocol_fault), .dxa_cmd_valid, .dxa_cmd_ready, .dxa_cmd_tag, .dxa_cmd_rank,
        .dxa_cmd_elem_log2, .dxa_cmd_source_base, .dxa_cmd_lmem_base, .dxa_cmd_shape, .dxa_cmd_extent,
        .dxa_cmd_origin, .dxa_cmd_strides, .dxa_cmd_cta_mask, .dxa_cmd_expected_bytes, .dxa_cmd_oob_fill,
        .dxa_cmd_swizzle, .dxa_cmd_im2col, .dxa_cmd_batch, .dxa_cmd_step, .dxa_cmd_dilation, .dxa_cmd_pad,
        .dxa_cmd_decompress, .dxa_cmd_codec, .dxa_cmd_input_bytes, .guard_req_valid(fetch_guard_req_valid),
        .guard_req_ready(fetch_guard_req_ready), .guard_req_op(fetch_guard_req_op),
        .guard_req_beat(fetch_guard_req_beat), .guard_req_tag(fetch_guard_req_tag),
        .guard_req_data(fetch_guard_req_data), .guard_req_strobe(fetch_guard_req_strobe),
        .guard_rsp_valid(fetch_guard_rsp_valid), .guard_rsp_ready(fetch_guard_rsp_ready),
        .guard_rsp_op(fetch_guard_rsp_op), .guard_rsp_tag(fetch_guard_rsp_tag),
        .guard_rsp_data(fetch_guard_rsp_data), .guard_rsp_corrected(fetch_guard_rsp_corrected),
        .guard_rsp_error(fetch_guard_rsp_error)
    );

    VX_dxa_v2_guarded_cta_service #(
        .ADDR_WIDTH(ADDR_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .DIM_WIDTH(DIM_WIDTH),
        .NUM_CTA(NUM_CTA), .TAG_WIDTH(TAG_WIDTH), .DE_HISTORY_BYTES(DE_HISTORY_BYTES),
        .HBM_ADDR_WIDTH(25), .HBM_DATA_BITS(512), .HBM_TAG_WIDTH(GUARD_TAG_WIDTH),
        .HBM_READ_TAG(PAYLOAD_READ_TAG), .LMEM_ROW_BYTES(32), .LMEM_ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS)
    ) u_cta (
        .clk, .reset, .cmd_valid(cta_cmd_valid), .cmd_ready(cta_cmd_ready), .cmd_tag(dxa_cmd_tag),
        .cmd_rank(dxa_cmd_rank), .cmd_elem_log2(dxa_cmd_elem_log2), .cmd_source_base(dxa_cmd_source_base),
        .cmd_lmem_base(dxa_cmd_lmem_base), .cmd_shape(dxa_cmd_shape), .cmd_extent(dxa_cmd_extent),
        .cmd_origin(dxa_cmd_origin), .cmd_strides(dxa_cmd_strides), .cmd_cta_mask(dxa_cmd_cta_mask),
        .cmd_expected_bytes(dxa_cmd_expected_bytes), .cmd_oob_fill(dxa_cmd_oob_fill),
        .cmd_swizzle(dxa_cmd_swizzle), .cmd_im2col(dxa_cmd_im2col), .cmd_batch(dxa_cmd_batch),
        .cmd_step(dxa_cmd_step), .cmd_dilation(dxa_cmd_dilation), .cmd_pad(dxa_cmd_pad),
        .cmd_decompress(dxa_cmd_decompress), .cmd_codec(dxa_cmd_codec),
        .cmd_input_bytes(dxa_cmd_input_bytes), .guard_req_valid(payload_guard_req_valid),
        .guard_req_ready(payload_guard_req_ready), .guard_req_op(payload_guard_req_op),
        .guard_req_beat(payload_guard_req_beat), .guard_req_tag(payload_guard_req_tag),
        .guard_req_data(payload_guard_req_data), .guard_req_strobe(payload_guard_req_strobe),
        .guard_rsp_valid(payload_guard_rsp_valid), .guard_rsp_ready(payload_guard_rsp_ready),
        .guard_rsp_op(payload_guard_rsp_op), .guard_rsp_tag(payload_guard_rsp_tag),
        .guard_rsp_data(payload_guard_rsp_data), .guard_rsp_corrected(payload_guard_rsp_corrected),
        .guard_rsp_error(payload_guard_rsp_error), .dma_bus_if, .cta_valid, .cta_ready, .cta_tag,
        .cta_outcome, .cta_bytes, .agg_valid, .agg_ready, .agg_tag, .agg_cta_mask, .agg_notified_mask,
        .agg_outcome, .agg_status, .agg_codec_status, .agg_bytes,
        .hbm_corrected_pulse(payload_hbm_corrected_pulse),
        .guard_protocol_fault(payload_guard_protocol_fault), .receiver_protocol_fault,
        .dispatch_protocol_fault
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            lease_live_q <= 1'b0;
            child_admitted_q <= 1'b0;
            publication_paid_q <= 1'b0;
            aggregate_paid_q <= 1'b0;
            result_held_q <= 1'b0;
            attempt_fault_q <= 1'b0;
            lease_protocol_fault <= 1'b0;
            lease_tag <= '0;
            lease_desc_addr <= '0;
            lease_payload_window_base <= '0;
            lease_payload_window_end <= '0;
            lease_lmem_base <= '0;
            lease_lmem_window_base <= '0;
            lease_lmem_window_end <= '0;
            lease_cta_mask <= '0;
            rsp_publish_status <= '0;
            rsp_publish_committed_bytes <= '0;
            rsp_fetch_valid <= 1'b0;
            rsp_fetch_status <= '0;
            rsp_fetch_meta_beats <= '0;
            rsp_fetch_corrected <= 1'b0;
            rsp_child_valid <= 1'b0;
            rsp_agg_cta_mask <= '0;
            rsp_agg_notified_mask <= '0;
            rsp_agg_outcome <= '0;
            rsp_agg_status <= '0;
            rsp_agg_codec_status <= '0;
            rsp_agg_bytes <= '0;
            rsp_lease_protocol_fault <= 1'b0;
        end else begin
            if (lease_fault_now)
                lease_protocol_fault <= 1'b1;

            if (publish_fire) begin
                lease_live_q <= 1'b1;
                child_admitted_q <= 1'b0;
                publication_paid_q <= 1'b0;
                aggregate_paid_q <= 1'b0;
                attempt_fault_q <= lease_fault_now;
                lease_tag <= publish_tag;
                lease_desc_addr <= publish_desc_addr;
                lease_payload_window_base <= publish_payload_window_base;
                lease_payload_window_end <= publish_payload_window_end;
                lease_lmem_base <= publish_lmem_base;
                lease_lmem_window_base <= publish_lmem_window_base;
                lease_lmem_window_end <= publish_lmem_window_end;
                lease_cta_mask <= publish_cta_mask;
                // No child fields may carry credit from the previous lease.
                rsp_child_valid <= 1'b0;
                rsp_agg_cta_mask <= '0;
                rsp_agg_notified_mask <= '0;
                rsp_agg_outcome <= '0;
                rsp_agg_status <= '0;
                rsp_agg_codec_status <= '0;
                rsp_agg_bytes <= '0;
            end else if (rsp_fire) begin
                lease_live_q <= 1'b0;
                result_held_q <= 1'b0;
            end else if (lease_live_q && !result_held_q) begin
                if (lease_fault_now)
                    attempt_fault_q <= 1'b1;
                if (dxa_cmd_fire)
                    child_admitted_q <= 1'b1;
                if (publish_rsp_fire) begin
                    publication_paid_q <= 1'b1;
                    rsp_publish_status <= publish_rsp_status;
                    rsp_publish_committed_bytes <= publish_rsp_committed_bytes;
                    rsp_fetch_valid <= publish_rsp_fetch_valid;
                    rsp_fetch_status <= publish_rsp_fetch_status;
                    rsp_fetch_meta_beats <= publish_rsp_fetch_meta_beats;
                    rsp_fetch_corrected <= publish_rsp_fetch_corrected;
                end
                if (agg_fire) begin
                    aggregate_paid_q <= 1'b1;
                    rsp_child_valid <= 1'b1;
                    rsp_agg_cta_mask <= agg_cta_mask;
                    rsp_agg_notified_mask <= agg_notified_mask;
                    rsp_agg_outcome <= agg_outcome;
                    rsp_agg_status <= agg_status;
                    rsp_agg_codec_status <= agg_codec_status;
                    rsp_agg_bytes <= agg_bytes;
                end
                if (complete_now) begin
                    result_held_q <= 1'b1;
                    rsp_lease_protocol_fault <= attempt_fault_q || lease_fault_now;
                end
            end
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        publish_fire == (publish_inner_valid && publish_inner_ready));
    assert property (@(posedge clk) disable iff (reset)
        dxa_cmd_fire == (cta_cmd_valid && cta_cmd_ready));
    assert property (@(posedge clk) disable iff (reset)
        dxa_cmd_fire |-> lease_live_q && !child_admitted_q);
    assert property (@(posedge clk) disable iff (reset)
        agg_fire |-> child_admitted_q && !aggregate_paid_q && agg_tag == lease_tag);
    assert property (@(posedge clk) disable iff (reset)
        lease_live_q |-> !publish_ready && !publish_inner_valid);
    assert property (@(posedge clk) disable iff (reset)
        lease_live_q && !rsp_fire |=> lease_live_q && $stable({
            lease_tag, lease_desc_addr, lease_payload_window_base, lease_payload_window_end,
            lease_lmem_base, lease_lmem_window_base, lease_lmem_window_end, lease_cta_mask}));
    assert property (@(posedge clk) disable iff (reset)
        child_admitted_q && lease_live_q && !aggregate_paid_q |-> !rsp_valid);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> lease_live_q && publication_paid_q && rsp_child_valid == child_admitted_q
        && (!child_admitted_q || aggregate_paid_q));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_child_valid |-> ({rsp_agg_cta_mask, rsp_agg_notified_mask,
            rsp_agg_outcome, rsp_agg_status, rsp_agg_codec_status, rsp_agg_bytes} == '0));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable({
            rsp_tag, rsp_publish_status, rsp_publish_committed_bytes, rsp_fetch_valid,
            rsp_fetch_status, rsp_fetch_meta_beats, rsp_fetch_corrected, rsp_child_valid,
            rsp_agg_cta_mask, rsp_agg_notified_mask, rsp_agg_outcome, rsp_agg_status,
            rsp_agg_codec_status, rsp_agg_bytes, rsp_lease_protocol_fault}));
`endif
endmodule
