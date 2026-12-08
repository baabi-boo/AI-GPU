// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// One real guarded descriptor publication and a sparse P41 destination
// group. Port role 0 is physical CTA slot 0; role 1 is physical slot 2.
// Slot 1 is outside the grant. The caller gates the real P41 publish with
// launch_ready, presents only its accepted edge, and connects the actual
// lease, event and unified terminal ports of that one P41 instance.
//
// The event channels relay actual paid physical events; they are not
// completion authority. The two typed result channels are projections of
// ONE fully reconciled group terminal, not two native P41 receipts. The
// third output retains the original raw terminal (including diagnostics)
// independently. None of these ports implements or drives a stock barrier.
// A consumer still has to qualify its own local EXPECT, ARRIVE, typed result
// delivery, and physical ownership before waking a successful program.
//
// Epochs are full-width, strictly increasing within a coordinated reset
// domain. Reset does not authorize replay or reuse of an old transport;
// the outer owner must drain it and retain its grants through retirement.
module VX_dxa_v2_guarded_cta_role_projector #(
    parameter integer TAG_WIDTH = 32,
    parameter integer LMEM_ADDR_WIDTH = `VX_CFG_LMEM_LOG_SIZE,
    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    input wire clk,
    input wire reset,

    output wire launch_ready,
    input wire launch_fire,
    input wire [TAG_WIDTH-1:0] launch_epoch,
    input wire [COUNT_WIDTH-1:0] launch_expected_bytes,

    input wire source_lease_valid,
    input wire [TAG_WIDTH-1:0] source_lease_tag,
    input wire source_child_admitted,

    input wire [2:0] cta_valid,
    output wire [2:0] cta_ready,
    input wire [2:0][TAG_WIDTH-1:0] cta_tag,
    input wire [2:0][1:0] cta_outcome,
    input wire [2:0][COUNT_WIDTH-1:0] cta_bytes,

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
    input wire [2:0] terminal_agg_cta_mask,
    input wire [2:0] terminal_agg_notified_mask,
    input wire [1:0] terminal_agg_outcome,
    input wire [3:0] terminal_agg_status,
    input wire [2:0] terminal_agg_codec_status,
    input wire [2:0][COUNT_WIDTH-1:0] terminal_agg_bytes,
    input wire terminal_lease_protocol_fault,

    output wire [1:0] role_event_valid,
    input wire [1:0] role_event_ready,
    output wire [1:0][TAG_WIDTH-1:0] role_event_epoch,
    output wire [1:0][1:0] role_event_outcome,
    output wire [1:0][COUNT_WIDTH-1:0] role_event_bytes,

    // Logical result kind: 0 success, 1 publisher/fetch failure, 2 child
    // preflight, 3 armed transfer failure, 4 protocol failure. Status is
    // 0, (0x10 | actual publisher status), 1, actual transfer status,
    // or 0x20. Only a well-formed real transfer may report a failure prefix.
    output wire [1:0] role_result_valid,
    input wire [1:0] role_result_ready,
    output wire [1:0][TAG_WIDTH-1:0] role_result_epoch,
    output wire [1:0][2:0] role_result_kind,
    output wire [1:0][7:0] role_result_status,
    output wire [1:0][COUNT_WIDTH-1:0] role_result_bytes,
    output wire [1:0] role_result_child_admitted,
    output wire [1:0] role_result_event_delivered,

    output wire raw_valid,
    input wire raw_ready,
    output wire [TAG_WIDTH-1:0] raw_tag,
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
    output wire [2:0][COUNT_WIDTH-1:0] raw_agg_bytes,
    output wire raw_lease_protocol_fault,

    output wire lease_active,
    output wire [TAG_WIDTH-1:0] lease_epoch,
    output logic protocol_fault
);
    localparam logic [2:0] SELECTED = 3'b101;
    localparam logic [COUNT_WIDTH-1:0] LMEM_CAPACITY = COUNT_WIDTH'(1) << LMEM_ADDR_WIDTH;
    localparam logic [1:0] CTA_OK = 2'd0, CTA_PREFLIGHT = 2'd1, CTA_TRANSFER = 2'd2, CTA_PROTOCOL = 2'd3;
    localparam logic [3:0] BAD_DESC = 4'd1, FIRST_TRANSFER_ERROR = 4'd2, LAST_TRANSFER_ERROR = 4'd6;
    localparam logic [7:0] RC_OK = 8'h00, RC_PUBLISH_BASE = 8'h10, RC_PROTOCOL = 8'h20;

    if (TAG_WIDTH < 16 || TAG_WIDTH > 64 || LMEM_ADDR_WIDTH < 7 || LMEM_ADDR_WIDTH > 30) begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_guarded_cta_role_projector: unsupported width");
    end

    typedef enum logic [1:0] { S_IDLE, S_COLLECT, S_DELIVER, S_BLOCKED } state_t;
    typedef enum logic [2:0] {
        ROLE_OK, ROLE_PUBLICATION, ROLE_PREFLIGHT, ROLE_TRANSFER, ROLE_PROTOCOL
    } role_kind_t;

    typedef struct packed {
        logic [TAG_WIDTH-1:0] tag;
        logic [2:0] publish_status;
        logic [7:0] publish_committed_bytes;
        logic fetch_valid;
        logic [2:0] fetch_status;
        logic [1:0] fetch_meta_beats;
        logic fetch_corrected, child_valid;
        logic [2:0] agg_cta_mask, agg_notified_mask;
        logic [1:0] agg_outcome;
        logic [3:0] agg_status;
        logic [2:0] agg_codec_status;
        logic [2:0][COUNT_WIDTH-1:0] agg_bytes;
        logic lease_protocol_fault;
    } native_terminal_t;

    state_t state_q;
    logic [TAG_WIDTH-1:0] epoch_q;
    logic [COUNT_WIDTH-1:0] expected_q;
    logic attempt_fault_q;
    logic [1:0] event_seen_q, event_delivered_q, role_paid_q;
    logic [1:0][1:0] event_outcome_q;
    logic [1:0][COUNT_WIDTH-1:0] event_bytes_q;
    native_terminal_t native_q;
    logic raw_paid_q;
    role_kind_t result_kind_q;
    logic [7:0] result_status_q;
    logic [1:0][COUNT_WIDTH-1:0] result_bytes_q;
    logic [1:0] result_child_q;

    wire launch_context_ok = launch_epoch != 0 && launch_epoch > epoch_q
                          && launch_expected_bytes != 0 && launch_expected_bytes <= LMEM_CAPACITY;
    assign launch_ready = !reset && state_q == S_IDLE && launch_context_ok;
    wire book = launch_fire && launch_ready;
    assign lease_active = !reset && state_q != S_IDLE;
    assign lease_epoch = lease_active ? epoch_q : '0;
    wire source_owned = state_q == S_COLLECT && source_lease_valid && source_lease_tag == epoch_q;

    // The raw terminal is a genuine transfer even when its payload fails
    // validation. Foreign tags cannot spend this group's debt. An event
    // accepted on the same edge as a terminal is not a prior paid event.
    assign terminal_ready = !reset;
    wire terminal_fire = terminal_valid && terminal_ready;
    wire terminal_take = terminal_fire && source_owned && terminal_tag == epoch_q;
    assign cta_ready = reset ? 3'b000 : SELECTED;
    wire [1:0] event_take, event_fault;
    wire [1:0] event_out_fire = role_event_valid & role_event_ready;
    wire [1:0] result_out_fire = role_result_valid & role_result_ready;
    wire all_events_delivered = event_delivered_q == event_seen_q;

    for (genvar r = 0; r < 2; ++r) begin : g_role
        localparam integer SLOT = 2*r;
        wire event_in_fire = cta_valid[SLOT] && cta_ready[SLOT];
        wire event_shape = (cta_outcome[SLOT] == CTA_OK && cta_bytes[SLOT] == expected_q)
                        || (cta_outcome[SLOT] == CTA_TRANSFER && cta_bytes[SLOT] <= expected_q)
                        || (cta_outcome[SLOT] == CTA_PROTOCOL && cta_bytes[SLOT] == 0);
        assign event_take[r] = event_in_fire && source_owned && source_child_admitted
                            && cta_tag[SLOT] == epoch_q && !event_seen_q[r] && !terminal_take;
        assign event_fault[r] = event_in_fire && (!event_take[r] || !event_shape);
        assign role_event_valid[r] = lease_active && event_seen_q[r] && !event_delivered_q[r];
        assign role_event_epoch[r] = lease_epoch;
        assign role_event_outcome[r] = event_outcome_q[r];
        assign role_event_bytes[r] = event_bytes_q[r];

        // The group is already reconciled before S_DELIVER. Only this
        // role's previously observed event must reach its own consumer;
        // neither an unready peer nor an absent event can block it.
        wire local_event_paid = !event_seen_q[r] || event_delivered_q[r];
        assign role_result_valid[r] = !reset && state_q == S_DELIVER && local_event_paid && !role_paid_q[r];
        assign role_result_epoch[r] = lease_epoch;
        assign role_result_kind[r] = result_kind_q;
        assign role_result_status[r] = result_status_q;
        assign role_result_bytes[r] = result_bytes_q[r];
        assign role_result_child_admitted[r] = result_child_q[r];
        assign role_result_event_delivered[r] = event_delivered_q[r];

        always_ff @(posedge clk) begin
            if (reset || book) begin
                event_outcome_q[r] <= '0;
                event_bytes_q[r] <= '0;
            end else if (event_take[r]) begin
                event_outcome_q[r] <= cta_outcome[SLOT];
                event_bytes_q[r] <= cta_bytes[SLOT];
            end
        end
    end

    assign raw_valid = !reset && state_q == S_DELIVER && !raw_paid_q;
    wire raw_fire = raw_valid && raw_ready;
    assign raw_tag = native_q.tag;
    assign raw_publish_status = native_q.publish_status;
    assign raw_publish_committed_bytes = native_q.publish_committed_bytes;
    assign raw_fetch_valid = native_q.fetch_valid;
    assign raw_fetch_status = native_q.fetch_status;
    assign raw_fetch_meta_beats = native_q.fetch_meta_beats;
    assign raw_fetch_corrected = native_q.fetch_corrected;
    assign raw_child_valid = native_q.child_valid;
    assign raw_agg_cta_mask = native_q.agg_cta_mask;
    assign raw_agg_notified_mask = native_q.agg_notified_mask;
    assign raw_agg_outcome = native_q.agg_outcome;
    assign raw_agg_status = native_q.agg_status;
    assign raw_agg_codec_status = native_q.agg_codec_status;
    assign raw_agg_bytes = native_q.agg_bytes;
    assign raw_lease_protocol_fault = native_q.lease_protocol_fault;

    wire no_events = terminal_agg_notified_mask == 0 && event_seen_q == 0;
    wire exact_events = terminal_agg_notified_mask == SELECTED && (&event_seen_q)
                     && event_outcome_q[0] == terminal_agg_outcome && event_outcome_q[1] == terminal_agg_outcome
                     && event_bytes_q == {terminal_agg_bytes[2], terminal_agg_bytes[0]};
    wire child_present = source_child_admitted && terminal_child_valid && terminal_agg_cta_mask == SELECTED;
    wire absent_child = !source_child_admitted && !terminal_child_valid && no_events
                     && ({terminal_agg_cta_mask, terminal_agg_outcome, terminal_agg_status,
                          terminal_agg_codec_status, terminal_agg_bytes} == '0);
    wire bounded = terminal_agg_bytes[0] <= expected_q && terminal_agg_bytes[2] <= expected_q
                && terminal_agg_bytes[1] == 0;
    wire cta_success = child_present && exact_events && bounded && terminal_agg_outcome == CTA_OK
                    && terminal_agg_status == 0 && terminal_agg_codec_status == 0
                    && terminal_agg_bytes[0] == expected_q && terminal_agg_bytes[2] == expected_q;
    wire cta_preflight = child_present && no_events && terminal_agg_outcome == CTA_PREFLIGHT
                      && terminal_agg_status == BAD_DESC && terminal_agg_codec_status == 0
                      && terminal_agg_bytes == '0;
    wire cta_transfer = child_present && exact_events && bounded && terminal_agg_outcome == CTA_TRANSFER
                     && terminal_agg_status >= FIRST_TRANSFER_ERROR && terminal_agg_status <= LAST_TRANSFER_ERROR;
    wire cta_protocol = child_present && (no_events || exact_events) && terminal_agg_outcome == CTA_PROTOCOL
                     && terminal_agg_bytes == '0;
    wire metadata_paid = terminal_publish_committed_bytes == 8'd128 && terminal_fetch_valid
                       && terminal_fetch_status == 0 && terminal_fetch_meta_beats == 2;
    wire prefetch_prefix = terminal_publish_committed_bytes == 0 || terminal_publish_committed_bytes == 8'd64;
    wire empty_fetch = !terminal_fetch_valid && terminal_fetch_status == 0
                    && terminal_fetch_meta_beats == 0 && !terminal_fetch_corrected;
    wire failed_fetch = terminal_fetch_valid && !terminal_fetch_corrected
                     && ((terminal_fetch_status == 1 && terminal_fetch_meta_beats == 0)
                      || ((terminal_fetch_status == 2 || terminal_fetch_status == 5)
                           && terminal_fetch_meta_beats <= 1)
                      || ((terminal_fetch_status == 3 || terminal_fetch_status == 4)
                           && terminal_fetch_meta_beats == 2));
    wire fetched_reject = terminal_publish_committed_bytes == 8'd128 && failed_fetch && absent_child;
    logic publish_shape;
    always_comb begin
        case (terminal_publish_status)
            3'd0: publish_shape = metadata_paid && child_present;
            3'd1, 3'd2: publish_shape = empty_fetch && absent_child && terminal_publish_committed_bytes == 0;
            3'd3: publish_shape = empty_fetch && absent_child && prefetch_prefix;
            3'd4: publish_shape = fetched_reject;
            // A poisoned publisher may already owe both recipients. Keep
            // the raw diagnostic but never qualify its result for a wake.
            3'd5: publish_shape = (empty_fetch && absent_child && prefetch_prefix)
                               || fetched_reject || (metadata_paid && child_present);
            default: publish_shape = 1'b0;
        endcase
    end
    wire terminal_shape = publish_shape && (absent_child || cta_success || cta_preflight || cta_transfer || cta_protocol);
    wire unexpected_transport = (|event_fault) || (!reset && cta_valid[1])
                             || (terminal_fire && !terminal_take);
    wire corrupt_native = !terminal_shape || terminal_lease_protocol_fault
                       || cta_protocol || terminal_publish_status == 3'd5;
    wire bad_terminal = attempt_fault_q || unexpected_transport || corrupt_native
                     || (launch_fire && !launch_ready);

    role_kind_t result_kind;
    logic [7:0] result_status;
    logic [1:0][COUNT_WIDTH-1:0] result_bytes;
    always_comb begin
        result_kind = ROLE_PROTOCOL;
        result_status = RC_PROTOCOL;
        result_bytes = '0;
        if (!bad_terminal) begin
            if (terminal_publish_status != 0) begin
                result_kind = ROLE_PUBLICATION;
                result_status = RC_PUBLISH_BASE | 8'(terminal_publish_status);
            end else if (cta_success) begin
                result_kind = ROLE_OK;
                result_status = RC_OK;
                result_bytes = {terminal_agg_bytes[2], terminal_agg_bytes[0]};
            end else if (cta_preflight) begin
                result_kind = ROLE_PREFLIGHT;
                result_status = 8'(terminal_agg_status);
            end else if (cta_transfer) begin
                result_kind = ROLE_TRANSFER;
                result_status = 8'(terminal_agg_status);
                result_bytes = {terminal_agg_bytes[2], terminal_agg_bytes[0]};
            end
        end
    end

    // The raw snapshot is not a normalization of the role table. Always
    // retain its full original masks, diagnostics and three byte counters.
    always_ff @(posedge clk) begin
        if (reset || book) begin
            native_q <= '0;
            result_kind_q <= ROLE_PROTOCOL;
            result_status_q <= RC_PROTOCOL;
            result_bytes_q <= '0;
            result_child_q <= '0;
        end else if (terminal_take) begin
            native_q <= '{
                tag: terminal_tag, publish_status: terminal_publish_status,
                publish_committed_bytes: terminal_publish_committed_bytes,
                fetch_valid: terminal_fetch_valid, fetch_status: terminal_fetch_status,
                fetch_meta_beats: terminal_fetch_meta_beats, fetch_corrected: terminal_fetch_corrected,
                child_valid: terminal_child_valid, agg_cta_mask: terminal_agg_cta_mask,
                agg_notified_mask: terminal_agg_notified_mask, agg_outcome: terminal_agg_outcome,
                agg_status: terminal_agg_status, agg_codec_status: terminal_agg_codec_status,
                agg_bytes: terminal_agg_bytes, lease_protocol_fault: terminal_lease_protocol_fault
            };
            result_kind_q <= result_kind;
            result_status_q <= result_status;
            result_bytes_q <= result_bytes;
            result_child_q <= {terminal_agg_cta_mask[2], terminal_agg_cta_mask[0]}
                            & {2{source_child_admitted && terminal_child_valid}};
        end
    end

    always_ff @(posedge clk) begin
        if (reset || book) begin
            event_seen_q <= '0;
            event_delivered_q <= '0;
            role_paid_q <= '0;
            raw_paid_q <= 1'b0;
        end else begin
            event_seen_q <= event_seen_q | event_take;
            event_delivered_q <= event_delivered_q | event_out_fire;
            role_paid_q <= role_paid_q | result_out_fire;
            raw_paid_q <= raw_paid_q || raw_fire;
        end
    end

    wire retire = state_q == S_DELIVER && all_events_delivered && (&(role_paid_q | result_out_fire))
               && (raw_paid_q || raw_fire);
    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= S_IDLE;
            epoch_q <= '0;
            expected_q <= '0;
            attempt_fault_q <= 1'b0;
            protocol_fault <= 1'b0;
        end else begin
            if ((launch_fire && !launch_ready) || unexpected_transport || (terminal_take && bad_terminal))
                protocol_fault <= 1'b1;
            case (state_q)
                S_IDLE: if (book) begin
                    epoch_q <= launch_epoch;
                    expected_q <= launch_expected_bytes;
                    attempt_fault_q <= unexpected_transport;
                    state_q <= S_COLLECT;
                end
                S_COLLECT: begin
                    if (unexpected_transport || launch_fire)
                        attempt_fault_q <= 1'b1;
                    if (terminal_take)
                        state_q <= S_DELIVER;
                end
                S_DELIVER: if (retire)
                    state_q <= S_IDLE;
                S_BLOCKED: begin end
                default: begin
                    state_q <= S_BLOCKED;
                    protocol_fault <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        book |=> lease_active && lease_epoch == $past(launch_epoch));
    assert property (@(posedge clk) disable iff (reset)
        lease_active && !retire |=> lease_active && $stable(lease_epoch));
    assert property (@(posedge clk) disable iff (reset)
        !cta_ready[1] && !(|(event_take & event_seen_q)));
    assert property (@(posedge clk) disable iff (reset)
        raw_valid && !raw_ready |=> raw_valid && $stable(native_q));
    assert property (@(posedge clk) disable iff (reset)
        terminal_take && bad_terminal |=> result_kind_q == ROLE_PROTOCOL
        && result_status_q == RC_PROTOCOL && result_bytes_q == '0);
    assert property (@(posedge clk) disable iff (reset)
        (|role_result_valid) && result_kind_q == ROLE_OK |-> result_status_q == RC_OK
        && native_q.agg_cta_mask == SELECTED && native_q.agg_notified_mask == SELECTED
        && (&event_seen_q) && native_q.agg_bytes[1] == 0 && (&result_child_q));
    assert property (@(posedge clk) disable iff (reset)
        (|role_result_valid) && result_kind_q != ROLE_OK |-> result_status_q != RC_OK);
    for (genvar q = 0; q < 2; ++q) begin : g_checks
        assert property (@(posedge clk) disable iff (reset)
            $rose(event_seen_q[q]) |-> $past(event_take[q]));
        assert property (@(posedge clk) disable iff (reset)
            role_event_valid[q] && !role_event_ready[q] |=> role_event_valid[q]
            && $stable({role_event_epoch[q], role_event_outcome[q], role_event_bytes[q]}));
        assert property (@(posedge clk) disable iff (reset)
            role_result_valid[q] && !role_result_ready[q] |=> role_result_valid[q]
            && $stable({role_result_epoch[q], role_result_kind[q], role_result_status[q],
                        role_result_bytes[q], role_result_child_admitted[q], role_result_event_delivered[q]}));
        assert property (@(posedge clk) disable iff (reset)
            role_result_valid[q] |-> !event_seen_q[q] || role_result_event_delivered[q]);
    end
`endif
endmodule
