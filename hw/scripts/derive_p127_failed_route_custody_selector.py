#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project exact opted-in terminal custody into the real resident selector."""

import argparse
import json
from hashlib import sha256
from pathlib import Path


OLD = "VX_dxa_v2_guarded_resident_source_select"
NEW = "VX_dxa_resident_source_select_failed_custody"
PIN = "ca1c5ed4ce52b3118a899b9ceefb936343779b1297d2627c71d78ce28a8080ff"

PORTS = """    input wire route_custody_binder_failed,
    input wire [31:0] route_custody_binder_epoch,
    input wire [1:0] route_custody_lender_failed_held,
    input wire route_custody_current_safe,
    input wire route_custody_hard_fault,

    input wire route_custody_apply,
    input wire route_custody_permit,
    output wire route_custody_ready,
    output wire route_custody_take,
    input wire route_custody_slot,
    input wire [31:0] route_custody_source_epoch,
    input wire [31:0] route_custody_group_epoch,
    input wire [1:0][31:0] route_custody_member_seq,
    input wire [31:0] route_custody_source_base,
    input wire [31:0] route_custody_source_end,
    input wire [31:0] route_custody_metadata_base,
    input wire [31:0] route_custody_metadata_end,

    output wire route_custody_failed_held,
    output logic route_custody_integrity_fault,
    output wire route_custody_ack_valid,
    input wire route_custody_ack_ready,
    output wire route_custody_ack_slot,
    output wire [31:0] route_custody_ack_source_epoch,
    output wire [31:0] route_custody_ack_group_epoch,
    output wire [1:0][31:0] route_custody_ack_member_seq,
    output wire [31:0] route_custody_ack_source_base,
    output wire [31:0] route_custody_ack_source_end,
    output wire [31:0] route_custody_ack_metadata_base,
    output wire [31:0] route_custody_ack_metadata_end,
    output wire route_custody_ack_before_live,
    output wire route_custody_ack_after_failed_custody,
    output wire [1:0] route_custody_ack_status
"""

STATE = """    typedef enum logic [1:0] {
        IDLE = 2'd0, RESERVED = 2'd1, LIVE = 2'd2, FAILED_ROUTE_CUSTODY = 2'd3
    } state_t;
"""

LIVE = """    wire ordinary_live = !reset && state_q == LIVE;
    assign route_custody_failed_held = !reset && state_q == FAILED_ROUTE_CUSTODY;
    // Keep the exact old owner route visible to all existing consumers.
    assign scope_live = ordinary_live || route_custody_failed_held;
"""

CLEAR_OLD = """    assign scope_clear_fire = scope_live && checked_release_q && old_idle_q
                           && stock_idle && !selected_owned && health_ok && !fault_now;
"""
CLEAR = """    assign scope_clear_fire = ordinary_live && checked_release_q && old_idle_q
                           && stock_idle && !selected_owned && health_ok && !fault_now;
"""

