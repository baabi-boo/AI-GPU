// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// One opt-in guarded publication, two physically private stock RV64 owners.
// The host leases both cores, both LMEMs, and metadata/payload grants together.
// Lane 0 is native CTA slot 0, lane 1 is slot 2, slot 1 has no receiver.
// The external contract never interprets either role as a native P41 terminal.
// A typed owner drain is a trusted certificate of complete old-core transport
// quiescence, not merely an instruction's ACK or the absence of core busy.
// Nothing on the failure path recycles a local stock barrier phase.
module VX_dxa_v2_rv64_guarded_role_pair_service import VX_gpu_pkg::*; import VX_dxa_pkg::*; #(
    parameter integer BYTE_ADDR_WIDTH = `VX_CFG_MEM_ADDR_WIDTH,
    parameter integer BUS_DATA_BYTES = DCACHE_WORD_SIZE,
    parameter integer BUS_TAG_BITS = DCACHE_TAG_WIDTH,
    parameter logic [1:0][BYTE_ADDR_WIDTH-1:0] MMIO_BASE = '0,
    parameter logic [1:0][BAR_ADDR_W-1:0] BAR_SLOT = '0,
    parameter logic [1:0][NW_WIDTH-1:0] RESIDENT_WID = '0,
    parameter integer ADDR_WIDTH = 48,
    parameter integer LMEM_ADDR_WIDTH = `VX_CFG_LMEM_LOG_SIZE,
    parameter integer DIM_WIDTH = 16,
    parameter integer GUARD_TAG_WIDTH = 8,
    parameter integer LMEM_ENDPOINT_ROWS = `VX_CFG_LMEM_SIZE / 32,
    parameter integer DE_HISTORY_BYTES = 65536,
    parameter logic [GUARD_TAG_WIDTH-1:0] PAYLOAD_READ_TAG = GUARD_TAG_WIDTH'(8'hd0),
    localparam integer TAG_WIDTH = 32,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    input wire clk,
    input wire reset,

    input wire bind_valid,
    output wire bind_ready,
    input wire [TAG_WIDTH-1:0] bind_epoch,
    input wire [1:0][31:0] bind_seq,
    input wire [1:0] bind_phase,
    input wire [1:0][`VX_CFG_XLEN-1:0] bind_pc,
    input wire [1:0][`VX_CFG_XLEN-1:0] bind_entry,
    input wire [31:0] bind_desc_addr,
    input wire [31:0] bind_desc_window_base,
    input wire [31:0] bind_desc_window_end,
    input wire [31:0] bind_payload_window_base,
    input wire [31:0] bind_payload_window_end,
    input wire [LMEM_ADDR_WIDTH-1:0] bind_lmem_base,
    input wire [COUNT_WIDTH-1:0] bind_lmem_window_base,
    input wire [COUNT_WIDTH-1:0] bind_lmem_window_end,
    input wire [2:0] bind_rank,
    input wire [1:0] bind_elem_log2,
    input wire [ADDR_WIDTH-1:0] bind_source_base,
    input wire [4:0][DIM_WIDTH-1:0] bind_shape,
    input wire [4:0][DIM_WIDTH-1:0] bind_extent,
    input wire [4:0][DIM_WIDTH:0] bind_origin,
    input wire [4:0][ADDR_WIDTH-1:0] bind_strides,
    input wire [COUNT_WIDTH-1:0] bind_expected_bytes,
    input wire [63:0] bind_oob_fill,
    input wire [1:0] bind_swizzle,
    input wire bind_im2col,
    input wire [DIM_WIDTH-1:0] bind_batch,
    input wire [1:0][DIM_WIDTH-1:0] bind_step,
    input wire [1:0][DIM_WIDTH-1:0] bind_dilation,
    input wire [1:0][DIM_WIDTH-1:0] bind_pad,
    input wire bind_decompress,
    input wire [1:0] bind_codec,
    input wire [31:0] bind_input_bytes,

    VX_kmu_bus_if.slave kmu_in_if [2],
    VX_kmu_bus_if.master kmu_out_if [2],
    VX_mem_bus_if.slave lsu_bus_if [2],
    VX_warp_shared_if.slave wctl_if [2],
    VX_warp_shared_if.master shared_if [2],
    VX_txbar_bus_if.master txbar_if [2],
    VX_mem_bus_if.master owner_dma_if [2],

    // One genuine native guard client per stage: metadata write, metadata
    // read, and payload read. None may be shared with old live traffic.
    output wire [2:0] guard_req_valid,
    input wire [2:0] guard_req_ready,
    output wire [2:0][1:0] guard_req_op,
    output wire [2:0][24:0] guard_req_beat,
    output wire [2:0][GUARD_TAG_WIDTH-1:0] guard_req_tag,
    output wire [2:0][511:0] guard_req_data,
    output wire [2:0][63:0] guard_req_strobe,
    input wire [2:0] guard_rsp_valid,
    output wire [2:0] guard_rsp_ready,
    input wire [2:0][1:0] guard_rsp_op,
    input wire [2:0][GUARD_TAG_WIDTH-1:0] guard_rsp_tag,
    input wire [2:0][511:0] guard_rsp_data,
    input wire [2:0] guard_rsp_corrected,
    input wire [2:0] guard_rsp_error,

    input wire [1:0] program_ack_allow,
    input wire [1:0] txbar_allow,
    input wire [1:0] owner_drain_valid,
    output wire [1:0] owner_drain_ready,
    input wire [1:0][TAG_WIDTH-1:0] owner_drain_epoch,
    input wire [1:0][31:0] owner_drain_seq,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [TAG_WIDTH-1:0] rsp_epoch,
    output wire rsp_success,
    output wire [1:0][31:0] rsp_member_seq,
    output wire [1:0][2:0] rsp_member_kind,
    output wire [1:0][7:0] rsp_member_status,
    output wire [1:0][31:0] rsp_member_bytes,
    output wire [1:0] rsp_member_projected,
    output wire [TAG_WIDTH-1:0] rsp_raw_tag,
    output wire [2:0] rsp_raw_publish_status,
    output wire [7:0] rsp_raw_publish_committed_bytes,
    output wire rsp_raw_fetch_valid,
    output wire [2:0] rsp_raw_fetch_status,
    output wire [1:0] rsp_raw_fetch_meta_beats,
    output wire rsp_raw_fetch_corrected,
    output wire rsp_raw_child_valid,
    output wire [2:0] rsp_raw_agg_cta_mask,
    output wire [2:0] rsp_raw_agg_notified_mask,
    output wire [1:0] rsp_raw_agg_outcome,
    output wire [3:0] rsp_raw_agg_status,
    output wire [2:0] rsp_raw_agg_codec_status,
    output wire [2:0][COUNT_WIDTH-1:0] rsp_raw_agg_bytes,
    output wire rsp_raw_lease_protocol_fault,

    output wire lease_active,
    output wire [TAG_WIDTH-1:0] lease_epoch,
    output wire [1:0][31:0] lease_member_seq,
    output wire [1:0] member_admitted,
    output wire [1:0] member_claimed,
    output wire [1:0] member_program_acked,
    output wire [1:0] member_owner_drained,
    output wire [1:0] member_expect_applied,
    output wire [1:0] member_arrive_applied,
    output wire [1:0] member_wait_applied,
    output wire [1:0] member_txbar_applied,
    output wire [1:0] member_quarantined,
    output wire [1:0] member_settled,
    output wire group_quarantined,
    output wire group_retire_fire,
    output logic group_protocol_fault,
    output wire [1:0] member_protocol_fault,
    output wire [1:0] mailbox_protocol_fault,
    output wire projector_protocol_fault,
    output wire service_lease_protocol_fault,
    output wire publish_protocol_fault,
    output wire fetch_protocol_fault,
    output wire payload_guard_protocol_fault,
    output wire receiver_protocol_fault,
    output wire dispatch_protocol_fault,
    output wire payload_hbm_corrected_pulse
);

    localparam integer NUM_CTA = 3;
    localparam logic [2:0] SELECTED = 3'b101;
    localparam logic [COUNT_WIDTH-1:0] LMEM_CAPACITY = COUNT_WIDTH'(1) << LMEM_ADDR_WIDTH;
    localparam logic [2:0] ROLE_OK = 3'd0, ROLE_TRANSFER = 3'd3;
    localparam logic [1:0] CTA_OK = 2'd0, CTA_TRANSFER = 2'd2;

    if (`VX_CFG_XLEN != 64 || LMEM_ADDR_WIDTH != `VX_CFG_LMEM_LOG_SIZE
        || LMEM_ENDPOINT_ROWS < 2 || LMEM_ENDPOINT_ROWS != `VX_CFG_LMEM_SIZE / DXA_LMEM_WORD_SIZE
        || DXA_LMEM_WORD_SIZE != 32 || $clog2(LMEM_ENDPOINT_ROWS) != DXA_LMEM_ADDR_W) begin : g_geometry
        initial $fatal(1, "two equally sized private stock RV64 LMEMs are required");
    end

    typedef enum logic [2:0] {
        S_IDLE, S_ARM, S_COLLECT, S_RESPONSE, S_RETIRE, S_FAILED, S_BLOCKED
    } state_t;
    typedef struct packed {
        logic [31:0] seq;
        logic [2:0] kind;
        logic [7:0] status;
        logic [31:0] bytes;
        logic projected;
    } member_receipt_t;
    typedef struct packed {
        logic [31:0] desc_addr;
        logic [31:0] desc_window_base;
        logic [31:0] desc_window_end;
        logic [31:0] payload_window_base;
        logic [31:0] payload_window_end;
        logic [LMEM_ADDR_WIDTH-1:0] lmem_base;
        logic [COUNT_WIDTH-1:0] lmem_window_base;
        logic [COUNT_WIDTH-1:0] lmem_window_end;
        logic [2:0] rank;
        logic [1:0] elem_log2;
        logic [ADDR_WIDTH-1:0] source_base;
        logic [4:0][DIM_WIDTH-1:0] shape;
        logic [4:0][DIM_WIDTH-1:0] extent;
        logic [4:0][DIM_WIDTH:0] origin;
        logic [4:0][ADDR_WIDTH-1:0] strides;
        logic [COUNT_WIDTH-1:0] expected_bytes;
        logic [63:0] oob_fill;
        logic [1:0] swizzle;
        logic im2col;
        logic [DIM_WIDTH-1:0] batch;
        logic [1:0][DIM_WIDTH-1:0] step;
        logic [1:0][DIM_WIDTH-1:0] dilation;
        logic [1:0][DIM_WIDTH-1:0] pad;
        logic decompress;
        logic [1:0] codec;
        logic [31:0] input_bytes;
    } submission_t;
    typedef struct packed {
        logic [TAG_WIDTH-1:0] tag;
        logic [2:0] publish_status;
        logic [7:0] publish_committed_bytes;
        logic fetch_valid;
        logic [2:0] fetch_status;
        logic [1:0] fetch_meta_beats;
        logic fetch_corrected;
        logic child_valid;
        logic [2:0] agg_cta_mask;
        logic [2:0] agg_notified_mask;
        logic [1:0] agg_outcome;
        logic [3:0] agg_status;
        logic [2:0] agg_codec_status;
        logic [2:0][COUNT_WIDTH-1:0] agg_bytes;
        logic lease_protocol_fault;
    } native_terminal_t;

    state_t state_q;
    submission_t job_q;
    logic [TAG_WIDTH-1:0] epoch_q;
    logic [1:0][31:0] seq_q;
    native_terminal_t raw_q;
    member_receipt_t member_q [2];
    logic [1:0] captured_members_q;
    logic captured_raw_q, held_publish_q, rsp_success_q, active_fault_q;

    wire [1:0] member_bind_ready, member_publish_allow, member_retire_ready;
    wire [1:0] member_active, member_done_valid, member_done_ready;
    wire [1:0][TAG_WIDTH-1:0] member_epoch, member_done_epoch;
    wire [1:0][31:0] member_seq, member_done_seq, member_done_bytes;
    wire [1:0][2:0] member_done_kind;
    wire [1:0][7:0] member_done_status;
    wire [1:0] member_done_projected;

    wire publish_ready, projector_launch_ready;
    wire projector_lease_active;
    wire [TAG_WIDTH-1:0] projector_lease_epoch;
    wire projection_raw_valid, projection_raw_ready;
    wire [TAG_WIDTH-1:0] projection_raw_tag;
    wire [2:0] projection_raw_publish_status;
    wire [7:0] projection_raw_publish_committed_bytes;
    wire projection_raw_fetch_valid;
    wire [2:0] projection_raw_fetch_status;
    wire [1:0] projection_raw_fetch_meta_beats;
    wire projection_raw_fetch_corrected;
    wire projection_raw_child_valid;
    wire [2:0] projection_raw_agg_cta_mask;
    wire [2:0] projection_raw_agg_notified_mask;
    wire [1:0] projection_raw_agg_outcome;
    wire [3:0] projection_raw_agg_status;
    wire [2:0] projection_raw_agg_codec_status;
    wire [2:0][COUNT_WIDTH-1:0] projection_raw_agg_bytes;
    wire projection_raw_lease_protocol_fault;
    wire [1:0] role_event_valid;
    wire [1:0] role_event_ready;
    wire [1:0][TAG_WIDTH-1:0] role_event_epoch;
    wire [1:0][1:0] role_event_outcome;
    wire [1:0][COUNT_WIDTH-1:0] role_event_bytes;
    wire [1:0] role_result_valid;
    wire [1:0] role_result_ready;
    wire [1:0][TAG_WIDTH-1:0] role_result_epoch;
    wire [1:0][2:0] role_result_kind;
    wire [1:0][7:0] role_result_status;
    wire [1:0][COUNT_WIDTH-1:0] role_result_bytes;
    wire [1:0] role_result_child_admitted;
    wire [1:0] role_result_event_delivered;
    wire [NUM_CTA-1:0] cta_valid;
    wire [NUM_CTA-1:0] cta_ready;
    wire [NUM_CTA-1:0][TAG_WIDTH-1:0] cta_tag;
    wire [NUM_CTA-1:0][1:0] cta_outcome;
    wire [NUM_CTA-1:0][COUNT_WIDTH-1:0] cta_bytes;
    wire native_rsp_valid;
    wire native_rsp_ready;
    wire [TAG_WIDTH-1:0] native_rsp_tag;
    wire [2:0] native_rsp_publish_status;
    wire [7:0] native_rsp_publish_committed_bytes;
    wire native_rsp_fetch_valid;
    wire [2:0] native_rsp_fetch_status;
    wire [1:0] native_rsp_fetch_meta_beats;
    wire native_rsp_fetch_corrected;
    wire native_rsp_child_valid;
    wire [NUM_CTA-1:0] native_rsp_agg_cta_mask;
    wire [NUM_CTA-1:0] native_rsp_agg_notified_mask;
    wire [1:0] native_rsp_agg_outcome;
    wire [3:0] native_rsp_agg_status;
    wire [2:0] native_rsp_agg_codec_status;
    wire [NUM_CTA-1:0][COUNT_WIDTH-1:0] native_rsp_agg_bytes;
    wire native_rsp_lease_protocol_fault;

    wire service_lease_valid, service_child_admitted;
    wire [TAG_WIDTH-1:0] service_lease_tag;
    VX_mem_bus_if #(
        .DATA_SIZE(DXA_LMEM_WORD_SIZE), .TAG_WIDTH(DXA_LMEM_OUT_TAG_W),
        .ATTR_WIDTH(DXA_LMEM_ATTR_W), .ADDR_WIDTH(DXA_LMEM_ADDR_W)
    ) native_dma [NUM_CTA] ();
    `UNUSED_VX_MEM_BUS_IF (native_dma[1])

    assign lease_active = !reset && state_q != S_IDLE;
    assign lease_epoch = lease_active ? epoch_q : '0;
    assign lease_member_seq = lease_active ? seq_q : '0;
    assign member_settled = lease_active ? captured_members_q : '0;
    wire bind_context_ok = bind_epoch > epoch_q && bind_seq[0] > seq_q[0] && bind_seq[1] > seq_q[1]
                         && bind_seq[0] != bind_seq[1]
                         && bind_expected_bytes != 0 && bind_expected_bytes <= LMEM_CAPACITY;
    // P63's readiness checks slot phase and full PC/entry without VALID.
    // Valid is a common commit pulse into these two private consumers,
    // never an offer that one could accept without the other.
    assign bind_ready = !reset && state_q == S_IDLE && bind_context_ok && (&member_bind_ready);
    wire bind_fire = bind_valid && bind_ready;
    wire denied_bind = !reset && state_q == S_IDLE && bind_valid && !bind_ready;

    wire [1:0] member_owned;
    wire launch_proven = (&member_owned) && (&member_admitted) && (&member_claimed)
                       && (&member_expect_applied) && (&member_publish_allow) && projector_launch_ready;
    // Start from real current prerequisites, not a speculative registered
    // readiness observation. Once offered, both frozen endpoints reserve
    // this P41 offer even if their local status changes before acceptance.
    wire publish_valid = !reset && state_q == S_ARM
                       && (held_publish_q || (launch_proven && !group_quarantined));
    wire publish_fire = publish_valid && publish_ready;

    // Collect independently. Native P41 releases into the P62 snapshot;
    // raw capture is never gated by either P53 ACK or either member receipt.
    wire source_collected = !service_lease_valid && !projector_lease_active;
    assign projection_raw_ready = !reset && state_q == S_COLLECT && !captured_raw_q
                                && projector_lease_active && projector_lease_epoch == epoch_q
                                && projection_raw_tag == epoch_q;
    wire raw_fire = projection_raw_valid && projection_raw_ready;
    wire member_capture_open = state_q == S_ARM || state_q == S_COLLECT || state_q == S_BLOCKED;
    wire [1:0] member_receipt_matches, member_fire;
    wire [1:0] member_success, wrong_projected_bytes;

    wire raw_success = raw_q.tag == epoch_q && raw_q.publish_status == 0
                    && raw_q.publish_committed_bytes == 8'd128
                    && raw_q.fetch_valid && raw_q.fetch_status == 0 && raw_q.fetch_meta_beats == 2
                    && raw_q.child_valid && raw_q.agg_cta_mask == SELECTED && raw_q.agg_notified_mask == SELECTED
                    && raw_q.agg_outcome == CTA_OK && raw_q.agg_status == 0 && raw_q.agg_codec_status == 0
                    && raw_q.agg_bytes == {job_q.expected_bytes, {COUNT_WIDTH{1'b0}}, job_q.expected_bytes}
                    && !raw_q.lease_protocol_fault;
    wire source_fault_now = (service_lease_valid && (!lease_active || service_lease_tag != epoch_q))
                         || (projector_lease_active && (!lease_active || projector_lease_epoch != epoch_q))
                         || cta_valid[1] || native_dma[1].req_valid || native_dma[1].rsp_ready
                         || (projection_raw_valid && !projection_raw_ready);
    wire member_fault_now = |(member_done_valid & ~member_done_ready);
    wire private_fault_now = source_fault_now || member_fault_now || (|wrong_projected_bytes);
    assign group_quarantined = lease_active && (active_fault_q || (|member_quarantined)
                            || state_q == S_BLOCKED || state_q == S_FAILED
                            || (state_q == S_RESPONSE && !rsp_success_q));

    wire complete = state_q == S_COLLECT && source_collected && captured_raw_q && (&captured_members_q);
    wire reusable = raw_success && (&member_success) && !group_quarantined && !private_fault_now;
    // A host response is evidence of settlement, not itself a P63 free.
    // A private barrier can retire only after the actual host acceptance.
    assign rsp_valid = !reset && state_q == S_RESPONSE;
    assign rsp_epoch = lease_epoch;
    assign rsp_success = rsp_success_q;
    wire rsp_fire = rsp_valid && rsp_ready;
    assign group_retire_fire = !reset && state_q == S_RETIRE && rsp_success_q
                            && !group_quarantined && !private_fault_now && source_collected
                            && (&member_owned) && (&member_retire_ready);
    assign rsp_raw_tag = raw_q.tag;
    assign rsp_raw_publish_status = raw_q.publish_status;
    assign rsp_raw_publish_committed_bytes = raw_q.publish_committed_bytes;
    assign rsp_raw_fetch_valid = raw_q.fetch_valid;
    assign rsp_raw_fetch_status = raw_q.fetch_status;
    assign rsp_raw_fetch_meta_beats = raw_q.fetch_meta_beats;
    assign rsp_raw_fetch_corrected = raw_q.fetch_corrected;
    assign rsp_raw_child_valid = raw_q.child_valid;
    assign rsp_raw_agg_cta_mask = raw_q.agg_cta_mask;
    assign rsp_raw_agg_notified_mask = raw_q.agg_notified_mask;
    assign rsp_raw_agg_outcome = raw_q.agg_outcome;
    assign rsp_raw_agg_status = raw_q.agg_status;
    assign rsp_raw_agg_codec_status = raw_q.agg_codec_status;
    assign rsp_raw_agg_bytes = raw_q.agg_bytes;
    assign rsp_raw_lease_protocol_fault = raw_q.lease_protocol_fault;

    for (genvar r = 0; r < 2; ++r) begin : g_member
        localparam integer SLOT = 2*r;
        `ASSIGN_VX_MEM_BUS_IF (owner_dma_if[r], native_dma[SLOT]);

        assign member_owned[r] = member_active[r] && member_epoch[r] == epoch_q && member_seq[r] == seq_q[r];
        assign member_receipt_matches[r] = member_owned[r] && member_done_epoch[r] == epoch_q
                                        && member_done_seq[r] == seq_q[r] && member_admitted[r]
                                        && member_claimed[r] && member_program_acked[r] && member_owner_drained[r];
        assign member_done_ready[r] = !reset && member_capture_open && member_receipt_matches[r]
                                    && !captured_members_q[r];
        assign member_fire[r] = member_done_valid[r] && member_done_ready[r];

        wire member_woke = member_wait_applied[r] && member_txbar_applied[r];
        assign member_success[r] = member_q[r].projected && member_q[r].kind == ROLE_OK
                                 && member_q[r].status == 0 && member_q[r].bytes == 32'(job_q.expected_bytes)
                                 && member_expect_applied[r] && member_arrive_applied[r] && member_woke;
        // Check the only nonzero projected count against its own raw slot.
        // Retain both immutable receipts even if this cross-check diagnoses
        // a wiring fault; neither a failure prefix nor equality is success.
        wire data_projection = member_q[r].projected
                             && (member_q[r].kind == ROLE_OK || member_q[r].kind == ROLE_TRANSFER);
        wire projection_matches = raw_q.agg_cta_mask == SELECTED && raw_q.agg_notified_mask == SELECTED
                               && member_q[r].status == 8'(raw_q.agg_status)
                               && member_q[r].bytes == 32'(raw_q.agg_bytes[SLOT])
                               && raw_q.agg_outcome == (member_q[r].kind == ROLE_OK ? CTA_OK : CTA_TRANSFER);
        assign wrong_projected_bytes[r] = captured_raw_q && captured_members_q[r]
                                        && data_projection && !projection_matches;

        assign rsp_member_seq[r] = member_q[r].seq;
        assign rsp_member_kind[r] = member_q[r].kind;
        assign rsp_member_status[r] = member_q[r].status;
        assign rsp_member_bytes[r] = member_q[r].bytes;
        assign rsp_member_projected[r] = member_q[r].projected;

        always_ff @(posedge clk) begin
            if (reset || bind_fire)
                member_q[r] <= '0;
            else if (member_fire[r])
                member_q[r] <= '{
                    seq: member_done_seq[r], kind: member_done_kind[r], status: member_done_status[r],
                    bytes: member_done_bytes[r], projected: member_done_projected[r]
                };
        end

        VX_dxa_v2_rv64_guarded_role_txbar_endpoint #(
            .BYTE_ADDR_WIDTH(BYTE_ADDR_WIDTH), .BUS_DATA_BYTES(BUS_DATA_BYTES), .BUS_TAG_BITS(BUS_TAG_BITS),
            .MMIO_BASE(MMIO_BASE[r]), .TAG_WIDTH(TAG_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH),
            .BAR_SLOT(BAR_SLOT[r]), .RESIDENT_WID(RESIDENT_WID[r])
        ) u_endpoint (
            .clk,
            .reset,
            .bind_valid(bind_fire),
            .bind_ready(member_bind_ready[r]),
            .bind_epoch,
            .bind_seq(bind_seq[r]),
            .bind_phase(bind_phase[r]),
            .bind_pc(bind_pc[r]),
            .bind_entry(bind_entry[r]),
            .bind_expected_bytes,
            .kmu_in_if(kmu_in_if[r]),
            .kmu_out_if(kmu_out_if[r]),
            .lsu_bus_if(lsu_bus_if[r]),
            .wctl_if(wctl_if[r]),
            .shared_if(shared_if[r]),
            .txbar_if(txbar_if[r]),
            .publish_allow(member_publish_allow[r]),
            .publish_valid,
            .publish_fire,
            .publish_epoch(epoch_q),
            .publish_mask(SELECTED),
            .role_event_valid(role_event_valid[r]),
            .role_event_ready(role_event_ready[r]),
            .role_event_epoch(role_event_epoch[r]),
            .role_event_outcome(role_event_outcome[r]),
            .role_event_bytes(role_event_bytes[r]),
            .role_result_valid(role_result_valid[r]),
            .role_result_ready(role_result_ready[r]),
            .role_result_epoch(role_result_epoch[r]),
            .role_result_kind(role_result_kind[r]),
            .role_result_status(role_result_status[r]),
            .role_result_bytes(role_result_bytes[r]),
            .role_result_child_admitted(role_result_child_admitted[r]),
            .role_result_event_delivered(role_result_event_delivered[r]),
            .program_ack_allow(program_ack_allow[r]),
            .txbar_allow(txbar_allow[r]),
            .owner_drain_valid(owner_drain_valid[r]),
            .owner_drain_ready(owner_drain_ready[r]),
            .owner_drain_epoch(owner_drain_epoch[r]),
            .owner_drain_seq(owner_drain_seq[r]),
            .group_retire_valid(group_retire_fire),
            .group_retire_ready(member_retire_ready[r]),
            .group_retire_epoch(epoch_q),
            .member_done_valid(member_done_valid[r]),
            .member_done_ready(member_done_ready[r]),
            .member_done_epoch(member_done_epoch[r]),
            .member_done_seq(member_done_seq[r]),
            .member_done_kind(member_done_kind[r]),
            .member_done_status(member_done_status[r]),
            .member_done_bytes(member_done_bytes[r]),
            .member_done_projected(member_done_projected[r]),
            .lease_active(member_active[r]),
            .lease_epoch(member_epoch[r]),
            .lease_seq(member_seq[r]),
            .lease_admitted(member_admitted[r]),
            .lease_claimed(member_claimed[r]),
            .lease_program_acked(member_program_acked[r]),
            .lease_owner_drained(member_owner_drained[r]),
            .expect_applied(member_expect_applied[r]),
            .arrive_applied(member_arrive_applied[r]),
            .wait_applied(member_wait_applied[r]),
            .txbar_applied(member_txbar_applied[r]),
            .quarantined(member_quarantined[r]),
            .protocol_fault(member_protocol_fault[r]),
            .mailbox_protocol_fault(mailbox_protocol_fault[r])
        );

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            bind_fire |-> member_bind_ready[r]);
        assert property (@(posedge clk) disable iff (reset)
            member_fire[r] |-> member_receipt_matches[r] && !captured_members_q[r]);
        assert property (@(posedge clk) disable iff (reset)
            (state_q == S_RETIRE) |-> member_owned[r] && captured_members_q[r] && member_success[r]);
        assert property (@(posedge clk) disable iff (reset)
            member_active[r] && !group_retire_fire |=> member_active[r]);
