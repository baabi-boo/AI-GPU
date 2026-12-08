// SPDX-License-Identifier: Apache-2.0
// Real three-endpoint guarded descriptor/decoder path. This fixture adds only
// external PHY timing, two-sided stalls and independent stock SRAM probes.
`include "VX_define.vh"

module tb_dxa_v2_guarded_cta_role_projector_top import VX_gpu_pkg::*; (
    input wire clk, reset,
    input wire submit_valid,
    input wire [1:0] submit_case,
    input wire [31:0] submit_epoch,
    output wire submit_ready, publish_fire, source_lease_valid, source_child_admitted,
    output wire [31:0] source_lease_tag,
    output wire lease_active, protocol_fault, service_fault, guard_fault,
    output wire [31:0] lease_epoch,

    input wire [2:0] bank_allow, source_event_allow,
    output wire [2:0] source_event_valid, source_event_ready,
    output wire [31:0] source_event_tag[3],
    output wire [1:0] source_event_outcome[3],
    output wire [13:0] source_event_bytes[3],
    output wire agg_native_valid, agg_native_fire, child_fire, engine_terminal_fire,
    output wire [31:0] agg_tag, engine_tag,
    output wire [2:0] agg_mask, agg_notified, agg_codec, engine_mask, engine_codec,
    output wire [1:0] agg_outcome,
    output wire [3:0] agg_status, engine_status,
    output wire [13:0] agg_bytes[3], engine_bytes[3],
    output wire [7:0] child_extent0,
    output wire [31:0] child_tag, child_source,
    output wire [2:0] child_mask,
    output wire [31:0] child_input_bytes,
    output wire [13:0] child_expected,
    output wire [2:0] child_rank,
    output wire [1:0] child_elem, child_codec,
    output wire child_decompress,

    output wire terminal_valid, terminal_ready, raw_valid,
    input wire raw_ready,
    output wire [31:0] terminal_tag,
    output wire [2:0] terminal_publish_status,
    output wire [7:0] terminal_publish_committed_bytes,
    output wire terminal_fetch_valid,
    output wire [2:0] terminal_fetch_status,
    output wire [1:0] terminal_fetch_meta_beats,
    output wire terminal_fetch_corrected,
    output wire terminal_child_valid,
    output wire [2:0] terminal_agg_cta_mask,
    output wire [2:0] terminal_agg_notified_mask,
    output wire [1:0] terminal_agg_outcome,
    output wire [3:0] terminal_agg_status,
    output wire [2:0] terminal_agg_codec_status,
    output wire [13:0] terminal_agg_bytes[3],
    output wire terminal_lease_protocol_fault,
    output wire [31:0] raw_tag,
    output wire [2:0] raw_publish_status,
    output wire [7:0] raw_publish_committed_bytes,
    output wire raw_fetch_valid,
    output wire [2:0] raw_fetch_status,
    output wire [1:0] raw_fetch_meta_beats,
    output wire raw_fetch_corrected,
    output wire raw_child_valid,
    output wire [2:0] raw_agg_cta_mask,
    output wire [2:0] raw_agg_notified_mask,
    output wire [1:0] raw_agg_outcome,
    output wire [3:0] raw_agg_status,
    output wire [2:0] raw_agg_codec_status,
    output wire [13:0] raw_agg_bytes[3],
    output wire raw_lease_protocol_fault,
    output wire [1:0] role_event_valid, role_result_valid,
    input wire [1:0] role_event_ready, role_result_ready,
    output wire [31:0] role_event_epoch[2], role_result_epoch[2],
    output wire [1:0] role_event_outcome[2],
    output wire [2:0] role_result_kind[2],
    output wire [7:0] role_result_status[2],
    output wire [13:0] role_event_bytes[2], role_result_bytes[2],
    output wire [1:0] role_result_child_admitted, role_result_event_delivered,

    output wire [2:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready,
    output wire [1:0] guard_op[3], guard_rsp_op[3],
    output wire [24:0] guard_beat[3],
    output wire [7:0] guard_tag[3], guard_rsp_tag[3],
    output wire [63:0] guard_strobe[3],
    output wire [511:0] guard_data[3], guard_rsp_data[3],
    output wire [2:0] guard_rsp_corrected, guard_rsp_error,
    output wire native_req_valid, native_req_ready, native_req_write,
    output wire [24:0] native_req_beat,
    output wire [7:0] native_req_tag,
    output wire [511:0] native_req_data,
    output wire native_rsp_valid, native_rsp_ready, native_rsp_write, native_rsp_error, native_rsp_corrected,
    output wire [7:0] native_rsp_tag,
    output wire [511:0] native_rsp_data,
    output wire [1:0] phy_cmd_valid, phy_cpl_ready, refresh_overdue, phy_protocol_fault,
    input wire [1:0] phy_cmd_ready, phy_cpl_valid, phy_cpl_error,
    output wire [2:0] phy_cmd_op[2], phy_cmd_bank[2],
    output wire [14:0] phy_cmd_row[2],
    output wire [5:0] phy_cmd_col[2], phy_cmd_token[2],
    output wire [575:0] phy_cmd_wcode[2],
    input wire [5:0] phy_cpl_token[2],
    input wire [575:0] phy_cpl_rcode[2],

    output wire src_valid, src_ready, src_rsp_valid, src_rsp_ready, src_error, src_corrected, feed_error,
    output wire [31:0] src_addr,
    output wire [1:0] src_size,
    output wire [63:0] src_value,
    output wire decoder_req_valid, decoder_req_ready, decoder_in_valid, decoder_in_ready,
    output wire decoder_out_valid, decoder_out_ready, decoder_last, decoder_done_valid, decoder_done_ready,
    output wire [1:0] decoder_codec,
    output wire [2:0] decoder_error,
    output wire [31:0] decoder_input_count, decoder_output_count,
    output wire [7:0] decoder_input, decoder_output,

    output wire [2:0] bank_valid, bank_ready, bank_fire,
    output wire [6:0] bank_row[3],
    output wire [31:0] bank_strobe[3],
    output wire [255:0] bank_data[3],
    output wire [3:0] bank_mask[3],
    output wire [1:0] commit_slot,
    output wire commit_valid, commit_ready, commit_error,

    input wire [2:0] lsu_valid, lsu_rsp_ready,
    output wire [2:0] lsu_ready, lsu_rsp_valid,
    input wire lsu_write,
    input wire [6:0] lsu_row,
    input wire [7:0] lsu_tag,
    input wire [255:0] lsu_wdata,
    output wire [7:0] lsu_rsp_tag[3],
    output wire [3:0] lsu_rsp_mask[3],
    output wire [255:0] lsu_rsp_data[3]
);
    localparam DMA_TAG_WIDTH = UUID_WIDTH + 1;
    wire [31:0] desc_addr = submit_case == 3 ? 32'h500 : 32'h180;
    wire [31:0] payload_base = submit_case == 1 ? 32'h580 : 32'h500;
    wire [31:0] source_base = submit_case == 1 ? 32'h5b4 : 32'h534;
    wire [12:0] dest_base = submit_case == 1 ? 13'h260 : 13'h160;
    wire publish_allow, publish_ready;
    wire publish_valid = submit_valid && publish_allow;
    assign submit_ready = publish_allow && publish_ready;
    assign publish_fire = publish_valid && publish_ready;

    wire [2:0] cta_ready;
    wire [2:0][31:0] cta_tag;
    wire [2:0][1:0] cta_outcome;
    wire [2:0][13:0] cta_bytes;
    assign source_event_ready = cta_ready & source_event_allow;
    for (genvar c=0; c<3; ++c) begin : g_source_event
        assign {source_event_tag[c],source_event_outcome[c],source_event_bytes[c]} =
               {cta_tag[c],cta_outcome[c],cta_bytes[c]};
    end
    wire [2:0][13:0] terminal_bytes_p, raw_bytes_p;
    for (genvar c=0; c<3; ++c) begin : g_from_terminal
        assign terminal_agg_bytes[c] = terminal_bytes_p[c];
        assign raw_agg_bytes[c] = raw_bytes_p[c];
    end

    wire [1:0][31:0] event_epoch_p, result_epoch_p;
    wire [1:0][1:0] event_outcome_p;
    wire [1:0][2:0] result_kind_p;
    wire [1:0][7:0] result_status_p;
    wire [1:0][13:0] event_bytes_p, result_bytes_p;
    for (genvar r=0; r<2; ++r) begin : g_role_tap
        assign {role_event_epoch[r],role_event_outcome[r],role_event_bytes[r]} =
               {event_epoch_p[r],event_outcome_p[r],event_bytes_p[r]};
        assign {role_result_epoch[r],role_result_kind[r],role_result_status[r],role_result_bytes[r]} =
               {result_epoch_p[r],result_kind_p[r],result_status_p[r],result_bytes_p[r]};
    end
    VX_dxa_v2_guarded_cta_role_projector #(.TAG_WIDTH(32), .LMEM_ADDR_WIDTH(13)) u_projector (
        .clk, .reset, .launch_ready(publish_allow), .launch_fire(publish_fire),
        .launch_epoch(submit_epoch), .launch_expected_bytes(14'd48),
        .source_lease_valid, .source_lease_tag, .source_child_admitted,
        .cta_valid(source_event_valid & source_event_allow), .cta_ready, .cta_tag, .cta_outcome, .cta_bytes,
        .terminal_valid, .terminal_ready,
        .terminal_tag(terminal_tag),
        .terminal_publish_status(terminal_publish_status),
        .terminal_publish_committed_bytes(terminal_publish_committed_bytes),
        .terminal_fetch_valid(terminal_fetch_valid),
        .terminal_fetch_status(terminal_fetch_status),
        .terminal_fetch_meta_beats(terminal_fetch_meta_beats),
        .terminal_fetch_corrected(terminal_fetch_corrected),
        .terminal_child_valid(terminal_child_valid),
        .terminal_agg_cta_mask(terminal_agg_cta_mask),
        .terminal_agg_notified_mask(terminal_agg_notified_mask),
        .terminal_agg_outcome(terminal_agg_outcome),
        .terminal_agg_status(terminal_agg_status),
        .terminal_agg_codec_status(terminal_agg_codec_status),
        .terminal_agg_bytes(terminal_bytes_p),
        .terminal_lease_protocol_fault(terminal_lease_protocol_fault),
        .role_event_valid, .role_event_ready, .role_event_epoch(event_epoch_p),
        .role_event_outcome(event_outcome_p), .role_event_bytes(event_bytes_p),
        .role_result_valid, .role_result_ready, .role_result_epoch(result_epoch_p),
        .role_result_kind(result_kind_p), .role_result_status(result_status_p), .role_result_bytes(result_bytes_p),
        .role_result_child_admitted, .role_result_event_delivered,
        .raw_valid, .raw_ready,
        .raw_tag(raw_tag),
        .raw_publish_status(raw_publish_status),
        .raw_publish_committed_bytes(raw_publish_committed_bytes),
        .raw_fetch_valid(raw_fetch_valid),
        .raw_fetch_status(raw_fetch_status),
        .raw_fetch_meta_beats(raw_fetch_meta_beats),
        .raw_fetch_corrected(raw_fetch_corrected),
        .raw_child_valid(raw_child_valid),
        .raw_agg_cta_mask(raw_agg_cta_mask),
        .raw_agg_notified_mask(raw_agg_notified_mask),
        .raw_agg_outcome(raw_agg_outcome),
        .raw_agg_status(raw_agg_status),
        .raw_agg_codec_status(raw_agg_codec_status),
        .raw_agg_bytes(raw_bytes_p),
        .raw_lease_protocol_fault(raw_lease_protocol_fault),
        .lease_active, .lease_epoch, .protocol_fault
    );
    VX_mem_bus_if #(.DATA_SIZE(32), .TAG_WIDTH(DMA_TAG_WIDTH), .ADDR_WIDTH(7)) service_dma[3]();
    wire service_lease_fault, pub_fault, fetch_fault, payload_fault, receiver_fault, dispatch_fault, corrected_pulse;
    wire [31:0] retained_desc, retained_payload_lo, retained_payload_hi;
    wire [12:0] retained_dest;
    wire [13:0] retained_dest_lo, retained_dest_hi;
    wire [2:0] retained_mask;
    assign service_fault = service_lease_fault || pub_fault || fetch_fault || payload_fault
                        || receiver_fault || dispatch_fault || corrected_pulse
                        || (source_lease_valid && (retained_mask != 3'b101 || retained_dest_lo != 14'(retained_dest)
                         || retained_dest_hi != retained_dest_lo + 14'd64
                         || retained_payload_hi != retained_payload_lo + 32'd128
                         || !(retained_desc == 32'h180 || retained_desc == 32'h500)));
    VX_dxa_v2_guarded_descriptor_service #(
        .ADDR_WIDTH(32), .LMEM_ADDR_WIDTH(13), .DIM_WIDTH(8), .NUM_CTA(3),
        .TAG_WIDTH(32), .GUARD_TAG_WIDTH(8), .DE_HISTORY_BYTES(512), .LMEM_ENDPOINT_ROWS(128)
    ) u_service (
        .clk, .reset, .publish_valid, .publish_ready, .publish_tag(submit_epoch),
        .publish_desc_addr(desc_addr), .publish_desc_window_base(desc_addr), .publish_desc_window_end(desc_addr + 32'd128),
        .publish_payload_window_base(payload_base), .publish_payload_window_end(payload_base + 32'd128),
        .publish_lmem_base(dest_base), .publish_lmem_window_base(14'(dest_base)), .publish_lmem_window_end(14'(dest_base) + 14'd64),
        .publish_cta_mask(3'b101), .publish_rank(3'd1), .publish_elem_log2(2'd3), .publish_source_base(source_base),
        .publish_shape('0), .publish_extent(submit_case == 2 ? 40'd5 : 40'd6), .publish_origin('0), .publish_strides('0),
        .publish_expected_bytes(14'd48), .publish_oob_fill('0), .publish_swizzle('0), .publish_im2col(1'b0),
        .publish_batch('0), .publish_step('0), .publish_dilation('0), .publish_pad('0),
        .publish_decompress(1'b1), .publish_codec('0), .publish_input_bytes(32'd30),
        .publish_terminal_allow(1'b1), .aggregate_terminal_allow(1'b1),
        .dma_bus_if(service_dma), .cta_valid(source_event_valid), .cta_ready(source_event_ready),
        .cta_tag, .cta_outcome, .cta_bytes,
        .rsp_valid(terminal_valid), .rsp_ready(terminal_ready),
        .rsp_tag(terminal_tag),
        .rsp_publish_status(terminal_publish_status),
        .rsp_publish_committed_bytes(terminal_publish_committed_bytes),
        .rsp_fetch_valid(terminal_fetch_valid),
        .rsp_fetch_status(terminal_fetch_status),
        .rsp_fetch_meta_beats(terminal_fetch_meta_beats),
        .rsp_fetch_corrected(terminal_fetch_corrected),
        .rsp_child_valid(terminal_child_valid),
        .rsp_agg_cta_mask(terminal_agg_cta_mask),
        .rsp_agg_notified_mask(terminal_agg_notified_mask),
        .rsp_agg_outcome(terminal_agg_outcome),
        .rsp_agg_status(terminal_agg_status),
        .rsp_agg_codec_status(terminal_agg_codec_status),
        .rsp_agg_bytes(terminal_bytes_p),
        .rsp_lease_protocol_fault(terminal_lease_protocol_fault),
        .lease_valid(source_lease_valid), .lease_tag(source_lease_tag), .lease_desc_addr(retained_desc),
        .lease_payload_window_base(retained_payload_lo), .lease_payload_window_end(retained_payload_hi),
        .lease_lmem_base(retained_dest), .lease_lmem_window_base(retained_dest_lo), .lease_lmem_window_end(retained_dest_hi),
        .lease_cta_mask(retained_mask), .lease_child_admitted(source_child_admitted),
        .lease_protocol_fault(service_lease_fault), .publish_protocol_fault(pub_fault), .fetch_protocol_fault(fetch_fault),
        .payload_guard_protocol_fault(payload_fault), .receiver_protocol_fault(receiver_fault),
        .dispatch_protocol_fault(dispatch_fault), .payload_hbm_corrected_pulse(corrected_pulse),
        .publish_guard_req_valid(guard_req_valid[0]),
        .publish_guard_req_ready(guard_req_ready[0]),
        .publish_guard_req_op(guard_op[0]),
        .publish_guard_req_beat(guard_beat[0]),
        .publish_guard_req_tag(guard_tag[0]),
        .publish_guard_req_data(guard_data[0]),
        .publish_guard_req_strobe(guard_strobe[0]),
        .publish_guard_rsp_valid(guard_rsp_valid[0]),
        .publish_guard_rsp_ready(guard_rsp_ready[0]),
        .publish_guard_rsp_op(guard_rsp_op[0]),
        .publish_guard_rsp_tag(guard_rsp_tag[0]),
        .publish_guard_rsp_data(guard_rsp_data[0]),
        .publish_guard_rsp_corrected(guard_rsp_corrected[0]),
        .publish_guard_rsp_error(guard_rsp_error[0]),
        .fetch_guard_req_valid(guard_req_valid[1]),
        .fetch_guard_req_ready(guard_req_ready[1]),
        .fetch_guard_req_op(guard_op[1]),
        .fetch_guard_req_beat(guard_beat[1]),
        .fetch_guard_req_tag(guard_tag[1]),
        .fetch_guard_req_data(guard_data[1]),
        .fetch_guard_req_strobe(guard_strobe[1]),
        .fetch_guard_rsp_valid(guard_rsp_valid[1]),
        .fetch_guard_rsp_ready(guard_rsp_ready[1]),
        .fetch_guard_rsp_op(guard_rsp_op[1]),
        .fetch_guard_rsp_tag(guard_rsp_tag[1]),
        .fetch_guard_rsp_data(guard_rsp_data[1]),
        .fetch_guard_rsp_corrected(guard_rsp_corrected[1]),
        .fetch_guard_rsp_error(guard_rsp_error[1]),
        .payload_guard_req_valid(guard_req_valid[2]),
        .payload_guard_req_ready(guard_req_ready[2]),
        .payload_guard_req_op(guard_op[2]),
        .payload_guard_req_beat(guard_beat[2]),
        .payload_guard_req_tag(guard_tag[2]),
        .payload_guard_req_data(guard_data[2]),
        .payload_guard_req_strobe(guard_strobe[2]),
        .payload_guard_rsp_valid(guard_rsp_valid[2]),
        .payload_guard_rsp_ready(guard_rsp_ready[2]),
        .payload_guard_rsp_op(guard_rsp_op[2]),
        .payload_guard_rsp_tag(guard_rsp_tag[2]),
        .payload_guard_rsp_data(guard_rsp_data[2]),
        .payload_guard_rsp_corrected(guard_rsp_corrected[2]),
        .payload_guard_rsp_error(guard_rsp_error[2])
    );
    assign child_fire = u_service.dxa_cmd_fire;
    assign child_extent0 = u_service.dxa_cmd_extent[0];
    assign engine_terminal_fire = u_service.u_cta.terminal_valid && u_service.u_cta.terminal_ready;
    assign {engine_tag,engine_mask,engine_status,engine_codec} =
           {u_service.u_cta.terminal_tag,u_service.u_cta.terminal_cta_mask,
            u_service.u_cta.terminal_status,u_service.u_cta.terminal_codec_status};
    assign {agg_tag,agg_mask,agg_notified,agg_outcome,agg_status,agg_codec} =
           {u_service.agg_tag,u_service.agg_cta_mask,u_service.agg_notified_mask,
            u_service.agg_outcome,u_service.agg_status,u_service.agg_codec_status};
    for (genvar c=0; c<3; ++c) begin : g_original_counts
        assign agg_bytes[c] = u_service.agg_bytes[c];
        assign engine_bytes[c] = u_service.u_cta.terminal_bytes[c];
    end
    assign {child_tag,child_source,child_mask,child_input_bytes,child_expected,child_rank,child_elem,child_codec,child_decompress} =
           {u_service.dxa_cmd_tag,u_service.dxa_cmd_source_base,u_service.dxa_cmd_cta_mask,u_service.dxa_cmd_input_bytes,
            u_service.dxa_cmd_expected_bytes,u_service.dxa_cmd_rank,u_service.dxa_cmd_elem_log2,u_service.dxa_cmd_codec,
            u_service.dxa_cmd_decompress};
    assign {agg_native_valid,agg_native_fire} = {u_service.agg_valid,u_service.agg_fire};
    assign {commit_valid,commit_ready,commit_slot,commit_error} =
           {u_service.u_cta.row_commit_valid,u_service.u_cta.row_commit_ready,
            u_service.u_cta.row_commit_id,u_service.u_cta.row_commit_error};
    assign {src_valid,src_ready,src_addr,src_size} =
           {u_service.u_cta.u_hbm.gmem_req_valid,u_service.u_cta.u_hbm.gmem_req_ready,
            u_service.u_cta.u_hbm.gmem_req_addr,u_service.u_cta.u_hbm.gmem_req_size};
    assign {src_rsp_valid,src_rsp_ready,src_error,src_corrected,src_value} =
           {u_service.u_cta.u_hbm.gmem_rsp_valid,u_service.u_cta.u_hbm.gmem_rsp_ready,
            u_service.u_cta.u_hbm.gmem_rsp_error,u_service.u_cta.u_hbm.gmem_rsp_corrected,
            u_service.u_cta.u_hbm.gmem_rsp_data};
    assign feed_error = u_service.u_cta.u_hbm.u_dxa.u_dma.feed_error;
    assign decoder_req_valid = u_service.u_cta.u_hbm.u_dxa.de_req_valid;
    assign decoder_req_ready = u_service.u_cta.u_hbm.u_dxa.de_req_ready;
    assign decoder_codec = u_service.u_cta.u_hbm.u_dxa.de_req_codec;
    assign decoder_input_count = u_service.u_cta.u_hbm.u_dxa.de_req_input_bytes;
    assign decoder_output_count = u_service.u_cta.u_hbm.u_dxa.de_req_output_bytes;
    assign decoder_in_valid = u_service.u_cta.u_hbm.u_dxa.de_in_valid;
    assign decoder_in_ready = u_service.u_cta.u_hbm.u_dxa.de_in_ready;
    assign decoder_input = u_service.u_cta.u_hbm.u_dxa.de_in_data;
    assign decoder_out_valid = u_service.u_cta.u_hbm.u_dxa.de_out_valid;
    assign decoder_out_ready = u_service.u_cta.u_hbm.u_dxa.de_out_ready;
    assign decoder_output = u_service.u_cta.u_hbm.u_dxa.de_out_data;
    assign decoder_last = u_service.u_cta.u_hbm.u_dxa.de_out_last;
    assign decoder_done_valid = u_service.u_cta.u_hbm.u_dxa.de_rsp_valid;
    assign decoder_done_ready = u_service.u_cta.u_hbm.u_dxa.de_rsp_ready;
    assign decoder_error = u_service.u_cta.u_hbm.u_dxa.de_rsp_error;

    VX_hbm3e_guarded_top #(.CLIENTS(3), .CLIENT_TAG_BITS(8), .NATIVE_TAG_BITS(8)) u_guard (
        .clk, .reset, .req_valid(guard_req_valid), .req_ready(guard_req_ready), .req_op(guard_op),
        .req_beat(guard_beat), .req_tag(guard_tag), .req_data(guard_data), .req_strobe(guard_strobe),
        .rsp_valid(guard_rsp_valid), .rsp_ready(guard_rsp_ready), .rsp_op(guard_rsp_op),
        .rsp_tag(guard_rsp_tag), .rsp_data(guard_rsp_data), .rsp_corrected(guard_rsp_corrected), .rsp_error(guard_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault(guard_fault)
    );
    assign {native_req_valid,native_req_ready,native_req_write,native_req_beat,native_req_tag,native_req_data} =
           {u_guard.native_req_valid,u_guard.native_req_ready,u_guard.native_req_write,u_guard.native_req_beat,
            u_guard.native_req_tag,u_guard.native_req_data};
    assign {native_rsp_valid,native_rsp_ready,native_rsp_write,native_rsp_error,native_rsp_corrected,native_rsp_tag,native_rsp_data} =
           {u_guard.native_rsp_valid,u_guard.native_rsp_ready,u_guard.native_rsp_write,u_guard.native_rsp_error,
            u_guard.native_rsp_corrected,u_guard.native_rsp_tag,u_guard.native_rsp_data};

    // Gate both halves of the one physical bank handshake symmetrically.
    // The upstream bridge sees no acceptance until the real stock SRAM does.
    for (genvar c=0; c<3; ++c) begin : g_endpoint
        VX_mem_bus_if #(.DATA_SIZE(32), .TAG_WIDTH(DMA_TAG_WIDTH), .ADDR_WIDTH(7)) stock_dma();
        VX_lsu_mem_if #(.NUM_LANES(4), .DATA_SIZE(8), .TAG_WIDTH(8), .ADDR_WIDTH(9)) lsu[1]();
        assign stock_dma.req_valid = service_dma[c].req_valid && bank_allow[c];
        assign stock_dma.req_data = service_dma[c].req_data;
        assign service_dma[c].req_ready = stock_dma.req_ready && bank_allow[c];
        assign service_dma[c].rsp_valid = stock_dma.rsp_valid;
        assign service_dma[c].rsp_data = stock_dma.rsp_data;
        assign stock_dma.rsp_ready = service_dma[c].rsp_ready;
        VX_lmem_unit #(
            .SIZE(4096), .NUM_BLOCKS(1), .NUM_LANES(4), .NUM_BANKS(4), .WORD_SIZE(8),
            .ADDR_WIDTH(9), .TAG_WIDTH(8), .DMA_ENABLE(1), .DMA_TAG_WIDTH(DMA_TAG_WIDTH), .AMO_ENABLE(0)
        ) u_lmem (
            .clk, .reset,
`ifdef PERF_ENABLE
            `UNUSED_PIN (lmem_perf),
`endif
            .lsu_mem_if(lsu), .dma_bus_if(stock_dma)
        );
        assign {bank_valid[c],bank_ready[c],bank_fire[c]} =
               {service_dma[c].req_valid,service_dma[c].req_ready,u_lmem.dma_fire};
        assign {bank_row[c],bank_strobe[c],bank_data[c]} =
               {stock_dma.req_data.addr,stock_dma.req_data.byteen,stock_dma.req_data.data};
        assign lsu[0].req_valid = lsu_valid[c];
        assign lsu[0].req_data.rw = lsu_write;
        assign lsu[0].req_data.mask = '1;
        assign lsu[0].req_data.user = '0;
        assign lsu[0].req_data.tag = lsu_tag;
        assign lsu[0].req_data.byteen = '1;
        assign lsu[0].req_data.data = lsu_wdata;
        assign lsu_ready[c] = lsu[0].req_ready;
        assign lsu[0].rsp_ready = lsu_rsp_ready[c];
        assign {lsu_rsp_valid[c],lsu_rsp_mask[c],lsu_rsp_tag[c],lsu_rsp_data[c]} =
               {lsu[0].rsp_valid,lsu[0].rsp_data.mask,lsu[0].rsp_data.tag,lsu[0].rsp_data.data};
        for (genvar b=0; b<4; ++b) begin : g_bank
            assign lsu[0].req_data.addr[b] = {lsu_row,2'(b)};
            assign bank_mask[c][b] = u_lmem.g_data_store[b].dma_wr_b;
        end
    end
endmodule
