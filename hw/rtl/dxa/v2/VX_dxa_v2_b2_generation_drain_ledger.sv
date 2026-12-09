// SPDX-License-Identifier: Apache-2.0

// Passive proof of one active protected two-slot descriptor generation.
// Neither a grant nor an old READY originates here. The binder supplies
// the real paid activation pulse and edges from the exclusive stock path.
module VX_dxa_v2_b2_generation_drain_ledger #(
    parameter logic [63:0] META_BASE = 64'h8000,
    parameter integer AXI_ID_W = 6,
    parameter logic [AXI_ID_W-1:0] AXI_ID = AXI_ID_W'(6'h19)
) (
    input wire clk,
    input wire reset,
    input wire independent_fault,

    input wire generation_fire,
    input wire [31:0] generation_from_epoch,
    input wire [31:0] generation_epoch,
    input wire [63:0] generation_base_ticket,

    input wire ingress_fire,
    input wire [31:0] ingress_page_epoch,
    input wire [63:0] ingress_ticket,
    input wire [31:0] ingress_epoch,
    input wire [7:0] ingress_tag,

    input wire meta_ar_valid,
    input wire meta_ar_ready,
    input wire [63:0] meta_ar_addr,
    input wire [AXI_ID_W-1:0] meta_ar_id,
    input wire [7:0] meta_ar_len,
    input wire [2:0] meta_ar_size,
    input wire [1:0] meta_ar_burst,
    input wire meta_r_valid,
    input wire meta_r_ready,
    input wire [AXI_ID_W-1:0] meta_r_id,
    input wire meta_r_last,
    input wire [1:0] meta_r_resp,

    input wire stage_valid,
    input wire stage_ready,
    input wire [63:0] stage_ticket,
    input wire [31:0] stage_epoch,
    input wire [7:0] stage_tag,

    input wire ingest_rsp_valid,
    input wire ingest_rsp_ready,
    input wire [63:0] ingest_rsp_ticket,
    input wire [31:0] ingest_rsp_epoch,
    input wire [7:0] ingest_rsp_tag,
    input wire [3:0] ingest_rsp_status,
    input wire [1:0] ingest_rsp_meta_beats,
    input wire ingest_rsp_stage_paid,

    input wire dispatch_valid,
    input wire dispatch_ready,
    input wire [63:0] dispatch_ticket,
    input wire [31:0] dispatch_epoch,
    input wire [7:0] dispatch_tag,

    input wire host_valid,
    input wire host_ready,
    input wire [63:0] host_ticket,
    input wire [31:0] host_epoch,
    input wire [7:0] host_tag,
    input wire host_success,
    input wire [1:0] host_first_bresp,
    input wire [1:0] host_second_bresp,
    input wire host_lease_protocol_fault,

    // Original stock retire acceptance, not its speculative VALID or its
    // resulting tail. Stock pays this beside the matching public head.
    input wire retire_fire,
    input wire [63:0] retire_ticket,
    input wire [31:0] retire_epoch,

    input wire [63:0] staged_tail,
    input wire [63:0] qualified_tail,
    input wire [63:0] retired_tail,
    input wire [1:0] slot_live,
    input wire dispatch_owed,
    input wire queue_busy,

    output wire booked,
    output wire [31:0] booked_epoch,
    output wire [63:0] booked_base,
    output wire [63:0] first_ticket,
    output wire [63:0] last_ticket,
    output wire [1:0] ingress_seen,
    output wire [1:0][1:0] metadata_paid,
    output wire [1:0] stage_seen,
    output wire [1:0] ingest_paid,
    output wire [1:0] dispatched,
    output wire [1:0] host_paid,
    output wire [1:0] retire_seen,

    output wire drained_now,
    output wire sealed_valid,
    output wire [31:0] sealed_epoch,
    output wire [63:0] sealed_end_ticket,
    output wire protocol_fault,
    output wire transport_fault,
    output wire terminal_failed,
    output wire pair_intake_checked,
    output wire host_checked_member
);
    localparam logic [64:0] META_END = {1'b0, META_BASE} + 65'd256;
    localparam bit CONFIG_OK = (AXI_ID_W > 0) && (META_BASE[6:0] === 7'd0)
        && ((META_END <= 65'h8000_0000) === 1'b1)
        && (((^AXI_ID) === 1'b0) || ((^AXI_ID) === 1'b1));
    if (!CONFIG_OK) begin : g_bad_config
        initial $fatal(1, "invalid protected descriptor ledger configuration");
    end

    typedef struct packed {
        logic [31:0] epoch;
        logic [7:0] tag;
    } job_t;
    job_t job_q[2];
    logic booked_q, sealed_q;
    logic [31:0] epoch_q, sealed_epoch_q;
    logic [63:0] base_q, first_q, last_q, sealed_end_q;
    logic [1:0] ingress_q, stage_q, ingest_q, ingest_good_q;
    logic [1:0] dispatch_q, host_q, host_good_q, retire_q;
    logic [1:0][1:0] metadata_q;
    logic ar_owed_q, ar_slot_q;
    logic [AXI_ID_W-1:0] ar_id_q;
    logic [1:0] qualification_q;
    logic protocol_q, transport_q, terminal_failed_q;

    function automatic bit known(input logic reduced);
        return (reduced === 1'b0) || (reduced === 1'b1);
    endfunction
    function automatic bit took(input logic valid, input logic ready);
        return (valid === 1'b1) && (ready === 1'b1);
    endfunction
    function automatic bit bad_control(input logic valid, input logic ready);
        return !known(valid) || ((valid === 1'b1) && !known(ready));
    endfunction
    function automatic bit job_match(
        input logic [63:0] seen_ticket,
        input logic [31:0] seen_epoch,
        input logic [7:0] seen_tag,
        input logic [63:0] expected_ticket,
        input job_t expected_job
    );
        return (seen_ticket === expected_ticket) && (seen_epoch === expected_job.epoch)
            && (seen_tag === expected_job.tag);
    endfunction
    function automatic bit ingress_terminal_shape(
        input logic [3:0] status,
        input logic [1:0] beats,
        input logic stage_paid,
        input logic stage_taken,
        input logic [1:0] counted
    );
        if (beats !== counted)
            return 1'b0;
        case (status)
            4'd0: return (beats === 2'd2) && (stage_paid === 1'b1) && stage_taken;
            4'd1, 4'd6: return (beats === 2'd0) && (stage_paid === 1'b0) && !stage_taken;
            4'd2, 4'd5: return (beats <= 2'd1) && (stage_paid === 1'b0) && !stage_taken;
            4'd3, 4'd4: return (beats === 2'd2) && (stage_paid === 1'b0) && !stage_taken;
            default: return 1'b0;
        endcase
    endfunction

    wire live = CONFIG_OK && (reset === 1'b0);
    wire armed = live && booked_q;
    wire first_ingress = (ingress_q == 2'b00);
    wire ingress_slot = !first_ingress;
    wire ingress_expected = first_ingress || ((ingress_q == 2'b01) && ingest_good_q[0]);
    wire ingress_match = ingress_expected && (ingress_page_epoch === epoch_q)
        && (ingress_ticket === (ingress_slot ? last_q : first_q))
        && known(^{ingress_epoch, ingress_tag}) && (ingress_epoch != 32'd0);
    wire ingress_take = armed && (ingress_fire === 1'b1) && ingress_match;

    // P164 serially books one descriptor and delimits its two guarded READs
    // before a later ingest. Fixed AXI ID does not authenticate an unrelated
    // peer: the exclusive original route and the retained slot are required.
    wire intake_a = ingress_q[0] && !ingest_q[0];
    wire intake_b = ingress_q[1] && !ingest_q[1];
    wire intake_slot = intake_b;
    wire intake_owned = intake_a != intake_b;
    wire [63:0] intake_ticket = intake_slot ? last_q : first_q;
    wire [1:0] intact_reads = metadata_q[intake_slot];
    wire [63:0] expected_ar = META_BASE + (intake_slot ? 64'd128 : 64'd0)
        + ((intact_reads == 2'd1) ? 64'd64 : 64'd0);
    wire ar_edge = took(meta_ar_valid, meta_ar_ready);
    wire r_edge = took(meta_r_valid, meta_r_ready);
    wire ar_match = intake_owned && !ar_owed_q && (intact_reads < 2'd2)
        && (meta_ar_addr === expected_ar) && (meta_ar_id === AXI_ID)
        && (meta_ar_len === 8'd0) && (meta_ar_size === 3'd6) && (meta_ar_burst === 2'd1);
    wire ar_take = armed && ar_edge && ar_match;
    wire r_match = ar_owed_q && intake_owned && (ar_slot_q === intake_slot)
        && (meta_r_id === ar_id_q) && (meta_r_last === 1'b1) && known(^meta_r_resp);
    wire r_take = armed && r_edge && r_match;
    wire r_good = (meta_r_resp === 2'd0);

    wire stage_edge = took(stage_valid, stage_ready);
    wire stage_match = intake_owned && !ar_owed_q && (intact_reads == 2'd2)
        && !stage_q[intake_slot] && job_match(stage_ticket, stage_epoch, stage_tag, intake_ticket, job_q[intake_slot]);
    wire stage_take = armed && stage_edge && stage_match;
    wire ingest_edge = took(ingest_rsp_valid, ingest_rsp_ready);
    wire ingest_rsp_match = intake_owned && !ar_owed_q
        && job_match(ingest_rsp_ticket, ingest_rsp_epoch, ingest_rsp_tag, intake_ticket, job_q[intake_slot])
        && ingress_terminal_shape(ingest_rsp_status, ingest_rsp_meta_beats,
                                  ingest_rsp_stage_paid, stage_q[intake_slot], intact_reads);
    wire ingest_pay = armed && ingest_edge && ingest_rsp_match;
    wire ingest_good = (ingest_rsp_status === 4'd0);

    wire front_slot = retire_q[0];
    wire [63:0] head_ticket = front_slot ? last_q : first_q;
    wire front_live = (retire_q != 2'b11) && stage_q[front_slot] && ingest_good_q[front_slot];
    wire dispatch_edge = took(dispatch_valid, dispatch_ready);
    wire dispatch_match = front_live && !dispatch_q[front_slot]
        && (dispatch_owed === 1'b0) && ((qualified_tail === last_q)
                                     || (!front_slot && (qualified_tail === first_q)))
        && job_match(dispatch_ticket, dispatch_epoch, dispatch_tag, head_ticket, job_q[front_slot]);
    wire dispatch_take = armed && dispatch_edge && dispatch_match;
    wire host_edge = took(host_valid, host_ready);
    wire host_transport_ok = (host_first_bresp === 2'd0) && (host_second_bresp === 2'd0);
    wire host_shape = known(^{host_success, host_first_bresp, host_second_bresp, host_lease_protocol_fault})
        && ((host_success === 1'b0) || (host_transport_ok && (host_lease_protocol_fault === 1'b0)));
    wire host_match = front_live && dispatch_q[front_slot] && !host_q[front_slot]
        && (dispatch_owed === 1'b1) && host_shape
        && job_match(host_ticket, host_epoch, host_tag, head_ticket, job_q[front_slot]);
    wire host_take = armed && host_edge && host_match;
    wire host_good = host_transport_ok && (host_success === 1'b1) && (host_lease_protocol_fault === 1'b0);
    wire retire_match = host_take && host_transport_ok && (host_lease_protocol_fault === 1'b0)
        && (retire_ticket === host_ticket) && (retire_epoch === host_epoch);
    wire retire_take = armed && (retire_fire === 1'b1) && retire_match;

    // Verify the observed queue frontier against separately accepted actions.
    // No current raw address, READY, empty bit, or historic tail can create
    // a job. Relative qualification permits the existing stock observation
    // of HI commit before its independent B/report is paid.
    wire [1:0] stage_ordinal = stage_q[1] ? 2'd2 : (stage_q[0] ? 2'd1 : 2'd0);
    wire [1:0] retire_ordinal = retire_q[1] ? 2'd2 : (retire_q[0] ? 2'd1 : 2'd0);
    wire [1:0] qualified_ordinal = (qualified_tail === last_q) ? 2'd2
        : ((qualified_tail === first_q) ? 2'd1 : 2'd0);
    wire qualified_in_range = (qualified_tail === base_q)
        || (qualified_tail === first_q) || (qualified_tail === last_q);
    wire [63:0] witnessed_stage = stage_q[1] ? last_q : (stage_q[0] ? first_q : base_q);
    wire [63:0] witnessed_retire = retire_q[1] ? last_q : (retire_q[0] ? first_q : base_q);
    wire [1:0] witnessed_slots = stage_q & ~retire_q;
    wire witnessed_owed = |(dispatch_q & ~retire_q);
    wire frontier_match = (staged_tail === witnessed_stage) && (retired_tail === witnessed_retire)
        && (slot_live === witnessed_slots) && (dispatch_owed === witnessed_owed)
        && (queue_busy === (|witnessed_slots)) && qualified_in_range
        && (qualified_ordinal <= stage_ordinal) && (qualified_ordinal >= retire_ordinal)
        && (qualified_ordinal >= qualification_q);

    wire transport_now = (independent_fault !== 1'b0)
        || (r_take && !r_good) || (host_take && !host_transport_ok);
    wire terminal_now = (r_take && !r_good) || (ingest_pay && !ingest_good) || (host_take && !host_good);
    wire observed_bad = armed && (!frontier_match
        || !known(^{ingress_fire, retire_fire})
        || ((ingress_fire === 1'b1) && !ingress_match)
        || bad_control(meta_ar_valid, meta_ar_ready) || (ar_edge && !ar_match)
        || bad_control(meta_r_valid, meta_r_ready) || (r_edge && !r_match)
        || bad_control(stage_valid, stage_ready) || (stage_edge && !stage_match)
        || bad_control(ingest_rsp_valid, ingest_rsp_ready) || (ingest_edge && !ingest_rsp_match)
        || bad_control(dispatch_valid, dispatch_ready) || (dispatch_edge && !dispatch_match)
        || bad_control(host_valid, host_ready) || (host_edge && !host_match)
        || ((retire_fire === 1'b1) && !retire_match));

    wire quiet = (meta_ar_valid === 1'b0) && (meta_r_valid === 1'b0)
        && (stage_valid === 1'b0) && (ingest_rsp_valid === 1'b0)
        && (dispatch_valid === 1'b0) && (host_valid === 1'b0)
        && (ingress_fire === 1'b0) && (retire_fire === 1'b0)
        && (slot_live === 2'b00) && (dispatch_owed === 1'b0) && (queue_busy === 1'b0)
        && !ar_owed_q;
    wire pair_drained = armed && quiet && frontier_match
        && (ingress_q == 2'b11) && (metadata_q == {2'd2, 2'd2}) && (stage_q == 2'b11)
        && (ingest_good_q == 2'b11) && (dispatch_q == 2'b11) && (host_good_q == 2'b11)
        && (retire_q == 2'b11) && (qualified_tail === last_q);
    wire safe_history = !protocol_q && !transport_q && !terminal_failed_q
        && !observed_bad && !transport_now && !terminal_now;

    wire [64:0] candidate_first = {1'b0, generation_base_ticket} + 65'd64;
    wire [64:0] candidate_last = {1'b0, generation_base_ticket} + 65'd128;
    wire generation_shape = known(^{generation_from_epoch, generation_epoch, generation_base_ticket})
        && (generation_epoch > generation_from_epoch) && (generation_base_ticket[6:0] === 7'd0)
        && !candidate_first[64] && !candidate_last[64] && quiet
        && (staged_tail === generation_base_ticket) && (qualified_tail === generation_base_ticket)
        && (retired_tail === generation_base_ticket)
        && (booked_q ? (pair_drained && (generation_from_epoch === epoch_q)
                                       && (generation_base_ticket === last_q))
                     : (generation_from_epoch === 32'd0));
    wire generation_bad = (generation_fire !== 1'b0)
        && ((generation_fire !== 1'b1) || !generation_shape);
    wire generation_take = live && (generation_fire === 1'b1) && generation_shape && safe_history;

    assign booked = armed;
    assign booked_epoch = booked ? epoch_q : '0;
    assign booked_base = booked ? base_q : '0;
    assign first_ticket = booked ? first_q : '0;
    assign last_ticket = booked ? last_q : '0;
    assign ingress_seen = booked ? ingress_q : '0;
    assign metadata_paid = booked ? metadata_q : '0;
    assign stage_seen = booked ? stage_q : '0;
    assign ingest_paid = booked ? ingest_q : '0;
    assign dispatched = booked ? dispatch_q : '0;
    assign host_paid = booked ? host_q : '0;
    assign retire_seen = booked ? retire_q : '0;

    // This predicate has no dependence on the successor's activation pulse.
    // A future composer can use it to qualify that pulse without feedback.
    assign drained_now = pair_drained && safe_history;
    assign sealed_valid = live && sealed_q;
    assign sealed_epoch = sealed_valid ? sealed_epoch_q : '0;
    assign sealed_end_ticket = sealed_valid ? sealed_end_q : '0;
    assign protocol_fault = live && protocol_q;
    assign transport_fault = live && transport_q;
    assign terminal_failed = live && terminal_failed_q;

    // Pre-POST evidence for the currently booked pair, not for an older
    // sealed generation. A raw offer is not quiet even when READY is low.
    // The composer still owns the scope check and fresh POST admission.
    assign pair_intake_checked = armed
        && (ingress_q === 2'b11) && (metadata_q === {2'd2, 2'd2})
        && (stage_q === 2'b11) && (ingest_q === 2'b11) && (ingest_good_q === 2'b11)
        && (meta_ar_valid === 1'b0) && (meta_r_valid === 1'b0)
        && (stage_valid === 1'b0) && (ingest_rsp_valid === 1'b0);

    // Only retained checked job identity. Neither host handshake nor a
    // later fault changes this membership; this does not grant or retire.
    assign host_checked_member = armed
        && (((ingest_good_q[0] === 1'b1)
             && job_match(host_ticket, host_epoch, host_tag, first_q, job_q[0]))
         || ((ingest_good_q[1] === 1'b1)
             && job_match(host_ticket, host_epoch, host_tag, last_q, job_q[1])));

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            {booked_q, epoch_q, base_q, first_q, last_q} <= '0;
            {sealed_q, sealed_epoch_q, sealed_end_q} <= '0;
            {protocol_q, transport_q, terminal_failed_q} <= '0;
            {ingress_q, stage_q, ingest_q, ingest_good_q} <= '0;
            {dispatch_q, host_q, host_good_q, retire_q} <= '0;
            {metadata_q, ar_owed_q, ar_slot_q, ar_id_q, qualification_q} <= '0;
            job_q[0] <= '0;
            job_q[1] <= '0;
        end else if (live) begin
            if (generation_bad || observed_bad) protocol_q <= 1'b1;
            if (transport_now) transport_q <= 1'b1;
            if (terminal_now) terminal_failed_q <= 1'b1;
            if (drained_now) begin
                sealed_q <= 1'b1;
                sealed_epoch_q <= epoch_q;
                sealed_end_q <= last_q;
            end
            if (generation_take) begin
                booked_q <= 1'b1;
                epoch_q <= generation_epoch;
                base_q <= generation_base_ticket;
                first_q <= candidate_first[63:0];
                last_q <= candidate_last[63:0];
                {ingress_q, stage_q, ingest_q, ingest_good_q} <= '0;
                {dispatch_q, host_q, host_good_q, retire_q} <= '0;
                {metadata_q, ar_owed_q, ar_slot_q, ar_id_q, qualification_q} <= '0;
                job_q[0] <= '0;
                job_q[1] <= '0;
            end else if (booked_q) begin
                if (frontier_match) qualification_q <= qualified_ordinal;
                if (ingress_take) begin
                    ingress_q[ingress_slot] <= 1'b1;
                    job_q[ingress_slot] <= '{epoch: ingress_epoch, tag: ingress_tag};
                end
                if (ar_take) begin
                    ar_owed_q <= 1'b1;
                    ar_slot_q <= intake_slot;
                    ar_id_q <= meta_ar_id;
                end
                if (r_take) begin
                    ar_owed_q <= 1'b0;
                    if (r_good) metadata_q[ar_slot_q] <= metadata_q[ar_slot_q] + 2'd1;
                end
                if (stage_take) stage_q[intake_slot] <= 1'b1;
                if (ingest_pay) begin
                    ingest_q[intake_slot] <= 1'b1;
                    ingest_good_q[intake_slot] <= ingest_good;
                end
                if (dispatch_take) dispatch_q[front_slot] <= 1'b1;
                if (host_take) begin
                    host_q[front_slot] <= 1'b1;
                    host_good_q[front_slot] <= host_good;
                end
                if (retire_take) retire_q[front_slot] <= 1'b1;
            end
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        generation_take |=> booked && (booked_epoch == $past(generation_epoch))
        && (first_ticket == $past(candidate_first[63:0])) && (last_ticket == $past(candidate_last[63:0]))
        && !(|{ingress_seen, metadata_paid, stage_seen, ingest_paid, dispatched, host_paid, retire_seen}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        generation_take && booked |-> drained_now && !ingress_take && !retire_take);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        generation_take && booked |=> sealed_valid && (sealed_epoch == $past(booked_epoch))
        && (sealed_end_ticket == $past(last_ticket)));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        !generation_take && !(r_take && r_good) |=> $stable(metadata_paid));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        !generation_take && !host_take && !retire_take |=> $stable({host_paid, retire_seen}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        retire_take |-> host_take && dispatch_owed);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        !drained_now |=> $stable({sealed_valid, sealed_epoch, sealed_end_ticket}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        (protocol_fault || transport_fault || terminal_failed) |-> !drained_now && !generation_take);
`endif
endmodule
