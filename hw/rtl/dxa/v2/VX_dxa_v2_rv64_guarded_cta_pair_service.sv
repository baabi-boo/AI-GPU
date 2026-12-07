// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Two exclusive, physically routed resident RV64 endpoints and one P41 job.
// The trusted caller supplies a single immutable descriptor/grant and an
// independent expected startup sequence per core. Each core owns its private
// uncached LSU aperture, world and full physical LMEM allocation. Its actual
// one-CTA stock KMU packet and its P53 bind transfer on the very same edge.
// Service slots 0 and 2 correspond to members 0 and 1; slot 1 is not granted.
// A physical port, not the ignored COMPUTE destination hint, identifies a core.
//
// No host submission, single group result, early core exit, or first program
// ACK releases a grant. Both authenticated mailbox settlements and both real
// trusted drain indications must reach retirement, and the outer result must
// then transfer. This unit is not a stock global CTA mapper or HBM coherency
// agent. It does not allocate, cancel, replay-protect or roll back a job.
// Both member sequences and the group tag must be fresh within the caller's
// retained namespace. Transport is reset together; no timeout frees an owner.
module VX_dxa_v2_rv64_guarded_cta_pair_service import VX_gpu_pkg::*; #(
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
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    input  wire                                    clk,
    input  wire                                    reset,

    input  wire                                    bind_valid,
    output wire                                    bind_ready,
    input  wire [31:0]                             bind_tag,
    input  wire [1:0][31:0]                        bind_seq,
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

    // Each held drain covers all old instruction, LSU, local DMA and
    // return traffic for that physically private owner. Permissions can
    // backpressure event reporting and each program's own posted ACK.
    input  wire [1:0]                              owner_drained,
    input  wire [1:0]                              program_ack_allow,
    input  wire [1:0]                              cta_event_allow,
    VX_kmu_bus_if.slave                            kmu_in_if [2],
    VX_kmu_bus_if.master                           kmu_out_if [2],
    VX_mem_bus_if.slave                            lsu_bus_if [2],
    VX_mem_bus_if.master                           dma_bus_if [3],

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
    output wire [1:0][31:0]                        lease_member_seq,
    output wire [1:0]                              lease_admitted,
    output wire [1:0]                              lease_claimed,
    output wire [1:0]                              lease_program_acked,
    output wire [1:0]                              lease_drained,

    output wire                                    rsp_valid,
    input  wire                                    rsp_ready,
    output wire [31:0]                             rsp_seq,
    output logic [7:0]                             rsp_status,
    output logic [1:0][31:0]                        rsp_bytes,
    output logic [2:0]                             rsp_publish_status,
    output logic [7:0]                             rsp_publish_committed_bytes,
    output logic                                   rsp_fetch_valid,
    output logic [2:0]                             rsp_fetch_status,
    output logic [1:0]                             rsp_fetch_meta_beats,
    output logic                                   rsp_fetch_corrected,
    output logic                                   rsp_child_valid,
    output logic [2:0]                              rsp_agg_cta_mask,
    output logic [2:0]                              rsp_agg_notified_mask,
    output logic [1:0]                             rsp_agg_outcome,
    output logic [3:0]                             rsp_agg_status,
    output logic [2:0]                             rsp_agg_codec_status,
    output logic [2:0][COUNT_WIDTH-1:0]             rsp_agg_bytes,
    output logic                                   rsp_lease_protocol_fault,
    output logic [2:0]                              rsp_cta_valid,
    output logic [2:0][1:0]                         rsp_cta_outcome,
    output logic [2:0][COUNT_WIDTH-1:0]             rsp_cta_bytes,

    output wire [1:0]                              mailbox_protocol_fault,
    output logic                                   provider_protocol_fault,
    output wire                                    service_lease_protocol_fault,
    output wire                                    publish_protocol_fault,
    output wire                                    fetch_protocol_fault,
    output wire                                    payload_guard_protocol_fault,
    output wire                                    receiver_protocol_fault,
    output wire                                    dispatch_protocol_fault,
    output wire                                    payload_hbm_corrected_pulse
);

    localparam integer TAG_WIDTH = 32;
    localparam [7:0] RC_OK = 8'd0, RC_PUBLISH_BASE = 8'h10, RC_PROTOCOL = 8'h20;
    localparam [1:0] CTA_OK = 2'd0, CTA_PREFLIGHT = 2'd1,
                     CTA_TRANSFER = 2'd2, CTA_PROTOCOL = 2'd3;
    localparam [3:0] BAD_DESC = 4'd1, FIRST_TRANSFER_ERROR = 4'd2, LAST_TRANSFER_ERROR = 4'd6;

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

    localparam logic [2:0] SELECTED = 3'b101;

    if (`VX_CFG_XLEN != 64 || `VX_CFG_MEM_ADDR_WIDTH < 32
        || LMEM_ADDR_WIDTH != `VX_CFG_LMEM_LOG_SIZE
        || LMEM_ENDPOINT_ROWS < 2 || LMEM_ENDPOINT_ROWS > `VX_CFG_LMEM_SIZE / 32) begin : g_bad_geometry
        initial $fatal(1, "RV64 pair service requires two equally sized private stock LMEM endpoints");
    end

    typedef enum logic [2:0] {
        S_IDLE, S_ADMIT, S_PUBLISH, S_SERVICE, S_RETIRE, S_HELD, S_QUARANTINE
    } state_t;
    state_t state_q;
    submission_t job_q;
    logic [31:0] group_q;
    logic [1:0][31:0] member_seq_q;
    logic [1:0] admitted_q, claimed_q, posted_q, acked_q, drain_sent_q, drained_q;
    logic attempt_fault_q;

    wire bind_identity_ok = bind_tag != 0 && bind_seq[0] != 0 && bind_seq[1] != 0
                         && bind_seq[0] != bind_seq[1];
    assign bind_ready = !reset && state_q == S_IDLE && bind_identity_ok;
    wire bind_fire = bind_valid && bind_ready;
    assign lease_active = !reset && state_q != S_IDLE;
    assign lease_seq = lease_active ? group_q : '0;
    assign lease_member_seq = lease_active ? member_seq_q : '0;
    assign lease_admitted = lease_active ? admitted_q : '0;
    assign lease_claimed = lease_active ? claimed_q : '0;
    assign lease_program_acked = lease_active ? acked_q : '0;
    assign lease_drained = lease_active ? drained_q : '0;
    assign rsp_valid = !reset && state_q == S_HELD;
    assign rsp_seq = lease_seq;
    wire rsp_fire = rsp_valid && rsp_ready;

    wire [1:0] mailbox_bind_ready, mailbox_bind_valid, admission_fire;
    wire [1:0] mailbox_claim_valid, mailbox_claim_ready, claim_fire;
    wire [1:0][31:0] mailbox_claim_seq;
    wire [1:0] mailbox_result_valid, mailbox_result_ready, mailbox_result_fire;
    wire [1:0][31:0] mailbox_result_seq, mailbox_result_bytes;
    wire [1:0][7:0] mailbox_result_status;
    wire [1:0] program_ack_valid, program_ack_ready, program_ack_fire;
    wire [1:0][31:0] program_ack_seq, program_ack_bytes;
    wire [1:0][7:0] program_ack_status;
    wire [1:0] mailbox_lease_active, mailbox_owner_drained, drain_finished;
    wire [1:0][31:0] mailbox_lease_seq;
    wire [1:0] owner_fault;

    for (genvar i = 0; i < 2; ++i) begin : g_owner
        wire kmu_req_t packet = kmu_req_t'(kmu_in_if[i].data);
        `UNUSED_VAR (packet)
        wire awaiting = !reset && state_q == S_ADMIT && !admitted_q[i];
        // This is an exclusive one-thread, one-CTA program, not an arbitrary
        // cluster or fragment distribution. Each admitted packet reserves its
        // physically private full LMEM, including any descriptor subwindow.
        wire packet_ok = kmu_in_if[i].kind == KMU_KIND_COMPUTE && kmu_in_if[i].eop
                      && packet.kind == KMU_KIND_COMPUTE
                      && packet.param == `VX_CFG_MEM_ADDR_WIDTH'(member_seq_q[i])
                      && packet.aligned_lmem_size == (`VX_CFG_LMEM_LOG_SIZE+1)'(`VX_CFG_LMEM_SIZE)
                      && packet.args.compute.grid_dim == {3{32'd1}}
                      && packet.args.compute.block_idx == '0
                      && packet.args.compute.block_dim == {3{(CTA_TID_WIDTH+1)'(1)}}
                      && packet.args.compute.block_size == (CTA_TID_WIDTH+1)'(1)
                      && packet.args.compute.cluster_size == (NW_WIDTH+1)'(1)
                      && packet.args.compute.is_first_of_cluster;

        // Fork only on a genuine simultaneous transfer. The mailbox reserves
        // the exact identity used by the scheduler (not a group tag). Its idle
        // ready depends on the stored sequence, not on the incoming valid.
        wire admissible = awaiting && packet_ok;
        assign kmu_in_if[i].ready = admissible && mailbox_bind_ready[i] && kmu_out_if[i].ready;
        assign kmu_out_if[i].valid = admissible && mailbox_bind_ready[i] && kmu_in_if[i].valid;
        assign kmu_out_if[i].kind = kmu_in_if[i].kind;
        assign kmu_out_if[i].eop = kmu_in_if[i].eop;
        assign kmu_out_if[i].dest = kmu_in_if[i].dest;
        assign kmu_out_if[i].data = kmu_in_if[i].data;
        assign mailbox_bind_valid[i] = admissible && kmu_in_if[i].valid && kmu_out_if[i].ready;
        assign admission_fire[i] = kmu_in_if[i].valid && kmu_in_if[i].ready;

        wire owned = admitted_q[i] && mailbox_lease_active[i]
                  && mailbox_lease_seq[i] == member_seq_q[i];
        // An early member can claim while its peer is still waiting for a
        // physical core. This acceptance books only that member's claim.
        wire claim_owned = state_q == S_ADMIT && owned && !claimed_q[i]
                        && mailbox_claim_seq[i] == member_seq_q[i];
        assign mailbox_claim_ready[i] = !reset && claim_owned;
        assign claim_fire[i] = mailbox_claim_valid[i] && mailbox_claim_ready[i];

        // Each mailbox pays once from registered P41 evidence. Its receipt is
        // tied to a member identity rather than submitting the group ID to both.
        assign mailbox_result_valid[i] = !reset && state_q == S_RETIRE && owned && !posted_q[i];
        assign mailbox_result_seq[i] = member_seq_q[i];
        assign mailbox_result_status[i] = rsp_status;
        assign mailbox_result_bytes[i] = rsp_bytes[i];
        assign mailbox_result_fire[i] = mailbox_result_valid[i] && mailbox_result_ready[i];
        wire ack_owned = state_q == S_RETIRE && owned && posted_q[i] && !acked_q[i]
                      && program_ack_seq[i] == member_seq_q[i]
                      && program_ack_status[i] == rsp_status && program_ack_bytes[i] == rsp_bytes[i];
        assign program_ack_ready[i] = !reset && ack_owned && program_ack_allow[i];
        assign program_ack_fire[i] = program_ack_valid[i] && program_ack_ready[i];

        // The actual P53 lease falls only after the matched program ACK and
        // a safe drain with no pending read/bus transfer. Observing the trusted
        // input in isolation is not release evidence. One core may disappear
        // from its private P53 long before the group grant is released.
        assign mailbox_owner_drained[i] = !reset && state_q == S_RETIRE && owned
                                       && acked_q[i] && owner_drained[i];
        assign drain_finished[i] = state_q == S_RETIRE && acked_q[i]
                                && drain_sent_q[i] && !mailbox_lease_active[i];

        assign owner_fault[i] = (awaiting && kmu_in_if[i].valid && !packet_ok)
                             || (mailbox_claim_valid[i] && !claim_owned)
                             || (program_ack_valid[i] && !ack_owned);

        VX_dxa_v2_rv64_cta_mailbox #(
            .BYTE_ADDR_WIDTH(BYTE_ADDR_WIDTH), .BUS_DATA_BYTES(BUS_DATA_BYTES),
            .BUS_TAG_BITS(BUS_TAG_BITS), .MMIO_BASE(MMIO_BASE)
        ) u_mailbox (
            .clk, .reset, .bind_valid(mailbox_bind_valid[i]), .bind_ready(mailbox_bind_ready[i]),
            .bind_seq(member_seq_q[i]), .claim_valid(mailbox_claim_valid[i]),
            .claim_ready(mailbox_claim_ready[i]), .claim_seq(mailbox_claim_seq[i]),
            .result_valid(mailbox_result_valid[i]), .result_ready(mailbox_result_ready[i]),
            .result_seq(mailbox_result_seq[i]), .result_status(mailbox_result_status[i]),
            .result_bytes(mailbox_result_bytes[i]), .ack_valid(program_ack_valid[i]),
            .ack_ready(program_ack_ready[i]), .ack_seq(program_ack_seq[i]),
            .ack_status(program_ack_status[i]), .ack_bytes(program_ack_bytes[i]),
            .owner_drained(mailbox_owner_drained[i]), .lease_active(mailbox_lease_active[i]),
            .lease_seq(mailbox_lease_seq[i]), .protocol_fault(mailbox_protocol_fault[i]),
            .lsu_bus_if(lsu_bus_if[i])
        );

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            admission_fire[i] == (kmu_out_if[i].valid && kmu_out_if[i].ready)
            && admission_fire[i] == (mailbox_bind_valid[i] && mailbox_bind_ready[i]));
        assert property (@(posedge clk) disable iff (reset)
            admission_fire[i] |-> awaiting && packet_ok && !admitted_q[i]);
        assert property (@(posedge clk) disable iff (reset)
            kmu_out_if[i].valid && !kmu_out_if[i].ready |=> kmu_out_if[i].valid
            && $stable({kmu_out_if[i].kind, kmu_out_if[i].eop, kmu_out_if[i].dest, kmu_out_if[i].data}));
        assert property (@(posedge clk) disable iff (reset)
            mailbox_result_valid[i] && !mailbox_result_ready[i] |=> mailbox_result_valid[i]
            && $stable({mailbox_result_seq[i], mailbox_result_status[i], mailbox_result_bytes[i]}));
        assert property (@(posedge clk) disable iff (reset)
            $rose(lease_claimed[i]) |-> $past(claim_fire[i]));
        assert property (@(posedge clk) disable iff (reset)
            $rose(lease_program_acked[i]) |-> $past(program_ack_fire[i]));
        assert property (@(posedge clk) disable iff (reset)
            $rose(lease_drained[i]) |-> $past(drain_finished[i]));
`endif
    end

    wire publish_ready;
    wire publish_valid = !reset && state_q == S_PUBLISH;
    wire publish_fire = publish_valid && publish_ready;
    wire [2:0] service_cta_valid, service_cta_ready;
    wire [2:0][TAG_WIDTH-1:0] service_cta_tag;
    wire [2:0][1:0] service_cta_outcome;
    wire [2:0][COUNT_WIDTH-1:0] service_cta_bytes;
    wire service_rsp_valid, service_rsp_ready;
    wire [TAG_WIDTH-1:0] service_rsp_tag, service_lease_tag;
    wire [2:0] service_rsp_publish_status, service_rsp_fetch_status;
    wire [7:0] service_rsp_publish_committed_bytes;
    wire service_rsp_fetch_valid, service_rsp_fetch_corrected, service_rsp_child_valid;
    wire [1:0] service_rsp_fetch_meta_beats;
    wire [2:0] service_rsp_agg_cta_mask, service_rsp_agg_notified_mask, service_rsp_agg_codec_status;
    wire [1:0] service_rsp_agg_outcome;
    wire [3:0] service_rsp_agg_status;
    wire [2:0][COUNT_WIDTH-1:0] service_rsp_agg_bytes;
    wire service_rsp_lease_protocol_fault, service_lease_valid, service_child_admitted;

    wire service_owned = state_q == S_SERVICE && service_lease_valid && service_lease_tag == group_q;
    wire service_rsp_owned = service_owned && service_rsp_tag == group_q;
    assign service_rsp_ready = !reset && service_rsp_owned;
    wire service_rsp_fire = service_rsp_valid && service_rsp_ready;

    // Pay actual child events independently so the dispatcher's pending mask
    // can empty. Waiting for the aggregate or a program ACK here deadlocks.
    wire [2:0] cta_owned, cta_fire;
    for (genvar s = 0; s < 3; ++s) begin : g_event
        assign cta_owned[s] = service_owned && service_child_admitted && SELECTED[s]
                           && !rsp_cta_valid[s] && service_cta_tag[s] == group_q;
        if (s == 1) begin : g_unselected
            assign service_cta_ready[s] = 1'b0;
        end else begin : g_selected
            assign service_cta_ready[s] = !reset && cta_owned[s] && cta_event_allow[s/2];
        end
        assign cta_fire[s] = service_cta_valid[s] && service_cta_ready[s];
        always_ff @(posedge clk) begin
            if (reset || bind_fire) begin
                rsp_cta_valid[s] <= 1'b0;
                rsp_cta_outcome[s] <= '0;
                rsp_cta_bytes[s] <= '0;
            end else if (cta_fire[s]) begin
                rsp_cta_valid[s] <= 1'b1;
                rsp_cta_outcome[s] <= service_cta_outcome[s];
                rsp_cta_bytes[s] <= service_cta_bytes[s];
            end
        end
    end

    wire meta_paid = service_rsp_publish_committed_bytes == 8'd128 && service_rsp_fetch_valid
                  && service_rsp_fetch_status == 3'd0 && service_rsp_fetch_meta_beats == 2'd2;
    wire empty_fetch = !service_rsp_fetch_valid && service_rsp_fetch_status == 0
                    && service_rsp_fetch_meta_beats == 0 && !service_rsp_fetch_corrected;
    wire failed_fetch = service_rsp_fetch_valid && !service_rsp_fetch_corrected
                     && ((service_rsp_fetch_status == 1 && service_rsp_fetch_meta_beats == 0)
                      || ((service_rsp_fetch_status == 2 || service_rsp_fetch_status == 5)
                           && service_rsp_fetch_meta_beats <= 1)
                      || ((service_rsp_fetch_status == 3 || service_rsp_fetch_status == 4)
                           && service_rsp_fetch_meta_beats == 2));
    wire no_events = service_rsp_agg_notified_mask == 0 && rsp_cta_valid == 0;
    wire exact_events = service_rsp_agg_notified_mask == SELECTED && rsp_cta_valid == SELECTED
                     && rsp_cta_outcome[0] == service_rsp_agg_outcome
                     && rsp_cta_outcome[2] == service_rsp_agg_outcome
                     && rsp_cta_bytes == service_rsp_agg_bytes;
    wire child_present = service_child_admitted && service_rsp_child_valid
                      && service_rsp_agg_cta_mask == SELECTED;
    wire absent_child = !service_child_admitted && !service_rsp_child_valid && no_events
                     && {service_rsp_agg_cta_mask, service_rsp_agg_outcome,
                         service_rsp_agg_status, service_rsp_agg_codec_status, service_rsp_agg_bytes} == '0;
    wire bounded_counts = service_rsp_agg_bytes[1] == 0
                       && service_rsp_agg_bytes[0] <= job_q.expected_bytes
                       && service_rsp_agg_bytes[2] <= job_q.expected_bytes;
    wire cta_success = child_present && exact_events && service_rsp_agg_outcome == CTA_OK
                    && service_rsp_agg_status == 0 && service_rsp_agg_codec_status == 0
                    && job_q.expected_bytes != 0 && service_rsp_agg_bytes[0] == job_q.expected_bytes
                    && service_rsp_agg_bytes[2] == job_q.expected_bytes && bounded_counts;
    wire cta_preflight = child_present && no_events && service_rsp_agg_outcome == CTA_PREFLIGHT
                      && service_rsp_agg_status == BAD_DESC && service_rsp_agg_codec_status == 0
                      && service_rsp_agg_bytes == 0;
    wire cta_transfer = child_present && exact_events && service_rsp_agg_outcome == CTA_TRANSFER
                     && service_rsp_agg_status >= FIRST_TRANSFER_ERROR
                     && service_rsp_agg_status <= LAST_TRANSFER_ERROR && bounded_counts;
    wire cta_protocol = child_present && (no_events || exact_events)
                     && service_rsp_agg_outcome == CTA_PROTOCOL && service_rsp_agg_bytes == 0;

    // A pre-publication denial, a write error, a fetch rejection and an
    // admitted child's preflight failure are different typed outcomes.
    // A poisoned publisher may still have an actually admitted child: the
    // true aggregate is still owed and any real prefix remains diagnostic.
    wire prefetch_prefix = service_rsp_publish_committed_bytes == 0
                        || service_rsp_publish_committed_bytes == 8'd64;
    wire late_reject = service_rsp_publish_committed_bytes == 8'd128 && failed_fetch && absent_child;
    logic publish_shape;
    always_comb begin
        case (service_rsp_publish_status)
            3'd0: publish_shape = meta_paid && child_present;
            3'd1, 3'd2: publish_shape = empty_fetch && absent_child && service_rsp_publish_committed_bytes == 0;
            3'd3: publish_shape = empty_fetch && absent_child && prefetch_prefix;
            3'd4: publish_shape = late_reject;
            3'd5: publish_shape = (empty_fetch && absent_child && prefetch_prefix)
                               || late_reject || (meta_paid && child_present);
            default: publish_shape = 1'b0;
        endcase
    end
    wire receipt_shape = publish_shape
                      && (absent_child || cta_success || cta_preflight || cta_transfer || cta_protocol);
    wire group_fault_now = (|(service_cta_valid & ~cta_owned)) || (service_rsp_valid && !service_rsp_owned);
    wire local_fault_now = (|owner_fault) || group_fault_now || (service_rsp_fire && !receipt_shape);
    wire [7:0] checked_status = (attempt_fault_q || local_fault_now || service_rsp_lease_protocol_fault
                                   || !receipt_shape) ? RC_PROTOCOL
                               : (service_rsp_publish_status != 0)
                                  ? (RC_PUBLISH_BASE | 8'(service_rsp_publish_status))
                               : cta_success ? RC_OK
                               : (cta_preflight || cta_transfer) ? 8'(service_rsp_agg_status) : RC_PROTOCOL;
    // Only event-and-aggregate corroborated, bounded bytes may be credited.
    // Keep the raw three-slot aggregate separately for diagnostics.
    wire credit_prefix = receipt_shape && (cta_success || cta_transfer);
    VX_dxa_v2_guarded_descriptor_service #(
        .ADDR_WIDTH(ADDR_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .DIM_WIDTH(DIM_WIDTH),
        .NUM_CTA(3), .TAG_WIDTH(TAG_WIDTH), .GUARD_TAG_WIDTH(GUARD_TAG_WIDTH),
        .LMEM_ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS), .DE_HISTORY_BYTES(DE_HISTORY_BYTES),
        .PAYLOAD_READ_TAG(PAYLOAD_READ_TAG)
    ) u_service (
        .clk, .reset, .publish_valid, .publish_ready, .publish_tag(group_q),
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
        .publish_input_bytes(job_q.input_bytes), .publish_cta_mask(SELECTED), .publish_terminal_allow(1'b1),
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

    // P41 is free after the raw terminal transfers into these registers.
    // The group stays booked while the two software endpoints settle in
    // either order. Never infer either program's receipt from a group pulse.
    always_ff @(posedge clk) begin
        if (reset || bind_fire) begin
            {rsp_status, rsp_bytes, rsp_publish_status, rsp_publish_committed_bytes,
             rsp_fetch_valid, rsp_fetch_status, rsp_fetch_meta_beats, rsp_fetch_corrected,
             rsp_child_valid, rsp_agg_cta_mask, rsp_agg_notified_mask, rsp_agg_outcome,
             rsp_agg_status, rsp_agg_codec_status, rsp_agg_bytes, rsp_lease_protocol_fault} <= '0;
        end else if (service_rsp_fire) begin
            rsp_status <= checked_status;
            rsp_bytes[0] <= credit_prefix ? 32'(service_rsp_agg_bytes[0]) : 32'd0;
            rsp_bytes[1] <= credit_prefix ? 32'(service_rsp_agg_bytes[2]) : 32'd0;
            rsp_publish_status <= service_rsp_publish_status;
            rsp_publish_committed_bytes <= service_rsp_publish_committed_bytes;
            rsp_fetch_valid <= service_rsp_fetch_valid;
            rsp_fetch_status <= service_rsp_fetch_status;
            rsp_fetch_meta_beats <= service_rsp_fetch_meta_beats;
            rsp_fetch_corrected <= service_rsp_fetch_corrected;
            rsp_child_valid <= service_rsp_child_valid;
            rsp_agg_cta_mask <= service_rsp_agg_cta_mask;
            rsp_agg_notified_mask <= service_rsp_agg_notified_mask;
            rsp_agg_outcome <= service_rsp_agg_outcome;
            rsp_agg_status <= service_rsp_agg_status;
            rsp_agg_codec_status <= service_rsp_agg_codec_status;
            rsp_agg_bytes <= service_rsp_agg_bytes;
            rsp_lease_protocol_fault <= service_rsp_lease_protocol_fault;
        end
    end

    always_ff @(posedge clk) begin
        if (reset || bind_fire) begin
            admitted_q <= '0;
            claimed_q <= '0;
            posted_q <= '0;
            acked_q <= '0;
            drain_sent_q <= '0;
            drained_q <= '0;
        end else begin
            admitted_q <= admitted_q | admission_fire;
            claimed_q <= claimed_q | claim_fire;
            posted_q <= posted_q | mailbox_result_fire;
            acked_q <= acked_q | program_ack_fire;
            drain_sent_q <= drain_sent_q | mailbox_owner_drained;
            drained_q <= drained_q | drain_finished;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            job_q <= '0;
            group_q <= '0;
            member_seq_q <= '0;
            provider_protocol_fault <= 1'b0;
            attempt_fault_q <= 1'b0;
        end else begin
            if (local_fault_now) begin
                provider_protocol_fault <= 1'b1;
                if (state_q == S_ADMIT || state_q == S_PUBLISH || state_q == S_SERVICE)
                    attempt_fault_q <= 1'b1;
            end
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
                    group_q <= bind_tag;
                    member_seq_q <= bind_seq;
                    attempt_fault_q <= 1'b0;
                    state_q <= S_ADMIT;
                end
                S_ADMIT: if (&(claimed_q | claim_fire))
                    state_q <= S_PUBLISH;
                S_PUBLISH: if (publish_fire)
                    state_q <= S_SERVICE;
                S_SERVICE: if (service_rsp_fire)
                    state_q <= S_RETIRE;
                S_RETIRE: if (&(drained_q | drain_finished))
                    state_q <= S_HELD;
                S_HELD: if (rsp_fire)
                    state_q <= S_IDLE;
                S_QUARANTINE: begin end
                default: begin
                    provider_protocol_fault <= 1'b1;
                    state_q <= S_QUARANTINE;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        $rose(publish_valid) |-> (&lease_claimed) && (&lease_admitted)
        && $past(|claim_fire));
    assert property (@(posedge clk) disable iff (reset)
        publish_valid && !publish_ready |=> publish_valid && $stable({job_q, group_q, member_seq_q}));
    assert property (@(posedge clk) disable iff (reset)
        (|guard_req_valid) |-> lease_active && (&lease_claimed) && (&lease_admitted));
    assert property (@(posedge clk) disable iff (reset)
        service_rsp_fire && checked_status == RC_OK |-> meta_paid && cta_success
        && !service_rsp_lease_protocol_fault);
    assert property (@(posedge clk) disable iff (reset)
        (|mailbox_result_fire) |-> state_q == S_RETIRE && (&claimed_q));
    assert property (@(posedge clk) disable iff (reset)
        $rose(rsp_valid) |-> $past(state_q == S_RETIRE && (&(drained_q | drain_finished))));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> lease_active && (&lease_drained) && (&lease_program_acked)
        && (&posted_q) && (&lease_claimed) && !bind_ready && !(|mailbox_lease_active));
    assert property (@(posedge clk) disable iff (reset)
        lease_active && !rsp_fire |=> lease_active && $stable({lease_seq, lease_member_seq, job_q}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable({
            rsp_seq, rsp_status, rsp_bytes, rsp_publish_status, rsp_publish_committed_bytes,
            rsp_fetch_valid, rsp_fetch_status, rsp_fetch_meta_beats, rsp_fetch_corrected,
            rsp_child_valid, rsp_agg_cta_mask, rsp_agg_notified_mask, rsp_agg_outcome,
            rsp_agg_status, rsp_agg_codec_status, rsp_agg_bytes, rsp_lease_protocol_fault,
            rsp_cta_valid, rsp_cta_outcome, rsp_cta_bytes}));
`endif
endmodule
