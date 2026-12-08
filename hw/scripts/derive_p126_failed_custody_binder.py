#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Introduce one retained FAILED_CUSTODY state in the frozen P105 128B binder."""

import argparse
import json
from hashlib import sha256
from pathlib import Path


BEFORE = "VX_dxa_v2_guarded_host_loan_pair_bind_resident128"
AFTER = "VX_dxa_host_loan_pair_bind_failed_custody"
INPUT_SHA256 = "826d7521f3a399fdd6787fa850807f21b0dd8c9c5e047cbc00bdc6b98816da26"

PORTS = """    input  wire                        selected_slot,
    input  wire                        custody_scope_live,
    input  wire [1:0]                  custody_route_mask,
    input  wire [1:0]                  custody_expected_quarantine,
    input  wire                        custody_lender_failed_held,
    input  wire                        custody_hard_fault,

    input  wire                        custody_apply,
    input  wire                        custody_permit,
    output wire                        custody_ready,
    output wire                        custody_take,
    input  wire                        custody_slot,
    input  wire [31:0]                 custody_source_epoch,
    input  wire [31:0]                 custody_group_epoch,
    input  wire [31:0]                 custody_source_base,
    input  wire [31:0]                 custody_source_end,
    input  wire [1:0][31:0]            custody_member_seq,

    output wire                        custody_parked,
    output wire                        custody_failed_held,
    output wire                        custody_owned_failed_receipt,
    output logic                       custody_integrity_fault,
    output wire                        custody_ack_valid,
    input  wire                        custody_ack_ready,
    output wire                        custody_ack_slot,
    output wire [31:0]                 custody_ack_source_epoch,
    output wire [31:0]                 custody_ack_group_epoch,
    output wire [31:0]                 custody_ack_source_base,
    output wire [31:0]                 custody_ack_source_end,
    output wire [1:0][31:0]            custody_ack_member_seq,
    output wire                        custody_ack_before_parked,
    output wire                        custody_ack_after_failed_held,
    output wire [1:0]                  custody_ack_status
"""

STATES_BEFORE = """    typedef enum logic [2:0] {
        IDLE, LIVE, WAIT_TILE_RETIRE, CHECK_TILE_CLEAR, OFFER_RELEASE, WAIT_FILL_RELEASE, CLEAR, PARKED
    } state_t;
"""
STATES_AFTER = """    // Keep all original state values, including the absorbing old PARKED.
    typedef enum logic [3:0] {
        IDLE = 4'd0, LIVE = 4'd1, WAIT_TILE_RETIRE = 4'd2, CHECK_TILE_CLEAR = 4'd3,
        OFFER_RELEASE = 4'd4, WAIT_FILL_RELEASE = 4'd5, CLEAR = 4'd6,
        PARKED = 4'd7, FAILED_CUSTODY = 4'd8
    } state_t;
"""

WITNESS = """    // The pre-bind offer escrow is not a post-bind window. Capture the
    // actual accepted joint source delta independently of held versus fast bind.
    logic accepted_slot_q;
    logic [31:0] accepted_base_q, accepted_end_q;
    logic owned_failed_q, custody_observe_q, custody_ack_q;
    logic custody_before_parked_q, custody_after_failed_held_q;
"""

PARK_FAULT_BEFORE = """    assign adapter_transport_fault = !reset && (tile_fault || tile_fault_now
                                                || adapter_protocol_fault || state_q == PARKED);
"""
PARK_FAULT_AFTER = """    // Both absorbing failure states carry the very same historical selected
    // binder quarantine; do not turn a custody observation into a lease release.
    assign adapter_transport_fault = !reset && (tile_fault || tile_fault_now
                                                || adapter_protocol_fault || state_q == PARKED
                                                || state_q == FAILED_CUSTODY);
"""

