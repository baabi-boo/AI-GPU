#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Introduce optional collector detachment in the exact mounted P121 pair."""

import argparse
import json
from hashlib import sha256
from pathlib import Path


OLD = "VX_dxa_v2_rv64_guarded_role_pair_service_abort_tombstone"
NEW = "VX_dxa_rv64_guarded_pair_detach_receipts"
PIN = "2ff958a7dd6aea6cdd1415795354c76056b694be99b5571d09fef3e9c90a628d"

PORTS = """    input wire detach_pair_host_paid,
    input wire detach_pair_current_safe,
    input wire detach_pair_hard_fault,

    input wire detach_pair_apply,
    input wire detach_pair_permit,
    output wire detach_pair_ready,
    output wire detach_pair_take,
    input wire [TAG_WIDTH-1:0] detach_pair_epoch,
    input wire [1:0][31:0] detach_pair_seq,
    input wire [2:0] detach_pair_role_mask,
    input wire [31:0] detach_pair_source_base,
    input wire [31:0] detach_pair_source_end,
    input wire [31:0] detach_pair_metadata_base,
    input wire [31:0] detach_pair_metadata_end,

    output wire [2:0] detach_pair_capture_mask,
    output wire detach_pair_detached,
    output wire detach_pair_source_collected,
    output wire detach_pair_raw_withdrawn,
    output logic detach_pair_integrity_fault,

    output wire detach_pair_ack_valid,
    input wire detach_pair_ack_ready,
    output wire [TAG_WIDTH-1:0] detach_pair_ack_epoch,
    output wire [1:0][31:0] detach_pair_ack_seq,
    output wire [2:0] detach_pair_ack_role_mask,
    output wire [31:0] detach_pair_ack_source_base,
    output wire [31:0] detach_pair_ack_source_end,
    output wire [31:0] detach_pair_ack_metadata_base,
    output wire [31:0] detach_pair_ack_metadata_end,
    output wire [2:0] detach_pair_ack_before_mask,
    output wire [2:0] detach_pair_ack_after_mask,
    output wire [1:0] detach_pair_ack_status
"""

OLD_STATES = """    typedef enum logic [2:0] {
        S_IDLE, S_ARM, S_COLLECT, S_RESPONSE, S_RETIRE, S_FAILED, S_BLOCKED, S_ABORTED
    } state_t;
"""
NEW_STATES = """    typedef enum logic [3:0] {
        S_IDLE = 4'd0, S_ARM = 4'd1, S_COLLECT = 4'd2, S_RESPONSE = 4'd3,
        S_RETIRE = 4'd4, S_FAILED = 4'd5, S_BLOCKED = 4'd6, S_ABORTED = 4'd7,
        S_ABORTED_RECEIPTS_DETACHED = 4'd8
    } state_t;
"""

ABORT_BODY = """raw_q.tag == epoch_q && raw_q.publish_status == 0
                         && raw_q.publish_committed_bytes == 8'd128
                         && raw_q.fetch_valid && raw_q.fetch_status == 0 && raw_q.fetch_meta_beats == 2
                         && raw_q.child_valid && raw_q.agg_cta_mask == SELECTED
                         && raw_q.agg_notified_mask == SELECTED && raw_q.agg_outcome == CTA_TRANSFER
                         && raw_q.agg_status == 4'd3 && raw_q.agg_codec_status == 0
                         && !raw_q.lease_protocol_fault
                         && member_q[0].projected && member_q[1].projected
                         && member_q[0].kind == ROLE_TRANSFER && member_q[1].kind == ROLE_TRANSFER
                         && member_q[0].status == 8'd3 && member_q[1].status == 8'd3
                         && member_q[0].seq == seq_q[0] && member_q[1].seq == seq_q[1]"""
ABORT_HEAD = """    wire paid_abort_scope = state_q == S_FAILED && !rsp_success_q && !rsp_valid
                         && captured_raw_q && (&captured_members_q) && source_collected
"""

