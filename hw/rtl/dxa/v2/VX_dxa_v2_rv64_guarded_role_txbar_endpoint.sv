// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// One physically private role of a genuine grouped P41 transfer. Connect
// the same owner's real KMU, core, local barrier slot, uncached P53 port,
// and fixed P62 role-event/result channel. A P62 role is not a native P41
// terminal. This endpoint has no publisher, descriptor, guard or DMA path.
//
// The caller gates the common P41 publication with both owners' permissions
// and supplies its actual group offer and acceptance. The full group epoch
// is distinct from this resident's private RV64 startup/P53 sequence; the
// physical role wires identify the recipient. The other program's WAIT,
// ACK and drain cannot pay any of this role's debts or gate its local wake.
//
// Correct firmware registers EXPECT(1), ARRIVE(1), reads the matching typed
// mailbox result, and WAITs only on success. One successful local WAIT is
// paid by one held TXBAR. An armed failure never emits TXBAR and cannot be
// recycled. Its typed failure is not a rollback or a substitute for reset.
//
// The trusted outer binder owns the core/slot and all grants. It certifies
// actual owner quiescence with both identifiers and later passes the real
// host-accepted group retirement; local member acceptance alone never
// relinquishes the successful grant. Quarantine clears only by coordinated
// reset of the actual core, barrier, child modules and all old transport.
module VX_dxa_v2_rv64_guarded_role_txbar_endpoint import VX_gpu_pkg::*; #(
    parameter integer BYTE_ADDR_WIDTH = `VX_CFG_MEM_ADDR_WIDTH,
    parameter integer BUS_DATA_BYTES = DCACHE_WORD_SIZE,
    parameter integer BUS_TAG_BITS = DCACHE_TAG_WIDTH,
    parameter logic [BYTE_ADDR_WIDTH-1:0] MMIO_BASE = '0,
    parameter integer TAG_WIDTH = 32,
    parameter integer LMEM_ADDR_WIDTH = `VX_CFG_LMEM_LOG_SIZE,
    parameter logic [BAR_ADDR_W-1:0] BAR_SLOT = '0,
    parameter logic [NW_WIDTH-1:0] RESIDENT_WID = '0,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    input wire clk,
    input wire reset,

    input wire bind_valid,
    output wire bind_ready,
    input wire [TAG_WIDTH-1:0] bind_epoch,
    input wire [31:0] bind_seq,
    input wire bind_phase,
    input wire [`VX_CFG_XLEN-1:0] bind_pc,
    input wire [`VX_CFG_XLEN-1:0] bind_entry,
    input wire [COUNT_WIDTH-1:0] bind_expected_bytes,
    VX_kmu_bus_if.slave kmu_in_if,
    VX_kmu_bus_if.master kmu_out_if,
    VX_mem_bus_if.slave lsu_bus_if,
    VX_warp_shared_if.slave wctl_if,
    VX_warp_shared_if.master shared_if,
    VX_txbar_bus_if.master txbar_if,

    output wire publish_allow,
    input wire publish_valid,
    input wire publish_fire,
    input wire [TAG_WIDTH-1:0] publish_epoch,
    input wire [2:0] publish_mask,

    input wire role_event_valid,
    output wire role_event_ready,
    input wire [TAG_WIDTH-1:0] role_event_epoch,
    input wire [1:0] role_event_outcome,
    input wire [COUNT_WIDTH-1:0] role_event_bytes,

    input wire role_result_valid,
    output wire role_result_ready,
    input wire [TAG_WIDTH-1:0] role_result_epoch,
    input wire [2:0] role_result_kind,
    input wire [7:0] role_result_status,
    input wire [COUNT_WIDTH-1:0] role_result_bytes,
    input wire role_result_child_admitted,
    input wire role_result_event_delivered,

    input wire program_ack_allow,
    input wire txbar_allow,
    input wire owner_drain_valid,
    output wire owner_drain_ready,
    input wire [TAG_WIDTH-1:0] owner_drain_epoch,
    input wire [31:0] owner_drain_seq,
    input wire group_retire_valid,
    output wire group_retire_ready,
    input wire [TAG_WIDTH-1:0] group_retire_epoch,

    output wire member_done_valid,
    input wire member_done_ready,
    output wire [TAG_WIDTH-1:0] member_done_epoch,
    output wire [31:0] member_done_seq,
    output wire [2:0] member_done_kind,
    output wire [7:0] member_done_status,
    output wire [31:0] member_done_bytes,
    output wire member_done_projected,

    output wire lease_active,
    output wire [TAG_WIDTH-1:0] lease_epoch,
    output wire [31:0] lease_seq,
    output wire lease_admitted,
    output wire lease_claimed,
    output wire lease_program_acked,
    output wire lease_owner_drained,
    output wire expect_applied,
    output wire arrive_applied,
    output wire wait_applied,
    output wire txbar_applied,
    output wire quarantined,
    output logic protocol_fault,
    output wire mailbox_protocol_fault
);
    localparam logic [2:0] SELECTED = 3'b101;
    localparam logic [COUNT_WIDTH-1:0] LMEM_CAPACITY = COUNT_WIDTH'(1) << LMEM_ADDR_WIDTH;
    localparam logic [NB_WIDTH-1:0] BAR_ID = NB_WIDTH'(BAR_SLOT);
    localparam logic [1:0] CTA_OK = 2'd0, CTA_TRANSFER = 2'd2, CTA_PROTOCOL = 2'd3;
    localparam logic [7:0] RC_OK = 8'h00, RC_PREFLIGHT = 8'h01, RC_PROTOCOL = 8'h20, NOT_POSTED = 8'hff;
    localparam bit PRIVATE_PORT_CONFIGURED = BYTE_ADDR_WIDTH >= 16 && BYTE_ADDR_WIDTH <= 64
                                          && (BUS_DATA_BYTES == 8 || BUS_DATA_BYTES == 16 || BUS_DATA_BYTES == 32)
                                          && BUS_TAG_BITS > UUID_WIDTH && MMIO_BASE != 0 && MMIO_BASE[7:0] == 0;

    if (`VX_CFG_XLEN != 64 || `VX_CFG_MEM_ADDR_WIDTH < 32 || TAG_WIDTH < 16 || TAG_WIDTH > 64
        || LMEM_ADDR_WIDTH != `VX_CFG_LMEM_LOG_SIZE || LMEM_ADDR_WIDTH < 7 || LMEM_ADDR_WIDTH > 30
        || NB_BITS < 1 || BAR_SIZE_W < 1 || `VX_CFG_MAX_BAR_EVENTS < 1
        || int'(BAR_ID) >= `VX_CFG_NUM_BARRIERS || (int'(BAR_SLOT) >> NB_BITS) >= `VX_CFG_NUM_WARPS
        || int'(RESIDENT_WID) >= `VX_CFG_NUM_WARPS
        || `VX_CFG_NUM_SFU_BLOCKS != 1 || (`VX_CFG_NUM_CORES * `VX_CFG_NUM_CLUSTERS) != 1) begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_rv64_guarded_role_txbar_endpoint: unsupported private stock core geometry");
    end

    typedef enum logic [2:0] { S_IDLE, S_ADMIT, S_LIVE, S_DONE, S_HOLD, S_FAILED, S_BROKEN } state_t;
    typedef enum logic [2:0] { ROLE_OK, ROLE_PUBLICATION, ROLE_PREFLIGHT, ROLE_TRANSFER, ROLE_PROTOCOL } role_kind_t;
    state_t state_q;
    logic [TAG_WIDTH-1:0] epoch_q;
    logic [31:0] seq_q;
    logic [COUNT_WIDTH-1:0] expected_q;
    logic [`VX_CFG_XLEN-1:0] startup_pc_q, startup_entry_q;
    logic slot_phase_q, phase_q;
    logic admitted_q, claimed_q, quarantine_q, attempt_fault_q;
    logic publish_offer_q, published_q;
    logic event_seen_q;
    logic [1:0] event_outcome_q;
    logic [COUNT_WIDTH-1:0] event_bytes_q;
    logic result_seen_q, result_paid_q, result_projected_q;
    role_kind_t kind_q;
    logic [7:0] status_q;
    logic [COUNT_WIDTH-1:0] bytes_q;
    logic acked_q, drain_certified_q, mailbox_drain_sent_q;
    logic expect_pipe_q, arrive_pipe_q, wait_pipe_q;
    logic expect_paid_q, arrive_paid_q, wait_paid_q;
    logic txbar_offer_q, txbar_pipe_q, txbar_paid_q;

    wire mailbox_bind_ready, mailbox_bind_valid, mailbox_lease_active;
    wire [31:0] mailbox_lease_seq;
    wire bind_context_ok = bind_epoch != 0 && bind_epoch > epoch_q
                        && bind_seq != 0 && bind_seq > seq_q && bind_phase == slot_phase_q
                        && bind_expected_bytes != 0 && bind_expected_bytes <= LMEM_CAPACITY
                        && to_fullPC(from_fullPC(bind_pc)) == bind_pc
                        && to_fullPC(from_fullPC(bind_entry)) == bind_entry;
    assign bind_ready = !reset && PRIVATE_PORT_CONFIGURED && state_q == S_IDLE && bind_context_ok
                     && !mailbox_lease_active && !quarantine_q;
    wire bind_fire = bind_valid && bind_ready;

    assign lease_active = !reset && state_q != S_IDLE;
    assign lease_epoch = lease_active ? epoch_q : '0;
    assign lease_seq = lease_active ? seq_q : '0;
    assign lease_admitted = lease_active && admitted_q;
    assign lease_claimed = lease_active && claimed_q;
    assign lease_program_acked = lease_active && acked_q;
    assign expect_applied = lease_active && expect_paid_q;
    assign arrive_applied = lease_active && arrive_paid_q;
    assign wait_applied = lease_active && wait_paid_q;
    assign txbar_applied = lease_active && txbar_paid_q;
    assign quarantined = !reset && (quarantine_q || state_q == S_FAILED || state_q == S_BROKEN);

    // Exact one-CTA compute envelope and full private LMEM reservation.
    // A physically connected core, not the unused COMPUTE destination hint,
    // identifies the recipient. Neither endpoint binds on a mere offer.
    wire kmu_req_t packet = kmu_req_t'(kmu_in_if.data);
    `UNUSED_VAR (packet)
    wire packet_ok = kmu_in_if.kind == KMU_KIND_COMPUTE && kmu_in_if.eop
                  && packet.kind == KMU_KIND_COMPUTE
                  && packet.param == `VX_CFG_MEM_ADDR_WIDTH'(seq_q)
                  && to_fullPC(packet.PC) == startup_pc_q && to_fullPC(packet.entry) == startup_entry_q
                  && packet.aligned_lmem_size == (`VX_CFG_LMEM_LOG_SIZE+1)'(`VX_CFG_LMEM_SIZE)
                  && packet.args.compute.grid_dim == {3{32'd1}} && packet.args.compute.block_idx == '0
                  && packet.args.compute.block_dim == {3{(CTA_TID_WIDTH+1)'(1)}}
                  && packet.args.compute.block_size == (CTA_TID_WIDTH+1)'(1)
                  && packet.args.compute.cluster_size == (NW_WIDTH+1)'(1) && packet.args.compute.is_first_of_cluster;
    wire admission_open = !reset && state_q == S_ADMIT && packet_ok;
    assign kmu_in_if.ready = admission_open && mailbox_bind_ready && kmu_out_if.ready;
    assign kmu_out_if.valid = admission_open && mailbox_bind_ready && kmu_in_if.valid;
    assign kmu_out_if.kind = kmu_in_if.kind;
    assign kmu_out_if.eop = kmu_in_if.eop;
    assign kmu_out_if.dest = kmu_in_if.dest;
    assign kmu_out_if.data = kmu_in_if.data;
    assign mailbox_bind_valid = admission_open && kmu_in_if.valid && kmu_out_if.ready;
    wire admission_fire = kmu_in_if.valid && kmu_in_if.ready;

    wire mailbox_owned = mailbox_lease_active && mailbox_lease_seq == seq_q;
    wire claim_valid, claim_ready;
    wire [31:0] claim_seq;
    wire claim_owned = state_q == S_LIVE && admitted_q && mailbox_owned && !claimed_q && claim_seq == seq_q;
    assign claim_ready = !reset && claim_owned;
    wire claim_fire = claim_valid && claim_ready;

    // Interpose only the reserved local slot. The direct stock phase
    // response is from the actual accepted EXPECT/ARRIVE; a request's
    // phase bit on these opcodes is not an epoch. The stock shared/barrier
    // write applies one edge after acceptance.
    wire reserved_request = wctl_if.req_data.kind == WSH_BAR && wctl_if.req_data.bar_addr == BAR_SLOT;
    wire owner_request = wctl_if.req_data.wid == RESIDENT_WID && !wctl_if.req_data.bar.is_global
                      && !wctl_if.req_data.bar.is_sync && wctl_if.req_data.bar.id == BAR_ID;
    wire expect_op = wctl_if.req_data.has_rsp && wctl_if.req_data.bar.is_event
                  && !wctl_if.req_data.bar.is_arrive && wctl_if.req_data.bar.phase
                  && wctl_if.req_data.bar.size_m1 == 0;
    wire arrive_op = wctl_if.req_data.has_rsp && !wctl_if.req_data.bar.is_event
                  && wctl_if.req_data.bar.is_arrive && wctl_if.req_data.bar.phase
                  && wctl_if.req_data.bar.size_m1 == 0;
    wire wait_op = !wctl_if.req_data.has_rsp && !wctl_if.req_data.bar.is_event
                && !wctl_if.req_data.bar.is_arrive && wctl_if.req_data.bar.phase == phase_q;
    wire expect_allowed = expect_op && !expect_pipe_q && !expect_paid_q;
    wire arrive_allowed = arrive_op && expect_paid_q && !arrive_pipe_q && !arrive_paid_q;
    wire wait_allowed = wait_op && arrive_paid_q && result_paid_q && status_q == RC_OK
                     && !wait_pipe_q && !wait_paid_q;
    // On a genuine early failure the one prior EXPECT is still owed.
    // Its sole matching ARRIVE may proceed so firmware can read typed
    // status; WAIT is never forwarded for that failure.
    wire reserved_allowed = state_q == S_LIVE && owner_request
                         && (arrive_allowed || (!quarantine_q && (expect_allowed || wait_allowed)));
    wire request_pass = !reserved_request || reserved_allowed;
    assign shared_if.req_valid = !reset && wctl_if.req_valid && request_pass;
    assign shared_if.req_data = wctl_if.req_data;
    assign wctl_if.req_ready = !reset && shared_if.req_ready && request_pass;
    assign wctl_if.rsp_valid = !reset && shared_if.rsp_valid;
    assign wctl_if.rsp_phase = shared_if.rsp_phase;

    wire stock_reserved_fire = shared_if.req_valid && shared_if.req_ready && reserved_request;
    wire expect_fire = stock_reserved_fire && expect_op;
    wire arrive_fire = stock_reserved_fire && arrive_op;
    wire wait_fire = stock_reserved_fire && wait_op;
    wire phase_match = shared_if.rsp_valid && shared_if.rsp_phase == phase_q;
    wire phase_fault = (expect_fire || arrive_fire) && !phase_match;
    wire malformed_wctl = wctl_if.req_valid && reserved_request && state_q == S_LIVE && !quarantine_q
                       && (!owner_request || !(expect_op || arrive_op || wait_op)
                        || (expect_op && (expect_paid_q || expect_pipe_q))
                        || (arrive_op && (arrive_paid_q || arrive_pipe_q))
                        || (wait_op && (wait_paid_q || wait_pipe_q)));

    // Keep a genuine common publication offer booked even if a later local
    // phase fault is discovered while P41 is backpressuring it. A real
    // accepted group transaction must still settle; it is not canceled.
    assign publish_allow = !reset && state_q == S_LIVE && mailbox_owned && claimed_q && expect_paid_q
                        && !published_q && !result_seen_q && (!quarantine_q || publish_offer_q);
    wire exact_offer = publish_valid && publish_epoch == epoch_q && publish_mask == SELECTED;
    wire own_offer = publish_allow && exact_offer;
    wire own_publish = own_offer && publish_fire;
    wire publish_fault = (publish_valid && !own_offer) || (publish_fire && !own_publish)
                      || (publish_offer_q && !exact_offer);

    // A posted role record is not a P41 native receipt and cannot create
    // its own event. We require a previously accepted real role event for
    // any armed success/transfer. No-child and unarmed preflight results
    // explicitly require no such event, so they cannot deadlock waiting.
    assign role_event_ready = !reset;
    assign role_result_ready = !reset;
    wire role_event_fire = role_event_valid && role_event_ready;
    wire role_result_fire = role_result_valid && role_result_ready;
    wire group_owned = state_q == S_LIVE && admitted_q && mailbox_owned && claimed_q && published_q;
    wire local_event = role_event_fire && role_event_epoch == epoch_q;
    wire local_result = role_result_fire && role_result_epoch == epoch_q;
    wire take_role_result = local_result && group_owned && !result_seen_q;
    wire take_role_event = local_event && group_owned && !event_seen_q && !result_seen_q && !take_role_result;
    wire event_shape = (role_event_outcome == CTA_OK && role_event_bytes == expected_q)
                    || (role_event_outcome == CTA_TRANSFER && role_event_bytes <= expected_q)
                    || (role_event_outcome == CTA_PROTOCOL && role_event_bytes == 0);
    wire event_fault = role_event_fire && (!take_role_event || !event_shape);
    wire armed_role = role_result_child_admitted && role_result_event_delivered && event_seen_q;
    wire absent_event = !role_result_event_delivered && !event_seen_q;
    wire result_ok = role_result_kind == ROLE_OK && role_result_status == RC_OK && armed_role
                  && event_outcome_q == CTA_OK && event_bytes_q == expected_q && role_result_bytes == expected_q;
    wire result_publication = role_result_kind == ROLE_PUBLICATION
                           && role_result_status >= 8'h11 && role_result_status <= 8'h14
                           && !role_result_child_admitted && absent_event && role_result_bytes == 0;
    wire result_preflight = role_result_kind == ROLE_PREFLIGHT && role_result_status == RC_PREFLIGHT
                         && role_result_child_admitted && absent_event && role_result_bytes == 0;
    wire result_transfer = role_result_kind == ROLE_TRANSFER && role_result_status >= 8'd2
                        && role_result_status <= 8'd6 && armed_role && event_outcome_q == CTA_TRANSFER
                        && event_bytes_q == role_result_bytes && role_result_bytes <= expected_q;
    wire result_protocol = role_result_kind == ROLE_PROTOCOL && role_result_status == RC_PROTOCOL
                        && role_result_bytes == 0 && role_result_event_delivered == event_seen_q;
    wire result_shape_ok = result_ok || result_publication || result_preflight || result_transfer || result_protocol;
    wire role_result_fault = role_result_fire && (!take_role_result || !result_shape_ok || result_protocol);
    wire owned_fault = phase_fault || (!result_seen_q && (publish_fault
                    || (local_event && event_fault) || (local_result && !take_role_result)));
    wire accept_as_protocol = !result_shape_ok || result_protocol || attempt_fault_q || owned_fault;

    // Deliver the independently checked typed result to the actual P53
    // aperture before WAIT. In particular a failed transfer with a full
    // prefix does not authorize a barrier event or a successful program.
    wire mailbox_result_owned = state_q == S_LIVE && mailbox_owned && claimed_q && result_seen_q && !result_paid_q;
    wire mailbox_result_valid = !reset && mailbox_result_owned && status_q != NOT_POSTED
                             && (status_q != RC_OK || (arrive_paid_q && !quarantine_q));
    wire mailbox_result_ready;
    wire [31:0] mailbox_result_seq = seq_q;
    wire [7:0] mailbox_result_status = status_q;
    wire [31:0] mailbox_result_bytes = 32'(bytes_q);
    wire mailbox_result_fire = mailbox_result_valid && mailbox_result_ready;

    wire program_ack_valid, program_ack_ready;
    wire [31:0] program_ack_seq, program_ack_bytes;
    wire [7:0] program_ack_status;
    wire ack_owned = state_q == S_LIVE && mailbox_owned && result_paid_q && !acked_q
                  && program_ack_seq == seq_q && program_ack_status == status_q && program_ack_bytes == 32'(bytes_q);
    assign program_ack_ready = !reset && ack_owned && program_ack_allow;
    wire program_ack_fire = program_ack_valid && program_ack_ready;

    wire drain_owned = state_q == S_LIVE && mailbox_owned && acked_q && !drain_certified_q
                    && owner_drain_epoch == epoch_q && owner_drain_seq == seq_q;
    assign owner_drain_ready = !reset && drain_owned;
    wire owner_drain_fire = owner_drain_valid && owner_drain_ready;
    wire mailbox_owner_drained = !reset && state_q == S_LIVE && mailbox_owned && acked_q && drain_certified_q;
    wire mailbox_retired = acked_q && drain_certified_q && mailbox_drain_sent_q && !mailbox_lease_active;
    assign lease_owner_drained = lease_active && mailbox_retired;

    VX_dxa_v2_rv64_cta_mailbox #(
        .BYTE_ADDR_WIDTH(BYTE_ADDR_WIDTH), .BUS_DATA_BYTES(BUS_DATA_BYTES),
        .BUS_TAG_BITS(BUS_TAG_BITS), .MMIO_BASE(MMIO_BASE)
    ) u_mailbox (
        .clk, .reset, .bind_valid(mailbox_bind_valid), .bind_ready(mailbox_bind_ready), .bind_seq(seq_q),
        .claim_valid, .claim_ready, .claim_seq,
        .result_valid(mailbox_result_valid), .result_ready(mailbox_result_ready),
        .result_seq(mailbox_result_seq), .result_status(mailbox_result_status), .result_bytes(mailbox_result_bytes),
        .ack_valid(program_ack_valid), .ack_ready(program_ack_ready), .ack_seq(program_ack_seq),
        .ack_status(program_ack_status), .ack_bytes(program_ack_bytes), .owner_drained(mailbox_owner_drained),
        .lease_active(mailbox_lease_active), .lease_seq(mailbox_lease_seq), .protocol_fault(mailbox_protocol_fault),
        .lsu_bus_if
    );

    wire start_txbar = !reset && state_q == S_LIVE && !quarantine_q && !txbar_offer_q && !txbar_pipe_q
                    && !txbar_paid_q && expect_paid_q && arrive_paid_q && wait_paid_q
                    && result_seen_q && result_paid_q && result_projected_q && status_q == RC_OK && txbar_allow;
    assign txbar_if.valid = !reset && txbar_offer_q;
    assign txbar_if.data = '{addr: BAR_SLOT, is_done: 1'b1};
    wire txbar_fire = txbar_if.valid && txbar_if.ready;

    wire complete_ok = status_q == RC_OK && wait_paid_q && txbar_paid_q && !quarantine_q;
    wire complete_error = status_q != RC_OK && quarantine_q && !txbar_paid_q;
    wire member_complete = result_paid_q && mailbox_retired && (complete_ok || complete_error);
    assign member_done_valid = !reset && state_q == S_DONE;
    assign member_done_epoch = lease_epoch;
    assign member_done_seq = lease_seq;
    assign member_done_kind = kind_q;
    assign member_done_status = status_q;
    assign member_done_bytes = 32'(bytes_q);
    assign member_done_projected = result_projected_q;
    wire member_done_fire = member_done_valid && member_done_ready;

    // The group can hold one member long after its program retired. This
    // physically private resource cannot refill until the matching group
    // retirement actually transfers, and a failed role never opens it.
    assign group_retire_ready = !reset && state_q == S_HOLD && group_retire_epoch == epoch_q
                             && mailbox_retired && txbar_paid_q && !quarantine_q
                             && !(wctl_if.req_valid && reserved_request);
    wire group_retire_fire = group_retire_valid && group_retire_ready;

    wire invalid_bind = bind_valid && state_q == S_IDLE && (!bind_context_ok || !PRIVATE_PORT_CONFIGURED);
    wire invalid_admission = kmu_in_if.valid && state_q == S_ADMIT && !packet_ok;
    wire invalid_drain = owner_drain_valid && (!lease_active || owner_drain_epoch != epoch_q || owner_drain_seq != seq_q);
    wire invalid_retire = group_retire_valid && (!lease_active || group_retire_epoch != epoch_q || quarantined);
    wire local_fault = invalid_bind || invalid_admission || invalid_drain || invalid_retire
                    || malformed_wctl || phase_fault || publish_fault || event_fault || role_result_fault
                    || (claim_valid && !claim_owned) || (program_ack_valid && !ack_owned);

    always_ff @(posedge clk) begin
        if (reset || bind_fire) begin
            expect_pipe_q <= 1'b0;
            arrive_pipe_q <= 1'b0;
            wait_pipe_q <= 1'b0;
            expect_paid_q <= 1'b0;
            arrive_paid_q <= 1'b0;
            wait_paid_q <= 1'b0;
            txbar_offer_q <= 1'b0;
            txbar_pipe_q <= 1'b0;
            txbar_paid_q <= 1'b0;
        end else begin
            expect_pipe_q <= expect_fire && phase_match;
            arrive_pipe_q <= arrive_fire && phase_match;
            wait_pipe_q <= wait_fire;
            expect_paid_q <= expect_paid_q || expect_pipe_q;
            arrive_paid_q <= arrive_paid_q || arrive_pipe_q;
            wait_paid_q <= wait_paid_q || wait_pipe_q;
            if (start_txbar)
                txbar_offer_q <= 1'b1;
            if (txbar_fire)
                txbar_offer_q <= 1'b0;
            txbar_pipe_q <= txbar_fire;
            txbar_paid_q <= txbar_paid_q || txbar_pipe_q;
        end
    end

    always_ff @(posedge clk) begin
        if (reset || bind_fire) begin
            admitted_q <= 1'b0;
            claimed_q <= 1'b0;
            publish_offer_q <= 1'b0;
            published_q <= 1'b0;
            event_seen_q <= 1'b0;
            event_outcome_q <= '0;
            event_bytes_q <= '0;
            result_seen_q <= 1'b0;
            result_paid_q <= 1'b0;
            result_projected_q <= 1'b0;
            kind_q <= ROLE_PROTOCOL;
            status_q <= RC_PROTOCOL;
            bytes_q <= '0;
            attempt_fault_q <= 1'b0;
            quarantine_q <= 1'b0;
            acked_q <= 1'b0;
            drain_certified_q <= 1'b0;
            mailbox_drain_sent_q <= 1'b0;
        end else if (lease_active) begin
            admitted_q <= admitted_q || admission_fire;
            claimed_q <= claimed_q || claim_fire;
            acked_q <= acked_q || program_ack_fire;
            drain_certified_q <= drain_certified_q || owner_drain_fire;
            mailbox_drain_sent_q <= mailbox_drain_sent_q || mailbox_owner_drained;
            result_paid_q <= result_paid_q || mailbox_result_fire;
            if (own_offer)
                publish_offer_q <= !own_publish;
            if (own_publish)
                published_q <= 1'b1;
            if (take_role_event) begin
                event_seen_q <= 1'b1;
                event_outcome_q <= role_event_outcome;
                event_bytes_q <= role_event_bytes;
            end

            if (state_q == S_LIVE) begin
                if (owned_fault) begin
                    attempt_fault_q <= 1'b1;
                    quarantine_q <= 1'b1;
                end
                if (take_role_result) begin
                    result_seen_q <= 1'b1;
                    result_projected_q <= 1'b1;
                    kind_q <= accept_as_protocol ? ROLE_PROTOCOL : role_kind_t'(role_result_kind);
                    status_q <= accept_as_protocol ? RC_PROTOCOL : role_result_status;
                    bytes_q <= accept_as_protocol ? '0 : role_result_bytes;
                    if (accept_as_protocol || !result_ok)
                        quarantine_q <= 1'b1;
                end else if (owned_fault && !published_q && !publish_offer_q && !own_offer && !result_seen_q) begin
                    // No group transaction was booked. This is a local
                    // protocol result for this owner, not a fabricated
                    // P62 receipt for it or for a peer.
                    result_seen_q <= 1'b1;
                    result_projected_q <= 1'b0;
                    kind_q <= ROLE_PROTOCOL;
                    status_q <= RC_PROTOCOL;
                    bytes_q <= '0;
                end else if (phase_fault && result_seen_q && status_q == RC_OK && !arrive_paid_q) begin
                    // A mismatched ARRIVE cannot revise a held success:
                    // success was never offered without its applied ARRIVE.
                    kind_q <= ROLE_PROTOCOL;
                    status_q <= RC_PROTOCOL;
                    bytes_q <= '0;
                end
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            epoch_q <= '0;
            seq_q <= '0;
            expected_q <= '0;
            startup_pc_q <= '0;
            startup_entry_q <= '0;
            slot_phase_q <= 1'b0;
            phase_q <= 1'b0;
            protocol_fault <= 1'b0;
        end else begin
            if (local_fault)
                protocol_fault <= 1'b1;
            if (txbar_pipe_q)
                slot_phase_q <= !phase_q;

            case (state_q)
                S_IDLE: if (bind_fire) begin
                    epoch_q <= bind_epoch;
                    seq_q <= bind_seq;
                    expected_q <= bind_expected_bytes;
                    startup_pc_q <= bind_pc;
                    startup_entry_q <= bind_entry;
                    phase_q <= bind_phase;
                    state_q <= S_ADMIT;
                end
                S_ADMIT: if (admission_fire)
                    state_q <= S_LIVE;
                S_LIVE: if (member_complete)
                    state_q <= S_DONE;
                S_DONE: if (member_done_fire)
                    state_q <= (status_q == RC_OK) ? S_HOLD : S_FAILED;
                S_HOLD: if (group_retire_fire)
                    state_q <= S_IDLE;
                S_FAILED, S_BROKEN: begin end
                default: begin
                    protocol_fault <= 1'b1;
                    state_q <= S_BROKEN;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        bind_fire |=> lease_active && lease_epoch == $past(bind_epoch) && lease_seq == $past(bind_seq));
    assert property (@(posedge clk) disable iff (reset)
        lease_active && !group_retire_fire |=> lease_active && $stable({lease_epoch, lease_seq}));
    assert property (@(posedge clk) disable iff (reset)
        admission_fire == (kmu_out_if.valid && kmu_out_if.ready)
        && admission_fire == (mailbox_bind_valid && mailbox_bind_ready));
    assert property (@(posedge clk) disable iff (reset)
        kmu_out_if.valid && !kmu_out_if.ready |=> kmu_out_if.valid
        && $stable({kmu_out_if.kind, kmu_out_if.eop, kmu_out_if.dest, kmu_out_if.data}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(lease_claimed) |-> $past(claim_fire));
    assert property (@(posedge clk) disable iff (reset)
        own_publish |-> lease_claimed && expect_applied && publish_mask == SELECTED);
    assert property (@(posedge clk) disable iff (reset)
        own_offer && !own_publish |=> publish_allow && lease_epoch == $past(publish_epoch));
    assert property (@(posedge clk) disable iff (reset)
        $rose(expect_applied) |-> $past(expect_pipe_q));
    assert property (@(posedge clk) disable iff (reset)
        $rose(arrive_applied) |-> expect_applied && $past(arrive_pipe_q));
    assert property (@(posedge clk) disable iff (reset)
        $rose(event_seen_q) |-> $past(take_role_event));
    assert property (@(posedge clk) disable iff (reset)
        take_role_result && accept_as_protocol |=> kind_q == ROLE_PROTOCOL && status_q == RC_PROTOCOL
        && bytes_q == 0 && quarantined);
    assert property (@(posedge clk) disable iff (reset)
        mailbox_result_valid && !mailbox_result_ready |=> mailbox_result_valid
        && $stable({mailbox_result_seq, mailbox_result_status, mailbox_result_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        mailbox_result_fire && status_q == RC_OK |-> result_projected_q && event_seen_q
        && bytes_q == expected_q && expect_applied && arrive_applied && !quarantined);
    assert property (@(posedge clk) disable iff (reset)
        wait_fire |-> result_paid_q && status_q == RC_OK && expect_applied && arrive_applied && !quarantined);
    assert property (@(posedge clk) disable iff (reset)
        txbar_if.valid |-> lease_active && result_paid_q && status_q == RC_OK
        && expect_applied && arrive_applied && wait_applied && !quarantined && !txbar_applied
        && txbar_if.data.addr == BAR_SLOT && txbar_if.data.is_done);
    assert property (@(posedge clk) disable iff (reset)
        txbar_if.valid && !txbar_if.ready |=> txbar_if.valid && $stable(txbar_if.data));
    assert property (@(posedge clk) disable iff (reset)
        txbar_fire |=> !txbar_if.valid && txbar_pipe_q);
    assert property (@(posedge clk) disable iff (reset)
        $rose(txbar_applied) |-> $past(txbar_pipe_q));
    assert property (@(posedge clk) disable iff (reset)
        owner_drain_fire |-> lease_program_acked && mailbox_lease_active
        && owner_drain_epoch == lease_epoch && owner_drain_seq == lease_seq);
    assert property (@(posedge clk) disable iff (reset)
        member_done_valid |-> lease_admitted && lease_claimed && lease_owner_drained && !mailbox_lease_active);
    assert property (@(posedge clk) disable iff (reset)
        member_done_valid && member_done_status != RC_OK |-> quarantined && !wait_applied
        && !txbar_applied && !txbar_if.valid && !group_retire_ready);
    assert property (@(posedge clk) disable iff (reset)
        member_done_valid && !member_done_ready |=> member_done_valid
        && $stable({member_done_epoch, member_done_seq, member_done_kind, member_done_status,
                    member_done_bytes, member_done_projected}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(state_q == S_HOLD) |-> $past(member_done_fire && member_done_status == RC_OK));
    assert property (@(posedge clk) disable iff (reset)
        $fell(lease_active) |-> $past(group_retire_fire && txbar_applied && lease_owner_drained));
    assert property (@(posedge clk) disable iff (reset)
        quarantined |=> quarantined && lease_active && !bind_ready && !group_retire_ready && !txbar_if.valid);
`endif
endmodule
