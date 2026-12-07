// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Opt-in single-owner transfer service. Attach one dedicated READ client
// of VX_hbm3e_beat_guard and one exclusive, direct stock LMEM DMA endpoint
// per locally assigned CTA. No stock/default barrier or cache binding.
module VX_dxa_v2_guarded_cta_service #(
    parameter integer ADDR_WIDTH = 48,
    parameter integer LMEM_ADDR_WIDTH = 18,
    parameter integer DIM_WIDTH = 16,
    parameter integer NUM_CTA = 8,
    parameter integer TAG_WIDTH = 8,
    parameter integer DE_HISTORY_BYTES = 65536,
    parameter integer HBM_ADDR_WIDTH = 25,
    parameter integer HBM_DATA_BITS = 512,
    parameter integer HBM_TAG_WIDTH = 8,
    parameter logic [HBM_TAG_WIDTH-1:0] HBM_READ_TAG = HBM_TAG_WIDTH'(8'hd0),
    parameter integer LMEM_ROW_BYTES = 32,
    parameter integer LMEM_ENDPOINT_ROWS = 128,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1,
    localparam integer CTA_WIDTH = (NUM_CTA > 1) ? $clog2(NUM_CTA) : 1,
    localparam integer LMEM_ROW_WIDTH = LMEM_ADDR_WIDTH - $clog2(LMEM_ROW_BYTES),
    localparam integer HBM_BEAT_BYTES = HBM_DATA_BITS / 8
) (
    input  wire                                clk,
    input  wire                                reset,

    input  wire                                cmd_valid,
    output wire                                cmd_ready,
    input  wire [TAG_WIDTH-1:0]                cmd_tag,
    input  wire [2:0]                          cmd_rank,
    input  wire [1:0]                          cmd_elem_log2,
    input  wire [ADDR_WIDTH-1:0]               cmd_source_base,
    input  wire [LMEM_ADDR_WIDTH-1:0]          cmd_lmem_base,
    input  wire [4:0][DIM_WIDTH-1:0]           cmd_shape,
    input  wire [4:0][DIM_WIDTH-1:0]           cmd_extent,
    input  wire [4:0][DIM_WIDTH:0]             cmd_origin,
    input  wire [4:0][ADDR_WIDTH-1:0]          cmd_strides,
    input  wire [NUM_CTA-1:0]                  cmd_cta_mask,
    input  wire [COUNT_WIDTH-1:0]              cmd_expected_bytes,
    input  wire [63:0]                         cmd_oob_fill,
    input  wire [1:0]                          cmd_swizzle,
    input  wire                                cmd_im2col,
    input  wire [DIM_WIDTH-1:0]                cmd_batch,
    input  wire [1:0][DIM_WIDTH-1:0]           cmd_step,
    input  wire [1:0][DIM_WIDTH-1:0]           cmd_dilation,
    input  wire [1:0][DIM_WIDTH-1:0]           cmd_pad,
    input  wire                                cmd_decompress,
    input  wire [1:0]                          cmd_codec,
    input  wire [31:0]                         cmd_input_bytes,

    // Normalized physical beat address, not the descriptor's byte address.
    output wire                              guard_req_valid,
    input  wire                              guard_req_ready,
    output wire [1:0]                        guard_req_op,
    output wire [HBM_ADDR_WIDTH-1:0]         guard_req_beat,
    output wire [HBM_TAG_WIDTH-1:0]          guard_req_tag,
    output wire [HBM_DATA_BITS-1:0]          guard_req_data,
    output wire [HBM_BEAT_BYTES-1:0]         guard_req_strobe,
    input  wire                              guard_rsp_valid,
    output wire                              guard_rsp_ready,
    input  wire [1:0]                        guard_rsp_op,
    input  wire [HBM_TAG_WIDTH-1:0]          guard_rsp_tag,
    input  wire [HBM_DATA_BITS-1:0]          guard_rsp_data,
    input  wire                              guard_rsp_corrected,
    input  wire                              guard_rsp_error,

    // A DMA write ready/valid edge must be the real endpoint bank write,
    // not a buffered row admission. Keep each CTA's endpoint assignment
    // until the aggregate transfers. The bridge checks mapped row bounds.
    VX_mem_bus_if.master dma_bus_if [NUM_CTA],

    output wire [NUM_CTA-1:0]                    cta_valid,
    input  wire [NUM_CTA-1:0]                    cta_ready,
    output wire [NUM_CTA-1:0][TAG_WIDTH-1:0]     cta_tag,
    output wire [NUM_CTA-1:0][1:0]               cta_outcome,
    output wire [NUM_CTA-1:0][COUNT_WIDTH-1:0]   cta_bytes,
    output wire                                  agg_valid,
    input  wire                                  agg_ready,
    output wire [TAG_WIDTH-1:0]                 agg_tag,
    output wire [NUM_CTA-1:0]                    agg_cta_mask,
    output wire [NUM_CTA-1:0]                    agg_notified_mask,
    output wire [1:0]                            agg_outcome,
    output wire [3:0]                            agg_status,
    output wire [2:0]                            agg_codec_status,
    output wire [NUM_CTA-1:0][COUNT_WIDTH-1:0]   agg_bytes,

    output wire hbm_corrected_pulse,
    output logic guard_protocol_fault,
    output wire receiver_protocol_fault,
    output wire dispatch_protocol_fault
);
    localparam logic [1:0] GUARD_READ = 2'd0;

    if ((NUM_CTA != 1 && NUM_CTA != 3 && NUM_CTA != 8) ||
        LMEM_ROW_BYTES != 32 || LMEM_ROW_WIDTH < 2 || LMEM_ROW_WIDTH > 25 ||
        LMEM_ENDPOINT_ROWS < 2 || LMEM_ENDPOINT_ROWS > (1 << LMEM_ROW_WIDTH) ||
        HBM_ADDR_WIDTH != 25 || HBM_DATA_BITS != 512 ||
        (HBM_TAG_WIDTH != 7 && HBM_TAG_WIDTH != 8)) begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_guarded_cta_service: unsupported guarded or direct DMA geometry");
    end

    wire engine_cmd_ready, receiver_launch_ready, dispatcher_launch_ready;
    wire expect_valid, expect_ready;
    wire [TAG_WIDTH-1:0] expect_tag;
    wire [NUM_CTA-1:0] expect_cta_mask;
    wire [COUNT_WIDTH-1:0] expect_bytes;

    wire terminal_valid, terminal_ready;
    wire [TAG_WIDTH-1:0] terminal_tag;
    wire [NUM_CTA-1:0] terminal_cta_mask;
    wire [3:0] terminal_status;
    wire [2:0] terminal_codec_status;
    wire [NUM_CTA-1:0][COUNT_WIDTH-1:0] terminal_bytes;

    wire retire_valid, retire_ready;
    wire [TAG_WIDTH-1:0] retire_tag;
    wire [NUM_CTA-1:0] retire_cta_mask;
    wire [1:0] retire_outcome;
    wire [3:0] retire_status;
    wire [2:0] retire_codec_status;
    wire [NUM_CTA-1:0][COUNT_WIDTH-1:0] retire_bytes;

    wire row_req_valid, row_req_ready;
    wire [CTA_WIDTH-1:0] row_req_id;
    wire [LMEM_ROW_WIDTH-1:0] row_req_row;
    wire [LMEM_ROW_BYTES-1:0] row_req_strb;
    wire [LMEM_ROW_BYTES*8-1:0] row_req_data;
    wire row_commit_valid, row_commit_ready, row_commit_error;
    wire [CTA_WIDTH-1:0] row_commit_id;

    logic read_pending_r, read_poison_r;
    wire hbm_req_valid, hbm_req_ready, hbm_rsp_valid, hbm_rsp_ready;
    wire hbm_rsp_error;

    // The dispatcher extends ownership beyond the engine's done handshake
    // and the receiver's retirement, through every selected event and the
    // final aggregate. Book all three on the one actual command transfer.
    wire admission_open = !reset && receiver_launch_ready && dispatcher_launch_ready && !read_pending_r;
    assign cmd_ready = engine_cmd_ready && admission_open;
    wire launch_fire = cmd_valid && cmd_ready;
    wire expect_fire = expect_valid && expect_ready;

    // The child issues a single fixed-tag READ at a time, even when a byte
    // access requires two beats. Do not let an unrelated envelope spend an
    // owed READ, or let its eventual genuine reply leak into a new owner.
    assign guard_req_valid = !reset && hbm_req_valid && !read_pending_r;
    assign hbm_req_ready = !reset && guard_req_ready && !read_pending_r;
    assign guard_req_op = GUARD_READ;
    assign guard_req_data = '0;
    assign guard_req_strobe = '0;
    wire guard_request_fire = guard_req_valid && guard_req_ready;
    wire reply_shape_ok = guard_rsp_op == GUARD_READ && guard_rsp_tag == HBM_READ_TAG;
    wire reply_match = read_pending_r && reply_shape_ok;

    // REQ_FIRST/REQ_NEXT cannot take a reply in the same cycle they issue.
    // Hold a correctly shaped coincident response until that real issue is
    // recorded. The attached beat guard's request ready is independent of
    // its response ready; no ready path feeds guard_req_valid.
    wire hold_coincident_reply = guard_request_fire && reply_shape_ok;
    assign guard_rsp_ready = !reset && !hold_coincident_reply && (!reply_match || hbm_rsp_ready);
    assign hbm_rsp_valid = !reset && guard_rsp_valid && reply_match;
    assign hbm_rsp_error = guard_rsp_error || read_poison_r;
    wire guard_echo_fire = guard_rsp_valid && guard_rsp_ready;
    wire guard_response_fire = guard_echo_fire && reply_match;
    wire foreign_echo = guard_echo_fire && !reply_match;

    // An unowned echo diagnoses but cannot mint data or close a debt. A
    // foreign echo alongside admission or during an owed READ poisons just
    // that READ; consume the real match and complete it as a transfer error.
    // No retry/timeout or equal-tag replay claim. Coordinate reset with the
    // guard and endpoints (including flushing old replies); an already
    // committed bank write is not canceled by reset or a later error.
    always_ff @(posedge clk) begin
        if (reset) begin
            read_pending_r <= 1'b0;
            read_poison_r <= 1'b0;
            guard_protocol_fault <= 1'b0;
        end else begin
            if (foreign_echo)
                guard_protocol_fault <= 1'b1;
            if (guard_request_fire) begin
                read_pending_r <= 1'b1;
                read_poison_r <= foreign_echo;
            end else if (guard_response_fire) begin
                read_pending_r <= 1'b0;
                read_poison_r <= 1'b0;
            end else if (read_pending_r && foreign_echo) begin
                read_poison_r <= 1'b1;
            end
        end
    end

    VX_dxa_v2_hbm #(
        .ADDR_WIDTH(ADDR_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .DIM_WIDTH(DIM_WIDTH),
        .NUM_CTA(NUM_CTA), .TAG_WIDTH(TAG_WIDTH), .DE_HISTORY_BYTES(DE_HISTORY_BYTES),
        .HBM_ADDR_WIDTH(HBM_ADDR_WIDTH), .HBM_DATA_BITS(HBM_DATA_BITS), .HBM_TAG_WIDTH(HBM_TAG_WIDTH),
        .HBM_READ_TAG(HBM_READ_TAG), .LMEM_ROW_BYTES(LMEM_ROW_BYTES)
    ) u_hbm (
        .clk, .reset, .cmd_valid(cmd_valid && admission_open), .cmd_ready(engine_cmd_ready),
        .cmd_tag, .cmd_rank, .cmd_elem_log2, .cmd_source_base, .cmd_lmem_base, .cmd_shape, .cmd_extent,
        .cmd_origin, .cmd_strides, .cmd_cta_mask, .cmd_expected_bytes, .cmd_oob_fill, .cmd_swizzle,
        .cmd_im2col, .cmd_batch, .cmd_step, .cmd_dilation, .cmd_pad, .cmd_decompress, .cmd_codec, .cmd_input_bytes,
        .expect_valid, .expect_ready, .expect_tag, .expect_cta_mask, .expect_bytes,
        .hbm_req_valid, .hbm_req_ready, .hbm_req_addr(guard_req_beat), .hbm_req_tag(guard_req_tag),
        .hbm_rsp_valid, .hbm_rsp_ready, .hbm_rsp_write(guard_rsp_op != GUARD_READ),
        .hbm_rsp_tag(guard_rsp_tag), .hbm_rsp_data(guard_rsp_data),
        .hbm_rsp_corrected(guard_rsp_corrected && !hbm_rsp_error), .hbm_rsp_error, .hbm_corrected_pulse,
        .cta_req_valid(row_req_valid), .cta_req_ready(row_req_ready), .cta_req_id(row_req_id),
        .cta_req_row(row_req_row), .cta_req_strb(row_req_strb), .cta_req_data(row_req_data),
        .cta_commit_valid(row_commit_valid), .cta_commit_ready(row_commit_ready),
        .cta_commit_id(row_commit_id), .cta_commit_error(row_commit_error),
        .done_valid(terminal_valid), .done_ready(terminal_ready), .done_tag(terminal_tag),
        .done_cta_mask(terminal_cta_mask), .done_status(terminal_status),
        .done_codec_status(terminal_codec_status), .done_bytes(terminal_bytes)
    );

    // Preserve the child's full logical row address into the endpoint
    // bounds check. High rows need not be representable on the physical
    // DMA bus: the bridge rejects them before it narrows that address.
    VX_dxa_v2_cta_lmem_bridge #(
        .NUM_CTA(NUM_CTA), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH),
        .ROW_BYTES(LMEM_ROW_BYTES), .ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS)
    ) u_lmem_bridge (
        .clk, .reset, .cta_req_valid(row_req_valid), .cta_req_ready(row_req_ready),
        .cta_req_id(row_req_id), .cta_req_row(row_req_row), .cta_req_strb(row_req_strb), .cta_req_data(row_req_data),
        .cta_commit_valid(row_commit_valid), .cta_commit_ready(row_commit_ready),
        .cta_commit_id(row_commit_id), .cta_commit_error(row_commit_error), .dma_bus_if
    );

    VX_dxa_v2_completion_receiver #(
        .NUM_CTA(NUM_CTA), .TAG_WIDTH(TAG_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH)
    ) u_receiver (
        .clk, .reset, .launch_ready(receiver_launch_ready), .launch_fire, .launch_tag(cmd_tag),
        .launch_cta_mask(cmd_cta_mask), .launch_expected_bytes(cmd_expected_bytes),
        .expect_valid, .expect_ready, .expect_tag, .expect_cta_mask, .expect_bytes,
        .done_valid(terminal_valid), .done_ready(terminal_ready), .done_tag(terminal_tag),
        .done_cta_mask(terminal_cta_mask), .done_status(terminal_status),
        .done_codec_status(terminal_codec_status), .done_bytes(terminal_bytes),
        .retire_valid, .retire_ready, .retire_outcome, .retire_tag, .retire_cta_mask,
        .retire_status, .retire_codec_status, .retire_bytes, .protocol_fault(receiver_protocol_fault)
    );

    VX_dxa_v2_cta_completion_dispatch #(
        .NUM_CTA(NUM_CTA), .TAG_WIDTH(TAG_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH)
    ) u_dispatch (
        .clk, .reset, .launch_ready(dispatcher_launch_ready), .launch_fire, .launch_tag(cmd_tag),
        .launch_cta_mask(cmd_cta_mask), .launch_expected_bytes(cmd_expected_bytes),
        .expect_fire, .expect_tag, .expect_cta_mask, .expect_bytes,
        .retire_valid, .retire_ready, .retire_tag, .retire_cta_mask, .retire_outcome, .retire_status,
        .retire_codec_status, .retire_bytes,
        .cta_valid, .cta_ready, .cta_tag, .cta_outcome, .cta_bytes,
        .agg_valid, .agg_ready, .agg_tag, .agg_cta_mask, .agg_notified_mask, .agg_outcome,
        .agg_status, .agg_codec_status, .agg_bytes, .protocol_fault(dispatch_protocol_fault)
    );

`ifdef ASSERTIONS
    wire terminal_fire = terminal_valid && terminal_ready;
    wire retire_fire = retire_valid && retire_ready;

    assert property (@(posedge clk) disable iff (reset)
        ((|cta_valid) || agg_valid || terminal_fire || retire_fire) |-> !cmd_ready);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid &&
        $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        guard_request_fire && guard_rsp_valid && reply_shape_ok |-> !guard_rsp_ready);
    assert property (@(posedge clk) disable iff (reset)
        foreign_echo && (read_pending_r || guard_request_fire) |=>
        read_pending_r && read_poison_r && guard_protocol_fault);
    assert property (@(posedge clk) disable iff (reset)
        hbm_rsp_valid |-> read_pending_r && reply_shape_ok);
`endif
endmodule