PRIVATE_FAULT = "    wire private_fault_now = source_fault_now || member_fault_now || (|wrong_projected_bytes);\n"
PRIVATE_CHECK = """    // The existing canonical body is shared with P121 without changing its
    // old acceptance predicate. Detached evidence remains immutable and
    // checked even after the real capture-valid bits have been drained.
    wire abort_receipt_body = """ + ABORT_BODY + """;
    wire detachable_receipt_body = abort_receipt_body && raw_q.agg_bytes[1] == 0
        && member_q[0].bytes == 32'(raw_q.agg_bytes[0]) && member_q[1].bytes == 32'(raw_q.agg_bytes[2])
        && raw_q.agg_bytes[0] <= job_q.expected_bytes && raw_q.agg_bytes[2] <= job_q.expected_bytes;
    wire private_fault_now = source_fault_now || member_fault_now || (|wrong_projected_bytes)
        || (state_q == S_ABORTED_RECEIPTS_DETACHED && !detachable_receipt_body);
"""

RULE = """    // P66's actual host payment allows the old inner answer to withdraw;
    // inner READY may stay high and has no debt or detachment-authority value.
    // This boundary also observes no raw P41/P62 or role offer and checks the
    // actual c4-c6 request/response signals, not a global controller drain.
    assign detach_pair_capture_mask = reset ? '0 : {captured_raw_q,captured_members_q};
    assign detach_pair_detached = !reset && state_q == S_ABORTED_RECEIPTS_DETACHED;
    assign detach_pair_source_collected = !reset && source_collected;
    assign detach_pair_raw_withdrawn = !reset && !rsp_valid && !native_rsp_valid && !projection_raw_valid
        && !(|member_done_valid) && !(|role_result_valid) && !(|role_event_valid) && !(|cta_valid);

    wire detach_pair_owned_now = (&abort_pair_execution_quiesced) && (&member_owned)
        && (&member_admitted) && (&member_claimed) && (&member_program_acked) && (&member_owner_drained)
        && (&member_quarantined) && (&member_expect_applied) && (&member_arrive_applied)
        && !(|member_wait_applied) && !(|member_txbar_applied);
    wire detach_pair_retained_now = !reset && detach_pair_host_paid && !rsp_success_q
        && detach_pair_current_safe && !detach_pair_hard_fault && !detach_pair_integrity_fault
        && detach_pair_source_collected && detach_pair_raw_withdrawn && detach_pair_owned_now
        && !(|guard_req_valid) && !(|guard_rsp_valid) && !held_publish_q && !publish_valid
        && !private_fault_now && !active_fault_q && !group_protocol_fault
        && !(|member_protocol_fault) && !(|mailbox_protocol_fault) && !projector_protocol_fault
        && !service_lease_protocol_fault && !publish_protocol_fault && !fetch_protocol_fault
        && !payload_guard_protocol_fault && !receiver_protocol_fault && !dispatch_protocol_fault
        && detachable_receipt_body;
    wire detach_pair_exact = detach_pair_epoch == epoch_q && detach_pair_seq == seq_q
        && detach_pair_role_mask == SELECTED
        && detach_pair_source_base == job_q.payload_window_base && detach_pair_source_end == job_q.payload_window_end
        && detach_pair_metadata_base == job_q.desc_window_base && detach_pair_metadata_end == job_q.desc_window_end;
    assign detach_pair_ready = state_q == S_ABORTED && detach_pair_retained_now && detach_pair_exact
        && (&detach_pair_capture_mask);
    assign detach_pair_take = detach_pair_apply && detach_pair_permit && detach_pair_ready;

    logic detach_observe_q, detach_ack_q;
    logic [2:0] detach_before_q, detach_after_q;
    assign detach_pair_ack_valid = !reset && detach_ack_q;
    assign detach_pair_ack_epoch = detach_pair_ack_valid ? epoch_q : '0;
    assign detach_pair_ack_seq = detach_pair_ack_valid ? seq_q : '0;
    assign detach_pair_ack_role_mask = detach_pair_ack_valid ? SELECTED : '0;
    assign detach_pair_ack_source_base = detach_pair_ack_valid ? job_q.payload_window_base : '0;
    assign detach_pair_ack_source_end = detach_pair_ack_valid ? job_q.payload_window_end : '0;
    assign detach_pair_ack_metadata_base = detach_pair_ack_valid ? job_q.desc_window_base : '0;
    assign detach_pair_ack_metadata_end = detach_pair_ack_valid ? job_q.desc_window_end : '0;
    assign detach_pair_ack_before_mask = detach_pair_ack_valid ? detach_before_q : '0;
    assign detach_pair_ack_after_mask = detach_pair_ack_valid ? detach_after_q : '0;
    assign detach_pair_ack_status = 2'd0; // Meaningful only while valid.

    always_ff @(posedge clk) begin
        if (reset) begin
            detach_observe_q <= 1'b0;
            detach_ack_q <= 1'b0;
            detach_before_q <= '0;
            detach_after_q <= '0;
            detach_pair_integrity_fault <= 1'b0;
        end else begin
            if (detach_pair_ack_valid && detach_pair_ack_ready)
                detach_ack_q <= 1'b0;
            if (detach_pair_apply && !detach_pair_take)
                detach_pair_integrity_fault <= 1'b1;
            if (detach_pair_take) begin
                detach_before_q <= detach_pair_capture_mask;
                detach_observe_q <= 1'b1;
            end
            if (detach_observe_q) begin
                detach_observe_q <= 1'b0;
                if ((&detach_before_q) && detach_pair_detached && detach_pair_capture_mask == 0
                    && detach_pair_retained_now && !detach_pair_apply) begin
                    detach_after_q <= detach_pair_capture_mask;
                    detach_ack_q <= 1'b1;
                end else begin
                    // Actual collector validity is not restored by an
                    // observation failure. Do not invent a success receipt.
                    detach_pair_integrity_fault <= 1'b1;
                end
            end
        end
    end

"""

