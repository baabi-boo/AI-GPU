// SPDX-License-Identifier: Apache-2.0
// One actual RV64 owner consumes role 0 of the real grouped guarded path.
// The second projected role remains a live independently held test sink.
// The source-bound private core is the same narrowly rewired scheduler fixture.
`include "VX_define.vh"

module tb_dxa_v2_rv64_guarded_role_txbar_endpoint_top
    import VX_gpu_pkg::*;
    import VX_dxa_pkg::*;
(
    input wire clk, reset,
    input wire [31:0] submit_seq,
    input wire submit_phase,
    output wire host_bind_fire,
    input wire dcr_valid,
    input wire [VX_DCR_ADDR_WIDTH-1:0] dcr_addr,
    input wire [31:0] dcr_data,
    output wire dcr_rsp_valid,
    output wire core_launch_fire, kmu_valid, kmu_busy, kmu_eop, kmu_single,
    output wire [63:0] kmu_pc, kmu_entry, kmu_param,
    output wire [31:0] kmu_lmem_size,
    output wire [7:0] kmu_context,
    output wire core_busy, lsu_busy,

    input wire txbar_allow, program_ack_allow, owner_drain_allow,
    input wire group_retire_valid, member_done_ready,
    input wire [31:0] group_retire_epoch,
    output wire group_retire_ready, member_done_valid, member_done_projected,
    output wire [31:0] member_done_epoch, member_done_seq, member_done_bytes,
    output wire [2:0] member_done_kind,
    output wire [7:0] member_done_status,
    output wire owner_drain_eligible, owner_drain_fire,
    output wire member_lease, member_admitted, member_claimed, member_acked, member_drained, member_quarantine,
    output wire [31:0] member_epoch, member_seq,
    output wire mailbox_fault, endpoint_fault, mailbox_live, mailbox_receptive,
    output wire cpu_claim, cpu_ack, claim_fire, result_post, program_ack_fire, mailbox_release,
    output wire mailbox_bind_fire, result_seq_seen, result_status_seen,
    output wire expect_applied, arrive_applied, wait_applied, txbar_applied,
    output wire stock_bar_fire, stock_bar_expect, stock_bar_arrive, stock_bar_wait,
    output wire stock_bar_rsp_valid, stock_bar_rsp_phase,
    output wire [BAR_ADDR_W-1:0] stock_bar_slot,
    output wire [NW_WIDTH-1:0] stock_bar_wid,
    output wire [BAR_SIZE_W-1:0] stock_bar_size_m1,
    output wire stock_bar_phase,
    output wire stock_store_valid, stock_store_event, stock_store_arrive, stock_store_direction,
    output wire [BAR_ADDR_W-1:0] stock_store_slot,
    output wire stock_old_phase, stock_new_phase,
    output wire [15:0] stock_old_debt, stock_new_debt,
    output wire [`VX_CFG_NUM_WARPS-1:0] stock_old_waiters, stock_new_waiters,
    output wire stock_unlock,
    output wire [`VX_CFG_NUM_WARPS-1:0] stock_unlock_mask, scheduler_active, scheduler_stalled,
    output wire txbar_offer, txbar_fire, txbar_done,
    output wire [BAR_ADDR_W-1:0] txbar_slot,
    output wire legacy_txbar_valid, legacy_txbar_ready, legacy_txbar_done,
    output wire [BAR_ADDR_W-1:0] legacy_txbar_addr,
    output wire dxa_req_valid, gbar_req_valid,

    output wire i_req_valid, i_req_write,
    input  wire i_req_ready,
    output wire [63:0] i_req_addr, i_req_tag,
    output wire [3:0] i_req_strb,
    output wire [31:0] i_req_attr,
    input  wire i_rsp_valid,
    output wire i_rsp_ready,
    input  wire [ICACHE_TAG_WIDTH-1:0] i_rsp_tag,
    input  wire [31:0] i_rsp_data,
    output wire i_req_fire, i_rsp_fire, i_debt,

    output wire d_req_valid, d_req_ready, d_req_write,
    output wire [63:0] d_req_addr, d_req_tag,
    output wire [31:0] d_req_strb, d_req_attr,
    output wire [255:0] d_req_data,
    output wire d_is_mailbox, d_req_fire, mailbox_bus_fire,
    output wire d_rsp_valid, d_rsp_ready, d_rsp_fire, d_debt,
    output wire [63:0] d_rsp_tag,
    output wire [255:0] d_rsp_data,
    input  wire d_return_allow, sink_ready,
    output wire sink_fire,
    output wire [7:0] d_ports, d_select_bits, d_word_bytes,
    output wire [DCACHE_NUM_REQS-1:0] d_core_req_valid, d_core_req_fire, d_core_rsp_fire,
    output wire [63:0] d_core_req_tag [DCACHE_NUM_REQS],
    output wire [63:0] d_core_rsp_tag [DCACHE_NUM_REQS],

    output wire local_req_valid, local_req_ready, local_req_write,
    output wire [3:0] local_req_mask,
    output wire [15:0] local_req_word [4],
    output wire [7:0] local_req_strb [4],
    output wire [63:0] local_req_tag,
    output wire local_rsp_valid, local_rsp_ready,
    output wire [3:0] local_rsp_mask,
    output wire [63:0] local_rsp_tag,
    output wire [63:0] local_rsp_data [4],
    output wire core_probe_fire,
    output wire [3:0] core_probe_mask,
    input wire peer_event_ready, peer_result_ready,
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
    output wire [1:0] role_event_ready, role_result_ready,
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
    localparam logic [BAR_ADDR_W-1:0] RESERVED_SLOT = BAR_ADDR_W'(3);
    localparam logic [63:0] KERNEL_PC = 64'h20000;
    logic [1:0] accepted_case_q;
    logic published_q, saw_core_busy_q, probe_read_pending_q;
    wire bind_ready, endpoint_publish_allow, publish_allow, publish_ready;
    wire fixture_idle = !reset && !lease_active && !kmu_busy && !core_busy && !lsu_busy && !(|lsu_valid)
                      && !probe_read_pending_q;
    assign submit_ready = fixture_idle && bind_ready;
    wire bind_valid = fixture_idle && submit_valid;
    assign host_bind_fire = bind_valid && bind_ready;
    always_ff @(posedge clk) begin
        if (reset) begin
            accepted_case_q <= '0;
            published_q <= 1'b0;
            saw_core_busy_q <= 1'b0;
        end else begin
            if (host_bind_fire) begin
                accepted_case_q <= submit_case;
                published_q <= 1'b0;
                saw_core_busy_q <= 1'b0;
            end else begin
                if (publish_fire) published_q <= 1'b1;
                if (member_admitted && core_busy) saw_core_busy_q <= 1'b1;
            end
        end
    end
    wire [31:0] desc_addr = 32'h180;
    wire [31:0] payload_base = accepted_case_q == 1 ? 32'h580 : 32'h500;
    wire [31:0] source_base = accepted_case_q == 1 ? 32'h5b4 : 32'h534;
    wire [12:0] dest_base = accepted_case_q == 1 ? 13'h260 : 13'h160;
    wire publish_valid = !published_q && endpoint_publish_allow && publish_allow;
    assign publish_fire = publish_valid && publish_ready;
    assign role_event_ready[1] = peer_event_ready;
    assign role_result_ready[1] = peer_result_ready;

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
        .launch_epoch(member_epoch), .launch_expected_bytes(14'd48),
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
        .clk, .reset, .publish_valid, .publish_ready, .publish_tag(member_epoch),
        .publish_desc_addr(desc_addr), .publish_desc_window_base(desc_addr), .publish_desc_window_end(desc_addr + 32'd128),
        .publish_payload_window_base(payload_base), .publish_payload_window_end(payload_base + 32'd128),
        .publish_lmem_base(dest_base), .publish_lmem_window_base(14'(dest_base)), .publish_lmem_window_end(14'(dest_base) + 14'd64),
        .publish_cta_mask(3'b101), .publish_rank(3'd1), .publish_elem_log2(2'd3), .publish_source_base(source_base),
        .publish_shape('0), .publish_extent(40'd6), .publish_origin('0), .publish_strides('0),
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
    for (genvar c=1; c<3; ++c) begin : g_endpoint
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

    localparam integer D_SEL_BITS = `ARB_SEL_BITS(DCACHE_NUM_REQS, 1);
    localparam integer D_JOIN_TAG_BITS = DCACHE_TAG_WIDTH + D_SEL_BITS;
    localparam [63:0] MAILBOX_BASE = 64'h9000;

    `STATIC_ASSERT(`VX_CFG_XLEN == 64 && ICACHE_NUM_REQS == 1,
                   ("single RV64 instruction endpoint required"))
    `STATIC_ASSERT(`VX_CFG_NUM_LSU_BLOCKS == 1 && `VX_CFG_NUM_LSU_LANES == 4
                 && `VX_CFG_LMEM_NUM_BANKS == 4 && DXA_LMEM_WORD_SIZE == 32,
                   ("single four-lane and four-bank RV64 LMEM fixture required"))
    `STATIC_ASSERT(DCACHE_WORD_SIZE == 8 || DCACHE_WORD_SIZE == 16 || DCACHE_WORD_SIZE == 32,
                   ("unsupported D-cache word size in RV64 mailbox fixture"))
    `STATIC_ASSERT(ICACHE_TAG_WIDTH <= 64 && D_JOIN_TAG_BITS <= 64 && DCACHE_NUM_REQS <= 8,
                   ("external memory probe shape too narrow"))

    VX_dcr_bus_if dcr_if();
    assign dcr_if.req_valid = dcr_valid && !reset;
    assign dcr_if.req_data = '{rw: 1'b1, addr: VX_DCR_ADDR_WIDTH'(dcr_addr), data: dcr_data};
    assign dcr_rsp_valid = dcr_if.rsp_valid;
    `UNUSED_VAR (dcr_if.rsp_data)

    VX_kmu_bus_if kmu_source();
    VX_kmu_bus_if kmu_core();
    kmu_req_t kmu_packet;
    assign kmu_packet = kmu_req_t'(kmu_source.data);
    `UNUSED_VAR (kmu_packet)

    VX_warp_shared_if core_to_service[1]();
    VX_warp_shared_if service_to_core[1]();
    VX_txbar_bus_if service_to_core_txbar();
    assign core_launch_fire = kmu_core.valid && kmu_core.ready;
    assign kmu_valid = kmu_source.valid;
    assign kmu_eop = kmu_source.eop;
    assign kmu_pc = 64'(to_fullPC(kmu_packet.PC));
    assign kmu_entry = 64'(to_fullPC(kmu_packet.entry));
    assign kmu_param = 64'(kmu_packet.param);
    assign kmu_lmem_size = 32'(kmu_packet.aligned_lmem_size);
    assign kmu_context = kmu_packet.ctx_id;
    assign kmu_single = kmu_source.kind == KMU_KIND_COMPUTE
                     && kmu_packet.kind == KMU_KIND_COMPUTE
                     && kmu_packet.args.compute.grid_dim == {3{32'd1}}
                     && kmu_packet.args.compute.block_idx == '0
                     && kmu_packet.args.compute.block_dim == {3{(CTA_TID_WIDTH+1)'(1)}}
                     && kmu_packet.args.compute.block_size == (CTA_TID_WIDTH+1)'(1)
                     && kmu_packet.args.compute.cluster_size == (NW_WIDTH+1)'(1)
                     && kmu_packet.args.compute.is_first_of_cluster;
    VX_kmu #(.INSTANCE_ID("p63-kmu")) u_kmu (
        .clk(clk), .reset(reset),
        .dcr_req_valid(dcr_if.req_valid), .dcr_req_rw(dcr_if.req_data.rw),
        .dcr_req_addr(dcr_if.req_data.addr), .dcr_req_data(dcr_if.req_data.data),
        .start(host_bind_fire), .busy(kmu_busy), .kmu_bus_if(kmu_source)
    );

    VX_mem_bus_if #(.DATA_SIZE(ICACHE_WORD_SIZE), .TAG_WIDTH(ICACHE_TAG_WIDTH))
        i_bus[ICACHE_NUM_REQS]();
    assign i_req_valid = i_bus[0].req_valid;
    assign i_req_write = i_bus[0].req_data.rw;
    assign i_req_addr = 64'(i_bus[0].req_data.addr) << 2;
    assign i_req_tag = 64'(i_bus[0].req_data.tag);
    assign i_req_strb = i_bus[0].req_data.byteen;
    assign i_req_attr = 32'(i_bus[0].req_data.attr);
    `UNUSED_VAR (i_bus[0].req_data.data)
    assign i_bus[0].req_ready = i_req_ready;
    assign i_bus[0].rsp_valid = i_rsp_valid;
    assign i_bus[0].rsp_data.tag = ICACHE_TAG_WIDTH'(i_rsp_tag);
    assign i_bus[0].rsp_data.data = i_rsp_data;
    assign i_rsp_ready = i_bus[0].rsp_ready;
    assign i_req_fire = i_req_valid && i_req_ready;
    assign i_rsp_fire = i_rsp_valid && i_rsp_ready;
    logic i_debt_q;
    always_ff @(posedge clk) begin
        if (reset)
            i_debt_q <= 1'b0;
        else if (i_req_fire != i_rsp_fire)
            i_debt_q <= i_req_fire;
    end
    assign i_debt = i_debt_q;

    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_TAG_WIDTH))
        d_bus[DCACHE_NUM_REQS]();
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(D_JOIN_TAG_BITS)) d_join[1]();
    VX_mem_bus_if #(.DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(D_JOIN_TAG_BITS)) mailbox_if();
    VX_mem_bus_arb #(
        .NUM_INPUTS(DCACHE_NUM_REQS), .NUM_OUTPUTS(1),
        .DATA_SIZE(DCACHE_WORD_SIZE), .TAG_WIDTH(DCACHE_TAG_WIDTH),
        .REQ_OUT_BUF(0), .RSP_OUT_BUF(0)
    ) u_d_join (
        .clk(clk), .reset(reset), .bus_in_if(d_bus), .bus_out_if(d_join)
    );
    assign d_ports = 8'(DCACHE_NUM_REQS);
    assign d_word_bytes = 8'(DCACHE_WORD_SIZE);
    assign d_select_bits = 8'(D_SEL_BITS);
    for (genvar p=0; p<DCACHE_NUM_REQS; ++p) begin : g_d_taps
        assign d_core_req_valid[p] = d_bus[p].req_valid;
        assign d_core_req_fire[p] = d_bus[p].req_valid && d_bus[p].req_ready;
        assign d_core_req_tag[p] = 64'(d_bus[p].req_data.tag);
        assign d_core_rsp_fire[p] = d_bus[p].rsp_valid && d_bus[p].rsp_ready;
        assign d_core_rsp_tag[p] = 64'(d_bus[p].rsp_data.tag);
    end

    assign d_req_valid = d_join[0].req_valid;
    assign d_req_ready = d_join[0].req_ready;
    assign d_req_write = d_join[0].req_data.rw;
    assign d_req_addr = 64'(d_join[0].req_data.addr) << $clog2(DCACHE_WORD_SIZE);
    assign d_req_tag = 64'(d_join[0].req_data.tag);
    assign d_req_strb = 32'(d_join[0].req_data.byteen);
    assign d_req_attr = 32'(d_join[0].req_data.attr);
    assign d_req_data = 256'(d_join[0].req_data.data);
    assign d_is_mailbox = d_req_addr[63:8] == MAILBOX_BASE[63:8];
    assign mailbox_if.req_valid = d_req_valid && d_is_mailbox;
    assign mailbox_if.req_data = d_join[0].req_data;
    assign d_join[0].req_ready = d_is_mailbox ? mailbox_if.req_ready
                                           : sink_ready && d_req_write;
    assign mailbox_receptive = mailbox_if.req_ready && d_return_allow;
    assign d_req_fire = d_req_valid && d_req_ready;
    assign sink_fire = d_req_fire && !d_is_mailbox;

    // A two-sided test hold on the actual tagged data return, not a generator.
    assign d_join[0].rsp_valid = mailbox_if.rsp_valid && d_return_allow;
    assign d_join[0].rsp_data = mailbox_if.rsp_data;
    assign mailbox_if.rsp_ready = d_join[0].rsp_ready && d_return_allow;
    assign d_rsp_valid = mailbox_if.rsp_valid;
    assign d_rsp_ready = mailbox_if.rsp_ready;
    assign d_rsp_data = 256'(mailbox_if.rsp_data.data);
    assign d_rsp_tag = 64'(mailbox_if.rsp_data.tag);
    assign d_rsp_fire = mailbox_if.rsp_valid && mailbox_if.rsp_ready;
    logic d_debt_q;
    always_ff @(posedge clk) begin
        if (reset)
            d_debt_q <= 1'b0;
        else if (d_rsp_fire || (d_req_fire && d_is_mailbox && !d_req_write))
            d_debt_q <= !d_rsp_fire;
    end
    assign d_debt = d_debt_q;

    VX_dxa_req_bus_if dxa_if();
    assign dxa_if.req_ready = 1'b1;
    assign dxa_req_valid = dxa_if.req_valid;
    `UNUSED_VAR (dxa_if.req_data)

    // Slot 0's real service write terminates at the same stock SRAM read by
    // the RV64 firmware. Test seed/audit uses its separate direct DMA mode.
    VX_mem_bus_if #(
        .DATA_SIZE(DXA_LMEM_WORD_SIZE), .TAG_WIDTH(DXA_LMEM_OUT_TAG_W),
        .ATTR_WIDTH(DXA_LMEM_ATTR_W), .ADDR_WIDTH(DXA_LMEM_ADDR_W)
    ) dma_if();
    wire audit_allowed = !reset && !lease_active && !core_busy && !lsu_busy && !kmu_busy && !probe_read_pending_q
                       && (!member_lease || (member_quarantine && member_drained && !member_done_valid && !lsu_write));
    wire probe_offer = audit_allowed && lsu_valid[0];
    assign dma_if.req_valid = probe_offer || (service_dma[0].req_valid && bank_allow[0]);
    assign dma_if.req_data.rw = probe_offer || service_dma[0].req_valid
                              ? (probe_offer ? lsu_write : service_dma[0].req_data.rw) : 1'b0;
    assign dma_if.req_data.addr = DXA_LMEM_ADDR_W'(probe_offer ? lsu_row : service_dma[0].req_data.addr);
    assign dma_if.req_data.tag = probe_offer ? DXA_LMEM_OUT_TAG_W'(lsu_tag) : DXA_LMEM_OUT_TAG_W'(service_dma[0].req_data.tag);
    assign dma_if.req_data.byteen = probe_offer ? '1 : service_dma[0].req_data.byteen;
    assign dma_if.req_data.data = probe_offer ? lsu_wdata : service_dma[0].req_data.data;
    // The verified service writes alone do not issue legacy TXBAR.
    assign dma_if.req_data.attr = '0;
    `UNUSED_VAR (service_dma[0].req_data.attr)
    assign service_dma[0].req_ready = !probe_offer && !probe_read_pending_q && bank_allow[0] && dma_if.req_ready;
    assign service_dma[0].rsp_valid = !probe_read_pending_q && dma_if.rsp_valid;
    assign service_dma[0].rsp_data.tag = DMA_TAG_WIDTH'(dma_if.rsp_data.tag);
    assign service_dma[0].rsp_data.data = dma_if.rsp_data.data;
    assign dma_if.rsp_ready = probe_read_pending_q ? lsu_rsp_ready[0] : service_dma[0].rsp_ready;
    assign lsu_ready[0] = audit_allowed && dma_if.req_ready;
    assign lsu_rsp_valid[0] = probe_read_pending_q && dma_if.rsp_valid;
    assign lsu_rsp_tag[0] = 8'(dma_if.rsp_data.tag);
    assign lsu_rsp_mask[0] = 4'hf;
    assign lsu_rsp_data[0] = dma_if.rsp_data.data;
    always_ff @(posedge clk) begin
        if (reset)
            probe_read_pending_q <= 1'b0;
        else if (probe_offer && lsu_ready[0] && !lsu_write)
            probe_read_pending_q <= 1'b1;
        else if (lsu_rsp_valid[0] && lsu_rsp_ready[0])
            probe_read_pending_q <= 1'b0;
    end

    VX_gbar_bus_if gbar_if();
    assign gbar_if.req_ready = 1'b1;
    assign gbar_if.rsp_valid = 1'b0;
    assign gbar_if.rsp_data = '0;
    assign gbar_req_valid = gbar_if.req_valid;
    `UNUSED_VAR ({gbar_if.req_data, gbar_if.rsp_ready})

    wire [`VX_CFG_NUM_LSU_BLOCKS-1:0] core_lsu_busy;
    assign lsu_busy = |core_lsu_busy;
    VX_core_p60_private #(.INSTANCE_ID("p63-rv64-core")) u_core (
        .clk(clk), .reset(reset), .core_id(CORE_ID_WIDTH'(0)),
        .dcr_bus_if(dcr_if), .dcache_bus_if(d_bus), .icache_bus_if(i_bus),
        .dcache_path_drained(!d_debt_q),
        .dxa_req_bus_if(dxa_if), .dxa_lmem_bus_if(dma_if),
        .p60_wctl_if(core_to_service), .p60_shared_if(service_to_core), .p60_txbar_if(service_to_core_txbar),
        .p60_legacy_txbar_valid(legacy_txbar_valid), .p60_legacy_txbar_ready(legacy_txbar_ready),
        .p60_legacy_txbar_addr(legacy_txbar_addr), .p60_legacy_txbar_done(legacy_txbar_done),
        .kmu_bus_if(kmu_core), .gbar_bus_if(gbar_if),
        .lsu_busy(core_lsu_busy), .busy(core_busy)
    );

    assign bank_valid[0] = service_dma[0].req_valid;
    assign bank_ready[0] = service_dma[0].req_ready;
    wire core_dma_fire = u_core.mem_unit.lmem_unit.dma_fire;
    assign core_probe_fire = core_dma_fire && probe_offer;
    assign bank_fire[0] = core_dma_fire && !probe_offer;
    assign bank_row[0] = service_dma[0].req_data.addr;
    assign bank_strobe[0] = service_dma[0].req_data.byteen;
    assign bank_data[0] = service_dma[0].req_data.data;
    assign local_req_valid = u_core.lsu_lmem_if[0].req_valid;
    assign local_req_ready = u_core.lsu_lmem_if[0].req_ready;
    assign local_req_write = u_core.lsu_lmem_if[0].req_data.rw;
    assign local_req_mask = u_core.lsu_lmem_if[0].req_data.mask;
    assign local_req_tag = 64'(u_core.lsu_lmem_if[0].req_data.tag);
    assign local_rsp_valid = u_core.lsu_lmem_if[0].rsp_valid;
    assign local_rsp_ready = u_core.lsu_lmem_if[0].rsp_ready;
    assign local_rsp_mask = u_core.lsu_lmem_if[0].rsp_data.mask;
    assign local_rsp_tag = 64'(u_core.lsu_lmem_if[0].rsp_data.tag);
    for (genvar b=0; b<4; ++b) begin : g_lmem_taps
        wire physical_dma_write = u_core.mem_unit.lmem_unit.g_data_store[b].dma_wr_b;
        assign bank_mask[0][b] = bank_fire[0] && physical_dma_write;
        assign core_probe_mask[b] = core_probe_fire && physical_dma_write;
        assign local_req_word[b] = 16'(u_core.lsu_lmem_if[0].req_data.addr[b]);
        assign local_req_strb[b] = u_core.lsu_lmem_if[0].req_data.byteen[b];
        assign local_rsp_data[b] = u_core.lsu_lmem_if[0].rsp_data.data[b];
    end

    assign {txbar_offer,txbar_done,txbar_slot} =
           {service_to_core_txbar.valid,service_to_core_txbar.data.is_done,service_to_core_txbar.data.addr};
    assign txbar_fire = txbar_offer && service_to_core_txbar.ready;
    wire stock_is_bar = service_to_core[0].req_data.kind == WSH_BAR;
    assign stock_bar_fire = service_to_core[0].req_valid && service_to_core[0].req_ready && stock_is_bar;
    assign stock_bar_expect = service_to_core[0].req_data.bar.is_event;
    assign stock_bar_arrive = service_to_core[0].req_data.bar.is_arrive;
    assign stock_bar_wait = !stock_bar_expect && !stock_bar_arrive;
    assign {stock_bar_rsp_valid,stock_bar_rsp_phase} = {service_to_core[0].rsp_valid,service_to_core[0].rsp_phase};
    assign {stock_bar_slot,stock_bar_wid,stock_bar_size_m1,stock_bar_phase} =
           {service_to_core[0].req_data.bar_addr,service_to_core[0].req_data.wid,
            service_to_core[0].req_data.bar.size_m1,service_to_core[0].req_data.bar.phase};
    assign stock_store_valid = u_core.scheduler.warp_shared_unit.bar_unit.store_state_write;
    assign stock_store_slot = u_core.scheduler.warp_shared_unit.bar_unit.store_waddr;
    assign stock_store_event = u_core.scheduler.warp_shared_unit.bar_unit.req_data.is_event;
    assign stock_store_arrive = u_core.scheduler.warp_shared_unit.bar_unit.req_data.is_arrive;
    assign stock_store_direction = u_core.scheduler.warp_shared_unit.bar_unit.req_data.phase;
    assign stock_old_phase = u_core.scheduler.warp_shared_unit.bar_unit.phase_r;
    assign stock_new_phase = u_core.scheduler.warp_shared_unit.bar_unit.phase_n;
    assign stock_old_debt = 16'(u_core.scheduler.warp_shared_unit.bar_unit.events_r);
    assign stock_new_debt = 16'(u_core.scheduler.warp_shared_unit.bar_unit.events_n);
    assign stock_old_waiters = u_core.scheduler.warp_shared_unit.bar_unit.mask_r;
    assign stock_new_waiters = u_core.scheduler.warp_shared_unit.bar_unit.mask_n;
    assign {stock_unlock,stock_unlock_mask,scheduler_active,scheduler_stalled} =
           {u_core.scheduler.bar_unlock_valid,u_core.scheduler.bar_unlock_mask,
            u_core.scheduler.active_warps,u_core.scheduler.stalled_warps};

    wire quiet = member_admitted && saw_core_busy_q && !core_busy && !lsu_busy && scheduler_active == 0
               && !kmu_busy && !i_debt_q && !d_debt_q && !i_req_valid && !i_rsp_valid && !d_req_valid && !d_rsp_valid
               && !local_req_valid && !local_rsp_valid && !probe_read_pending_q && !(|bank_valid);
    logic quiet_q, drain_sent_q;
    always_ff @(posedge clk) begin
        if (reset || host_bind_fire) begin
            quiet_q <= 1'b0;
            drain_sent_q <= 1'b0;
        end else begin
            quiet_q <= quiet;
            if (owner_drain_fire) drain_sent_q <= 1'b1;
        end
    end
    assign owner_drain_eligible = quiet && quiet_q && member_acked && !drain_sent_q;
    wire owner_drain_valid = owner_drain_eligible && owner_drain_allow;
    wire owner_drain_ready;
    assign owner_drain_fire = owner_drain_valid && owner_drain_ready;
    VX_dxa_v2_rv64_guarded_role_txbar_endpoint #(
        .BYTE_ADDR_WIDTH(`VX_CFG_MEM_ADDR_WIDTH), .BUS_DATA_BYTES(DCACHE_WORD_SIZE),
        .BUS_TAG_BITS(D_JOIN_TAG_BITS), .MMIO_BASE(`VX_CFG_MEM_ADDR_WIDTH'(MAILBOX_BASE)),
        .TAG_WIDTH(32), .BAR_SLOT(RESERVED_SLOT), .RESIDENT_WID(NW_WIDTH'(0))
    ) u_endpoint (
        .clk,.reset,.bind_valid,.bind_ready,.bind_epoch(submit_epoch),.bind_seq(submit_seq),.bind_phase(submit_phase),
        .bind_pc(KERNEL_PC), .bind_entry(KERNEL_PC), .bind_expected_bytes((`VX_CFG_LMEM_LOG_SIZE+1)'(48)),
        .kmu_in_if(kmu_source), .kmu_out_if(kmu_core), .lsu_bus_if(mailbox_if),
        .wctl_if(core_to_service[0]), .shared_if(service_to_core[0]), .txbar_if(service_to_core_txbar),
        .publish_allow(endpoint_publish_allow), .publish_valid, .publish_fire, .publish_epoch(member_epoch), .publish_mask(3'b101),
        .role_event_valid(role_event_valid[0]), .role_event_ready(role_event_ready[0]), .role_event_epoch(event_epoch_p[0]),
        .role_event_outcome(event_outcome_p[0]), .role_event_bytes((`VX_CFG_LMEM_LOG_SIZE+1)'(event_bytes_p[0])),
        .role_result_valid(role_result_valid[0]), .role_result_ready(role_result_ready[0]), .role_result_epoch(result_epoch_p[0]),
        .role_result_kind(result_kind_p[0]), .role_result_status(result_status_p[0]),
        .role_result_bytes((`VX_CFG_LMEM_LOG_SIZE+1)'(result_bytes_p[0])),
        .role_result_child_admitted(role_result_child_admitted[0]),
        .role_result_event_delivered(role_result_event_delivered[0]),
        .program_ack_allow, .txbar_allow, .owner_drain_valid, .owner_drain_ready,
        .owner_drain_epoch(member_epoch), .owner_drain_seq(member_seq),
        .group_retire_valid, .group_retire_ready, .group_retire_epoch,
        .member_done_valid, .member_done_ready, .member_done_epoch, .member_done_seq, .member_done_kind,
        .member_done_status, .member_done_bytes, .member_done_projected,
        .lease_active(member_lease), .lease_epoch(member_epoch), .lease_seq(member_seq),
        .lease_admitted(member_admitted), .lease_claimed(member_claimed), .lease_program_acked(member_acked),
        .lease_owner_drained(member_drained), .expect_applied, .arrive_applied, .wait_applied, .txbar_applied,
        .quarantined(member_quarantine), .protocol_fault(endpoint_fault), .mailbox_protocol_fault(mailbox_fault)
    );
    assign mailbox_live = u_endpoint.mailbox_lease_active;
    assign mailbox_bind_fire = u_endpoint.u_mailbox.bind_fire;
    assign {claim_fire,result_post,program_ack_fire} =
           {u_endpoint.claim_fire,u_endpoint.mailbox_result_fire,u_endpoint.program_ack_fire};
    assign {cpu_claim,cpu_ack,mailbox_bus_fire,result_seq_seen,result_status_seen,mailbox_release} =
           {u_endpoint.u_mailbox.cpu_claim,u_endpoint.u_mailbox.cpu_ack,u_endpoint.u_mailbox.bus_fire,
            u_endpoint.u_mailbox.result_seq_seen_q,u_endpoint.u_mailbox.result_status_seen_q,u_endpoint.u_mailbox.release_fire};
endmodule