RULE = """    // Successful binder custody and lender retention are real lower statuses,
    // not a new source. The selected historical binder transport contribution
    // remains expected. Independent current fault and permission inputs must
    // not be derived from this command, its ACK READY, or a legacy READY.
    logic custody_observe_q, custody_ack_q, custody_before_live_q, custody_after_failed_q;
    wire custody_retained_now = scope_live && SHAPE_OK && media_open && selected_owned
        && adapter_active && tile_lease_active && route_custody_binder_failed
        && route_custody_binder_epoch == group_epoch_q
        && route_custody_lender_failed_held == route_mask
        && !source_prepared[slot_q] && source_quarantined[slot_q]
        && adapter_transport_fault && slot_transport_fault == route_mask
        && !checked_release_q && !old_idle_q && source_release_fire == 0
        && route_custody_current_safe && !route_custody_hard_fault
        && !fault_now && !protocol_fault && !route_custody_integrity_fault;
    wire custody_exact = route_custody_slot == slot_q && route_custody_source_epoch == source_epoch_q
        && route_custody_group_epoch == group_epoch_q && route_custody_member_seq == seq_q
        && route_custody_source_base == SOURCE_BASE[slot_q] && route_custody_source_end == SOURCE_END[slot_q][31:0]
        && route_custody_metadata_base == METADATA_BASE[slot_q] && route_custody_metadata_end == META_END[slot_q][31:0];

    // This private synchronous APPLY is a separately qualified pulse, not
    // an unconstrained offer. The old bind and release have their own gates.
    assign route_custody_ready = ordinary_live && custody_retained_now && custody_exact;
    assign route_custody_take = route_custody_apply && route_custody_permit && route_custody_ready;

    // Use the real immutable selected record for the held lower response.
    // New unsafe observations can veto its later upstream payment, but never
    // retract an ACK that was already offered or free this selector.
    assign route_custody_ack_valid = !reset && custody_ack_q;
    assign route_custody_ack_slot = route_custody_ack_valid && selected_slot;
    assign route_custody_ack_source_epoch = route_custody_ack_valid ? selected_source_epoch : '0;
    assign route_custody_ack_group_epoch = route_custody_ack_valid ? selected_group_epoch : '0;
    assign route_custody_ack_member_seq = route_custody_ack_valid ? selected_seq : '0;
    assign route_custody_ack_source_base = route_custody_ack_valid ? selected_source_base : '0;
    assign route_custody_ack_source_end = route_custody_ack_valid ? selected_source_end : '0;
    assign route_custody_ack_metadata_base = route_custody_ack_valid ? selected_metadata_base : '0;
    assign route_custody_ack_metadata_end = route_custody_ack_valid ? selected_metadata_end : '0;
    assign route_custody_ack_before_live = route_custody_ack_valid && custody_before_live_q;
    assign route_custody_ack_after_failed_custody = route_custody_ack_valid && custody_after_failed_q;
    assign route_custody_ack_status = 2'd0; // Meaningful only while valid.

    always_ff @(posedge clk) begin
        if (reset) begin
            custody_observe_q <= 1'b0;
            custody_ack_q <= 1'b0;
            custody_before_live_q <= 1'b0;
            custody_after_failed_q <= 1'b0;
            route_custody_integrity_fault <= 1'b0;
        end else begin
            if (route_custody_ack_valid && route_custody_ack_ready)
                custody_ack_q <= 1'b0;
            if (route_custody_apply && !route_custody_take)
                route_custody_integrity_fault <= 1'b1;
            if (route_custody_take) begin
                custody_before_live_q <= ordinary_live;
                custody_observe_q <= 1'b1;
            end
            if (custody_observe_q) begin
                custody_observe_q <= 1'b0;
                if (custody_before_live_q && route_custody_failed_held && custody_retained_now && !route_custody_apply) begin
                    custody_after_failed_q <= route_custody_failed_held;
                    custody_ack_q <= 1'b1;
                end else begin
                    // The actual state remains held even if its new typed
                    // receipt cannot be proved on the observation edge.
                    route_custody_integrity_fault <= 1'b1;
                end
            end
        end
    end
"""