ASSERTS = """    assert property (@(posedge clk) disable iff (reset)
        detach_pair_take |-> state_q == S_ABORTED && detach_pair_capture_mask == 3'b111
        && detach_pair_retained_now && detach_pair_exact && !detach_pair_ack_valid
        && !bind_fire && !publish_fire && !abort_pair_commit && !group_retire_fire && !raw_fire && member_fire == 0);
    assert property (@(posedge clk) disable iff (reset)
        detach_pair_take |=> detach_pair_detached && detach_pair_capture_mask == 0 && member_settled == 0
        && detach_observe_q && !detach_pair_ack_valid && group_quarantined && lease_active
        && (&abort_pair_execution_quiesced) && $stable({epoch_q,seq_q,job_q,raw_q,member_q[0],member_q[1]}));
    assert property (@(posedge clk) disable iff (reset)
        detach_pair_detached |-> lease_active && group_quarantined && (&abort_pair_execution_quiesced)
        && detach_pair_capture_mask == 0 && member_settled == 0
        && !bind_ready && !publish_valid && !rsp_valid && !abort_pair_ready && !group_retire_fire);
    assert property (@(posedge clk) disable iff (reset)
        detach_pair_detached |=> detach_pair_detached && $stable({epoch_q,seq_q,job_q,raw_q,member_q[0],member_q[1]}));
    assert property (@(posedge clk) disable iff (reset)
        detach_pair_detached && !detachable_receipt_body |-> private_fault_now);
    assert property (@(posedge clk) disable iff (reset)
        detach_pair_detached && (|wrong_projected_bytes) |=> group_protocol_fault);
    assert property (@(posedge clk) disable iff (reset)
        detach_observe_q |-> detach_pair_detached && detach_before_q == 3'b111 && !detach_pair_ack_valid);
    assert property (@(posedge clk) disable iff (reset)
        detach_observe_q && detach_pair_capture_mask == 0 && detach_pair_retained_now && !detach_pair_apply
        |=> detach_pair_ack_valid && detach_pair_ack_before_mask == 3'b111 && detach_pair_ack_after_mask == 0);
    assert property (@(posedge clk) disable iff (reset)
        detach_observe_q && (!detach_pair_retained_now || detach_pair_apply || detach_pair_capture_mask != 0)
        |=> !detach_pair_ack_valid && detach_pair_integrity_fault && detach_pair_detached);
    assert property (@(posedge clk) disable iff (reset)
        detach_pair_ack_valid |-> detach_pair_detached && detach_pair_ack_before_mask == 3'b111
        && detach_pair_ack_after_mask == 0 && detach_pair_ack_status == 2'd0);
    assert property (@(posedge clk) disable iff (reset)
        detach_pair_ack_valid && !detach_pair_ack_ready |=> detach_pair_ack_valid
        && $stable({detach_pair_ack_epoch,detach_pair_ack_seq,detach_pair_ack_role_mask,
                    detach_pair_ack_source_base,detach_pair_ack_source_end,
                    detach_pair_ack_metadata_base,detach_pair_ack_metadata_end,
                    detach_pair_ack_before_mask,detach_pair_ack_after_mask,detach_pair_ack_status}));
"""