`endif
    end

    VX_dxa_v2_guarded_descriptor_service #(
        .ADDR_WIDTH(ADDR_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .DIM_WIDTH(DIM_WIDTH),
        .NUM_CTA(NUM_CTA), .TAG_WIDTH(TAG_WIDTH), .GUARD_TAG_WIDTH(GUARD_TAG_WIDTH),
        .LMEM_ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS), .DE_HISTORY_BYTES(DE_HISTORY_BYTES),
        .PAYLOAD_READ_TAG(PAYLOAD_READ_TAG)
    ) u_service (
        .clk,
        .reset,
        .publish_valid,
        .publish_ready,
        .publish_tag(epoch_q),
        .publish_desc_addr(job_q.desc_addr),
        .publish_desc_window_base(job_q.desc_window_base),
        .publish_desc_window_end(job_q.desc_window_end),
        .publish_payload_window_base(job_q.payload_window_base),
        .publish_payload_window_end(job_q.payload_window_end),
        .publish_lmem_base(job_q.lmem_base),
        .publish_lmem_window_base(job_q.lmem_window_base),
        .publish_lmem_window_end(job_q.lmem_window_end),
        .publish_cta_mask(SELECTED),
        .publish_rank(job_q.rank),
        .publish_elem_log2(job_q.elem_log2),
        .publish_source_base(job_q.source_base),
        .publish_shape(job_q.shape),
        .publish_extent(job_q.extent),
        .publish_origin(job_q.origin),
        .publish_strides(job_q.strides),
        .publish_expected_bytes(job_q.expected_bytes),
        .publish_oob_fill(job_q.oob_fill),
        .publish_swizzle(job_q.swizzle),
        .publish_im2col(job_q.im2col),
        .publish_batch(job_q.batch),
        .publish_step(job_q.step),
        .publish_dilation(job_q.dilation),
        .publish_pad(job_q.pad),
        .publish_decompress(job_q.decompress),
        .publish_codec(job_q.codec),
        .publish_input_bytes(job_q.input_bytes),
        .publish_terminal_allow(1'b1),
        .aggregate_terminal_allow(1'b1),
        .publish_guard_req_valid(guard_req_valid[0]),
        .publish_guard_req_ready(guard_req_ready[0]),
        .publish_guard_req_op(guard_req_op[0]),
        .publish_guard_req_beat(guard_req_beat[0]),
        .publish_guard_req_tag(guard_req_tag[0]),
        .publish_guard_req_data(guard_req_data[0]),
        .publish_guard_req_strobe(guard_req_strobe[0]),
        .publish_guard_rsp_valid(guard_rsp_valid[0]),
        .publish_guard_rsp_ready(guard_rsp_ready[0]),
        .publish_guard_rsp_op(guard_rsp_op[0]),
        .publish_guard_rsp_tag(guard_rsp_tag[0]),
        .publish_guard_rsp_data(guard_rsp_data[0]),
        .publish_guard_rsp_corrected(guard_rsp_corrected[0]),
        .publish_guard_rsp_error(guard_rsp_error[0]),
        .fetch_guard_req_valid(guard_req_valid[1]),
        .fetch_guard_req_ready(guard_req_ready[1]),
        .fetch_guard_req_op(guard_req_op[1]),
        .fetch_guard_req_beat(guard_req_beat[1]),
        .fetch_guard_req_tag(guard_req_tag[1]),
        .fetch_guard_req_data(guard_req_data[1]),
        .fetch_guard_req_strobe(guard_req_strobe[1]),
        .fetch_guard_rsp_valid(guard_rsp_valid[1]),
        .fetch_guard_rsp_ready(guard_rsp_ready[1]),
        .fetch_guard_rsp_op(guard_rsp_op[1]),
        .fetch_guard_rsp_tag(guard_rsp_tag[1]),
        .fetch_guard_rsp_data(guard_rsp_data[1]),
        .fetch_guard_rsp_corrected(guard_rsp_corrected[1]),
        .fetch_guard_rsp_error(guard_rsp_error[1]),
        .payload_guard_req_valid(guard_req_valid[2]),
        .payload_guard_req_ready(guard_req_ready[2]),
        .payload_guard_req_op(guard_req_op[2]),
        .payload_guard_req_beat(guard_req_beat[2]),
        .payload_guard_req_tag(guard_req_tag[2]),
        .payload_guard_req_data(guard_req_data[2]),
        .payload_guard_req_strobe(guard_req_strobe[2]),
        .payload_guard_rsp_valid(guard_rsp_valid[2]),
        .payload_guard_rsp_ready(guard_rsp_ready[2]),
        .payload_guard_rsp_op(guard_rsp_op[2]),
        .payload_guard_rsp_tag(guard_rsp_tag[2]),
        .payload_guard_rsp_data(guard_rsp_data[2]),
        .payload_guard_rsp_corrected(guard_rsp_corrected[2]),
        .payload_guard_rsp_error(guard_rsp_error[2]),
        .dma_bus_if(native_dma),
        .cta_valid,
        .cta_ready,
        .cta_tag,
        .cta_outcome,
        .cta_bytes,
        .rsp_valid(native_rsp_valid),
        .rsp_ready(native_rsp_ready),
        .rsp_tag(native_rsp_tag),
        .rsp_publish_status(native_rsp_publish_status),
        .rsp_publish_committed_bytes(native_rsp_publish_committed_bytes),
        .rsp_fetch_valid(native_rsp_fetch_valid),
        .rsp_fetch_status(native_rsp_fetch_status),
        .rsp_fetch_meta_beats(native_rsp_fetch_meta_beats),
        .rsp_fetch_corrected(native_rsp_fetch_corrected),
        .rsp_child_valid(native_rsp_child_valid),
        .rsp_agg_cta_mask(native_rsp_agg_cta_mask),
        .rsp_agg_notified_mask(native_rsp_agg_notified_mask),
        .rsp_agg_outcome(native_rsp_agg_outcome),
        .rsp_agg_status(native_rsp_agg_status),
        .rsp_agg_codec_status(native_rsp_agg_codec_status),
        .rsp_agg_bytes(native_rsp_agg_bytes),
        .rsp_lease_protocol_fault(native_rsp_lease_protocol_fault),
        .lease_valid(service_lease_valid),
        .lease_tag(service_lease_tag),
        `UNUSED_PIN (lease_desc_addr),
        `UNUSED_PIN (lease_payload_window_base),
        `UNUSED_PIN (lease_payload_window_end),
        `UNUSED_PIN (lease_lmem_base),
        `UNUSED_PIN (lease_lmem_window_base),
        `UNUSED_PIN (lease_lmem_window_end),
        `UNUSED_PIN (lease_cta_mask),
        .lease_child_admitted(service_child_admitted),
        .lease_protocol_fault(service_lease_protocol_fault),
        .publish_protocol_fault,
        .fetch_protocol_fault,
        .payload_guard_protocol_fault,
        .receiver_protocol_fault,
        .dispatch_protocol_fault,
        .payload_hbm_corrected_pulse
    );

    VX_dxa_v2_guarded_cta_role_projector #(
        .TAG_WIDTH(TAG_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH)
    ) u_projector (
        .clk,
        .reset,
        .launch_ready(projector_launch_ready),
        .launch_fire(publish_fire),
        .launch_epoch(epoch_q),
        .launch_expected_bytes(job_q.expected_bytes),
        .source_lease_valid(service_lease_valid),
        .source_lease_tag(service_lease_tag),
        .source_child_admitted(service_child_admitted),
        .cta_valid,
        .cta_ready,
        .cta_tag,
        .cta_outcome,
        .cta_bytes,
        .terminal_valid(native_rsp_valid),
        .terminal_ready(native_rsp_ready),
        .terminal_tag(native_rsp_tag),
        .terminal_publish_status(native_rsp_publish_status),
        .terminal_publish_committed_bytes(native_rsp_publish_committed_bytes),
        .terminal_fetch_valid(native_rsp_fetch_valid),
        .terminal_fetch_status(native_rsp_fetch_status),
        .terminal_fetch_meta_beats(native_rsp_fetch_meta_beats),
        .terminal_fetch_corrected(native_rsp_fetch_corrected),
        .terminal_child_valid(native_rsp_child_valid),
        .terminal_agg_cta_mask(native_rsp_agg_cta_mask),
        .terminal_agg_notified_mask(native_rsp_agg_notified_mask),
        .terminal_agg_outcome(native_rsp_agg_outcome),
        .terminal_agg_status(native_rsp_agg_status),
        .terminal_agg_codec_status(native_rsp_agg_codec_status),
        .terminal_agg_bytes(native_rsp_agg_bytes),
        .terminal_lease_protocol_fault(native_rsp_lease_protocol_fault),
        .role_event_valid,
        .role_event_ready,
        .role_event_epoch,
        .role_event_outcome,
        .role_event_bytes,
        .role_result_valid,
        .role_result_ready,
        .role_result_epoch,
        .role_result_kind,
        .role_result_status,
        .role_result_bytes,
        .role_result_child_admitted,
        .role_result_event_delivered,
        .raw_valid(projection_raw_valid),
        .raw_ready(projection_raw_ready),
        .raw_tag(projection_raw_tag),
        .raw_publish_status(projection_raw_publish_status),
        .raw_publish_committed_bytes(projection_raw_publish_committed_bytes),
        .raw_fetch_valid(projection_raw_fetch_valid),
        .raw_fetch_status(projection_raw_fetch_status),
        .raw_fetch_meta_beats(projection_raw_fetch_meta_beats),
        .raw_fetch_corrected(projection_raw_fetch_corrected),
        .raw_child_valid(projection_raw_child_valid),
        .raw_agg_cta_mask(projection_raw_agg_cta_mask),
        .raw_agg_notified_mask(projection_raw_agg_notified_mask),
        .raw_agg_outcome(projection_raw_agg_outcome),
        .raw_agg_status(projection_raw_agg_status),
        .raw_agg_codec_status(projection_raw_agg_codec_status),
        .raw_agg_bytes(projection_raw_agg_bytes),
        .raw_lease_protocol_fault(projection_raw_lease_protocol_fault),
        .lease_active(projector_lease_active),
        .lease_epoch(projector_lease_epoch),
        .protocol_fault(projector_protocol_fault)
    );

    always_ff @(posedge clk) begin
        if (reset || bind_fire) begin
            raw_q <= '0;
            captured_raw_q <= 1'b0;
            captured_members_q <= '0;
        end else begin
            captured_members_q <= captured_members_q | member_fire;
            if (raw_fire) begin
                raw_q <= '{
                    tag: projection_raw_tag,
                    publish_status: projection_raw_publish_status,
                    publish_committed_bytes: projection_raw_publish_committed_bytes,
                    fetch_valid: projection_raw_fetch_valid,
                    fetch_status: projection_raw_fetch_status,
                    fetch_meta_beats: projection_raw_fetch_meta_beats,
                    fetch_corrected: projection_raw_fetch_corrected,
                    child_valid: projection_raw_child_valid,
                    agg_cta_mask: projection_raw_agg_cta_mask,
                    agg_notified_mask: projection_raw_agg_notified_mask,
                    agg_outcome: projection_raw_agg_outcome,
                    agg_status: projection_raw_agg_status,
                    agg_codec_status: projection_raw_agg_codec_status,
                    agg_bytes: projection_raw_agg_bytes,
                    lease_protocol_fault: projection_raw_lease_protocol_fault
                };
                captured_raw_q <= 1'b1;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset || bind_fire || publish_fire)
            held_publish_q <= 1'b0;
        else if (publish_valid)
            held_publish_q <= 1'b1;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            epoch_q <= '0;
            seq_q <= '0;
            job_q <= '0;
            rsp_success_q <= 1'b0;
            active_fault_q <= 1'b0;
            group_protocol_fault <= 1'b0;
        end else begin
            if (private_fault_now || denied_bind)
                group_protocol_fault <= 1'b1;
            if (lease_active && private_fault_now)
                active_fault_q <= 1'b1;
            case (state_q)
                S_IDLE: if (bind_fire) begin
                    epoch_q <= bind_epoch;
                    seq_q <= bind_seq;
                    job_q <= '{
                        desc_addr: bind_desc_addr,
                        desc_window_base: bind_desc_window_base,
                        desc_window_end: bind_desc_window_end,
                        payload_window_base: bind_payload_window_base,
                        payload_window_end: bind_payload_window_end,
                        lmem_base: bind_lmem_base,
                        lmem_window_base: bind_lmem_window_base,
                        lmem_window_end: bind_lmem_window_end,
                        rank: bind_rank,
                        elem_log2: bind_elem_log2,
                        source_base: bind_source_base,
                        shape: bind_shape,
                        extent: bind_extent,
                        origin: bind_origin,
                        strides: bind_strides,
                        expected_bytes: bind_expected_bytes,
                        oob_fill: bind_oob_fill,
                        swizzle: bind_swizzle,
                        im2col: bind_im2col,
                        batch: bind_batch,
                        step: bind_step,
                        dilation: bind_dilation,
                        pad: bind_pad,
                        decompress: bind_decompress,
                        codec: bind_codec,
                        input_bytes: bind_input_bytes
                    };
                    rsp_success_q <= 1'b0;
                    active_fault_q <= 1'b0;
                    state_q <= S_ARM;
                end
                S_ARM: begin
                    if (publish_fire)
                        state_q <= S_COLLECT;
                    else if (!publish_valid && (group_quarantined || private_fault_now)) begin
                        // Before a true P41 acceptance there is no common
                        // terminal and no legal logical peer result. Do not
                        // synthesize one to make the other endpoint cancel.
                        group_protocol_fault <= 1'b1;
                        state_q <= S_BLOCKED;
                    end
                end
                S_COLLECT: if (complete) begin
                    rsp_success_q <= reusable;
                    state_q <= S_RESPONSE;
                end
                S_RESPONSE: if (rsp_fire)
                    state_q <= (rsp_success_q && !group_quarantined && !private_fault_now) ? S_RETIRE : S_FAILED;
                S_RETIRE: begin
                    if (group_retire_fire)
                        state_q <= S_IDLE;
                    else if (group_quarantined || private_fault_now)
                        state_q <= S_FAILED;
                end
                S_FAILED, S_BLOCKED: begin end
                default: begin
                    group_protocol_fault <= 1'b1;
                    state_q <= S_BLOCKED;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        bind_fire |=> lease_active && lease_epoch == $past(bind_epoch)
        && lease_member_seq == $past(bind_seq) && (&member_active));
    assert property (@(posedge clk) disable iff (reset)
        !native_dma[1].req_valid && !native_dma[1].rsp_valid && !cta_valid[1] && !cta_ready[1]);
    assert property (@(posedge clk) disable iff (reset)
        publish_valid && !held_publish_q |-> launch_proven && !group_quarantined);
    assert property (@(posedge clk) disable iff (reset)
        publish_valid && !publish_ready |=> publish_valid && $stable({epoch_q, job_q}));
    assert property (@(posedge clk) disable iff (reset)
        publish_fire |-> (&member_publish_allow) && projector_launch_ready && (&member_owned));
    assert property (@(posedge clk) disable iff (reset)
        raw_fire |-> projector_lease_active && projection_raw_tag == lease_epoch && !captured_raw_q);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> captured_raw_q && (&captured_members_q) && source_collected);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid
        && $stable({epoch_q, rsp_success_q, raw_q, member_q[0], member_q[1]}));
    assert property (@(posedge clk) disable iff (reset)
        (state_q == S_RETIRE) && $past(state_q) != S_RETIRE |-> $past(rsp_fire && rsp_success));
    assert property (@(posedge clk) disable iff (reset)
        group_retire_fire |-> (&member_retire_ready) && rsp_success_q && !rsp_valid
        && (&member_owner_drained) && !group_quarantined);
    assert property (@(posedge clk) disable iff (reset)
        $fell(lease_active) |-> $past(group_retire_fire));
    assert property (@(posedge clk) disable iff (reset)
        group_retire_fire |=> !lease_active && member_active == 0);
    assert property (@(posedge clk) disable iff (reset)
        (state_q == S_FAILED || state_q == S_BLOCKED) |=> group_quarantined
        && lease_active && !bind_ready && !publish_valid && !group_retire_fire);
`endif
endmodule