ASSERTS = """    assert property (@(posedge clk) disable iff (reset)
        route_custody_take |-> ordinary_live && custody_exact && selected_owned
        && !scope_reserve_fire && !route_joint_fire && !scope_clear_fire && !checked_release
        && !route_custody_ack_valid);
    assert property (@(posedge clk) disable iff (reset)
        route_custody_take |=> route_custody_failed_held && custody_observe_q && !route_custody_ack_valid
        && $stable({route_mask,selected_slot,selected_source_epoch,selected_group_epoch,selected_seq,
                    selected_source_base,selected_source_end,selected_metadata_base,selected_metadata_end,
                    group_floor_q,seq_floor_q}));
    assert property (@(posedge clk) disable iff (reset)
        route_custody_failed_held |-> scope_live && scope_valid && $onehot(route_mask)
        && !scope_reserve_fire && !route_joint_fire && !route_bind_valid && !bind_ready
        && !scope_clear_fire && !checked_release && !checked_release_q && !old_idle_q);
    assert property (@(posedge clk) disable iff (reset)
        route_custody_failed_held |=> route_custody_failed_held
        && $stable({route_mask,selected_slot,selected_source_epoch,selected_group_epoch,selected_seq,
                    selected_source_base,selected_source_end,selected_metadata_base,selected_metadata_end,
                    group_floor_q,seq_floor_q}));
    assert property (@(posedge clk) disable iff (reset)
        custody_observe_q |-> route_custody_failed_held && custody_before_live_q && !route_custody_ack_valid);
    assert property (@(posedge clk) disable iff (reset)
        custody_observe_q && custody_retained_now && !route_custody_apply
        |=> route_custody_ack_valid && route_custody_ack_before_live && route_custody_ack_after_failed_custody);
    assert property (@(posedge clk) disable iff (reset)
        custody_observe_q && (!custody_retained_now || route_custody_apply)
        |=> !route_custody_ack_valid && route_custody_integrity_fault && route_custody_failed_held);
    assert property (@(posedge clk) disable iff (reset)
        route_custody_ack_valid |-> route_custody_failed_held
        && route_custody_ack_before_live && route_custody_ack_after_failed_custody
        && route_custody_ack_status == 2'd0);
    assert property (@(posedge clk) disable iff (reset)
        route_custody_ack_valid && !route_custody_ack_ready |=> route_custody_ack_valid
        && $stable({route_custody_ack_slot,route_custody_ack_source_epoch,route_custody_ack_group_epoch,
                    route_custody_ack_member_seq,route_custody_ack_source_base,route_custody_ack_source_end,
                    route_custody_ack_metadata_base,route_custody_ack_metadata_end,route_custody_ack_before_live,
                    route_custody_ack_after_failed_custody,route_custody_ack_status}));
"""


def project(raw):
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("expected exact tracked P105 resident source selector")
    old_port = "    output logic protocol_fault\n"
    live_actions = "                LIVE: begin\n"
    end_state = "                default: protocol_fault <= 1'b1;\n"
    end_asserts = "`endif\nendmodule\n"
    edits = (
        ("module " + OLD + " #(", "module " + NEW + " #("),
        (old_port, old_port.rstrip("\n") + ",\n\n" + PORTS),
        ("    typedef enum logic [1:0] {IDLE, RESERVED, LIVE} state_t;\n", STATE),
        ("    assign scope_live = !reset && state_q == LIVE;\n", LIVE),
        ("    wire checked_release = scope_live && !checked_release_q && adapter_active\n",
         "    wire checked_release = ordinary_live && !checked_release_q && adapter_active\n"),
        (CLEAR_OLD, CLEAR + "\n" + RULE),
        (live_actions, live_actions + "                    if (route_custody_take)\n"
                                      "                        state_q <= FAILED_ROUTE_CUSTODY;\n"),
        (end_state, "                FAILED_ROUTE_CUSTODY: ;\n" + end_state),
        (end_asserts, ASSERTS + end_asserts),
    )
    out = raw.decode("ascii")
    for a, b in edits:
        if out.count(a) != 1 or b in out:
            raise ValueError("missing or duplicate exact selector edit anchor")
        out = out.replace(a, b, 1)
    inverse = out
    for a, b in reversed(edits):
        if inverse.count(b) != 1:
            raise ValueError("missing or duplicate selector inverse")
        inverse = inverse.replace(b, a, 1)
    if inverse.encode("ascii") != raw:
        raise ValueError("projection did not reverse to the exact preceding selector")
    return out.encode("ascii"), len(edits)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("source", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    if args.out.name != NEW + ".sv":
        cli.error(f"exact projected filename is {NEW}.sv")
    body, edits = project(args.source.read_bytes())
    with args.out.open("xb") as stream:
        stream.write(body)
    print(json.dumps({"input": PIN, "output": sha256(body).hexdigest(), "edits": edits,
                      "inverse": True, "file": args.out.name}, sort_keys=True))


if __name__ == "__main__":
    main()