def project(raw):
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("expected exact mounted P121 pair service/collector")
    s = raw.decode("ascii")
    port = "    output wire payload_hbm_corrected_pulse\n"
    quarantine = "                            || state_q == S_BLOCKED || state_q == S_FAILED || state_q == S_ABORTED\n"
    commit = "    assign abort_pair_commit = abort_pair_valid && abort_pair_ready && abort_pair_permit;\n"
    compare = """        assign wrong_projected_bytes[r] = captured_raw_q && captured_members_q[r]
                                        && data_projection && !projection_matches;
"""
    both = """        end else begin
            captured_members_q <= captured_members_q | member_fire;
"""
    state = "                S_BLOCKED, S_ABORTED: begin end\n"
    old_tomb = "        (|abort_pair_execution_quiesced) |-> state_q == S_ABORTED\n"
    end_guard = "`endif\nendmodule\n"
    edits = (
        ("module " + OLD + " ", "module " + NEW + " "),
        (port, port.rstrip("\n") + ",\n\n" + PORTS),
        (OLD_STATES, NEW_STATES),
        (PRIVATE_FAULT, PRIVATE_CHECK),
        (quarantine, quarantine + "                            || state_q == S_ABORTED_RECEIPTS_DETACHED\n"),
        (ABORT_HEAD + "                         && " + ABORT_BODY + ";\n",
         ABORT_HEAD + "                         && abort_receipt_body;\n"),
        (commit, commit + "\n" + RULE.rstrip("\n") + "\n"),
        (compare, """        assign wrong_projected_bytes[r] = ((captured_raw_q && captured_members_q[r])
                                            || state_q == S_ABORTED_RECEIPTS_DETACHED)
                                        && data_projection && !projection_matches;
"""),
        (both, """        end else if (detach_pair_take) begin
            captured_raw_q <= 1'b0;
            captured_members_q <= '0;
""" + both),
        (state, """                S_ABORTED: if (detach_pair_take)
                    state_q <= S_ABORTED_RECEIPTS_DETACHED;
                S_BLOCKED, S_ABORTED_RECEIPTS_DETACHED: begin end
"""),
        (old_tomb, """        (|abort_pair_execution_quiesced) |-> (state_q == S_ABORTED || state_q == S_ABORTED_RECEIPTS_DETACHED)
"""),
        (end_guard, ASSERTS + end_guard),
    )
    for old, new in edits:
        if s.count(old) != 1 or new in s:
            raise ValueError("missing or duplicate mounted P121 replacement site")
        s = s.replace(old, new, 1)
    inverse = s
    for old, new in reversed(edits):
        if inverse.count(new) != 1:
            raise ValueError("missing or duplicate mounted P121 inverse site")
        inverse = inverse.replace(new, old, 1)
    if inverse.encode("ascii") != raw:
        raise ValueError("detachment projection did not reconstruct exact mounted P121")
    return s.encode("ascii"), len(edits)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("source", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    if args.out.name != NEW + ".sv":
        cli.error(f"expected exact projected module file {NEW}.sv")
    body, edits = project(args.source.read_bytes())
    with args.out.open("xb") as f:
        f.write(body)
    print(json.dumps({"input": PIN, "output": sha256(body).hexdigest(), "edits": edits,
                      "inverse": True, "file": args.out.name}, sort_keys=True))


if __name__ == "__main__":
    main()
