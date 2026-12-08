#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project an optional FAILED_HELD transition onto the exact 128-byte lender and pair."""

import argparse
import json
from hashlib import sha256
from pathlib import Path


OWNER_BEFORE = "VX_dxa_v2_guarded_host_fill_burst_owner"
PAIR_BEFORE = "VX_dxa_v2_guarded_host_fill_pair"
OWNER = "VX_dxa_fill_burst_owner_failed_hold"
PAIR = "VX_dxa_fill_pair_failed_hold"
OWNER_SHA = "4113fc5f768ad6d6099945933ec62253bae115dcad1063214c1e63adeccfcda6"
PAIR_SHA = "14bf14d78e0644e331792cc665f5ad47a70ac7b4dc2c6b0dd5de8dc5375631b6"


OWNER_PORTS = """    input  wire        failed_hold_valid,
    output wire        failed_hold_ready,
    input  wire [31:0] failed_hold_source_epoch,
    input  wire [31:0] failed_hold_source_base,
    input  wire [31:0] failed_hold_source_end,
    input  wire        failed_hold_expected_transport,
    input  wire        failed_hold_hard_fault,
    output wire        failed_hold_taken,
    output wire        source_loaned,
    output wire        source_failed_held
"""

OWNER_RULE = """    // No healthy escape from the old loan. This exception is scoped to
    // its genuine expected binder quarantine, never to the merged unsafe
    // predicate. The pair independently proves the actual no-new-debt
    // boundary and hard-fault origins before applying the one pulse.
    // A denied held ARM owns nothing and is not a competing acceptance.
    assign source_loaned = !reset && state_q == LOANED;
    assign source_failed_held = !reset && state_q == FAILED_HELD;
    assign failed_hold_ready = source_loaned && SHAPE_OK && media_open
        && failed_hold_expected_transport && transport_fault && transport_fault_q
        && !failed_hold_hard_fault && !protocol_now && !protocol_fault
        && source_prepared && source_write_paid_mask == 2'b11 && source_b_paid
        && w_count_q == 2'd2 && status_q == FILL_TRANSPORT && !loan_held_q
        && failed_hold_source_epoch == epoch_q && failed_hold_source_epoch != 0
        && failed_hold_source_base == SOURCE_BASE && failed_hold_source_end == SOURCE_END[31:0]
        && !arm_fire && !aw_fire && !w_fire && !b_fire && !fill_capture_fire
        && !fill_req_fire && !fill_rsp_fire && !bind_valid && !loan_valid && !loan_release_valid;
    assign failed_hold_taken = failed_hold_valid && failed_hold_ready;

"""

OWNER_ASSERT = """    assert property (@(posedge clk) disable iff (reset)
        failed_hold_taken |-> source_loaned && source_prepared && source_b_paid
        && source_write_paid_mask == 2'b11 && !release_take && !release_fire);
    assert property (@(posedge clk) disable iff (reset)
        failed_hold_taken |=> source_failed_held && !source_loaned && !source_prepared
        && $stable({epoch_q,w_count_q,write_paid_q,b_paid_q}));
    assert property (@(posedge clk) disable iff (reset)
        source_failed_held |-> lease_active && quarantined && !source_prepared && source_b_paid
        && source_write_paid_mask == 2'b11 && !arm_ready && !bind_ready && !loan_valid
        && !loan_release_ready && !release_fire && !permit_source_fill);
    assert property (@(posedge clk) disable iff (reset)
        source_failed_held |=> source_failed_held);
"""