RULE = """    // Only the real, earlier native payment in LIVE can prove the owned failure.
    // PARKED also represents rejected and unrelated records, so is insufficient.
    wire owned_failed_take = state_q == LIVE && tile_rsp_fire && receipt_owned && !tile_rsp_success;
    assign custody_parked = !reset && state_q == PARKED;
    assign custody_failed_held = !reset && state_q == FAILED_CUSTODY;
    assign custody_owned_failed_receipt = !reset && owned_failed_q;

    // In this mount the existing bind_* identity fields are the real retained
    // selector tuple, not a new source offer. The sole selected binder-origin
    // quarantine is expected. Real current owner/protocol/hard faults are not.
    wire [1:0] accepted_route = 2'b01 << accepted_slot_q;
    wire custody_retained_now = !reset && owned_failed_q && custody_scope_live
        && selected_slot == accepted_slot_q && custody_route_mask == accepted_route
        && bind_epoch == epoch_q && bind_source_epoch == source_epoch_q && bind_seq == seq_q
        && bind_source_base == accepted_base_q && bind_source_end == accepted_end_q
        && custody_expected_quarantine == accepted_route
        && fill_owned && fill_quarantined && !fill_source_prepared && custody_lender_failed_held && tile_owned
        && !custody_hard_fault && !custody_integrity_fault && !adapter_protocol_fault
        && !tile_fault_now && !loan_fault_now;
    wire custody_request_exact = custody_slot == accepted_slot_q && custody_source_epoch == source_epoch_q
        && custody_group_epoch == epoch_q && custody_member_seq == seq_q
        && custody_source_base == accepted_base_q && custody_source_end == accepted_end_q;
    // A synchronous local apply pulse is qualified by the outer coordinator
    // after READY and its separate permission. No same-edge VALID/READY loop.
    assign custody_ready = custody_parked && custody_retained_now && custody_request_exact;
    assign custody_take = custody_apply && custody_permit && custody_ready;

    // Reuse the immutable, real old binder book for the held lower ACK. Neither
    // current external safety nor a second offer can retract an offered record.
    // The caller independently rechecks current scope on its true ACK payment.
    assign custody_ack_valid = !reset && custody_ack_q;
    assign custody_ack_slot = custody_ack_valid ? accepted_slot_q : 1'b0;
    assign custody_ack_source_epoch = custody_ack_valid ? source_epoch_q : '0;
    assign custody_ack_group_epoch = custody_ack_valid ? epoch_q : '0;
    assign custody_ack_source_base = custody_ack_valid ? accepted_base_q : '0;
    assign custody_ack_source_end = custody_ack_valid ? accepted_end_q : '0;
    assign custody_ack_member_seq = custody_ack_valid ? seq_q : '0;
    assign custody_ack_before_parked = custody_ack_valid && custody_before_parked_q;
    assign custody_ack_after_failed_held = custody_ack_valid && custody_after_failed_held_q;
    assign custody_ack_status = 2'd0; // Meaningful only while valid.

    always_ff @(posedge clk) begin
        if (reset) begin
            accepted_slot_q <= 1'b0;
            accepted_base_q <= '0;
            accepted_end_q <= '0;
            owned_failed_q <= 1'b0;
            custody_observe_q <= 1'b0;
            custody_ack_q <= 1'b0;
            custody_before_parked_q <= 1'b0;
            custody_after_failed_held_q <= 1'b0;
            custody_integrity_fault <= 1'b0;
        end else begin
            if (joint_bind) begin
                accepted_slot_q <= selected_slot;
                accepted_base_q <= loan_source_base;
                accepted_end_q <= loan_source_end;
                owned_failed_q <= 1'b0;
            end
            if (owned_failed_take)
                owned_failed_q <= 1'b1;
            if (custody_ack_valid && custody_ack_ready)
                custody_ack_q <= 1'b0;
            if (custody_apply && !custody_take)
                custody_integrity_fault <= 1'b1;
            if (custody_take) begin
                custody_before_parked_q <= state_q == PARKED;
                custody_observe_q <= 1'b1;
            end
            if (custody_observe_q) begin
                custody_observe_q <= 1'b0;
                if (custody_before_parked_q && custody_failed_held && custody_retained_now && !custody_apply) begin
                    custody_after_failed_held_q <= state_q == FAILED_CUSTODY;
                    custody_ack_q <= 1'b1;
                end else begin
                    // The applied state cannot be rolled back. No unchecked
                    // success is invented when the later proof cannot be paid.
                    custody_integrity_fault <= 1'b1;
                end
            end
        end
    end

"""

