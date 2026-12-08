// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// One private RV64 core, one real stock LMEM DMA endpoint and one exclusive
// stock local barrier slot. This opt-in binding deliberately does not add a
// stock-core port, choose a default route or manufacture a scheduler wake.
//
// The trusted caller owns the configured program/epoch, the selected
// physical core, the private uncached mailbox aperture, the guarded HBM
// windows and direct DMA arbitration. It keeps all grants stable from host
// bind through outward retirement. Only the real one-CTA KMU admission
// binds P53 and P59, and only the program's actual CLAIM enables P41.
//
// Firmware registers EXPECT(1) and ARRIVE(1), consumes the typed result,
// then uses WAIT only on success. A failure reports its true prefix and
// permits P53/owner drain, but cannot thaw the P59 slot. A failure receipt
// is not an authorization to reuse an armed slot. Coordinated reset of the
// core, stock barrier, leaves and old transports is required to clear it.
//
// owner_drain is an authenticated-by-placement, tagged certification, not
// a way for the device program to release itself. Supply it only after the
// matching resident has exited and all instruction, LSU and DMA debt has
// drained, including held offers/returns; no old activity may follow it.
module VX_dxa_v2_rv64_guarded_txbar_service import VX_gpu_pkg::*; #(
    parameter integer BYTE_ADDR_WIDTH = `VX_CFG_MEM_ADDR_WIDTH,
    parameter integer BUS_DATA_BYTES = DCACHE_WORD_SIZE,
    parameter integer BUS_TAG_BITS = DCACHE_TAG_WIDTH,
    parameter logic [BYTE_ADDR_WIDTH-1:0] MMIO_BASE = '0,
    parameter integer ADDR_WIDTH = 48,
    parameter integer LMEM_ADDR_WIDTH = `VX_CFG_LMEM_LOG_SIZE,
    parameter integer DIM_WIDTH = 16,
    parameter integer GUARD_TAG_WIDTH = 8,
    parameter integer LMEM_ENDPOINT_ROWS = `VX_CFG_LMEM_SIZE / 32,
    parameter integer DE_HISTORY_BYTES = 65536,
    parameter logic [GUARD_TAG_WIDTH-1:0] PAYLOAD_READ_TAG = GUARD_TAG_WIDTH'(8'hd0),
    parameter logic [BAR_ADDR_W-1:0] BAR_SLOT = '0,
    parameter logic [NW_WIDTH-1:0] RESIDENT_WID = '0,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    input  wire                                    clk,
    input  wire                                    reset,

    input  wire                                    bind_valid,
    output wire                                    bind_ready,
    input  wire [31:0]                             bind_seq,
    input  wire                                    bind_phase,
    input  wire [`VX_CFG_XLEN-1:0]                   bind_pc,
    input  wire [`VX_CFG_XLEN-1:0]                   bind_entry,
    input  wire [31:0]                             bind_desc_addr,
    input  wire [31:0]                             bind_desc_window_base,
    input  wire [31:0]                             bind_desc_window_end,
    input  wire [31:0]                             bind_payload_window_base,
    input  wire [31:0]                             bind_payload_window_end,
    input  wire [LMEM_ADDR_WIDTH-1:0]              bind_lmem_base,
    input  wire [COUNT_WIDTH-1:0]                  bind_lmem_window_base,
    input  wire [COUNT_WIDTH-1:0]                  bind_lmem_window_end,
    input  wire [2:0]                              bind_rank,
    input  wire [1:0]                              bind_elem_log2,
    input  wire [ADDR_WIDTH-1:0]                   bind_source_base,
    input  wire [4:0][DIM_WIDTH-1:0]               bind_shape,
    input  wire [4:0][DIM_WIDTH-1:0]               bind_extent,
    input  wire [4:0][DIM_WIDTH:0]                 bind_origin,
    input  wire [4:0][ADDR_WIDTH-1:0]              bind_strides,
    input  wire [COUNT_WIDTH-1:0]                  bind_expected_bytes,
    input  wire [63:0]                             bind_oob_fill,
    input  wire [1:0]                              bind_swizzle,
    input  wire                                    bind_im2col,
    input  wire [DIM_WIDTH-1:0]                    bind_batch,
    input  wire [1:0][DIM_WIDTH-1:0]               bind_step,
    input  wire [1:0][DIM_WIDTH-1:0]               bind_dilation,
    input  wire [1:0][DIM_WIDTH-1:0]               bind_pad,
    input  wire                                    bind_decompress,
    input  wire [1:0]                              bind_codec,
    input  wire [31:0]                             bind_input_bytes,

    // These are the real private KMU source and its stock core sink.
    VX_kmu_bus_if.slave                            kmu_in_if,
    VX_kmu_bus_if.master                           kmu_out_if,
    VX_mem_bus_if.slave                            lsu_bus_if,
    VX_mem_bus_if.master                           dma_bus_if [1],
    VX_warp_shared_if.slave                        wctl_if,
    VX_warp_shared_if.master                       shared_if,
    VX_txbar_bus_if.master                         txbar_if,

    input  wire                                    owner_drain_valid,
    output wire                                    owner_drain_ready,
    input  wire [31:0]                             owner_drain_seq,
    input  wire                                    program_ack_allow,
    input  wire                                    txbar_allow,

    // Shared native guard client 0 = publish WRITE, 1 = descriptor READ,
    // 2 = tensor payload READ. None is the core's instruction or data bus.
    output wire [2:0]                              guard_req_valid,
    input  wire [2:0]                              guard_req_ready,
    output wire [2:0][1:0]                         guard_req_op,
    output wire [2:0][24:0]                        guard_req_beat,
    output wire [2:0][GUARD_TAG_WIDTH-1:0]         guard_req_tag,
    output wire [2:0][511:0]                       guard_req_data,
    output wire [2:0][63:0]                        guard_req_strobe,
    input  wire [2:0]                              guard_rsp_valid,
    output wire [2:0]                              guard_rsp_ready,
    input  wire [2:0][1:0]                         guard_rsp_op,
    input  wire [2:0][GUARD_TAG_WIDTH-1:0]         guard_rsp_tag,
    input  wire [2:0][511:0]                       guard_rsp_data,
    input  wire [2:0]                              guard_rsp_corrected,
    input  wire [2:0]                              guard_rsp_error,

    output wire                                    lease_active,
    output wire [31:0]                             lease_seq,
    output wire                                    lease_admitted,
    output wire                                    lease_claimed,
    output wire                                    lease_program_acked,
    output wire                                    lease_owner_drained,
    output wire                                    barrier_expect_applied,
    output wire                                    barrier_arrive_applied,
    output wire                                    barrier_wait_applied,
    output wire                                    barrier_txbar_applied,
    output wire                                    quarantined,

    output wire                                    rsp_valid,
    input  wire                                    rsp_ready,
    output wire [31:0]                             rsp_seq,
    output logic [7:0]                             rsp_status,
    output logic [31:0]                            rsp_bytes,
    output logic                                   rsp_transport_valid,
    output logic [2:0]                             rsp_publish_status,
    output logic [7:0]                             rsp_publish_committed_bytes,
    output logic                                   rsp_fetch_valid,
    output logic [2:0]                             rsp_fetch_status,
    output logic [1:0]                             rsp_fetch_meta_beats,
    output logic                                   rsp_fetch_corrected,
    output logic                                   rsp_child_valid,
    output logic                                   rsp_agg_cta_mask,
    output logic                                   rsp_agg_notified_mask,
    output logic [1:0]                             rsp_agg_outcome,
    output logic [3:0]                             rsp_agg_status,
    output logic [2:0]                             rsp_agg_codec_status,
    output logic [COUNT_WIDTH-1:0]                 rsp_agg_bytes,
    output logic                                   rsp_lease_protocol_fault,
    output logic                                   rsp_cta_valid,
    output logic [1:0]                             rsp_cta_outcome,
    output logic [COUNT_WIDTH-1:0]                 rsp_cta_bytes,

    output wire                                    mailbox_protocol_fault,
    output wire                                    barrier_protocol_fault,
    output logic                                   provider_protocol_fault,
    output wire                                    service_lease_protocol_fault,
    output wire                                    publish_protocol_fault,
    output wire                                    fetch_protocol_fault,
    output wire                                    payload_guard_protocol_fault,
    output wire                                    receiver_protocol_fault,
    output wire                                    dispatch_protocol_fault,
    output wire                                    payload_hbm_corrected_pulse
);

    typedef struct packed {
        logic [31:0] desc_addr, desc_window_base, desc_window_end;
        logic [31:0] payload_window_base, payload_window_end;
        logic [LMEM_ADDR_WIDTH-1:0] lmem_base;
        logic [COUNT_WIDTH-1:0] lmem_window_base, lmem_window_end;
        logic [2:0] rank;
        logic [1:0] elem_log2;
        logic [ADDR_WIDTH-1:0] source_base;
        logic [4:0][DIM_WIDTH-1:0] shape, extent;
        logic [4:0][DIM_WIDTH:0] origin;
        logic [4:0][ADDR_WIDTH-1:0] strides;
        logic [COUNT_WIDTH-1:0] expected_bytes;
        logic [63:0] oob_fill;
        logic [1:0] swizzle;
        logic im2col;
        logic [DIM_WIDTH-1:0] batch;
        logic [1:0][DIM_WIDTH-1:0] step, dilation, pad;
        logic decompress;
        logic [1:0] codec;
        logic [31:0] input_bytes;
    } submission_t;

    localparam integer TAG_WIDTH = 32;
    localparam logic [7:0] RC_OK = 8'd0, NOT_POSTED = 8'hff;
    localparam logic [COUNT_WIDTH-1:0] LMEM_CAPACITY = COUNT_WIDTH'(1) << LMEM_ADDR_WIDTH;
    localparam bit PRIVATE_PORT_CONFIGURED = BYTE_ADDR_WIDTH >= 16 && BYTE_ADDR_WIDTH <= 64
                                          && (BUS_DATA_BYTES == 8 || BUS_DATA_BYTES == 16 || BUS_DATA_BYTES == 32)
                                          && BUS_TAG_BITS > UUID_WIDTH && MMIO_BASE != 0 && MMIO_BASE[7:0] == 0;

    if (`VX_CFG_XLEN != 64 || `VX_CFG_MEM_ADDR_WIDTH < TAG_WIDTH
        || `VX_CFG_NUM_SFU_BLOCKS != 1 || (`VX_CFG_NUM_CORES * `VX_CFG_NUM_CLUSTERS) != 1
        || LMEM_ADDR_WIDTH != `VX_CFG_LMEM_LOG_SIZE || LMEM_ENDPOINT_ROWS != `VX_CFG_LMEM_SIZE / 32
        || int'(RESIDENT_WID) >= `VX_CFG_NUM_WARPS) begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_rv64_guarded_txbar_service: unsupported private stock core geometry");
    end

    typedef enum logic [2:0] {
        S_IDLE, S_ADMIT, S_RUN, S_HELD, S_RECLAIM, S_FAILED, S_BROKEN
    } state_t;
    state_t state_q;
    submission_t job_q;
    logic [TAG_WIDTH-1:0] seq_q;
    logic pending_phase_q, next_phase_q;
    logic [`VX_CFG_XLEN-1:0] startup_pc_q, startup_entry_q;
    logic admitted_q, claimed_q, published_q, terminal_q, result_paid_q;
    logic acked_q, drain_certified_q, mailbox_drain_sent_q;

    wire mailbox_bind_ready, mailbox_bind_valid, mailbox_lease_active;
    wire [TAG_WIDTH-1:0] mailbox_lease_seq;
    wire bridge_bind_ready, bridge_bind_valid, bridge_lease_active, bridge_lease_phase;
    wire [TAG_WIDTH-1:0] bridge_lease_epoch;
    wire bridge_quarantined;
    wire service_lease_valid, service_child_admitted;
    wire [TAG_WIDTH-1:0] service_lease_tag;

    wire bind_context_ok = bind_seq != 0 && bind_seq > seq_q && bind_phase == next_phase_q
                   && bind_expected_bytes != 0 && bind_expected_bytes <= LMEM_CAPACITY
                   && to_fullPC(from_fullPC(bind_pc)) == bind_pc
                   && to_fullPC(from_fullPC(bind_entry)) == bind_entry;
    assign bind_ready = !reset && PRIVATE_PORT_CONFIGURED && state_q == S_IDLE && bind_context_ok
                     && !mailbox_lease_active && !bridge_lease_active && !service_lease_valid && !bridge_quarantined;
    wire bind_fire = bind_valid && bind_ready;

    assign lease_active = !reset && state_q != S_IDLE;
    assign lease_seq = lease_active ? seq_q : '0;
    assign lease_admitted = lease_active && admitted_q;
    assign lease_claimed = lease_active && claimed_q;
    assign lease_program_acked = lease_active && acked_q;
    assign quarantined = !reset && (bridge_quarantined || state_q == S_FAILED || state_q == S_BROKEN);
    assign rsp_valid = !reset && state_q == S_HELD;
    assign rsp_seq = lease_seq;
    wire rsp_fire = rsp_valid && rsp_ready;

    // Match the exact, resident stock launch. The COMPUTE destination hint
    // supplies no authority: it is the authenticated private physical port
    // and the complete typed startup envelope that authorize the handoff.
    wire kmu_req_t packet = kmu_req_t'(kmu_in_if.data);
    `UNUSED_VAR (packet)
    wire packet_ok = kmu_in_if.kind == KMU_KIND_COMPUTE && kmu_in_if.eop
                  && packet.kind == KMU_KIND_COMPUTE
                  && packet.param == `VX_CFG_MEM_ADDR_WIDTH'(seq_q)
                  && to_fullPC(packet.PC) == startup_pc_q
                  && to_fullPC(packet.entry) == startup_entry_q
                  && packet.aligned_lmem_size == (`VX_CFG_LMEM_LOG_SIZE+1)'(`VX_CFG_LMEM_SIZE)
                  && packet.args.compute.grid_dim == {3{32'd1}}
                  && packet.args.compute.block_idx == '0
                  && packet.args.compute.block_dim == {3{(CTA_TID_WIDTH+1)'(1)}}
                  && packet.args.compute.block_size == (CTA_TID_WIDTH+1)'(1)
                  && packet.args.compute.cluster_size == (NW_WIDTH+1)'(1)
                  && packet.args.compute.is_first_of_cluster;
    wire admission_open = !reset && state_q == S_ADMIT && packet_ok;
    assign kmu_in_if.ready = admission_open && mailbox_bind_ready && bridge_bind_ready && kmu_out_if.ready;
    assign kmu_out_if.valid = admission_open && mailbox_bind_ready && bridge_bind_ready && kmu_in_if.valid;
    assign kmu_out_if.kind = kmu_in_if.kind;
    assign kmu_out_if.eop = kmu_in_if.eop;
    assign kmu_out_if.dest = kmu_in_if.dest;
    assign kmu_out_if.data = kmu_in_if.data;
    assign mailbox_bind_valid = admission_open && kmu_in_if.valid && kmu_out_if.ready && bridge_bind_ready;
    assign bridge_bind_valid = admission_open && kmu_in_if.valid && kmu_out_if.ready && mailbox_bind_ready;
    wire admission_fire = kmu_in_if.valid && kmu_in_if.ready;

    wire mailbox_owned = mailbox_lease_active && mailbox_lease_seq == seq_q;
    wire bridge_owned = bridge_lease_active && bridge_lease_epoch == seq_q && bridge_lease_phase == pending_phase_q;
    wire claim_valid, claim_ready, claim_fire;
    wire [TAG_WIDTH-1:0] claim_seq;
    wire claim_owned = state_q == S_RUN && admitted_q && mailbox_owned && bridge_owned
                    && !claimed_q && claim_seq == seq_q;
    assign claim_ready = !reset && claim_owned;
    assign claim_fire = claim_valid && claim_ready;

    // Use the real P59 typed result. Status is not inferred from client
    // publication, last bank writes, core exit, or the subsequent ACK.
    wire result_valid, result_ready, result_fire, result_transport;
    wire [TAG_WIDTH-1:0] result_seq;
    wire [7:0] result_status;
    wire [COUNT_WIDTH-1:0] bridge_result_bytes;
    wire [31:0] result_bytes = 32'(bridge_result_bytes);
    wire mailbox_result_ready;
    // The wrapper retains its own accepted raw records for the external
    // receipt. If those records contradict a claimed success, do not allow
    // the P53 result edge that would authorize the P59 wake.
    wire success_corroborated = result_transport && terminal_q && rsp_publish_status == 0
                              && rsp_fetch_valid && rsp_fetch_status == 0 && rsp_child_valid
                              && rsp_agg_cta_mask && rsp_agg_notified_mask && rsp_cta_valid
                              && rsp_cta_outcome == 0 && rsp_agg_outcome == 0 && rsp_agg_status == 0
                              && rsp_agg_codec_status == 0 && rsp_cta_bytes == job_q.expected_bytes
                              && rsp_agg_bytes == job_q.expected_bytes && result_bytes == 32'(job_q.expected_bytes);
    wire result_owned = state_q == S_RUN && mailbox_owned && bridge_owned && !result_paid_q
                     && result_seq == seq_q && result_status != NOT_POSTED && (!result_transport || terminal_q)
                     && (result_status != RC_OK || success_corroborated);
    assign result_ready = !reset && result_owned && mailbox_result_ready;
    assign result_fire = result_valid && result_ready;

    wire program_ack_valid, program_ack_ready, program_ack_fire;
    wire [TAG_WIDTH-1:0] program_ack_seq;
    wire [7:0] program_ack_status;
    wire [31:0] program_ack_bytes;
    wire ack_owned = state_q == S_RUN && mailbox_owned && bridge_owned && result_paid_q && !acked_q
                  && program_ack_seq == seq_q && program_ack_status == rsp_status && program_ack_bytes == rsp_bytes;
    assign program_ack_ready = !reset && ack_owned && program_ack_allow;
    assign program_ack_fire = program_ack_valid && program_ack_ready;

    wire drain_owned = state_q == S_RUN && mailbox_owned && bridge_owned && acked_q
                    && !drain_certified_q && owner_drain_seq == seq_q;
    assign owner_drain_ready = !reset && drain_owned;
    wire owner_drain_fire = owner_drain_valid && owner_drain_ready;
    wire mailbox_owner_drained = !reset && state_q == S_RUN && mailbox_owned
                              && acked_q && drain_certified_q;
    wire mailbox_retired = acked_q && drain_certified_q && mailbox_drain_sent_q && !mailbox_lease_active;
    assign lease_owner_drained = lease_active && mailbox_retired;

    // A transferred outward receipt may finally allow a successful bridge
    // to surrender its slot. The wrapper keeps its own lease until it sees
    // that real deassertion. In the failed case never drive this path.
    wire bridge_owner_drained = !reset && state_q == S_RECLAIM && mailbox_retired && !bridge_quarantined;

    VX_dxa_v2_rv64_cta_mailbox #(
        .BYTE_ADDR_WIDTH(BYTE_ADDR_WIDTH), .BUS_DATA_BYTES(BUS_DATA_BYTES),
        .BUS_TAG_BITS(BUS_TAG_BITS), .MMIO_BASE(MMIO_BASE)
    ) u_mailbox (
        .clk, .reset, .bind_valid(mailbox_bind_valid), .bind_ready(mailbox_bind_ready), .bind_seq(seq_q),
        .claim_valid, .claim_ready, .claim_seq, .result_valid(result_valid && result_owned),
        .result_ready(mailbox_result_ready), .result_seq, .result_status, .result_bytes,
        .ack_valid(program_ack_valid), .ack_ready(program_ack_ready), .ack_seq(program_ack_seq),
        .ack_status(program_ack_status), .ack_bytes(program_ack_bytes), .owner_drained(mailbox_owner_drained),
        .lease_active(mailbox_lease_active), .lease_seq(mailbox_lease_seq),
        .protocol_fault(mailbox_protocol_fault), .lsu_bus_if
    );

    wire publish_allow, publish_ready;
    wire publish_valid = !reset && state_q == S_RUN && mailbox_owned && bridge_owned
                      && claimed_q && !published_q && publish_allow;
    wire publish_fire = publish_valid && publish_ready;
    wire [0:0] service_cta_valid, service_cta_ready;
    wire [0:0][TAG_WIDTH-1:0] service_cta_tag;
    wire [0:0][1:0] service_cta_outcome;
    wire [0:0][COUNT_WIDTH-1:0] service_cta_bytes;
    wire service_rsp_valid, service_rsp_ready;
    wire [TAG_WIDTH-1:0] service_rsp_tag;
    wire [2:0] service_rsp_publish_status, service_rsp_fetch_status;
    wire [7:0] service_rsp_publish_committed_bytes;
    wire service_rsp_fetch_valid, service_rsp_fetch_corrected, service_rsp_child_valid;
    wire [1:0] service_rsp_fetch_meta_beats;
    wire [0:0] service_rsp_agg_cta_mask, service_rsp_agg_notified_mask;
    wire [1:0] service_rsp_agg_outcome;
    wire [3:0] service_rsp_agg_status;
    wire [2:0] service_rsp_agg_codec_status;
    wire [0:0][COUNT_WIDTH-1:0] service_rsp_agg_bytes;
    wire service_rsp_lease_protocol_fault;

    VX_dxa_v2_guarded_cta_txbar_bridge #(
        .TAG_WIDTH(TAG_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .BAR_SLOT(BAR_SLOT)
    ) u_bridge (
        .clk, .reset,
        .bind_valid(bridge_bind_valid), .bind_ready(bridge_bind_ready), .bind_epoch(seq_q),
        .bind_bar_addr(BAR_SLOT), .bind_wid(RESIDENT_WID), .bind_phase(pending_phase_q),
        .bind_expected_bytes(job_q.expected_bytes), .wctl_if, .shared_if, .txbar_if,
        .publish_allow, .publish_valid, .publish_fire, .publish_tag(seq_q),
        .cta_valid(service_cta_valid[0]), .cta_ready(service_cta_ready[0]), .cta_tag(service_cta_tag[0]),
        .cta_outcome(service_cta_outcome[0]), .cta_bytes(service_cta_bytes[0]),
        .terminal_valid(service_rsp_valid), .terminal_ready(service_rsp_ready), .terminal_tag(service_rsp_tag),
        .terminal_publish_status(service_rsp_publish_status),
        .terminal_publish_committed_bytes(service_rsp_publish_committed_bytes),
        .terminal_fetch_valid(service_rsp_fetch_valid), .terminal_fetch_status(service_rsp_fetch_status),
        .terminal_fetch_meta_beats(service_rsp_fetch_meta_beats),
        .terminal_fetch_corrected(service_rsp_fetch_corrected), .terminal_child_valid(service_rsp_child_valid),
        .terminal_agg_cta_mask(service_rsp_agg_cta_mask[0]),
        .terminal_agg_notified_mask(service_rsp_agg_notified_mask[0]), .terminal_agg_outcome(service_rsp_agg_outcome),
        .terminal_agg_status(service_rsp_agg_status), .terminal_agg_codec_status(service_rsp_agg_codec_status),
        .terminal_agg_bytes(service_rsp_agg_bytes[0]), .terminal_lease_protocol_fault(service_rsp_lease_protocol_fault),
        .result_valid, .result_ready, .result_epoch(result_seq), .result_status, .result_bytes(bridge_result_bytes),
        .result_transport_valid(result_transport), .txbar_allow, .owner_drained(bridge_owner_drained),
        .lease_active(bridge_lease_active), .lease_epoch(bridge_lease_epoch), .lease_phase(bridge_lease_phase),
        .expect_applied(barrier_expect_applied), .arrive_applied(barrier_arrive_applied),
        .wait_applied(barrier_wait_applied), .txbar_applied(barrier_txbar_applied),
        .quarantined(bridge_quarantined), .protocol_fault(barrier_protocol_fault)
    );

    VX_dxa_v2_guarded_descriptor_service #(
        .ADDR_WIDTH(ADDR_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .DIM_WIDTH(DIM_WIDTH),
        .NUM_CTA(1), .TAG_WIDTH(TAG_WIDTH), .GUARD_TAG_WIDTH(GUARD_TAG_WIDTH),
        .LMEM_ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS), .DE_HISTORY_BYTES(DE_HISTORY_BYTES),
        .PAYLOAD_READ_TAG(PAYLOAD_READ_TAG)
    ) u_service (
        .clk, .reset, .publish_valid, .publish_ready, .publish_tag(seq_q),
        .publish_desc_addr(job_q.desc_addr), .publish_desc_window_base(job_q.desc_window_base),
        .publish_desc_window_end(job_q.desc_window_end),
        .publish_payload_window_base(job_q.payload_window_base),
        .publish_payload_window_end(job_q.payload_window_end), .publish_lmem_base(job_q.lmem_base),
        .publish_lmem_window_base(job_q.lmem_window_base), .publish_lmem_window_end(job_q.lmem_window_end),
        .publish_rank(job_q.rank), .publish_elem_log2(job_q.elem_log2),
        .publish_source_base(job_q.source_base), .publish_shape(job_q.shape), .publish_extent(job_q.extent),
        .publish_origin(job_q.origin), .publish_strides(job_q.strides),
        .publish_expected_bytes(job_q.expected_bytes), .publish_oob_fill(job_q.oob_fill),
        .publish_swizzle(job_q.swizzle), .publish_im2col(job_q.im2col), .publish_batch(job_q.batch),
        .publish_step(job_q.step), .publish_dilation(job_q.dilation), .publish_pad(job_q.pad),
        .publish_decompress(job_q.decompress), .publish_codec(job_q.codec),
        .publish_input_bytes(job_q.input_bytes), .publish_cta_mask(1'b1), .publish_terminal_allow(1'b1),
        .aggregate_terminal_allow(1'b1), .publish_guard_req_valid(guard_req_valid[0]),
        .publish_guard_req_ready(guard_req_ready[0]), .publish_guard_req_op(guard_req_op[0]),
        .publish_guard_req_beat(guard_req_beat[0]), .publish_guard_req_tag(guard_req_tag[0]),
        .publish_guard_req_data(guard_req_data[0]), .publish_guard_req_strobe(guard_req_strobe[0]),
        .publish_guard_rsp_valid(guard_rsp_valid[0]), .publish_guard_rsp_ready(guard_rsp_ready[0]),
        .publish_guard_rsp_op(guard_rsp_op[0]), .publish_guard_rsp_tag(guard_rsp_tag[0]),
        .publish_guard_rsp_data(guard_rsp_data[0]), .publish_guard_rsp_corrected(guard_rsp_corrected[0]),
        .publish_guard_rsp_error(guard_rsp_error[0]), .fetch_guard_req_valid(guard_req_valid[1]),
        .fetch_guard_req_ready(guard_req_ready[1]), .fetch_guard_req_op(guard_req_op[1]),
        .fetch_guard_req_beat(guard_req_beat[1]), .fetch_guard_req_tag(guard_req_tag[1]),
        .fetch_guard_req_data(guard_req_data[1]), .fetch_guard_req_strobe(guard_req_strobe[1]),
        .fetch_guard_rsp_valid(guard_rsp_valid[1]), .fetch_guard_rsp_ready(guard_rsp_ready[1]),
        .fetch_guard_rsp_op(guard_rsp_op[1]), .fetch_guard_rsp_tag(guard_rsp_tag[1]),
        .fetch_guard_rsp_data(guard_rsp_data[1]), .fetch_guard_rsp_corrected(guard_rsp_corrected[1]),
        .fetch_guard_rsp_error(guard_rsp_error[1]), .payload_guard_req_valid(guard_req_valid[2]),
        .payload_guard_req_ready(guard_req_ready[2]), .payload_guard_req_op(guard_req_op[2]),
        .payload_guard_req_beat(guard_req_beat[2]), .payload_guard_req_tag(guard_req_tag[2]),
        .payload_guard_req_data(guard_req_data[2]), .payload_guard_req_strobe(guard_req_strobe[2]),
        .payload_guard_rsp_valid(guard_rsp_valid[2]), .payload_guard_rsp_ready(guard_rsp_ready[2]),
        .payload_guard_rsp_op(guard_rsp_op[2]), .payload_guard_rsp_tag(guard_rsp_tag[2]),
        .payload_guard_rsp_data(guard_rsp_data[2]), .payload_guard_rsp_corrected(guard_rsp_corrected[2]),
        .payload_guard_rsp_error(guard_rsp_error[2]), .dma_bus_if, .cta_valid(service_cta_valid),
        .cta_ready(service_cta_ready), .cta_tag(service_cta_tag), .cta_outcome(service_cta_outcome),
        .cta_bytes(service_cta_bytes), .rsp_valid(service_rsp_valid), .rsp_ready(service_rsp_ready),
        .rsp_tag(service_rsp_tag), .rsp_publish_status(service_rsp_publish_status),
        .rsp_publish_committed_bytes(service_rsp_publish_committed_bytes),
        .rsp_fetch_valid(service_rsp_fetch_valid), .rsp_fetch_status(service_rsp_fetch_status),
        .rsp_fetch_meta_beats(service_rsp_fetch_meta_beats),
        .rsp_fetch_corrected(service_rsp_fetch_corrected), .rsp_child_valid(service_rsp_child_valid),
        .rsp_agg_cta_mask(service_rsp_agg_cta_mask), .rsp_agg_notified_mask(service_rsp_agg_notified_mask),
        .rsp_agg_outcome(service_rsp_agg_outcome), .rsp_agg_status(service_rsp_agg_status),
        .rsp_agg_codec_status(service_rsp_agg_codec_status), .rsp_agg_bytes(service_rsp_agg_bytes),
        .rsp_lease_protocol_fault(service_rsp_lease_protocol_fault), .lease_valid(service_lease_valid),
        .lease_tag(service_lease_tag), `UNUSED_PIN (lease_desc_addr), `UNUSED_PIN (lease_payload_window_base),
        `UNUSED_PIN (lease_payload_window_end), `UNUSED_PIN (lease_lmem_base),
        `UNUSED_PIN (lease_lmem_window_base), `UNUSED_PIN (lease_lmem_window_end),
        `UNUSED_PIN (lease_cta_mask), .lease_child_admitted(service_child_admitted),
        .lease_protocol_fault(service_lease_protocol_fault), .publish_protocol_fault, .fetch_protocol_fault,
        .payload_guard_protocol_fault, .receiver_protocol_fault, .dispatch_protocol_fault,
        .payload_hbm_corrected_pulse
    );

    wire service_owned = state_q == S_RUN && published_q && service_lease_valid && service_lease_tag == seq_q;
    wire service_cta_fire = service_cta_valid[0] && service_cta_ready[0];
    wire service_rsp_fire = service_rsp_valid && service_rsp_ready;
    wire take_event = service_cta_fire && service_owned && service_child_admitted
                   && service_cta_tag[0] == seq_q && !rsp_cta_valid && !terminal_q;
    wire take_terminal = service_rsp_fire && service_owned && service_rsp_tag == seq_q && !terminal_q;

    // This conservatively requires a successful program to have taken its
    // matching WAIT as well as the actual completed TXBAR. The failure path
    // does not wait for a barrier event that must not exist.
    wire success_complete = result_paid_q && rsp_status == RC_OK && rsp_transport_valid && terminal_q
                         && barrier_wait_applied && barrier_txbar_applied && !bridge_quarantined;
    wire failure_complete = result_paid_q && rsp_status != RC_OK
                         && bridge_quarantined && !barrier_txbar_applied;
    wire host_complete = mailbox_retired && bridge_owned && !service_lease_valid
                      && (success_complete || failure_complete);

    wire bad_bind = bind_valid && state_q == S_IDLE && (!bind_context_ok || !PRIVATE_PORT_CONFIGURED);
    wire bad_admission = kmu_in_if.valid && state_q == S_ADMIT && !packet_ok;
    wire bad_drain = owner_drain_valid && (!lease_active || owner_drain_seq != seq_q);
    wire local_fault = bad_bind || bad_admission || bad_drain || (claim_valid && !claim_owned)
                    || (result_valid && !result_owned) || (program_ack_valid && !ack_owned)
                    || (service_cta_fire && !take_event) || (service_rsp_fire && !take_terminal);

    // Raw transport provenance and the typed program result originate on
    // different accepted edges. Keep both through the held external receipt.
    always_ff @(posedge clk) begin
        if (reset || bind_fire) begin
            {rsp_status, rsp_bytes, rsp_transport_valid, rsp_publish_status,
             rsp_publish_committed_bytes, rsp_fetch_valid, rsp_fetch_status,
             rsp_fetch_meta_beats, rsp_fetch_corrected, rsp_child_valid,
             rsp_agg_cta_mask, rsp_agg_notified_mask, rsp_agg_outcome, rsp_agg_status,
             rsp_agg_codec_status, rsp_agg_bytes, rsp_lease_protocol_fault,
             rsp_cta_valid, rsp_cta_outcome, rsp_cta_bytes} <= '0;
        end else begin
            if (take_event) begin
                rsp_cta_valid <= 1'b1;
                rsp_cta_outcome <= service_cta_outcome[0];
                rsp_cta_bytes <= service_cta_bytes[0];
            end
            if (take_terminal) begin
                rsp_publish_status <= service_rsp_publish_status;
                rsp_publish_committed_bytes <= service_rsp_publish_committed_bytes;
                rsp_fetch_valid <= service_rsp_fetch_valid;
                rsp_fetch_status <= service_rsp_fetch_status;
                rsp_fetch_meta_beats <= service_rsp_fetch_meta_beats;
                rsp_fetch_corrected <= service_rsp_fetch_corrected;
                rsp_child_valid <= service_rsp_child_valid;
                rsp_agg_cta_mask <= service_rsp_agg_cta_mask[0];
                rsp_agg_notified_mask <= service_rsp_agg_notified_mask[0];
                rsp_agg_outcome <= service_rsp_agg_outcome;
                rsp_agg_status <= service_rsp_agg_status;
                rsp_agg_codec_status <= service_rsp_agg_codec_status;
                rsp_agg_bytes <= service_rsp_agg_bytes[0];
                rsp_lease_protocol_fault <= service_rsp_lease_protocol_fault;
            end
            if (result_fire) begin
                rsp_status <= result_status;
                rsp_bytes <= result_bytes;
                rsp_transport_valid <= result_transport;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset || bind_fire) begin
            admitted_q <= 1'b0;
            claimed_q <= 1'b0;
            published_q <= 1'b0;
            terminal_q <= 1'b0;
            result_paid_q <= 1'b0;
            acked_q <= 1'b0;
            drain_certified_q <= 1'b0;
            mailbox_drain_sent_q <= 1'b0;
        end else begin
            admitted_q <= admitted_q || admission_fire;
            claimed_q <= claimed_q || claim_fire;
            published_q <= published_q || publish_fire;
            terminal_q <= terminal_q || take_terminal;
            result_paid_q <= result_paid_q || result_fire;
            acked_q <= acked_q || program_ack_fire;
            drain_certified_q <= drain_certified_q || owner_drain_fire;
            mailbox_drain_sent_q <= mailbox_drain_sent_q || mailbox_owner_drained;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            job_q <= '0;
            seq_q <= '0;
            startup_pc_q <= '0;
            startup_entry_q <= '0;
            pending_phase_q <= 1'b0;
            next_phase_q <= 1'b0;
            provider_protocol_fault <= 1'b0;
        end else begin
            if (local_fault)
                provider_protocol_fault <= 1'b1;
            case (state_q)
                S_IDLE: if (bind_fire) begin
                    job_q <= '{
                        desc_addr: bind_desc_addr, desc_window_base: bind_desc_window_base,
                        desc_window_end: bind_desc_window_end,
                        payload_window_base: bind_payload_window_base,
                        payload_window_end: bind_payload_window_end, lmem_base: bind_lmem_base,
                        lmem_window_base: bind_lmem_window_base, lmem_window_end: bind_lmem_window_end,
                        rank: bind_rank, elem_log2: bind_elem_log2, source_base: bind_source_base,
                        shape: bind_shape, extent: bind_extent, origin: bind_origin,
                        strides: bind_strides, expected_bytes: bind_expected_bytes,
                        oob_fill: bind_oob_fill, swizzle: bind_swizzle, im2col: bind_im2col,
                        batch: bind_batch, step: bind_step, dilation: bind_dilation, pad: bind_pad,
                        decompress: bind_decompress, codec: bind_codec, input_bytes: bind_input_bytes
                    };
                    seq_q <= bind_seq;
                    startup_pc_q <= bind_pc;
                    startup_entry_q <= bind_entry;
                    pending_phase_q <= bind_phase;
                    state_q <= S_ADMIT;
                end
                S_ADMIT: if (admission_fire)
                    state_q <= S_RUN;
                S_RUN: if (host_complete)
                    state_q <= S_HELD;
                S_HELD: if (rsp_fire)
                    state_q <= (rsp_status == RC_OK) ? S_RECLAIM : S_FAILED;
                S_RECLAIM: if (!bridge_lease_active) begin
                    next_phase_q <= !pending_phase_q;
                    state_q <= S_IDLE;
                end
                S_FAILED, S_BROKEN: begin end
                default: begin
                    provider_protocol_fault <= 1'b1;
                    state_q <= S_BROKEN;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        admission_fire == (kmu_out_if.valid && kmu_out_if.ready)
        && admission_fire == (mailbox_bind_valid && mailbox_bind_ready)
        && admission_fire == (bridge_bind_valid && bridge_bind_ready));
    assert property (@(posedge clk) disable iff (reset)
        kmu_out_if.valid && !kmu_out_if.ready |=> kmu_out_if.valid
        && $stable({kmu_out_if.kind, kmu_out_if.eop, kmu_out_if.dest, kmu_out_if.data}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(lease_admitted) |-> $past(admission_fire));
    assert property (@(posedge clk) disable iff (reset)
        $rose(lease_claimed) |-> $past(claim_fire));
    assert property (@(posedge clk) disable iff (reset)
        publish_valid |-> lease_admitted && lease_claimed && barrier_expect_applied);
    assert property (@(posedge clk) disable iff (reset)
        publish_valid && !publish_ready |=> publish_valid && $stable({seq_q, job_q}));
    assert property (@(posedge clk) disable iff (reset)
        result_fire && result_status == RC_OK |-> result_transport && terminal_q && barrier_arrive_applied);
    assert property (@(posedge clk) disable iff (reset)
        owner_drain_fire |-> lease_program_acked && mailbox_lease_active && owner_drain_seq == lease_seq);
    assert property (@(posedge clk) disable iff (reset)
        $rose(lease_owner_drained) |-> lease_program_acked && !mailbox_lease_active);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> lease_active && lease_admitted && lease_claimed && lease_owner_drained
        && bridge_lease_active && !bind_ready && !mailbox_lease_active);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status == RC_OK |-> barrier_wait_applied && barrier_txbar_applied && !quarantined);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status != RC_OK |-> quarantined && !barrier_txbar_applied && !txbar_if.valid);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable({
            rsp_seq, rsp_status, rsp_bytes, rsp_transport_valid, rsp_publish_status,
            rsp_publish_committed_bytes, rsp_fetch_valid, rsp_fetch_status, rsp_fetch_meta_beats,
            rsp_fetch_corrected, rsp_child_valid, rsp_agg_cta_mask, rsp_agg_notified_mask,
            rsp_agg_outcome, rsp_agg_status, rsp_agg_codec_status, rsp_agg_bytes,
            rsp_lease_protocol_fault, rsp_cta_valid, rsp_cta_outcome, rsp_cta_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(state_q == S_RECLAIM) |-> $past(rsp_fire && rsp_status == RC_OK));
    assert property (@(posedge clk) disable iff (reset)
        $fell(lease_active) |-> $past(state_q == S_RECLAIM && !bridge_lease_active));
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_FAILED |=> state_q == S_FAILED && quarantined && !rsp_valid && !bind_ready);
`endif
endmodule