PAIR_PORTS = """    // VALID && PERMIT with READY is one qualified synchronous pulse.
    // READY never depends on either new input or changes a legacy READY.
    input  wire        failed_hold_valid,
    output wire        failed_hold_ready,
    input  wire        failed_hold_permit,
    input  wire        failed_hold_slot,
    input  wire [31:0] failed_hold_source_epoch,
    input  wire [31:0] failed_hold_group_epoch,
    input  wire [31:0] failed_hold_source_base,
    input  wire [31:0] failed_hold_source_end,

    input  wire        failed_scope_live,
    input  wire        failed_scope_slot,
    input  wire [31:0] failed_scope_source_epoch,
    input  wire [31:0] failed_scope_group_epoch,
    input  wire [31:0] failed_scope_source_base,
    input  wire [31:0] failed_scope_source_end,
    input  wire [1:0]  failed_expected_quarantine,
    input  wire        failed_hard_fault,

    output wire [1:0]  source_loaned,
    output wire [1:0]  source_failed_held,
    output wire        failed_hold_taken,
    output wire        failed_hold_integrity_fault,
    output wire        failed_hold_ack_valid,
    input  wire        failed_hold_ack_ready,
    output wire        failed_hold_ack_slot,
    output wire [31:0] failed_hold_ack_source_epoch,
    output wire [31:0] failed_hold_ack_group_epoch,
    output wire [31:0] failed_hold_ack_source_base,
    output wire [31:0] failed_hold_ack_source_end,
    output wire [1:0]  failed_hold_ack_before_prepared,
    output wire [1:0]  failed_hold_ack_after_prepared,
    output wire [1:0]  failed_hold_ack_status
"""

PAIR_RULE = """    // Keep the legacy observer and its arbitration completely upstream
    // of this optional synchronous cut. The expected input is the real
    // old selected binder fault only, not a waiver for merged hard bits.
    typedef struct packed {
        logic slot;
        logic [31:0] source_epoch;
        logic [31:0] group_epoch;
        logic [31:0] source_base;
        logic [31:0] source_end;
    } failed_scope_t;
    typedef struct packed {
        logic [1:0] prepared;
        logic [1:0] loaned;
        logic [1:0] failed_held;
        logic [1:0] lease;
        logic [1:0][31:0] epoch;
        logic [1:0] quarantine;
        logic [1:0] b_paid;
        logic [1:0][1:0] write_mask;
        logic [1:0][3:0] status;
    } failed_records_t;

    failed_scope_t failed_owner_q;
    failed_records_t failed_before_q;
    logic failed_seen_q, failed_check_q, failed_ack_q, failed_bad_q;
    logic [1:0] failed_after_prepared_q;
    wire [1:0] failed_slot_ready, failed_slot_taken;
    wire failed_scope_t failed_offer = {
        failed_hold_slot, failed_hold_source_epoch, failed_hold_group_epoch,
        failed_hold_source_base, failed_hold_source_end
    };
    wire failed_scope_t failed_current_scope = {
        failed_scope_slot, failed_scope_source_epoch, failed_scope_group_epoch,
        failed_scope_source_base, failed_scope_source_end
    };
    wire failed_records_t failed_records = {
        source_prepared, source_loaned, source_failed_held, lease_active, lease_epoch,
        quarantined, source_b_paid, source_write_paid_mask, fill_status
    };
    wire [1:0] failed_candidate_mask = failed_hold_slot ? 2'b10 : 2'b01;
    wire [1:0] failed_owned_mask = failed_owner_q.slot ? 2'b10 : 2'b01;
    wire failed_pair_hard = failed_hard_fault || common_transport_fault || common_protocol_fault
        || common_protocol_now || (|protocol_fault);
    wire failed_pair_quiet = !reset && SHAPE_OK && media_open && !failed_pair_hard
        && !bulk_aw_active_q && !aw_fire && !w_fire && !b_fire
        && !(|fill_capture_fire) && !fill_req_fire && !fill_rsp_fire && !(|permit_source_fill)
        && !(|(arm_valid & arm_ready)) && !(|bind_valid) && !(|loan_valid)
        && !(|loan_release_valid) && !(|release_fire);
    wire failed_apply_shape = failed_scope_live && failed_offer == failed_current_scope
        && failed_hold_source_epoch != 0 && failed_hold_group_epoch != 0
        && failed_hold_source_base == SOURCE_BASE[failed_hold_slot]
        && failed_hold_source_end == SOURCE_END[failed_hold_slot][31:0]
        && failed_expected_quarantine == failed_candidate_mask
        && source_transport_fault == failed_candidate_mask
        && source_loaned[failed_hold_slot] && source_prepared[failed_hold_slot]
        && !source_failed_held[failed_hold_slot] && quarantined[failed_hold_slot]
        && lease_active[failed_hold_slot] && lease_epoch[failed_hold_slot] == failed_hold_source_epoch;
    wire failed_pair_can_apply = failed_pair_quiet && failed_apply_shape
        && !failed_seen_q && !failed_check_q && !failed_ack_q && !failed_bad_q;
    assign failed_hold_ready = failed_pair_can_apply && failed_slot_ready[failed_hold_slot];
    assign failed_hold_taken = |failed_slot_taken;
    assign failed_hold_integrity_fault = !reset && failed_bad_q;

    // Record the actual two pre-edge lenders. At the separate observation
    // edge, verify exactly the selected change and no peer mutation. This
    // check cannot roll back the preceding real transition if it fails.
    wire failed_records_t failed_after_expected = {
        failed_before_q.prepared & ~failed_owned_mask, failed_before_q.loaned & ~failed_owned_mask,
        failed_before_q.failed_held | failed_owned_mask, failed_before_q.lease, failed_before_q.epoch,
        failed_before_q.quarantine, failed_before_q.b_paid, failed_before_q.write_mask, failed_before_q.status
    };
    wire failed_transition_exact = failed_pair_quiet && !failed_bad_q && failed_scope_live
        && failed_current_scope == failed_owner_q && failed_expected_quarantine == failed_owned_mask
        && source_transport_fault == failed_owned_mask && failed_records == failed_after_expected;
    wire failed_bad_apply = failed_hold_valid && failed_hold_permit && !failed_hold_taken;
    assign failed_hold_ack_valid = !reset && failed_ack_q;
    wire failed_scope_t failed_ack_scope = failed_hold_ack_valid ? failed_owner_q : '0;
    assign {failed_hold_ack_slot, failed_hold_ack_source_epoch, failed_hold_ack_group_epoch,
        failed_hold_ack_source_base, failed_hold_ack_source_end} = failed_ack_scope;
    assign failed_hold_ack_before_prepared = failed_hold_ack_valid ? failed_before_q.prepared : '0;
    assign failed_hold_ack_after_prepared = failed_hold_ack_valid ? failed_after_prepared_q : '0;
    assign failed_hold_ack_status = 2'd0; // Meaningful only with VALID; no synthetic error/success.
    wire failed_ack_pay = failed_hold_ack_valid && failed_hold_ack_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            failed_owner_q <= '0;
            failed_before_q <= '0;
            failed_seen_q <= 1'b0;
            failed_check_q <= 1'b0;
            failed_ack_q <= 1'b0;
            failed_bad_q <= 1'b0;
            failed_after_prepared_q <= '0;
        end else begin
            if (failed_bad_apply || (failed_check_q && !failed_transition_exact))
                failed_bad_q <= 1'b1;
            if (failed_hold_taken) begin
                failed_owner_q <= failed_offer;
                failed_before_q <= failed_records;
                failed_seen_q <= 1'b1;
                failed_check_q <= 1'b1;
            end else if (failed_check_q) begin
                failed_check_q <= 1'b0;
                if (failed_transition_exact && !failed_bad_apply) begin
                    failed_after_prepared_q <= source_prepared;
                    failed_ack_q <= 1'b1;
                end
            end
            if (failed_ack_pay)
                failed_ack_q <= 1'b0;
        end
    end

"""