ASSERTS = """    assert property (@(posedge clk) disable iff (reset)
        joint_bind |=> {accepted_slot_q,accepted_base_q,accepted_end_q}
                    == $past({selected_slot,loan_source_base,loan_source_end}));
    assert property (@(posedge clk) disable iff (reset)
        owned_failed_take |=> custody_parked && custody_owned_failed_receipt);
    assert property (@(posedge clk) disable iff (reset)
        custody_take |-> custody_parked && custody_owned_failed_receipt && fill_owned && tile_owned
        && custody_lender_failed_held && !custody_ack_valid && !loan_release_valid && !joint_bind);
    assert property (@(posedge clk) disable iff (reset)
        custody_take |=> custody_failed_held && custody_observe_q && !custody_ack_valid
        && $stable({epoch_q,source_epoch_q,seq_q,accepted_slot_q,accepted_base_q,accepted_end_q}));
    assert property (@(posedge clk) disable iff (reset)
        custody_observe_q |-> custody_failed_held && custody_before_parked_q && !custody_ack_valid);
    assert property (@(posedge clk) disable iff (reset)
        custody_observe_q && custody_retained_now && !custody_apply
        |=> custody_ack_valid && custody_ack_before_parked && custody_ack_after_failed_held);
    assert property (@(posedge clk) disable iff (reset)
        custody_observe_q && (!custody_retained_now || custody_apply)
        |=> !custody_ack_valid && custody_integrity_fault && custody_failed_held);
    assert property (@(posedge clk) disable iff (reset)
        custody_ack_valid |-> custody_failed_held && custody_ack_before_parked && custody_ack_after_failed_held
        && custody_ack_status == 2'd0);
    assert property (@(posedge clk) disable iff (reset)
        custody_ack_valid && !custody_ack_ready |=> custody_ack_valid
        && $stable({custody_ack_slot,custody_ack_source_epoch,custody_ack_group_epoch,custody_ack_source_base,
                    custody_ack_source_end,custody_ack_member_seq,custody_ack_before_parked,
                    custody_ack_after_failed_held,custody_ack_status}));
    assert property (@(posedge clk) disable iff (reset)
        custody_failed_held |-> adapter_active && adapter_epoch == epoch_q && adapter_transport_fault
        && adapter_quarantined && !loan_release_valid && !fill_bind_valid && !loan_ready && !tile_bind_valid);
    assert property (@(posedge clk) disable iff (reset)
        custody_failed_held |=> custody_failed_held
        && $stable({epoch_q,source_epoch_q,seq_q,accepted_slot_q,accepted_base_q,accepted_end_q}));
"""


def digest(body: bytes) -> str:
    return sha256(body).hexdigest()


def project(raw: bytes) -> tuple[bytes, int]:
    if digest(raw) != INPUT_SHA256:
        raise ValueError("expected exact mounted P105 128-byte binder")
    port = "    output wire                        adapter_transport_fault\n"
    record = "    logic [JOB_BITS-1:0] held_job_q;\n"
    logic_anchor = "    assign adapter_quarantined = !reset && (unsafe || loan_fault_now);\n"
    branch = "                PARKED: ;\n"
    last_guard = "`endif\nendmodule\n"
    edits = (
        ("module " + BEFORE + " #(", "module " + AFTER + " #("),
        ('"' + BEFORE + ": invalid parameter geometry", '"' + AFTER + ": invalid parameter geometry"),
        (port, port.rstrip("\n") + ",\n\n" + PORTS),
        (STATES_BEFORE, STATES_AFTER),
        (record, record + "\n" + WITNESS),
        (PARK_FAULT_BEFORE, PARK_FAULT_AFTER),
        (logic_anchor, logic_anchor + "\n" + RULE.rstrip("\n") + "\n"),
        (branch, "                PARKED: if (custody_take) state_q <= FAILED_CUSTODY;\n"
                 "                FAILED_CUSTODY: ;\n"),
        (last_guard, ASSERTS + last_guard),
    )
    out = raw.decode("ascii")
    for source, target in edits:
        if out.count(source) != 1 or target in out:
            raise ValueError("duplicate or missing P126 projection anchor")
        out = out.replace(source, target, 1)
    inverse = out
    for source, target in reversed(edits):
        if inverse.count(target) != 1:
            raise ValueError("duplicate or missing P126 inverse anchor")
        inverse = inverse.replace(target, source, 1)
    if inverse.encode("ascii") != raw:
        raise ValueError("P126 projection did not round-trip to the exact prior binder")
    return out.encode("ascii"), len(edits)


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("source", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    if args.out.name != AFTER + ".sv":
        cli.error(f"exact projected filename is {AFTER}.sv")
    body, edits = project(args.source.read_bytes())
    with args.out.open("xb") as stream:
        stream.write(body)
    print(json.dumps({"input": INPUT_SHA256, "output": digest(body), "edits": edits,
                      "inverse": True, "file": args.out.name}, sort_keys=True))


if __name__ == "__main__":
    main()
