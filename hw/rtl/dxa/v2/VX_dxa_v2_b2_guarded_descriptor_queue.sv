// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Optional one-QID, two-record trusted staging profile. The protected
// allocation is fixed in this profile; the stock Q_TAIL register only
// commits an already staged ticket. There is no untrusted ring fetch/ABI.
module VX_dxa_v2_b2_guarded_descriptor_queue
    import VX_cp_pkg::*;
    import VX_dxa_v2_b2_descriptor_queue_pkg::*;
#(
    parameter logic [63:0] COMPLETION_BASE = 64'h1000,
    parameter int DE_HISTORY_BYTES = 65536,
    parameter int CMP_ID_W = VX_CP_AXI_TID_WIDTH_C,
    parameter logic [CMP_ID_W-1:0] CMP_ID = '0,
    parameter bit WIDE_LMEM_WINDOW = 1'b0,
    parameter bit EXPORT_RETIRE_OBSERVATION = 1'b0,
    parameter bit EXPORT_DISPATCH_OBSERVATION = 1'b0
) (
    input wire clk,
    input wire reset,
    input wire trusted_profile_enabled,
    input wire stop_new,
    VX_cp_axil_s_if.slave axil,
    VX_mem_axi_if.master completion_axi,

    input wire stage_valid,
    output wire stage_ready,
    input wire [63:0] stage_ticket,
    input wire [31:0] stage_epoch,
    input stage_desc_t stage_desc,

    input wire publish_terminal_allow,
    input wire aggregate_terminal_allow,
output wire publish_guard_req_valid,
    input wire publish_guard_req_ready,
    output wire [1:0] publish_guard_req_op,
    output wire [24:0] publish_guard_req_beat,
    output wire [8-1:0] publish_guard_req_tag,
    output wire [511:0] publish_guard_req_data,
    output wire [63:0] publish_guard_req_strobe,
    input wire publish_guard_rsp_valid,
    output wire publish_guard_rsp_ready,
    input wire [1:0] publish_guard_rsp_op,
    input wire [8-1:0] publish_guard_rsp_tag,
    input wire [511:0] publish_guard_rsp_data,
    input wire publish_guard_rsp_corrected,
    input wire publish_guard_rsp_error,
    output wire fetch_guard_req_valid,
    input wire fetch_guard_req_ready,
    output wire [1:0] fetch_guard_req_op,
    output wire [24:0] fetch_guard_req_beat,
    output wire [8-1:0] fetch_guard_req_tag,
    output wire [511:0] fetch_guard_req_data,
    output wire [63:0] fetch_guard_req_strobe,
    input wire fetch_guard_rsp_valid,
    output wire fetch_guard_rsp_ready,
    input wire [1:0] fetch_guard_rsp_op,
    input wire [8-1:0] fetch_guard_rsp_tag,
    input wire [511:0] fetch_guard_rsp_data,
    input wire fetch_guard_rsp_corrected,
    input wire fetch_guard_rsp_error,
    output wire payload_guard_req_valid,
    input wire payload_guard_req_ready,
    output wire [1:0] payload_guard_req_op,
    output wire [24:0] payload_guard_req_beat,
    output wire [8-1:0] payload_guard_req_tag,
    output wire [511:0] payload_guard_req_data,
    output wire [63:0] payload_guard_req_strobe,
    input wire payload_guard_rsp_valid,
    output wire payload_guard_rsp_ready,
    input wire [1:0] payload_guard_rsp_op,
    input wire [8-1:0] payload_guard_rsp_tag,
    input wire [511:0] payload_guard_rsp_data,
    input wire payload_guard_rsp_corrected,
    input wire payload_guard_rsp_error,
    output wire [3-1:0] cta_valid,
    input wire [3-1:0] cta_ready,
    output wire [3-1:0][8-1:0] cta_tag,
    output wire [3-1:0][1:0] cta_outcome,
    output wire [3-1:0][14-1:0] cta_bytes,
    VX_mem_bus_if.master dma_bus_if [3],

    output wire host_valid,
    input wire host_ready,
    output wire [63:0] host_ticket,
    output wire [31:0] host_epoch,
    output wire [7:0] host_tag,
    output service_report_t host_report,
    output wire host_success,
    output wire [1:0] host_first_bresp,
    output wire [1:0] host_second_bresp,

    output wire [63:0] staged_tail,
    output wire [63:0] qualified_tail,
    output wire [63:0] retired_tail,
    output wire [1:0] slot_live,
    output wire dispatch_owed,
    output wire busy,
    output wire parked,
    output wire protocol_fault,
    // Same-edge observations of the stock queue retirement path.
    output wire retire_obs_fire,
    output wire retire_obs_nonreusable,
    output wire [63:0] retire_obs_ticket,
    output wire [31:0] retire_obs_epoch,
    // Raw observations of the queue-to-service dispatch interface.
    output wire dispatch_obs_valid,
    output wire dispatch_obs_ready,
    output wire [63:0] dispatch_obs_ticket,
    output wire [31:0] dispatch_obs_epoch,
    output wire [7:0] dispatch_obs_tag
);
    localparam logic [2:0] CTA_MASK = 3'b101;
    localparam int STAGE_BITS = $bits(stage_desc_t);
    localparam int REPORT_BITS = $bits(service_report_t);

    cpe_state_t q_state [1];
    wire [63:0] q_head [1];
    wire [63:0] q_seqnum [1];
    wire [31:0] q_error [1];
    wire [63:0] satp;
    wire q_reset_pulse [1];
    wire q_clear_ack [1];
    wire writer_valid, writer_ready, observer_fault, host_owner_fault, host_parked;
    wire stage_protocol_fault;
    logic aperture_live_q, boundary_fault_q;

    assign q_head[0] = retired_tail;
    assign q_seqnum[0] = retired_tail;
    assign q_error[0] = {31'd0, parked};
    assign q_clear_ack[0] = 1'b0;
    assign protocol_fault = stage_protocol_fault || host_owner_fault || boundary_fault_q;
    `UNUSED_VAR (satp)

    VX_cp_axil_regfile #(.NUM_QUEUES(1), .AXI_TID_W(CMP_ID_W)) regs (
        .clk, .reset, .axil_s(axil), .cp_busy(busy), .cp_error(parked),
        .q_head, .q_seqnum, .q_error, .last_dcr_rsp(32'd0),
        .q_state, .satp, .q_reset_pulse, .dbg_host_w_counts(32'd0), .dbg_host_r_counts(32'd0),
        .q_clear_ack
    );

    wire aperture_matches = q_state[0].cmpl_addr == COMPLETION_BASE;
    wire profile_active = trusted_profile_enabled && q_state[0].enabled && aperture_matches;
    wire slot_b_in = !stage_ticket[6];
    wire source_in_scope = slot_b_in
        ? (stage_desc.source_base >= 32'h480 && stage_desc.source_base < 32'h600)
        : (stage_desc.source_base >= 32'h200 && stage_desc.source_base < 32'h380);
    // The untouched stock regfile ignores WSTRB. Watch all accepted writes
    // in this full-word local profile, and fail closed before the resulting
    // registered tail can open a descriptor. No general MMIO bus ABI here.
    wire partial_word = axil.wvalid && axil.wready && axil.wstrb != 4'hf;
    wire remap = aperture_live_q && !aperture_matches;
    wire bad_stage_source = stage_valid && profile_active && !stop_new && !source_in_scope;
    wire boundary_now = partial_word || remap || bad_stage_source;
    always_ff @(posedge clk) begin
        if (reset) begin
            aperture_live_q <= 1'b0;
            boundary_fault_q <= 1'b0;
        end else begin
            if (profile_active)
                aperture_live_q <= 1'b1;
            if (boundary_now)
                boundary_fault_q <= 1'b1;
        end
    end

    wire dispatch_valid, dispatch_ready, child_publish_ready, host_owner_idle;
    wire [63:0] dispatch_ticket;
    wire [31:0] dispatch_epoch;
    wire [STAGE_BITS-1:0] dispatch_bits;
    wire retire_valid, retire_ready, retire_reusable;
    wire [63:0] retire_ticket;
    wire [31:0] retire_epoch;

    // The host report can pay without releasing the queue slot. Observe
    // the real stock accept separately from an explicit nonreusable pay.
    assign retire_obs_fire = EXPORT_RETIRE_OBSERVATION
        && (retire_valid === 1'b1) && (retire_ready === 1'b1);
    assign retire_obs_nonreusable = EXPORT_RETIRE_OBSERVATION
        && (retire_valid === 1'b1) && (retire_reusable === 1'b0);
    wire retire_observed = retire_obs_fire || retire_obs_nonreusable;
    assign retire_obs_ticket = retire_observed ? retire_ticket : 64'd0;
    assign retire_obs_epoch  = retire_observed ? retire_epoch : 32'd0;

    wire slot_b = !dispatch_ticket[6];
    // Revalidate against the same fixed profile after staging.
    wire [13:0] lmem_window_end = WIDE_LMEM_WINDOW
        ? (slot_b ? 14'h19c : 14'h09c) : (slot_b ? 14'h160 : 14'h060);
    wire stage_internal_ready;
    assign stage_ready = source_in_scope && stage_internal_ready;
    wire stage_to_owner = stage_valid && source_in_scope;
    assign dispatch_ready = child_publish_ready;
    `UNUSED_VAR (host_owner_idle)
    wire dispatch_fire = dispatch_valid && dispatch_ready;
    wire actor_hard_fault = host_owner_fault || host_parked || boundary_fault_q || boundary_now;

    VX_dxa_v2_b2_descriptor_stage_owner #(.CMD_WIDTH(STAGE_BITS)) staging (
        .clk, .reset, .enable(profile_active), .stop_new, .queue_clear(q_reset_pulse[0]),
        .independent_fault(actor_hard_fault), .committed_tail(q_state[0].tail),
        .stage_valid(stage_to_owner), .stage_ready(stage_internal_ready),
        .stage_ticket, .stage_epoch, .stage_cmd(stage_desc),
        .dispatch_valid, .dispatch_ready, .dispatch_ticket, .dispatch_epoch, .dispatch_cmd(dispatch_bits),
        .retire_valid, .retire_ready, .retire_ticket, .retire_epoch, .retire_reusable,
        .staged_tail, .qualified_tail, .retired_tail, .slot_live, .dispatch_owed, .busy, .parked,
        .protocol_fault(stage_protocol_fault)
    );
    `UNUSED_VAR (retire_ready)

    stage_desc_t desc;
    assign desc = stage_desc_t'(dispatch_bits);

    // A held offer is visible before acceptance. The observation does not
    // participate in the dispatch handshake or the service lease.
    assign dispatch_obs_valid  = EXPORT_DISPATCH_OBSERVATION ? dispatch_valid : 1'b0;
    assign dispatch_obs_ready  = EXPORT_DISPATCH_OBSERVATION ? dispatch_ready : 1'b0;
    assign dispatch_obs_ticket = EXPORT_DISPATCH_OBSERVATION ? dispatch_ticket : 64'd0;
    assign dispatch_obs_epoch  = EXPORT_DISPATCH_OBSERVATION ? dispatch_epoch : 32'd0;
    assign dispatch_obs_tag    = EXPORT_DISPATCH_OBSERVATION ? desc.tag : 8'd0;

    logic [13:0] expected_bytes_q;
    always_ff @(posedge clk) begin
        if (reset)
            expected_bytes_q <= '0;
        else if (dispatch_fire)
            expected_bytes_q <= desc.expected_bytes;
    end

    service_report_t service_report;
    wire service_valid, service_ready;
    wire [7:0] service_tag;
    wire unused_lease_valid, unused_lease_child, unused_lease_fault;
    wire [7:0] unused_lease_tag;
    wire [31:0] unused_desc_addr, unused_payload_base, unused_payload_end;
    wire [12:0] unused_lmem_base;
    wire [13:0] unused_lmem_begin, unused_lmem_end;
    wire [2:0] unused_mask;
    wire publish_fault, fetch_fault, payload_fault, receiver_fault, dispatch_fault, corrected_pulse;
    `UNUSED_VAR ({unused_lease_valid, unused_lease_child, unused_lease_fault, unused_lease_tag,
                  unused_desc_addr, unused_payload_base, unused_payload_end, unused_lmem_base,
                  unused_lmem_begin, unused_lmem_end, unused_mask, corrected_pulse})

    VX_dxa_v2_guarded_descriptor_service #(
        .ADDR_WIDTH(32), .LMEM_ADDR_WIDTH(13), .DIM_WIDTH(8), .NUM_CTA(3),
        .TAG_WIDTH(8), .GUARD_TAG_WIDTH(8), .LMEM_ENDPOINT_ROWS(128),
        .DE_HISTORY_BYTES(DE_HISTORY_BYTES)
    ) service (
        .clk, .reset,
        .publish_valid(dispatch_valid), .publish_ready(child_publish_ready),
        .publish_desc_addr(slot_b ? 32'h400 : 32'h180),
        .publish_desc_window_base(slot_b ? 32'h400 : 32'h180),
        .publish_desc_window_end(slot_b ? 32'h480 : 32'h200),
        .publish_payload_window_base(slot_b ? 32'h480 : 32'h200),
        .publish_payload_window_end(slot_b ? 32'h600 : 32'h380),
        .publish_lmem_base(slot_b ? 13'h13c : 13'h03c),
        .publish_lmem_window_base(slot_b ? 14'h120 : 14'h020),
        .publish_lmem_window_end(lmem_window_end),
        .publish_cta_mask(CTA_MASK),
        .publish_tag(desc.tag),
        .publish_rank(desc.rank),
        .publish_elem_log2(desc.elem_log2),
        .publish_source_base(desc.source_base),
        .publish_shape(desc.shape),
        .publish_extent(desc.extent),
        .publish_origin(desc.origin),
        .publish_strides(desc.strides),
        .publish_expected_bytes(desc.expected_bytes),
        .publish_oob_fill(desc.oob_fill),
        .publish_swizzle(desc.swizzle),
        .publish_im2col(desc.im2col),
        .publish_batch(desc.batch),
        .publish_step(desc.step),
        .publish_dilation(desc.dilation),
        .publish_pad(desc.pad),
        .publish_decompress(desc.decompress),
        .publish_codec(desc.codec),
        .publish_input_bytes(desc.input_bytes),
        .publish_terminal_allow, .aggregate_terminal_allow,
        .publish_guard_req_valid,
        .publish_guard_req_ready,
        .publish_guard_req_op,
        .publish_guard_req_beat,
        .publish_guard_req_tag,
        .publish_guard_req_data,
        .publish_guard_req_strobe,
        .publish_guard_rsp_valid,
        .publish_guard_rsp_ready,
        .publish_guard_rsp_op,
        .publish_guard_rsp_tag,
        .publish_guard_rsp_data,
        .publish_guard_rsp_corrected,
        .publish_guard_rsp_error,
        .fetch_guard_req_valid,
        .fetch_guard_req_ready,
        .fetch_guard_req_op,
        .fetch_guard_req_beat,
        .fetch_guard_req_tag,
        .fetch_guard_req_data,
        .fetch_guard_req_strobe,
        .fetch_guard_rsp_valid,
        .fetch_guard_rsp_ready,
        .fetch_guard_rsp_op,
        .fetch_guard_rsp_tag,
        .fetch_guard_rsp_data,
        .fetch_guard_rsp_corrected,
        .fetch_guard_rsp_error,
        .payload_guard_req_valid,
        .payload_guard_req_ready,
        .payload_guard_req_op,
        .payload_guard_req_beat,
        .payload_guard_req_tag,
        .payload_guard_req_data,
        .payload_guard_req_strobe,
        .payload_guard_rsp_valid,
        .payload_guard_rsp_ready,
        .payload_guard_rsp_op,
        .payload_guard_rsp_tag,
        .payload_guard_rsp_data,
        .payload_guard_rsp_corrected,
        .payload_guard_rsp_error,
        .cta_valid,
        .cta_ready,
        .cta_tag,
        .cta_outcome,
        .cta_bytes,
        .dma_bus_if,
        .rsp_valid(service_valid), .rsp_ready(service_ready), .rsp_tag(service_tag),
        .rsp_publish_status(service_report.publish_status),
        .rsp_publish_committed_bytes(service_report.publish_committed_bytes),
        .rsp_fetch_valid(service_report.fetch_valid),
        .rsp_fetch_status(service_report.fetch_status),
        .rsp_fetch_meta_beats(service_report.fetch_meta_beats),
        .rsp_fetch_corrected(service_report.fetch_corrected),
        .rsp_child_valid(service_report.child_valid),
        .rsp_agg_cta_mask(service_report.agg_cta_mask),
        .rsp_agg_notified_mask(service_report.agg_notified_mask),
        .rsp_agg_outcome(service_report.agg_outcome),
        .rsp_agg_status(service_report.agg_status),
        .rsp_agg_codec_status(service_report.agg_codec_status),
        .rsp_agg_bytes(service_report.agg_bytes),
        .rsp_lease_protocol_fault(service_report.lease_protocol_fault),
        .lease_valid(unused_lease_valid), .lease_tag(unused_lease_tag),
        .lease_desc_addr(unused_desc_addr), .lease_payload_window_base(unused_payload_base),
        .lease_payload_window_end(unused_payload_end), .lease_lmem_base(unused_lmem_base),
        .lease_lmem_window_base(unused_lmem_begin), .lease_lmem_window_end(unused_lmem_end),
        .lease_cta_mask(unused_mask), .lease_child_admitted(unused_lease_child),
        .lease_protocol_fault(unused_lease_fault), .publish_protocol_fault(publish_fault),
        .fetch_protocol_fault(fetch_fault), .payload_guard_protocol_fault(payload_fault),
        .receiver_protocol_fault(receiver_fault), .dispatch_protocol_fault(dispatch_fault),
        .payload_hbm_corrected_pulse(corrected_pulse)
    );
    wire report_coherent = service_report.child_valid
        ? ((service_report.agg_cta_mask == CTA_MASK)
             && (service_report.agg_notified_mask == CTA_MASK)
             && (service_report.agg_bytes[1] == 14'd0)
             && (service_report.agg_bytes[0] <= expected_bytes_q)
             && (service_report.agg_bytes[2] <= expected_bytes_q))
        : ((service_report.publish_status != 3'd0)
             && (service_report.agg_cta_mask == 3'd0)
             && (service_report.agg_notified_mask == 3'd0)
             && (service_report.agg_bytes == '0));
    wire service_success = (service_report.publish_status == 3'd0)
        && (service_report.publish_committed_bytes == 8'd128)
        && service_report.fetch_valid && (service_report.fetch_status == 3'd0)
        && (service_report.fetch_meta_beats == 2'd2)
        && service_report.child_valid && (service_report.agg_outcome == 2'd0)
        && (service_report.agg_status == 4'd0)
        && (service_report.agg_bytes[0] == expected_bytes_q)
        && (service_report.agg_bytes[2] == expected_bytes_q);
    wire reusable_service = report_coherent && !service_report.lease_protocol_fault
        && !publish_fault && !fetch_fault && !payload_fault && !receiver_fault && !dispatch_fault
        && (!service_report.child_valid || service_report.agg_outcome != 2'd0 || service_success);

    wire [63:0] writer_sequence, writer_base;
    wire [31:0] writer_epoch;
    wire writer_evts [1], writer_readys [1];
    wire [63:0] writer_sequences [1], writer_bases [1];
    wire [31:0] writer_epochs [1];
    wire [5:0] writer_qids [1];
    wire [0:0] wm_valid, wm_update, wm_ok;
    wire [5:0] wm_qid [1];
    wire [31:0] wm_epoch [1];
    wire [63:0] wm_sequence [1];
    wire [1:0] wm_first [1], wm_second [1];
    assign writer_evts[0] = writer_valid;
    assign writer_ready = writer_readys[0];
    assign writer_sequences[0] = writer_sequence;
    assign writer_bases[0] = writer_base;
    assign writer_epochs[0] = writer_epoch;
    assign writer_qids[0] = 6'd0;
    `UNUSED_VAR (wm_ok)

    VX_cp_completion #(.NUM_QUEUES(1), .FIFO_DEPTH(2), .ID_W(CMP_ID_W), .TID_PREFIX(CMP_ID)) writer (
        .clk, .reset, .retire_evt(writer_evts), .retire_seqnum(writer_sequences),
        .cmpl_addr(writer_bases), .retire_ready(writer_readys), .axi_m(completion_axi)
    );

    VX_cp_b2_completion_observer #(
        .SOURCES(1), .WRITER_FIFO_DEPTH(2), .QID_W(6), .GEN_W(32), .AXI_ID_W(CMP_ID_W)
    ) observer (
        .clk, .reset, .retire_evt(writer_evts), .retire_ready(writer_readys), .retire_qid(writer_qids),
        .retire_gen(writer_epochs), .retire_seqnum(writer_sequences), .cmpl_addr(writer_bases),
        .awvalid(completion_axi.awvalid), .awready(completion_axi.awready), .awaddr(completion_axi.awaddr),
        .awid(completion_axi.awid), .awlen(completion_axi.awlen), .awsize(completion_axi.awsize),
        .awburst(completion_axi.awburst), .wvalid(completion_axi.wvalid), .wready(completion_axi.wready),
        .wdata(completion_axi.wdata), .wstrb(completion_axi.wstrb), .wlast(completion_axi.wlast),
        .bvalid(completion_axi.bvalid), .bready(completion_axi.bready), .bid(completion_axi.bid),
        .bresp(completion_axi.bresp), .watermark_valid(wm_valid), .watermark_update(wm_update),
        .watermark_ok(wm_ok), .watermark_qid(wm_qid), .watermark_gen(wm_epoch),
        .watermark_seqnum(wm_sequence), .watermark_first_bresp(wm_first), .watermark_second_bresp(wm_second),
        .observer_fault
    );

    VX_dxa_v2_b2_descriptor_host_owner #(
        .TAG_WIDTH(8), .EPOCH_WIDTH(32), .RESULT_WIDTH(REPORT_BITS), .COMPLETION_BASE(COMPLETION_BASE)
    ) retirement (
        .clk, .reset, .dispatch_fire, .dispatch_ticket, .dispatch_epoch, .dispatch_tag(desc.tag),
        .service_valid, .service_ready, .service_tag, .service_result(service_report),
        .service_success, .service_reusable(reusable_service),
        .writer_valid, .writer_ready, .writer_sequence, .writer_base, .writer_epoch,
        .observe_valid(wm_valid[0]), .observe_update(wm_update[0]), .observe_qid(wm_qid[0]),
        .observe_epoch(wm_epoch[0]), .observe_sequence(wm_sequence[0]),
        .observe_first_bresp(wm_first[0]), .observe_second_bresp(wm_second[0]), .observe_fault(observer_fault),
        .host_valid, .host_ready, .host_ticket, .host_epoch, .host_tag, .host_result(host_report),
        .host_success, .host_first_bresp, .host_second_bresp,
        .retire_valid, .retire_ticket, .retire_epoch, .retire_reusable,
        .idle(host_owner_idle), .parked(host_parked), .fault(host_owner_fault)
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        dispatch_valid && !dispatch_ready |=> dispatch_valid
        && $stable({dispatch_ticket, dispatch_epoch, dispatch_bits}));
    assert property (@(posedge clk) disable iff (reset)
        retire_ready && retire_valid |-> host_valid && host_ready);
`endif
endmodule