PAIR_BINDS = """            .failed_hold_valid(failed_hold_valid && failed_hold_permit
                               && failed_pair_can_apply && failed_hold_slot == 1'(s)),
            .failed_hold_ready(failed_slot_ready[s]), .failed_hold_source_epoch,
            .failed_hold_source_base, .failed_hold_source_end,
            .failed_hold_expected_transport(failed_expected_quarantine[s]),
            .failed_hold_hard_fault(failed_pair_hard), .failed_hold_taken(failed_slot_taken[s]),
            .source_loaned(source_loaned[s]), .source_failed_held(source_failed_held[s]),
"""

PAIR_ASSERT = """    assert property (@(posedge clk) disable iff (reset)
        failed_hold_taken == (failed_hold_valid && failed_hold_ready && failed_hold_permit));
    assert property (@(posedge clk) disable iff (reset)
        failed_hold_taken |-> $onehot(failed_slot_taken) && !failed_ack_q && !failed_check_q
        && (failed_slot_taken == failed_candidate_mask) && failed_pair_quiet);
    assert property (@(posedge clk) disable iff (reset)
        failed_hold_taken |=> failed_check_q && !failed_hold_ack_valid);
    assert property (@(posedge clk) disable iff (reset)
        $rose(failed_hold_ack_valid) |-> $past(failed_check_q && failed_transition_exact && !failed_bad_apply));
    assert property (@(posedge clk) disable iff (reset)
        failed_hold_ack_valid |-> failed_seen_q && !failed_check_q
        && failed_hold_ack_after_prepared == (failed_hold_ack_before_prepared & ~failed_owned_mask));
    assert property (@(posedge clk) disable iff (reset)
        failed_hold_ack_valid && !failed_hold_ack_ready |=> failed_hold_ack_valid
        && $stable({failed_ack_scope, failed_hold_ack_before_prepared, failed_hold_ack_after_prepared,
                    failed_hold_ack_status}));
"""


