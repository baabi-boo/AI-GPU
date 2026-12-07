// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Real integrated descriptor service sharing native media among its three
// children, with actual stock SRAM writes and independent LSU readback.
module tb_dxa_v2_guarded_descriptor_service_top
    import VX_gpu_pkg::*;
(
    input wire clk,
    input wire reset,
    input wire publish_valid,
    output wire publish_ready,
    input wire [7:0] publish_tag,
    input wire [31:0] publish_desc_addr,
    input wire [31:0] publish_desc_window_base,
    input wire [31:0] publish_desc_window_end,
    input wire [31:0] publish_payload_window_base,
    input wire [31:0] publish_payload_window_end,
    input wire [12:0] publish_lmem_base,
    input wire [13:0] publish_lmem_window_base,
    input wire [13:0] publish_lmem_window_end,
    input wire [2:0] publish_cta_mask,
    input wire [2:0] publish_rank,
    input wire [1:0] publish_elem_log2,
    input wire [31:0] publish_source_base,
    input wire [4:0][7:0] publish_shape,
    input wire [4:0][7:0] publish_extent,
    input wire [4:0][8:0] publish_origin,
    input wire [4:0][31:0] publish_strides,
    input wire [13:0] publish_expected_bytes,
    input wire [63:0] publish_oob_fill,
    input wire [1:0] publish_swizzle,
    input wire publish_im2col,
    input wire [7:0] publish_batch,
    input wire [1:0][7:0] publish_step,
    input wire [1:0][7:0] publish_dilation,
    input wire [1:0][7:0] publish_pad,
    input wire publish_decompress,
    input wire [1:0] publish_codec,
    input wire [31:0] publish_input_bytes,
    output wire publish_rsp_valid,
    output wire publish_rsp_ready,
    output wire [7:0] publish_rsp_tag,
    output wire [2:0] publish_rsp_status,
    output wire [7:0] publish_rsp_committed_bytes,
    output wire publish_rsp_fetch_valid,
    output wire [2:0] publish_rsp_fetch_status,
    output wire [1:0] publish_rsp_fetch_meta_beats,
    output wire publish_rsp_fetch_corrected,
    output wire publish_protocol_fault,
    output wire fetch_valid,
    output wire fetch_ready,
    output wire [7:0] fetch_tag,
    output wire [31:0] fetch_desc_addr,
    output wire [31:0] fetch_desc_window_base,
    output wire [31:0] fetch_desc_window_end,
    output wire [31:0] fetch_payload_window_base,
    output wire [31:0] fetch_payload_window_end,
    output wire [12:0] fetch_lmem_base,
    output wire [13:0] fetch_lmem_window_base,
    output wire [13:0] fetch_lmem_window_end,
    output wire [2:0] fetch_cta_mask,
    output wire fetch_rsp_valid,
    output wire fetch_rsp_ready,
    output wire [7:0] fetch_rsp_tag,
    output wire [2:0] fetch_rsp_status,
    output wire [1:0] fetch_rsp_meta_beats,
    output wire fetch_rsp_corrected,
    output wire fetch_protocol_fault,
    output wire dxa_cmd_valid,
    output wire dxa_cmd_ready,
    output wire [7:0] dxa_cmd_tag,
    output wire [2:0] dxa_cmd_rank,
    output wire [1:0] dxa_cmd_elem_log2,
    output wire [31:0] dxa_cmd_source_base,
    output wire [12:0] dxa_cmd_lmem_base,
    output wire [4:0][7:0] dxa_cmd_shape,
    output wire [4:0][7:0] dxa_cmd_extent,
    output wire [4:0][8:0] dxa_cmd_origin,
    output wire [4:0][31:0] dxa_cmd_strides,
    output wire [2:0] dxa_cmd_cta_mask,
    output wire [13:0] dxa_cmd_expected_bytes,
    output wire [63:0] dxa_cmd_oob_fill,
    output wire [1:0] dxa_cmd_swizzle,
    output wire dxa_cmd_im2col,
    output wire [7:0] dxa_cmd_batch,
    output wire [1:0][7:0] dxa_cmd_step,
    output wire [1:0][7:0] dxa_cmd_dilation,
    output wire [1:0][7:0] dxa_cmd_pad,
    output wire dxa_cmd_decompress,
    output wire [1:0] dxa_cmd_codec,
    output wire [31:0] dxa_cmd_input_bytes,
    output wire launch_fire,
    output wire engine_launch_fire,
    output wire expect_valid,
    output wire expect_ready,
    output wire expect_fire,
    output wire [7:0] expect_tag,
    output wire [2:0] expect_cta_mask,
    output wire [13:0] expect_bytes,
    output wire done_valid,
    output wire done_ready,
    output wire done_fire,
    output wire [7:0] done_tag,
    output wire [2:0] done_cta_mask,
    output wire [3:0] done_status,
    output wire [2:0] done_codec_status,
    output wire [13:0] done_bytes [3],
    output wire retire_valid,
    output wire retire_ready,
    output wire retire_fire,
    output wire [7:0] retire_tag,
    output wire [2:0] retire_cta_mask,
    output wire [1:0] retire_outcome,
    output wire [3:0] retire_status,
    output wire [2:0] retire_codec_status,
    output wire [13:0] retire_bytes [3],

    output wire [2:0] cta_valid,
    input wire [2:0] cta_ready,
    output wire [7:0] cta_tag [3],
    output wire [1:0] cta_outcome [3],
    output wire [13:0] cta_bytes [3],
    output wire agg_valid,
    output wire agg_ready,
    output wire [7:0] agg_tag,
    output wire [2:0] agg_cta_mask,
    output wire [2:0] agg_notified_mask,
    output wire [1:0] agg_outcome,
    output wire [3:0] agg_status,
    output wire [2:0] agg_codec_status,
    output wire [13:0] agg_bytes [3],

    output wire src_valid,
    output wire src_ready,
    output wire [31:0] src_addr,
    output wire [1:0] src_size,
    output wire src_rsp_valid,
    output wire src_rsp_ready,
    output wire [63:0] src_rsp_data,
    output wire src_rsp_corrected,
    output wire src_rsp_error,
    output wire guard_req_valid,
    output wire guard_req_ready,
    output wire [1:0] guard_req_op,
    output wire [24:0] guard_req_beat,
    output wire [7:0] guard_req_tag,
    output wire [511:0] guard_req_data,
    output wire [63:0] guard_req_strobe,
    output wire guard_rsp_valid,
    output wire guard_rsp_ready,
    output wire [1:0] guard_rsp_op,
    output wire [7:0] guard_rsp_tag,
    output wire [511:0] guard_rsp_data,
    output wire guard_rsp_write,
    output wire guard_rsp_corrected,
    output wire guard_rsp_error,
    output wire hbm_corrected_pulse,
    output wire service_guard_protocol_fault,
    output wire receiver_protocol_fault,
    output wire dispatch_protocol_fault,
    output wire service_read_pending,
    output wire service_read_poison,


    output wire write_req_valid,
    output wire write_req_ready,
    output wire [1:0] write_req_op,
    output wire [24:0] write_req_beat,
    output wire [7:0] write_req_tag,
    output wire [511:0] write_req_data,
    output wire [63:0] write_req_strobe,
    output wire write_rsp_valid,
    output wire write_rsp_ready,
    output wire [1:0] write_rsp_op,
    output wire [7:0] write_rsp_tag,
    output wire [511:0] write_rsp_data,
    output wire write_rsp_corrected,
    output wire write_rsp_error,

    output wire meta_req_valid,
    output wire meta_req_ready,
    output wire [1:0] meta_req_op,
    output wire [24:0] meta_req_beat,
    output wire [7:0] meta_req_tag,
    output wire [511:0] meta_req_data,
    output wire [63:0] meta_req_strobe,
    output wire meta_rsp_valid,
    output wire meta_rsp_ready,
    output wire [1:0] meta_rsp_op,
    output wire [7:0] meta_rsp_tag,
    output wire [511:0] meta_rsp_data,
    output wire meta_rsp_corrected,
    output wire meta_rsp_error,

    output wire native_req_valid,
    output wire native_req_ready,
    output wire native_req_write,
    output wire [24:0] native_req_beat,
    output wire [7:0] native_req_tag,
    output wire [511:0] native_req_data,
    output wire native_rsp_valid,
    output wire native_rsp_ready,
    output wire native_rsp_write,
    output wire [7:0] native_rsp_tag,
    output wire [511:0] native_rsp_data,
    output wire native_rsp_corrected,
    output wire native_rsp_error,
    output wire [1:0] phy_cmd_valid,
    input wire [1:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op [2],
    output wire [2:0] phy_cmd_bank [2],
    output wire [14:0] phy_cmd_row [2],
    output wire [5:0] phy_cmd_col [2],
    output wire [5:0] phy_cmd_token [2],
    output wire [575:0] phy_cmd_wcode [2],
    input wire [1:0] phy_cpl_valid,
    output wire [1:0] phy_cpl_ready,
    input wire [5:0] phy_cpl_token [2],
    input wire [575:0] phy_cpl_rcode [2],
    input wire [1:0] phy_cpl_error,
    output wire [1:0] refresh_overdue,
    output wire [1:0] phy_protocol_fault,
    output wire guard_protocol_fault,

    output wire ingress_valid,
    output wire ingress_ready,
    output wire [1:0] ingress_id,
    output wire [7:0] ingress_row,
    output wire [31:0] ingress_strb,
    output wire [255:0] ingress_data,
    output wire commit_valid,
    output wire commit_ready,
    output wire [1:0] commit_id,
    output wire commit_error,

    output wire [2:0] bank_valid,
    output wire [2:0] bank_ready,
    output wire [2:0] bank_fire,
    output wire [6:0] bank_row [3],
    output wire [31:0] bank_strb [3],
    output wire [255:0] bank_data [3],
    output wire [3:0] bank_write_mask [3],

    // Seed and read the same SRAM by its ordinary independent LSU path.
    input wire [2:0] lsu_valid,
    output wire [2:0] lsu_ready,
    input wire lsu_write,
    input wire [6:0] lsu_row,
    input wire [7:0] lsu_tag,
    input wire [255:0] lsu_wdata,
    output wire [2:0] lsu_rsp_valid,
    input wire [2:0] lsu_rsp_ready,
    output wire [7:0] lsu_rsp_tag [3],
    output wire [3:0] lsu_rsp_mask [3],
    output wire [255:0] lsu_rsp_data [3],

    // Only actual admitted private terminals feed this held outer result.
    input wire publish_terminal_allow,
    input wire aggregate_terminal_allow,
    output wire rsp_valid,
    input wire rsp_ready,
    output wire [7:0] rsp_tag,
    output wire [2:0] rsp_publish_status,
    output wire [7:0] rsp_publish_committed_bytes,
    output wire rsp_fetch_valid,
    output wire [2:0] rsp_fetch_status,
    output wire [1:0] rsp_fetch_meta_beats,
    output wire rsp_fetch_corrected,
    output wire rsp_child_valid,
    output wire [2:0] rsp_agg_cta_mask,
    output wire [2:0] rsp_agg_notified_mask,
    output wire [1:0] rsp_agg_outcome,
    output wire [3:0] rsp_agg_status,
    output wire [2:0] rsp_agg_codec_status,
    output wire [13:0] rsp_agg_bytes [3],
    output wire rsp_lease_protocol_fault,
    output wire lease_valid,
    output wire [7:0] lease_tag,
    output wire [31:0] lease_desc_addr,
    output wire [31:0] lease_payload_window_base,
    output wire [31:0] lease_payload_window_end,
    output wire [12:0] lease_lmem_base,
    output wire [13:0] lease_lmem_window_base,
    output wire [13:0] lease_lmem_window_end,
    output wire [2:0] lease_cta_mask,
    output wire lease_child_admitted,
    output wire lease_protocol_fault,
    output wire publish_fire,
    output wire publication_terminal_fire,
    output wire aggregate_terminal_fire,
    output wire leaf_publish_valid,
    output wire leaf_publish_ready
);
    localparam int DMA_TAG_W = UUID_WIDTH + 1;
    VX_mem_bus_if #(.DATA_SIZE(32), .TAG_WIDTH(DMA_TAG_W), .ADDR_WIDTH(7)) dma_ports[3]();
    wire [2:0][7:0] svc_cta_tag;
    wire [2:0][1:0] svc_cta_outcome;
    wire [2:0][13:0] svc_cta_bytes, svc_agg_bytes, joined_agg_bytes;
    wire [511:0] guard_data [3];
    wire [1:0] guard_op [3];
    wire [7:0] guard_tag [3];
    wire [2:0] hbm_ready, hbm_valid, hbm_corrected, hbm_error;

    VX_dxa_v2_guarded_descriptor_service #(
        .ADDR_WIDTH(32), .LMEM_ADDR_WIDTH(13), .DIM_WIDTH(8), .NUM_CTA(3),
        .TAG_WIDTH(8), .GUARD_TAG_WIDTH(8), .DE_HISTORY_BYTES(512), .LMEM_ENDPOINT_ROWS(128)
    ) u_service (
        .clk, .reset, .publish_valid,
        .publish_ready, .publish_tag, .publish_desc_addr,
        .publish_desc_window_base, .publish_desc_window_end, .publish_payload_window_base,
        .publish_payload_window_end, .publish_lmem_base, .publish_lmem_window_base,
        .publish_lmem_window_end, .publish_cta_mask, .publish_rank,
        .publish_elem_log2, .publish_source_base, .publish_shape,
        .publish_extent, .publish_origin, .publish_strides,
        .publish_expected_bytes, .publish_oob_fill, .publish_swizzle,
        .publish_im2col, .publish_batch, .publish_step,
        .publish_dilation, .publish_pad, .publish_decompress,
        .publish_codec, .publish_input_bytes, .publish_terminal_allow,
        .aggregate_terminal_allow, .rsp_valid, .rsp_ready,
        .rsp_tag, .rsp_publish_status, .rsp_publish_committed_bytes,
        .rsp_fetch_valid, .rsp_fetch_status, .rsp_fetch_meta_beats,
        .rsp_fetch_corrected, .rsp_child_valid, .rsp_agg_cta_mask,
        .rsp_agg_notified_mask, .rsp_agg_outcome, .rsp_agg_status,
        .rsp_agg_codec_status, .rsp_lease_protocol_fault, .lease_valid,
        .lease_tag, .lease_desc_addr, .lease_payload_window_base,
        .lease_payload_window_end, .lease_lmem_base, .lease_lmem_window_base,
        .lease_lmem_window_end, .lease_cta_mask, .lease_child_admitted,
        .lease_protocol_fault, .publish_protocol_fault, .fetch_protocol_fault,
        .receiver_protocol_fault, .dispatch_protocol_fault, .cta_valid,
        .cta_ready, .rsp_agg_bytes(joined_agg_bytes), .payload_guard_protocol_fault(service_guard_protocol_fault),
        .payload_hbm_corrected_pulse(hbm_corrected_pulse), .cta_tag(svc_cta_tag), .cta_outcome(svc_cta_outcome),
        .cta_bytes(svc_cta_bytes), .dma_bus_if(dma_ports), .publish_guard_req_valid(write_req_valid),
        .fetch_guard_req_valid(meta_req_valid), .payload_guard_req_valid(guard_req_valid), .publish_guard_req_ready(write_req_ready),
        .fetch_guard_req_ready(meta_req_ready), .payload_guard_req_ready(guard_req_ready), .publish_guard_req_op(write_req_op),
        .fetch_guard_req_op(meta_req_op), .payload_guard_req_op(guard_req_op), .publish_guard_req_beat(write_req_beat),
        .fetch_guard_req_beat(meta_req_beat), .payload_guard_req_beat(guard_req_beat), .publish_guard_req_tag(write_req_tag),
        .fetch_guard_req_tag(meta_req_tag), .payload_guard_req_tag(guard_req_tag), .publish_guard_req_data(write_req_data),
        .fetch_guard_req_data(meta_req_data), .payload_guard_req_data(guard_req_data), .publish_guard_req_strobe(write_req_strobe),
        .fetch_guard_req_strobe(meta_req_strobe), .payload_guard_req_strobe(guard_req_strobe), .publish_guard_rsp_valid(write_rsp_valid),
        .fetch_guard_rsp_valid(meta_rsp_valid), .payload_guard_rsp_valid(guard_rsp_valid), .publish_guard_rsp_ready(write_rsp_ready),
        .fetch_guard_rsp_ready(meta_rsp_ready), .payload_guard_rsp_ready(guard_rsp_ready), .publish_guard_rsp_op(write_rsp_op),
        .fetch_guard_rsp_op(meta_rsp_op), .payload_guard_rsp_op(guard_rsp_op), .publish_guard_rsp_tag(write_rsp_tag),
        .fetch_guard_rsp_tag(meta_rsp_tag), .payload_guard_rsp_tag(guard_rsp_tag), .publish_guard_rsp_data(write_rsp_data),
        .fetch_guard_rsp_data(meta_rsp_data), .payload_guard_rsp_data(guard_rsp_data), .publish_guard_rsp_corrected(write_rsp_corrected),
        .fetch_guard_rsp_corrected(meta_rsp_corrected), .payload_guard_rsp_corrected(guard_rsp_corrected), .publish_guard_rsp_error(write_rsp_error),
        .fetch_guard_rsp_error(meta_rsp_error), .payload_guard_rsp_error(guard_rsp_error)
    );

    // The original two actual child terminals: observation, not fabrication.
    assign publish_rsp_valid = u_service.u_publish.publish_rsp_valid;
    assign publish_rsp_ready = u_service.u_publish.publish_rsp_ready;
    assign publish_rsp_tag = u_service.u_publish.publish_rsp_tag;
    assign publish_rsp_status = u_service.u_publish.publish_rsp_status;
    assign publish_rsp_committed_bytes = u_service.u_publish.publish_rsp_committed_bytes;
    assign publish_rsp_fetch_valid = u_service.u_publish.publish_rsp_fetch_valid;
    assign publish_rsp_fetch_status = u_service.u_publish.publish_rsp_fetch_status;
    assign publish_rsp_fetch_meta_beats = u_service.u_publish.publish_rsp_fetch_meta_beats;
    assign publish_rsp_fetch_corrected = u_service.u_publish.publish_rsp_fetch_corrected;
    assign fetch_valid = u_service.u_fetch.fetch_valid;
    assign fetch_ready = u_service.u_fetch.fetch_ready;
    assign fetch_tag = u_service.u_fetch.fetch_tag;
    assign fetch_desc_addr = u_service.u_fetch.fetch_desc_addr;
    assign fetch_desc_window_base = u_service.u_fetch.fetch_desc_window_base;
    assign fetch_desc_window_end = u_service.u_fetch.fetch_desc_window_end;
    assign fetch_payload_window_base = u_service.u_fetch.fetch_payload_window_base;
    assign fetch_payload_window_end = u_service.u_fetch.fetch_payload_window_end;
    assign fetch_lmem_base = u_service.u_fetch.fetch_lmem_base;
    assign fetch_lmem_window_base = u_service.u_fetch.fetch_lmem_window_base;
    assign fetch_lmem_window_end = u_service.u_fetch.fetch_lmem_window_end;
    assign fetch_cta_mask = u_service.u_fetch.fetch_cta_mask;
    assign fetch_rsp_valid = u_service.u_fetch.fetch_rsp_valid;
    assign fetch_rsp_ready = u_service.u_fetch.fetch_rsp_ready;
    assign fetch_rsp_tag = u_service.u_fetch.fetch_rsp_tag;
    assign fetch_rsp_status = u_service.u_fetch.fetch_rsp_status;
    assign fetch_rsp_meta_beats = u_service.u_fetch.fetch_rsp_meta_beats;
    assign fetch_rsp_corrected = u_service.u_fetch.fetch_rsp_corrected;
    assign dxa_cmd_valid = u_service.u_fetch.dxa_cmd_valid;
    assign dxa_cmd_ready = u_service.u_fetch.dxa_cmd_ready;
    assign dxa_cmd_tag = u_service.u_fetch.dxa_cmd_tag;
    assign dxa_cmd_rank = u_service.u_fetch.dxa_cmd_rank;
    assign dxa_cmd_elem_log2 = u_service.u_fetch.dxa_cmd_elem_log2;
    assign dxa_cmd_source_base = u_service.u_fetch.dxa_cmd_source_base;
    assign dxa_cmd_lmem_base = u_service.u_fetch.dxa_cmd_lmem_base;
    assign dxa_cmd_shape = u_service.u_fetch.dxa_cmd_shape;
    assign dxa_cmd_extent = u_service.u_fetch.dxa_cmd_extent;
    assign dxa_cmd_origin = u_service.u_fetch.dxa_cmd_origin;
    assign dxa_cmd_strides = u_service.u_fetch.dxa_cmd_strides;
    assign dxa_cmd_cta_mask = u_service.u_fetch.dxa_cmd_cta_mask;
    assign dxa_cmd_expected_bytes = u_service.u_fetch.dxa_cmd_expected_bytes;
    assign dxa_cmd_oob_fill = u_service.u_fetch.dxa_cmd_oob_fill;
    assign dxa_cmd_swizzle = u_service.u_fetch.dxa_cmd_swizzle;
    assign dxa_cmd_im2col = u_service.u_fetch.dxa_cmd_im2col;
    assign dxa_cmd_batch = u_service.u_fetch.dxa_cmd_batch;
    assign dxa_cmd_step = u_service.u_fetch.dxa_cmd_step;
    assign dxa_cmd_dilation = u_service.u_fetch.dxa_cmd_dilation;
    assign dxa_cmd_pad = u_service.u_fetch.dxa_cmd_pad;
    assign dxa_cmd_decompress = u_service.u_fetch.dxa_cmd_decompress;
    assign dxa_cmd_codec = u_service.u_fetch.dxa_cmd_codec;
    assign dxa_cmd_input_bytes = u_service.u_fetch.dxa_cmd_input_bytes;
    assign agg_valid = u_service.u_cta.agg_valid;
    assign agg_ready = u_service.u_cta.agg_ready;
    assign agg_tag = u_service.u_cta.agg_tag;
    assign agg_cta_mask = u_service.u_cta.agg_cta_mask;
    assign agg_notified_mask = u_service.u_cta.agg_notified_mask;
    assign agg_outcome = u_service.u_cta.agg_outcome;
    assign agg_status = u_service.u_cta.agg_status;
    assign agg_codec_status = u_service.u_cta.agg_codec_status;
    assign svc_agg_bytes = u_service.u_cta.agg_bytes;
    assign publish_fire = u_service.publish_fire;
    assign publication_terminal_fire = u_service.publish_rsp_fire;
    assign aggregate_terminal_fire = u_service.agg_fire;
    assign leaf_publish_valid = u_service.u_publish.publish_valid;
    assign leaf_publish_ready = u_service.u_publish.publish_ready;

    // p0 writes descriptors, p1 reads them back, p2 is the existing
    // guarded DXA payload stream. No modeled descriptor substitute.
    VX_hbm3e_guarded_top #(.CLIENTS(3), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8)) u_guard (
        .clk, .reset,
        .req_valid({guard_req_valid, meta_req_valid, write_req_valid}), .req_ready(hbm_ready),
        .req_op('{write_req_op, meta_req_op, guard_req_op}), .req_beat('{write_req_beat, meta_req_beat, guard_req_beat}),
        .req_tag('{write_req_tag, meta_req_tag, guard_req_tag}), .req_data('{write_req_data, meta_req_data, guard_req_data}),
        .req_strobe('{write_req_strobe, meta_req_strobe, guard_req_strobe}),
        .rsp_valid(hbm_valid), .rsp_ready({guard_rsp_ready, meta_rsp_ready, write_rsp_ready}),
        .rsp_op(guard_op), .rsp_tag(guard_tag), .rsp_data(guard_data),
        .rsp_corrected(hbm_corrected), .rsp_error(hbm_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row,
        .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );
    assign write_req_ready = hbm_ready[0];
    assign write_rsp_valid = hbm_valid[0];
    assign write_rsp_op = guard_op[0];
    assign write_rsp_tag = guard_tag[0];
    assign write_rsp_data = guard_data[0];
    assign write_rsp_corrected = hbm_corrected[0];
    assign write_rsp_error = hbm_error[0];

    assign meta_req_ready = hbm_ready[1];
    assign meta_rsp_valid = hbm_valid[1];
    assign meta_rsp_op = guard_op[1];
    assign meta_rsp_tag = guard_tag[1];
    assign meta_rsp_data = guard_data[1];
    assign meta_rsp_corrected = hbm_corrected[1];
    assign meta_rsp_error = hbm_error[1];

    assign guard_req_ready = hbm_ready[2];
    assign guard_rsp_valid = hbm_valid[2];
    assign guard_rsp_op = guard_op[2];
    assign guard_rsp_tag = guard_tag[2];
    assign guard_rsp_data = guard_data[2];
    assign guard_rsp_write = guard_op[2] != 2'b00;
    assign guard_rsp_corrected = hbm_corrected[2];
    assign guard_rsp_error = hbm_error[2];

    assign native_req_valid = u_guard.native_req_valid;
    assign native_req_ready = u_guard.native_req_ready;
    assign native_req_write = u_guard.native_req_write;
    assign native_req_beat = u_guard.native_req_beat;
    assign native_req_tag = u_guard.native_req_tag;
    assign native_req_data = u_guard.native_req_data;
    assign native_rsp_valid = u_guard.native_rsp_valid;
    assign native_rsp_ready = u_guard.native_rsp_ready;
    assign native_rsp_write = u_guard.native_rsp_write;
    assign native_rsp_tag = u_guard.native_rsp_tag;
    assign native_rsp_data = u_guard.native_rsp_data;
    assign native_rsp_corrected = u_guard.native_rsp_corrected;
    assign native_rsp_error = u_guard.native_rsp_error;

    // Passive taps only. Ingress is not the commit point, and the
    // engine terminal and receiver retirement do not imply CTA delivery.
    assign launch_fire = u_service.dxa_cmd_fire;
    assign engine_launch_fire = u_service.u_cta.u_hbm.cmd_valid && u_service.u_cta.u_hbm.cmd_ready;
    assign expect_valid = u_service.u_cta.expect_valid;
    assign expect_ready = u_service.u_cta.expect_ready;
    assign expect_fire = u_service.u_cta.expect_fire;
    assign expect_tag = u_service.u_cta.expect_tag;
    assign expect_cta_mask = u_service.u_cta.expect_cta_mask;
    assign expect_bytes = u_service.u_cta.expect_bytes;
    assign done_valid = u_service.u_cta.terminal_valid;
    assign done_ready = u_service.u_cta.terminal_ready;
    assign done_fire = done_valid && done_ready;
    assign done_tag = u_service.u_cta.terminal_tag;
    assign done_cta_mask = u_service.u_cta.terminal_cta_mask;
    assign done_status = u_service.u_cta.terminal_status;
    assign done_codec_status = u_service.u_cta.terminal_codec_status;
    assign retire_valid = u_service.u_cta.retire_valid;
    assign retire_ready = u_service.u_cta.retire_ready;
    assign retire_fire = retire_valid && retire_ready;
    assign retire_tag = u_service.u_cta.retire_tag;
    assign retire_cta_mask = u_service.u_cta.retire_cta_mask;
    assign retire_outcome = u_service.u_cta.retire_outcome;
    assign retire_status = u_service.u_cta.retire_status;
    assign retire_codec_status = u_service.u_cta.retire_codec_status;
    assign ingress_valid = u_service.u_cta.row_req_valid;
    assign ingress_ready = u_service.u_cta.row_req_ready;
    assign ingress_id = u_service.u_cta.row_req_id;
    assign ingress_row = u_service.u_cta.row_req_row;
    assign ingress_strb = u_service.u_cta.row_req_strb;
    assign ingress_data = u_service.u_cta.row_req_data;
    assign commit_valid = u_service.u_cta.row_commit_valid;
    assign commit_ready = u_service.u_cta.row_commit_ready;
    assign commit_id = u_service.u_cta.row_commit_id;
    assign commit_error = u_service.u_cta.row_commit_error;
    assign src_valid = u_service.u_cta.u_hbm.gmem_req_valid;
    assign src_ready = u_service.u_cta.u_hbm.gmem_req_ready;
    assign src_addr = u_service.u_cta.u_hbm.gmem_req_addr;
    assign src_size = u_service.u_cta.u_hbm.gmem_req_size;
    assign src_rsp_valid = u_service.u_cta.u_hbm.gmem_rsp_valid;
    assign src_rsp_ready = u_service.u_cta.u_hbm.gmem_rsp_ready;
    assign src_rsp_data = u_service.u_cta.u_hbm.gmem_rsp_data;
    assign src_rsp_corrected = u_service.u_cta.u_hbm.gmem_rsp_corrected;
    assign src_rsp_error = u_service.u_cta.u_hbm.gmem_rsp_error;
    assign service_read_pending = u_service.u_cta.read_pending_r;
    assign service_read_poison = u_service.u_cta.read_poison_r;

    for (genvar i = 0; i < 3; ++i) begin : g_cta
        VX_lsu_mem_if #(.NUM_LANES(4), .DATA_SIZE(8), .TAG_WIDTH(8), .ADDR_WIDTH(9)) lsu_port[1]();
        VX_lmem_unit #(
            .SIZE(4096), .NUM_BLOCKS(1), .NUM_LANES(4), .NUM_BANKS(4), .WORD_SIZE(8),
            .ADDR_WIDTH(9), .TAG_WIDTH(8), .DMA_ENABLE(1), .DMA_TAG_WIDTH(DMA_TAG_W), .AMO_ENABLE(0)
        ) u_lmem (
            .clk, .reset,
`ifdef PERF_ENABLE
            `UNUSED_PIN (lmem_perf),
`endif
            .lsu_mem_if(lsu_port), .dma_bus_if(dma_ports[i])
        );
        assign done_bytes[i] = u_service.u_cta.terminal_bytes[i];
        assign retire_bytes[i] = u_service.u_cta.retire_bytes[i];
        assign cta_tag[i] = svc_cta_tag[i];
        assign cta_outcome[i] = svc_cta_outcome[i];
        assign cta_bytes[i] = svc_cta_bytes[i];
        assign agg_bytes[i] = svc_agg_bytes[i];
        assign rsp_agg_bytes[i] = joined_agg_bytes[i];
        assign bank_valid[i] = dma_ports[i].req_valid;
        assign bank_ready[i] = dma_ports[i].req_ready;
        assign bank_fire[i] = u_lmem.dma_fire;
        assign bank_row[i] = dma_ports[i].req_data.addr;
        assign bank_strb[i] = dma_ports[i].req_data.byteen;
        assign bank_data[i] = dma_ports[i].req_data.data;

        assign lsu_port[0].req_valid = lsu_valid[i];
        assign lsu_port[0].req_data.rw = lsu_write;
        assign lsu_port[0].req_data.mask = '1;
        assign lsu_port[0].req_data.user = '0;
        assign lsu_port[0].req_data.tag = lsu_tag;
        assign lsu_port[0].req_data.byteen = '1;
        assign lsu_port[0].req_data.data = lsu_wdata;
        assign lsu_ready[i] = lsu_port[0].req_ready;
        assign lsu_rsp_valid[i] = lsu_port[0].rsp_valid;
        assign lsu_rsp_tag[i] = lsu_port[0].rsp_data.tag;
        assign lsu_rsp_mask[i] = lsu_port[0].rsp_data.mask;
        assign lsu_rsp_data[i] = lsu_port[0].rsp_data.data;
        assign lsu_port[0].rsp_ready = lsu_rsp_ready[i];
        for (genvar bank = 0; bank < 4; ++bank) begin : g_bank
            assign lsu_port[0].req_data.addr[bank] = {lsu_row, 2'(bank)};
            assign bank_write_mask[i][bank] = u_lmem.g_data_store[bank].dma_wr_b;
        end
    end
endmodule
