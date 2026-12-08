// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Private single-recipient adapter for the unchanged direct WCTL/shared
// barrier blocks. The adapter is the only writer of the reserved local
// barrier slot. No external or legacy txbar source may address that slot.
// The caller supplies a dedicated, direct shared unit with one requester;
// this module does not plug into the stock VX_core or its default DMA path.
//
// Join real architectural EXPECT(1) and ARRIVE(1) with one guarded P41
// terminal corroborated by the actual P9 event. An event is one transaction,
// not one byte. A failed transfer may leave a real committed prefix, but
// never emits a stock txbar decrement, advances phase or authorizes a WAIT.
// Software must examine its separately delivered typed status before WAIT.
// An armed failed slot is quarantined, not silently canceled or reassigned.
// Only coordinated reset of this owner, the barrier and all old transport
// clears quarantine. A successful caller also drains the old owner before
// reuse; the full monotonic epoch is carried as the P41 tag, not phase parity.
module VX_dxa_v2_guarded_cta_txbar_bridge import VX_gpu_pkg::*; #(
    parameter integer TAG_WIDTH = 32,
    parameter integer LMEM_ADDR_WIDTH = `VX_CFG_LMEM_LOG_SIZE,
    parameter logic [BAR_ADDR_W-1:0] BAR_SLOT = '0,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    input wire clk,
    input wire reset,

    input wire bind_valid,
    output wire bind_ready,
    input wire [TAG_WIDTH-1:0] bind_epoch,
    input wire [BAR_ADDR_W-1:0] bind_bar_addr,
    input wire [NW_WIDTH-1:0] bind_wid,
    input wire bind_phase,
    input wire [COUNT_WIDTH-1:0] bind_expected_bytes,

    VX_warp_shared_if.slave wctl_if,
    VX_warp_shared_if.master shared_if,
    VX_txbar_bus_if.master txbar_if,

    // Start the real P41 offer only with publish_allow; use lease_epoch
    // unchanged on its tag. Observe both its actual held VALID and its
    // VALID && READY admission, not a software claim or later owner ACK.
    output wire publish_allow,
    input wire publish_valid,
    input wire publish_fire,
    input wire [TAG_WIDTH-1:0] publish_tag,

    // Wires from the actual direct single-CTA P41 service. The event and
    // terminal may be drained independently; never wait for the aggregate
    // before accepting the event it needs to retire.
    input wire cta_valid,
    output wire cta_ready,
    input wire [TAG_WIDTH-1:0] cta_tag,
    input wire [1:0] cta_outcome,
    input wire [COUNT_WIDTH-1:0] cta_bytes,
    input wire terminal_valid,
    output wire terminal_ready,
    input wire [TAG_WIDTH-1:0] terminal_tag,
    input wire [2:0] terminal_publish_status,
    input wire [7:0] terminal_publish_committed_bytes,
    input wire terminal_fetch_valid,
    input wire [2:0] terminal_fetch_status,
    input wire [1:0] terminal_fetch_meta_beats,
    input wire terminal_fetch_corrected,
    input wire terminal_child_valid,
    input wire terminal_agg_cta_mask,
    input wire terminal_agg_notified_mask,
    input wire [1:0] terminal_agg_outcome,
    input wire [3:0] terminal_agg_status,
    input wire [2:0] terminal_agg_codec_status,
    input wire [COUNT_WIDTH-1:0] terminal_agg_bytes,
    input wire terminal_lease_protocol_fault,

    // This is accepted by a typed result sink before architectural wake.
    // It is deliberately not the later program ACK or owner-drained edge.
    output wire result_valid,
    input wire result_ready,
    output wire [TAG_WIDTH-1:0] result_epoch,
    output wire [7:0] result_status,
    output wire [COUNT_WIDTH-1:0] result_bytes,
    output wire result_transport_valid,

    // txbar_allow gates only a new offer. After VALID rises the event is held
    // to actual shared READY. owner_drained describes all prior owner work,
    // including any pending instruction/cache/DMA and typed result returns.
    input wire txbar_allow,
    input wire owner_drained,
    output wire lease_active,
    output wire [TAG_WIDTH-1:0] lease_epoch,
    output wire lease_phase,
    output wire expect_applied,
    output wire arrive_applied,
    output wire wait_applied,
    output wire txbar_applied,
    output wire quarantined,
    output logic protocol_fault
);
    localparam logic [COUNT_WIDTH-1:0] LMEM_CAPACITY = COUNT_WIDTH'(1) << LMEM_ADDR_WIDTH;
    localparam logic [NB_WIDTH-1:0] BAR_ID = NB_WIDTH'(BAR_SLOT);
    localparam logic [7:0] RC_OK = 8'd0, RC_PUBLISH_BASE = 8'h10, RC_PROTOCOL = 8'h20;
    localparam logic [1:0] CTA_OK = 2'd0, CTA_PREFLIGHT = 2'd1,
                           CTA_TRANSFER = 2'd2, CTA_PROTOCOL = 2'd3;
    localparam logic [3:0] BAD_DESC = 4'd1, FIRST_TRANSFER_ERROR = 4'd2, LAST_TRANSFER_ERROR = 4'd6;

    if (TAG_WIDTH < 16 || TAG_WIDTH > 64 || LMEM_ADDR_WIDTH < 7 || LMEM_ADDR_WIDTH > 30
        || NB_BITS < 1 || BAR_SIZE_W < 1 || `VX_CFG_MAX_BAR_EVENTS < 1
        || int'(BAR_ID) >= `VX_CFG_NUM_BARRIERS || (int'(BAR_SLOT) >> NB_BITS) >= `VX_CFG_NUM_WARPS
        || `VX_CFG_NUM_SFU_BLOCKS != 1 || `VX_CFG_NUM_CORES * `VX_CFG_NUM_CLUSTERS != 1) begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_guarded_cta_txbar_bridge requires direct single-core local barrier geometry");
    end

    logic lease_q, quarantine_q, slot_phase_q, phase_q;
    logic [TAG_WIDTH-1:0] epoch_q;
    logic [NW_WIDTH-1:0] wid_q;
    logic [COUNT_WIDTH-1:0] expected_q;
    logic expect_pipe_q, arrive_pipe_q, wait_pipe_q;
    logic expected_applied_q, arrival_applied_q, waiter_applied_q;
    logic publish_offer_q, published_q, attempt_fault_q, event_seen_q;
    logic [1:0] event_outcome_q;
    logic [COUNT_WIDTH-1:0] event_bytes_q;
    logic result_pending_q, result_paid_q, result_transport_q;
    logic [7:0] status_q;
    logic [COUNT_WIDTH-1:0] bytes_q;
    logic txbar_offer_q, txbar_pipe_q, txbar_applied_q;

    wire bind_ok = bind_epoch != 0 && bind_epoch > epoch_q
                && bind_bar_addr == BAR_SLOT && bind_phase == slot_phase_q
                && int'(bind_wid) < `VX_CFG_NUM_WARPS
                && bind_expected_bytes != 0 && bind_expected_bytes <= LMEM_CAPACITY;
    assign bind_ready = !reset && !lease_q && !quarantine_q && bind_ok;
    wire bind_fire = bind_valid && bind_ready;
    assign lease_active = !reset && lease_q;
    assign lease_epoch = lease_active ? epoch_q : '0;
    assign lease_phase = lease_active && phase_q;
    assign quarantined = !reset && quarantine_q;
    assign expect_applied = lease_active && expected_applied_q;
    assign arrive_applied = lease_active && arrival_applied_q;
    assign wait_applied = lease_active && waiter_applied_q;
    assign txbar_applied = lease_active && txbar_applied_q;

    // WCTL's real direct phase response corresponds to the accepted request
    // on this interface. For EXPECT its request phase is a direction bit,
    // not the sampled barrier phase. ARRIVE(1) also encodes a low operand
    // bit of one; the actual generation is the stock phase response.
    wire reserved_request = wctl_if.req_data.kind == WSH_BAR && wctl_if.req_data.bar_addr == BAR_SLOT;
    wire owner_request = wctl_if.req_data.wid == wid_q && !wctl_if.req_data.bar.is_global
                      && !wctl_if.req_data.bar.is_sync && wctl_if.req_data.bar.id == BAR_ID;
    wire expect_op = wctl_if.req_data.has_rsp && wctl_if.req_data.bar.is_event
                  && !wctl_if.req_data.bar.is_arrive && wctl_if.req_data.bar.phase
                  && wctl_if.req_data.bar.size_m1 == 0;
    wire arrive_op = wctl_if.req_data.has_rsp && !wctl_if.req_data.bar.is_event
                  && wctl_if.req_data.bar.is_arrive && wctl_if.req_data.bar.phase
                  && wctl_if.req_data.bar.size_m1 == 0;
    wire wait_op = !wctl_if.req_data.has_rsp && !wctl_if.req_data.bar.is_event
                && !wctl_if.req_data.bar.is_arrive && wctl_if.req_data.bar.phase == phase_q;

    wire expect_allowed = expect_op && !expect_pipe_q && !expected_applied_q;
    wire arrive_allowed = arrive_op && expected_applied_q && !arrive_pipe_q && !arrival_applied_q;
    wire wait_allowed = wait_op && arrival_applied_q && result_paid_q && status_q == RC_OK
                     && !wait_pipe_q && !waiter_applied_q;
    // An early failure can precede the program's normal ARRIVE. Its one
    // expectation is still owed, so this one matching arrival is safe and
    // lets the program proceed to inspect status. Never admit a failed WAIT.
    wire reserved_allowed = lease_q && owner_request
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
    wire stock_phase_fault = (expect_fire || arrive_fire) && !phase_match;

    // Suspect offered WCTL traffic cannot write the reserved slot. Keep
    // lawful first offers backpressured while prior evidence is applying.
    wire malformed_wctl = wctl_if.req_valid && reserved_request && lease_q && !quarantine_q
                       && (!owner_request || !(expect_op || arrive_op || wait_op)
                        || (expect_op && (expected_applied_q || expect_pipe_q))
                        || (arrive_op && (arrival_applied_q || arrive_pipe_q))
                        || (wait_op && (waiter_applied_q || wait_pipe_q)));
    wire invalid_bind = bind_valid && !lease_q && !quarantine_q && !bind_ok;

    // Phase validation can fail while an already authorized P41 offer is
    // held. Do not retract it or report a synthetic terminal: keep the old
    // authority through its real admission and eventual matching terminal.
    assign publish_allow = !reset && lease_q && expected_applied_q && !published_q
                        && !result_pending_q && (!quarantine_q || publish_offer_q);
    wire tagged_offer = publish_valid && publish_tag == epoch_q;
    wire own_offer = publish_allow && tagged_offer;
    wire own_publish = publish_fire && own_offer;
    wire publish_fault = (publish_fire && !own_publish)
                      || (publish_valid && !own_offer)
                      || (publish_offer_q && !tagged_offer);

    assign cta_ready = !reset;
    assign terminal_ready = !reset;
    wire cta_fire = cta_valid && cta_ready;
    wire terminal_fire = terminal_valid && terminal_ready;
    wire cta_owner = lease_q && cta_tag == epoch_q && !result_pending_q;
    wire terminal_owner = lease_q && terminal_tag == epoch_q && !result_pending_q;
    wire take_event = cta_fire && cta_owner && published_q && !event_seen_q;
    wire take_terminal = terminal_fire && terminal_owner && published_q;
    wire event_shape = (cta_outcome == CTA_OK && cta_bytes == expected_q)
                    || (cta_outcome == CTA_TRANSFER && cta_bytes <= expected_q)
                    || (cta_outcome == CTA_PROTOCOL && cta_bytes == 0);
    wire event_fault = cta_fire && (!take_event || !event_shape);
    wire early_terminal = terminal_fire && terminal_owner && !published_q;
    wire owned_fault = stock_phase_fault || (publish_fault && !result_pending_q)
                    || (event_fault && cta_owner) || early_terminal;

    // P41 retires the real publisher and (when admitted) the genuine P9
    // CTA aggregate. Neither metadata success nor a bare raw status grants
    // anything. No-arm rejects have no CTA event to wait on; successful or
    // failed armed work must agree with the separately accepted event.
    wire metadata_paid = terminal_publish_committed_bytes == 8'd128 && terminal_fetch_valid
                       && terminal_fetch_status == 0 && terminal_fetch_meta_beats == 2;
    wire empty_fetch = !terminal_fetch_valid && terminal_fetch_status == 0
                    && terminal_fetch_meta_beats == 0 && !terminal_fetch_corrected;
    wire failed_fetch = terminal_fetch_valid && !terminal_fetch_corrected
                     && ((terminal_fetch_status == 1 && terminal_fetch_meta_beats == 0)
                      || ((terminal_fetch_status == 2 || terminal_fetch_status == 5)
                           && terminal_fetch_meta_beats <= 1)
                      || ((terminal_fetch_status == 3 || terminal_fetch_status == 4)
                           && terminal_fetch_meta_beats == 2));
    wire no_event = !terminal_agg_notified_mask && !event_seen_q;
    wire event_matches = terminal_agg_notified_mask && event_seen_q
                       && event_outcome_q == terminal_agg_outcome && event_bytes_q == terminal_agg_bytes;
    wire child_present = terminal_child_valid && terminal_agg_cta_mask;
    wire absent_child = !terminal_child_valid && no_event
                     && {terminal_agg_cta_mask, terminal_agg_outcome, terminal_agg_status,
                         terminal_agg_codec_status, terminal_agg_bytes} == '0;
    wire cta_success = child_present && event_matches && terminal_agg_outcome == CTA_OK
                    && terminal_agg_status == 0 && terminal_agg_codec_status == 0
                    && terminal_agg_bytes == expected_q;
    wire cta_preflight = child_present && no_event && terminal_agg_outcome == CTA_PREFLIGHT
                      && terminal_agg_status == BAD_DESC && terminal_agg_codec_status == 0
                      && terminal_agg_bytes == 0;
    wire cta_transfer = child_present && event_matches && terminal_agg_outcome == CTA_TRANSFER
                     && terminal_agg_status >= FIRST_TRANSFER_ERROR
                     && terminal_agg_status <= LAST_TRANSFER_ERROR && terminal_agg_bytes <= expected_q;
    wire cta_protocol = child_present && (no_event || event_matches)
                     && terminal_agg_outcome == CTA_PROTOCOL && terminal_agg_bytes == 0;
    wire prefetch_prefix = terminal_publish_committed_bytes == 0 || terminal_publish_committed_bytes == 8'd64;
    wire late_reject = terminal_publish_committed_bytes == 8'd128 && failed_fetch && absent_child;
    logic publish_shape;
    always_comb begin
        case (terminal_publish_status)
            3'd0: publish_shape = metadata_paid && child_present;
            3'd1, 3'd2: publish_shape = empty_fetch && absent_child && terminal_publish_committed_bytes == 0;
            3'd3: publish_shape = empty_fetch && absent_child && prefetch_prefix;
            3'd4: publish_shape = late_reject;
            // A poisoned publisher may still have admitted the true child.
            3'd5: publish_shape = (empty_fetch && absent_child && prefetch_prefix)
                               || late_reject || (metadata_paid && child_present);
            default: publish_shape = 1'b0;
        endcase
    end
    wire receipt_shape = publish_shape
                      && (absent_child || cta_success || cta_preflight || cta_transfer || cta_protocol);
    wire terminal_protocol = !receipt_shape || terminal_lease_protocol_fault || cta_protocol;
    wire [7:0] checked_status = (attempt_fault_q || owned_fault || terminal_protocol) ? RC_PROTOCOL
                               : terminal_publish_status != 0
                                  ? (RC_PUBLISH_BASE | 8'(terminal_publish_status))
                               : cta_success ? RC_OK
                               : (cta_preflight || cta_transfer) ? 8'(terminal_agg_status)
                               : RC_PROTOCOL;
    // Diagnostics only: exact cross-checked bank prefixes are useful even
    // when the operation failed. They never pay any fraction of the event.
    wire credit_prefix = receipt_shape && (cta_success || cta_transfer);

    // Failure can be consumed as soon as the typed terminal settles. Success
    // is not exposed before the old-phase ARRIVE has genuinely applied.
    // This keeps later phase validation from changing a held success.
    assign result_valid = lease_active && result_pending_q && !result_paid_q
                       && (status_q != RC_OK || arrival_applied_q);
    assign result_epoch = lease_epoch;
    assign result_status = status_q;
    assign result_bytes = bytes_q;
    assign result_transport_valid = result_transport_q;
    wire result_fire = result_valid && result_ready;

    wire start_txbar = lease_active && !quarantine_q && !txbar_offer_q && !txbar_pipe_q
                    && !txbar_applied_q && expected_applied_q && arrival_applied_q
                    && result_pending_q && result_paid_q && result_transport_q && status_q == RC_OK
                    && txbar_allow;
    assign txbar_if.valid = !reset && txbar_offer_q;
    assign txbar_if.data = '{addr: BAR_SLOT, is_done: 1'b1};
    wire txbar_fire = txbar_if.valid && txbar_if.ready;

    wire stock_slots_clear = !(expect_pipe_q || arrive_pipe_q || wait_pipe_q || txbar_pipe_q)
                          && !(wctl_if.req_valid && reserved_request);
    wire release_lease = lease_active && !quarantine_q && txbar_applied_q && result_paid_q
                      && owner_drained && stock_slots_clear;

    always_ff @(posedge clk) begin
        if (reset) begin
            lease_q <= 1'b0;
            quarantine_q <= 1'b0;
            slot_phase_q <= 1'b0;
            epoch_q <= '0;
            wid_q <= '0;
            phase_q <= 1'b0;
            expected_q <= '0;
            protocol_fault <= 1'b0;
        end else begin
            if (invalid_bind || malformed_wctl || publish_fault || event_fault
                || stock_phase_fault || (terminal_fire && !take_terminal)
                || (take_terminal && (terminal_protocol || terminal_publish_status == 3'd5)))
                protocol_fault <= 1'b1;

            if (bind_fire) begin
                lease_q <= 1'b1;
                epoch_q <= bind_epoch;
                wid_q <= bind_wid;
                phase_q <= bind_phase;
                expected_q <= bind_expected_bytes;
            end else if (lease_q) begin
                if (owned_fault || (take_terminal && checked_status != RC_OK))
                    quarantine_q <= 1'b1;
                if (release_lease)
                    lease_q <= 1'b0;
            end

            // Shared unit accepted the txbar one edge before its local RAM
            // applies the sole decrement. With the reserved slot exclusive
            // and both prior writes applied, this one debt advances phase.
            if (txbar_pipe_q)
                slot_phase_q <= !phase_q;
        end
    end

    always_ff @(posedge clk) begin
        if (reset || bind_fire) begin
            expect_pipe_q <= 1'b0;
            arrive_pipe_q <= 1'b0;
            wait_pipe_q <= 1'b0;
            expected_applied_q <= 1'b0;
            arrival_applied_q <= 1'b0;
            waiter_applied_q <= 1'b0;
            txbar_offer_q <= 1'b0;
            txbar_pipe_q <= 1'b0;
            txbar_applied_q <= 1'b0;
        end else begin
            // The unchanged direct shared unit reads on request acceptance
            // and writes on the following edge. Match its apply pipeline.
            expect_pipe_q <= expect_fire && phase_match;
            arrive_pipe_q <= arrive_fire && phase_match;
            wait_pipe_q <= wait_fire;
            expected_applied_q <= expected_applied_q || expect_pipe_q;
            arrival_applied_q <= arrival_applied_q || arrive_pipe_q;
            waiter_applied_q <= waiter_applied_q || wait_pipe_q;
            if (start_txbar)
                txbar_offer_q <= 1'b1;
            if (txbar_fire)
                txbar_offer_q <= 1'b0;
            txbar_pipe_q <= txbar_fire;
            txbar_applied_q <= txbar_applied_q || txbar_pipe_q;
        end
    end

    always_ff @(posedge clk) begin
        if (reset || bind_fire) begin
            publish_offer_q <= 1'b0;
            published_q <= 1'b0;
            attempt_fault_q <= 1'b0;
            event_seen_q <= 1'b0;
            event_outcome_q <= '0;
            event_bytes_q <= '0;
            result_pending_q <= 1'b0;
            result_paid_q <= 1'b0;
            result_transport_q <= 1'b0;
            status_q <= '0;
            bytes_q <= '0;
        end else if (lease_q) begin
            if (own_offer)
                publish_offer_q <= !own_publish;
            if (own_publish)
                published_q <= 1'b1;
            if (owned_fault)
                attempt_fault_q <= 1'b1;
            if (take_event) begin
                event_seen_q <= 1'b1;
                event_outcome_q <= cta_outcome;
                event_bytes_q <= cta_bytes;
            end
            if (take_terminal) begin
                result_pending_q <= 1'b1;
                result_transport_q <= 1'b1;
                status_q <= checked_status;
                bytes_q <= credit_prefix ? terminal_agg_bytes : '0;
            end else if (owned_fault && !publish_offer_q && !own_offer
                         && !published_q && !result_pending_q) begin
                // Genuine P41 never started. Diagnose local failure without
                // pretending a transport receipt or a committed prefix.
                result_pending_q <= 1'b1;
                result_transport_q <= 1'b0;
                status_q <= RC_PROTOCOL;
                bytes_q <= '0;
            end else if (stock_phase_fault && result_pending_q && status_q == RC_OK) begin
                // This ARRIVE has not qualified, so success has not been
                // visible. Preserve the independently proven byte prefix.
                status_q <= RC_PROTOCOL;
            end
            if (result_fire)
                result_paid_q <= 1'b1;
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        bind_fire |=> lease_active && lease_epoch == $past(bind_epoch));
    assert property (@(posedge clk) disable iff (reset)
        lease_active && !release_lease |=> lease_active && $stable({lease_epoch, lease_phase}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(expect_applied) |-> $past(expect_pipe_q));
    assert property (@(posedge clk) disable iff (reset)
        $rose(arrive_applied) |-> expect_applied && $past(arrive_pipe_q));
    assert property (@(posedge clk) disable iff (reset)
        own_publish |-> expect_applied && publish_tag == lease_epoch);
    assert property (@(posedge clk) disable iff (reset)
        own_offer && !own_publish |=> publish_allow && lease_epoch == $past(publish_tag));
    assert property (@(posedge clk) disable iff (reset)
        publish_offer_q |-> lease_active && expect_applied && !published_q);
    assert property (@(posedge clk) disable iff (reset)
        wait_fire |-> result_paid_q && status_q == RC_OK && arrive_applied && !quarantined);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && !result_ready |=> result_valid
        && $stable({result_epoch, result_status, result_bytes, result_transport_valid}));
    assert property (@(posedge clk) disable iff (reset)
        result_valid && result_status == RC_OK |-> expect_applied && arrive_applied
        && result_transport_valid && result_bytes == expected_q && !quarantined);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && result_status != RC_OK |-> !txbar_if.valid && !txbar_applied);
    assert property (@(posedge clk) disable iff (reset)
        txbar_if.valid |-> lease_active && expect_applied && arrive_applied && result_paid_q
        && result_status == RC_OK && !quarantined && !txbar_applied
        && txbar_if.data.addr == BAR_SLOT && txbar_if.data.is_done);
    assert property (@(posedge clk) disable iff (reset)
        txbar_if.valid && !txbar_if.ready |=> txbar_if.valid && $stable(txbar_if.data));
    assert property (@(posedge clk) disable iff (reset)
        txbar_fire |=> !txbar_if.valid && txbar_pipe_q);
    assert property (@(posedge clk) disable iff (reset)
        $rose(txbar_applied) |-> $past(txbar_pipe_q) && !txbar_if.valid);
    assert property (@(posedge clk) disable iff (reset)
        $changed(slot_phase_q) |-> $past(txbar_pipe_q));
    assert property (@(posedge clk) disable iff (reset)
        quarantined |=> quarantined && lease_active && !bind_ready && !txbar_if.valid);
`endif
endmodule
