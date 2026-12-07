// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Opt-in P53 owner and P41 guarded descriptor service for one resident CTA.
// The trusted binder joins bind to actual admission of its selected stock
// core, maps the private uncached port and the exclusive direct DMA port,
// and keeps the physical HBM/LMEM grants immutable until external retirement.
// No queue, address allocator or VM policy is implied by this interface.
//
// The core's actual mailbox claim is required to launch P41. Only P41's
// real unified terminal can post a mailbox result. A paid P41 result frees
// its internal service, not the resident CTA's grants: the core must still
// read and acknowledge the result and the binder must drain that owner.
// A reported failure may include true partial bank commits; no rollback,
// shared memory coherence, stock txbar, or legacy descriptor routing.
module VX_dxa_v2_rv64_guarded_cta_service import VX_gpu_pkg::*; #(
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
    input  wire [31:0]                             bind_seq,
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

    // The binder asserts a held, registered drain for this actual resident
    // owner, after all of its instructions and old memory transport drain.
    // A trusted sink may independently defer accepting the program ACK.
    input  wire                                    owner_drained,
    input  wire                                    program_ack_allow,
    VX_mem_bus_if.slave                            lsu_bus_if,
    VX_mem_bus_if.master                           dma_bus_if [1],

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
    output wire                                    lease_claimed,
    output wire                                    lease_program_acked,

    output wire                                    rsp_valid,
    input  wire                                    rsp_ready,
    output wire [31:0]                             rsp_seq,
    output logic [7:0]                             rsp_status,
    output logic [31:0]                            rsp_bytes,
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

    typedef enum logic [2:0] {
        S_IDLE, S_WAIT_CLAIM, S_PUBLISH, S_SERVICE,
        S_WAIT_ACK, S_DRAIN, S_HELD, S_QUARANTINE
    } state_t;
    state_t state_q;
    submission_t job_q;
    logic [TAG_WIDTH-1:0] seq_q;
    logic claimed_q, program_acked_q, attempt_fault_q;

    wire mailbox_bind_ready;
    wire mailbox_claim_valid, mailbox_claim_ready;
    wire [TAG_WIDTH-1:0] mailbox_claim_seq;
    wire mailbox_result_valid, mailbox_result_ready;
    wire [7:0] mailbox_result_status;
    wire [31:0] mailbox_result_bytes;
    wire program_ack_valid, program_ack_ready;
    wire [TAG_WIDTH-1:0] program_ack_seq;
    wire [7:0] program_ack_status;
    wire [31:0] program_ack_bytes;
    wire mailbox_lease_active;
    wire [TAG_WIDTH-1:0] mailbox_lease_seq;

    wire publish_ready;
    wire [0:0] service_cta_valid, service_cta_ready;
    wire [0:0][TAG_WIDTH-1:0] service_cta_tag;
    wire [0:0][1:0] service_cta_outcome;
    wire [0:0][COUNT_WIDTH-1:0] service_cta_bytes;
    wire service_rsp_valid, service_rsp_ready;
    wire [TAG_WIDTH-1:0] service_rsp_tag;
    wire [2:0] service_rsp_publish_status;
    wire [7:0] service_rsp_publish_committed_bytes;
    wire service_rsp_fetch_valid;
    wire [2:0] service_rsp_fetch_status;
    wire [1:0] service_rsp_fetch_meta_beats;
    wire service_rsp_fetch_corrected;
    wire service_rsp_child_valid;
    wire [0:0] service_rsp_agg_cta_mask, service_rsp_agg_notified_mask;
    wire [1:0] service_rsp_agg_outcome;
    wire [3:0] service_rsp_agg_status;
    wire [2:0] service_rsp_agg_codec_status;
    wire [0:0][COUNT_WIDTH-1:0] service_rsp_agg_bytes;
    wire service_rsp_lease_protocol_fault;
    wire service_lease_valid, service_child_admitted;
    wire [TAG_WIDTH-1:0] service_lease_tag;

    // The outer and mailbox bind edges are the same. A held host submission
    // can remain offered while the old core or final external sink waits.
    wire bind_open = !reset && state_q == S_IDLE;
    wire mailbox_bind_valid = bind_open && bind_valid;
    assign bind_ready = bind_open && mailbox_bind_ready;
    wire bind_fire = bind_valid && bind_ready;
    assign lease_active = !reset && state_q != S_IDLE;
    assign lease_seq = lease_active ? seq_q : '0;
    assign lease_claimed = lease_active && claimed_q;
    assign lease_program_acked = lease_active && program_acked_q;
    assign rsp_valid = !reset && state_q == S_HELD;
    assign rsp_seq = lease_seq;
    wire rsp_fire = rsp_valid && rsp_ready;

    wire mailbox_owned = mailbox_lease_active && mailbox_lease_seq == seq_q;
    wire claim_owned = state_q == S_WAIT_CLAIM && mailbox_owned && mailbox_claim_seq == seq_q;
    assign mailbox_claim_ready = !reset && claim_owned;
    wire claim_fire = mailbox_claim_valid && mailbox_claim_ready;
    wire publish_valid = !reset && state_q == S_PUBLISH;
    wire publish_fire = publish_valid && publish_ready;

    // P9 must be able to pay its actual selected event before the P41
    // aggregate. Never wait for the kernel ACK on this ready path.
    wire service_owned = state_q == S_SERVICE && service_lease_valid && service_lease_tag == seq_q;
    wire cta_owned = service_owned && !rsp_cta_valid && service_cta_tag[0] == seq_q;
    assign service_cta_ready[0] = !reset && cta_owned;
    wire cta_fire = service_cta_valid[0] && service_cta_ready[0];

    // P41's actual unified terminal pays exactly one real P53 receipt
    // on the same edge. P41's local lease can then end; the outer resident
    // lease cannot. No publication-only result is forwarded.
    wire service_rsp_owned = service_owned && mailbox_owned && service_rsp_tag == seq_q;
    assign mailbox_result_valid = !reset && service_rsp_owned && service_rsp_valid;
    assign service_rsp_ready = !reset && service_rsp_owned && mailbox_result_ready;
    wire service_rsp_fire = service_rsp_valid && service_rsp_ready;
    wire mailbox_result_fire = mailbox_result_valid && mailbox_result_ready;

    wire meta_paid = service_rsp_publish_committed_bytes == 8'd128
                  && service_rsp_fetch_valid && service_rsp_fetch_status == 0
                  && service_rsp_fetch_meta_beats == 2'd2;
    wire exact_event = service_rsp_agg_notified_mask[0] && rsp_cta_valid
                    && rsp_cta_outcome == service_rsp_agg_outcome
                    && rsp_cta_bytes == service_rsp_agg_bytes[0];
    wire no_event = !service_rsp_agg_notified_mask[0] && !rsp_cta_valid;
    wire child_present = service_rsp_child_valid && service_child_admitted && service_rsp_agg_cta_mask[0];
    wire child_count_bounded = service_rsp_agg_bytes[0] <= job_q.expected_bytes;
    wire cta_success = child_present && exact_event && job_q.expected_bytes != 0
                    && service_rsp_agg_outcome == CTA_OK && service_rsp_agg_status == 0
                    && service_rsp_agg_codec_status == 0
                    && service_rsp_agg_bytes[0] == job_q.expected_bytes;
    wire cta_preflight = child_present && no_event && service_rsp_agg_outcome == CTA_PREFLIGHT
                      && service_rsp_agg_status == BAD_DESC && service_rsp_agg_codec_status == 0
                      && service_rsp_agg_bytes[0] == 0;
    wire cta_transfer = child_present && exact_event && child_count_bounded
                     && service_rsp_agg_outcome == CTA_TRANSFER
                     && service_rsp_agg_status >= FIRST_TRANSFER_ERROR
                     && service_rsp_agg_status <= LAST_TRANSFER_ERROR;
    wire cta_protocol = child_present && (exact_event || no_event) && service_rsp_agg_outcome == CTA_PROTOCOL
                     && service_rsp_agg_bytes[0] == 0;
    wire absent_child = !service_rsp_child_valid && !service_child_admitted && no_event
                     && ({service_rsp_agg_cta_mask, service_rsp_agg_outcome,
                          service_rsp_agg_status, service_rsp_agg_codec_status, service_rsp_agg_bytes} == '0);
    wire publish_count_ok = (service_rsp_publish_committed_bytes == 0)
                         || (service_rsp_publish_committed_bytes == 8'd64)
                         || (service_rsp_publish_committed_bytes == 8'd128);
    wire receipt_shape = service_rsp_publish_status <= 3'd5 && publish_count_ok
                      && (cta_success || cta_preflight || cta_transfer || cta_protocol || absent_child)
                      && (service_rsp_publish_status != 0 || (meta_paid && child_present));

    wire ack_owned = state_q == S_WAIT_ACK && mailbox_owned && program_ack_seq == seq_q
                  && program_ack_status == rsp_status && program_ack_bytes == rsp_bytes;
    assign program_ack_ready = !reset && ack_owned && program_ack_allow;
    wire program_ack_fire = program_ack_valid && program_ack_ready;
    wire mailbox_owner_drained = state_q == S_DRAIN && owner_drained;
    wire local_fault_now = (mailbox_claim_valid && !claim_owned)
                        || (service_cta_valid[0] && !cta_owned)
                        || (service_rsp_valid && !service_rsp_owned)
                        || (program_ack_valid && !ack_owned)
                        || (service_rsp_fire && !receipt_shape);

    // The mailbox sees the actual CTA byte prefix, or zero when no mapped
    // child was reported. Raw service diagnostics remain separate. A stock
    // mailbox fault (e.g. a stale firmware ACK) is separate from this result.
    assign mailbox_result_bytes = child_present && child_count_bounded
                                ? 32'(service_rsp_agg_bytes[0]) : 32'd0;
    assign mailbox_result_status = (attempt_fault_q || service_rsp_lease_protocol_fault
                                    || !receipt_shape) ? RC_PROTOCOL
                                 : service_rsp_publish_status != 0
                                    ? (RC_PUBLISH_BASE | 8'(service_rsp_publish_status))
                                 : cta_success ? RC_OK
                                 : (cta_preflight || cta_transfer) ? 8'(service_rsp_agg_status)
                                 : RC_PROTOCOL;


    VX_dxa_v2_rv64_cta_mailbox #(
        .BYTE_ADDR_WIDTH(BYTE_ADDR_WIDTH), .BUS_DATA_BYTES(BUS_DATA_BYTES),
        .BUS_TAG_BITS(BUS_TAG_BITS), .MMIO_BASE(MMIO_BASE)
    ) u_mailbox (
        .clk, .reset,
        .bind_valid(mailbox_bind_valid), .bind_ready(mailbox_bind_ready), .bind_seq,
        .claim_valid(mailbox_claim_valid), .claim_ready(mailbox_claim_ready), .claim_seq(mailbox_claim_seq),
        .result_valid(mailbox_result_valid), .result_ready(mailbox_result_ready),
        .result_seq(service_rsp_tag), .result_status(mailbox_result_status), .result_bytes(mailbox_result_bytes),
        .ack_valid(program_ack_valid), .ack_ready(program_ack_ready), .ack_seq(program_ack_seq),
        .ack_status(program_ack_status), .ack_bytes(program_ack_bytes), .owner_drained(mailbox_owner_drained),
        .lease_active(mailbox_lease_active), .lease_seq(mailbox_lease_seq),
        .protocol_fault(mailbox_protocol_fault), .lsu_bus_if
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

    // Retain the actual child event and original P41 receipt. After both
    // tagged result reads, the program's posted ACK writes only its original
    // sequence. P53 holds the captured status and count on its typed ACK
    // sideband. No second copy of the transported tensor is kept.
    always_ff @(posedge clk) begin
        if (reset || bind_fire) begin
            {rsp_status, rsp_bytes, rsp_publish_status, rsp_publish_committed_bytes, rsp_fetch_valid,
             rsp_fetch_status, rsp_fetch_meta_beats, rsp_fetch_corrected, rsp_child_valid,
             rsp_agg_cta_mask, rsp_agg_notified_mask, rsp_agg_outcome, rsp_agg_status,
             rsp_agg_codec_status, rsp_agg_bytes, rsp_lease_protocol_fault, rsp_cta_valid,
             rsp_cta_outcome, rsp_cta_bytes} <= '0;
        end else begin
            if (cta_fire) begin
                rsp_cta_valid <= 1'b1;
                rsp_cta_outcome <= service_cta_outcome[0];
                rsp_cta_bytes <= service_cta_bytes[0];
            end
            if (service_rsp_fire) begin
                rsp_status <= mailbox_result_status;
                rsp_bytes <= mailbox_result_bytes;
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
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            job_q <= '0;
            seq_q <= '0;
            claimed_q <= 1'b0;
            program_acked_q <= 1'b0;
            attempt_fault_q <= 1'b0;
            provider_protocol_fault <= 1'b0;
        end else begin
            if (local_fault_now) begin
                provider_protocol_fault <= 1'b1;
                // Once an owned receipt is offered, its typed value is
                // independent of READY and of later unrelated diagnostics.
                if (state_q != S_IDLE && state_q != S_HELD
                    && !(state_q == S_SERVICE && service_rsp_valid && service_rsp_owned))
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
                    seq_q <= bind_seq;
                    claimed_q <= 1'b0;
                    program_acked_q <= 1'b0;
                    attempt_fault_q <= local_fault_now;
                    state_q <= S_WAIT_CLAIM;
                end
                S_WAIT_CLAIM: if (claim_fire) begin
                    claimed_q <= 1'b1;
                    state_q <= S_PUBLISH;
                end
                S_PUBLISH: if (publish_fire)
                    state_q <= S_SERVICE;
                S_SERVICE: if (service_rsp_fire)
                    state_q <= S_WAIT_ACK;
                S_WAIT_ACK: if (program_ack_fire) begin
                    program_acked_q <= 1'b1;
                    state_q <= S_DRAIN;
                end
                S_DRAIN: if (owner_drained && !mailbox_lease_active)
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
        bind_fire == (mailbox_bind_valid && mailbox_bind_ready));
    assert property (@(posedge clk) disable iff (reset)
        $rose(publish_valid) |-> $past(claim_fire));
    assert property (@(posedge clk) disable iff (reset)
        publish_valid && !publish_ready |=> publish_valid && $stable({job_q, seq_q}));
    assert property (@(posedge clk) disable iff (reset)
        (|guard_req_valid) |-> lease_active && lease_claimed);
    assert property (@(posedge clk) disable iff (reset)
        service_rsp_fire == mailbox_result_fire);
    assert property (@(posedge clk) disable iff (reset)
        mailbox_result_valid && !mailbox_result_ready |=> mailbox_result_valid
        && $stable({service_rsp_tag, mailbox_result_status, mailbox_result_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        mailbox_result_fire && mailbox_result_status == RC_OK
        |-> meta_paid && cta_success && !service_rsp_lease_protocol_fault);
    assert property (@(posedge clk) disable iff (reset)
        $rose(lease_program_acked) |-> $past(program_ack_fire));
    assert property (@(posedge clk) disable iff (reset)
        $rose(rsp_valid) |-> $past(state_q == S_DRAIN && owner_drained && !mailbox_lease_active));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> lease_active && lease_claimed && lease_program_acked && !bind_ready);
    assert property (@(posedge clk) disable iff (reset)
        lease_active && !rsp_fire |=> lease_active);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid && $stable({
            rsp_seq, rsp_status, rsp_bytes, rsp_publish_status, rsp_publish_committed_bytes,
            rsp_fetch_valid, rsp_fetch_status, rsp_fetch_meta_beats, rsp_fetch_corrected,
            rsp_child_valid, rsp_agg_cta_mask, rsp_agg_notified_mask, rsp_agg_outcome,
            rsp_agg_status, rsp_agg_codec_status, rsp_agg_bytes, rsp_lease_protocol_fault,
            rsp_cta_valid, rsp_cta_outcome, rsp_cta_bytes}));
`endif
endmodule