def project(raw, expected, filename, edits):
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"exact published 128-byte lender input changed: {filename}")
    text = raw.decode("utf-8")
    for before, after in edits:
        if text.count(before) != 1:
            raise ValueError(f"nonunique forward anchor: {filename}: {before[:96]}")
        text = text.replace(before, after, 1)
    inverse = text
    for before, after in reversed(edits):
        if inverse.count(after) != 1:
            raise ValueError(f"nonunique inverse anchor: {filename}: {after[:96]}")
        inverse = inverse.replace(after, before, 1)
    if inverse.encode("utf-8") != raw:
        raise ValueError(f"inverse differs from published physical lender: {filename}")
    out = text.encode("utf-8")
    return out, {"file": filename, "input": expected, "output": sha256(out).hexdigest(),
                 "edits": len(edits), "inverse": True}


def owner_projection(raw):
    last_port = "    output logic       protocol_fault\n);"
    states = "        WAIT_B, PREPARED, LOANED, RELEASE_CHECK, PARKED\n"
    loaned = """                LOANED: if (release_take)
                    state_q <= RELEASE_CHECK;
"""
    quarantine = "    assign quarantined = !reset && (state_q == PARKED || unsafe);\n"
    assertion = "`ifndef SYNTHESIS\n    assert property (@(posedge clk) disable iff (reset)\n"
    return project(raw, OWNER_SHA, OWNER + ".sv", (
        (f"module {OWNER_BEFORE} #(", f"module {OWNER} #("),
        (last_port, last_port.replace("\n);", ",\n\n" + OWNER_PORTS + ");")),
        (states, states.rstrip("\n") + ", FAILED_HELD\n"),
        (quarantine, quarantine.replace("state_q == PARKED || unsafe", "state_q == PARKED || source_failed_held || unsafe")
         + "\n" + OWNER_RULE),
        (loaned, loaned + "                else if (failed_hold_taken)\n                    state_q <= FAILED_HELD;\n"),
        ("                PARKED: ;\n", "                PARKED, FAILED_HELD: ;\n"),
        (assertion, "`ifndef SYNTHESIS\n" + OWNER_ASSERT + "    assert property (@(posedge clk) disable iff (reset)\n"),
    ))


def pair_projection(raw):
    last_port = "    output logic common_protocol_fault\n);"
    loop = "    for (genvar s = 0; s < 2; ++s) begin : g_slot\n"
    bind = "            .quarantined(quarantined[s]), .protocol_fault(protocol_fault[s])\n"
    assertion = "`ifndef SYNTHESIS\n    assert property (@(posedge clk) disable iff (reset) $onehot0(bulk_aw_window));\n"
    return project(raw, PAIR_SHA, PAIR + ".sv", (
        (f"module {PAIR_BEFORE} #(", f"module {PAIR} #("),
        (last_port, last_port.replace("\n);", ",\n\n" + PAIR_PORTS + ");")),
        (loop, PAIR_RULE + loop),
        (f"        {OWNER_BEFORE} #(", f"        {OWNER} #("),
        (bind, PAIR_BINDS + bind),
        (assertion, "`ifndef SYNTHESIS\n" + PAIR_ASSERT + assertion.removeprefix("`ifndef SYNTHESIS\n")),
    ))


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("owner", type=Path)
    parser.add_argument("pair", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    result = dict(owner=owner_projection(args.owner.read_bytes()), pair=pair_projection(args.pair.read_bytes()))
    args.out.mkdir()
    for rendered, pin in result.values():
        with (args.out / pin["file"]).open("xb") as stream:
            stream.write(rendered)
    print(json.dumps({k: v[1] for k, v in result.items()}, sort_keys=True))


if __name__ == "__main__":
    main()
