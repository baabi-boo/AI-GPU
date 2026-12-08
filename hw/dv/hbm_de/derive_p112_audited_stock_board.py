#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the exact P106 stock fixture onto the optional P112 audit interface."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

OLD = "dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile"
NEW = "dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile"
OLD_BOARD_SHA256 = "c26b3f5421f0a5df386f2aef916becd0a1c40ee03ee07539a7174fffa026ee8d"
AUDIT_LEAF_SHA256 = "a23b567e3d9933a0e4bc7f3a4dfc7488bf648a2c5ed951decbb1163d0e6c0c92"

# Extract only the public audit surface, in frozen leaf declaration order.
AUDIT_NAMES = frozenset({
    "audit_cmd_valid", "audit_cmd_ready", "audit_cmd_slot", "audit_cmd_source_epoch",
    "audit_rsp_valid", "audit_rsp_ready", "audit_rsp_slot", "audit_rsp_source_epoch",
    "audit_rsp_status", "audit_rsp_match_mask", "audit_rsp_issued_mask",
    "audit_rsp_paid_mask", "audit_rsp_prefix_bytes", "audit_rsp_fault_beat_valid",
    "audit_rsp_fault_beat", "qualified_source", "qualified_epoch", "audit_slot_parked",
    "audit_slot_transport_fault", "audit_active", "audit_guard_owed", "audit_common_fault",
})
PORT = re.compile(r"\s*(input|output)\s+(?:wire|logic)\s+((?:\[[^\]\n]+\]\s*)*)(\w+)\s*,?")

# No new stimulus reaches an internal net. The original P106 board already
# exports lease_b_fire, slot_b_fire, route_joint_fire, fill_release_fire,
# scope_clear_fire and the true stock I/D, LMEM, guard and PHY signals.
PASSIVE = (
    ("[1:0]", "audit_raw_source_prepared", "u_audit.fill_source_prepared"),
    ("[1:0]", "audit_c0_capture", "u_audit.c0_capture"),
    ("", "audit_cmd_fire", "u_audit.take_cmd"),
    ("", "audit_read_issue_fire", "u_audit.take_read"),
    ("", "audit_read_pay_fire", "u_audit.read_pay"),
    ("", "audit_rsp_fire", "u_audit.take_report"),
    ("", "audit_good_fire", "u_audit.accept_good"),
    ("[1:0]", "audit_checked_release_fire", "u_audit.fill_checked_release_fire"),
    ("[1:0]", "selector_source_prepared", "u_resident_select.source_prepared"),
    ("[1:0]", "selector_route_mask", "u_resident_select.route_mask"),
)

def require(condition, message):
    if not condition:
        raise ValueError(message)

def audit_ports(leaf):
    header = leaf[leaf.index(") (\n") + 4:leaf.index("\n);")]
    pins = {}
    for line in header.splitlines():
        if not line.strip():
            continue
        match = PORT.fullmatch(line)
        require(match is not None, f"unexpected audited leaf declaration: {line!r}")
        direction, width, name = match.groups()
        if name in AUDIT_NAMES:
            require(name not in pins, f"duplicate frozen audit port: {name}")
            pins[name] = f"{direction} wire {width}{name}"
    require(pins.keys() == AUDIT_NAMES, "missing or extra public audit input/output")
    return pins

def project(old_bytes, leaf_bytes):
    require(sha256(old_bytes).hexdigest() == OLD_BOARD_SHA256, "P106 board input bytes changed")
    require(sha256(leaf_bytes).hexdigest() == AUDIT_LEAF_SHA256, "P111 audit leaf input bytes changed")
    old = old_bytes.decode("utf-8")
    pins = audit_ports(leaf_bytes.decode("utf-8"))
    projected = old
    edits = []

    def put(before, after):
        nonlocal projected
        require(before != after and projected.count(before) == 1, f"non-unique board anchor: {before!r}")
        projected = projected.replace(before, after, 1)
        edits.append((before, after))

    put("module tb_" + OLD + "_top import", "module tb_" + NEW + "_top import")
    put("\nVX_" + OLD + " #(\n", "\nVX_" + NEW + " #(\n")
    put(' .INSTANCE_ID("native-p106-rs-resident-buffered-stock"),',
        ' .INSTANCE_ID("native-p112-rs-audited-resident-buffered-stock"),')

    pin_anchor = "    output wire fill_bind_valid,\n"
    pin_decls = "".join(f"    {declaration},\n" for declaration in pins.values())
    tap_decls = "".join(
        f"    output wire {width + ' ' if width else ''}{name},\n"
        for width, name, _ in PASSIVE
    )
    put(pin_anchor, pin_decls + tap_decls + pin_anchor)
    map_anchor = "        .fill_bind_valid(submit_valid),\n"
    put(map_anchor, "".join(f"        .{name},\n" for name in pins) + map_anchor)
    tap_anchor = "    assign lease_b_fire = u_dut.u_fill_pair.b_fire;\n"
    tap_assigns = "".join(f"    assign {name} = u_dut.{hierarchy};\n" for _, name, hierarchy in PASSIVE)
    put(tap_anchor, tap_anchor + tap_assigns)

    # Existing clients and all four original PHY stripes retain their indices.
    # The new auditor is c7. Only the four internal patrol indices move up.
    for line, before, after in (
        ("    output wire [10:0]          router_protocol_fault,", "[10:0]", "[11:0]"),
        ("    output wire [6:0] bridge_req_valid, bridge_req_fire, bridge_rsp_valid, bridge_rsp_fire,", "[6:0]", "[7:0]"),
        ("    output wire [6:0] bridge_rsp_error, bridge_rsp_corrected,", "[6:0]", "[7:0]"),
        ("    output wire [1:0] bridge_req_op [7], bridge_rsp_op [7],", "[7]", "[8]"),
        ("    output wire [25:0] bridge_req_beat [7],", "[7]", "[8]"),
        ("    output wire [7:0] bridge_req_tag [7], bridge_rsp_tag [7],", "[7]", "[8]"),
        ("    output wire [511:0] bridge_req_data [7], bridge_rsp_data [7],", "[7]", "[8]"),
        ("    output wire [63:0] bridge_req_strobe [7],", "[7]", "[8]"),
        ("    output wire [10:0] lane_guard_valid [4], lane_guard_ready [4], lane_guard_fire [4],", "[10:0]", "[11:0]"),
        ("    output wire [1:0] lane_guard_op [4][11],", "[11]", "[12]"),
        ("    output wire [23:0] lane_guard_beat [4][11],", "[11]", "[12]"),
        ("    output wire [7:0] lane_guard_tag [4][11],", "[11]", "[12]"),
        ("    for (genvar c = 0; c < 7; ++c) begin : g_bridge", "c < 7", "c < 8"),
        ("        for (genvar c = 0; c < 11; ++c) begin : g_guard", "c < 11", "c < 12"),
        ("        localparam integer SCRUB_CLIENT = 7 + l;", "= 7 + l;", "= 8 + l;"),
    ):
        put(line, line.replace(before, after))

    inverse = projected
    for before, after in reversed(edits):
        require(inverse.count(after) == 1, f"non-unique inverse anchor: {after!r}")
        inverse = inverse.replace(after, before, 1)
    require(inverse.encode("utf-8") == old_bytes, "board projection is not byte-reversible")
    body = projected.encode("utf-8")
    return body, {
        "old_board_sha256": OLD_BOARD_SHA256,
        "audit_leaf_sha256": AUDIT_LEAF_SHA256,
        "projected_board_sha256": sha256(body).hexdigest(),
        "projected_board": "tb_" + NEW + "_top.sv",
        "inverse": True,
        "edits": len(edits),
        "new_audit_pins": len(pins),
        "passive_taps": len(PASSIVE),
        "foreground_clients": 8,
        "audit_client": 7,
        "first_patrol_client": 8,
    }

def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("old_board", type=Path)
    parser.add_argument("audit_leaf", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--check", action="store_true", help="verify an already projected board without writing")
    args = parser.parse_args()
    body, receipt = project(args.old_board.read_bytes(), args.audit_leaf.read_bytes())
    if args.check:
        require(args.output.read_bytes() == body, "projected board bytes changed")
    else:
        with args.output.open("xb") as stream:
            stream.write(body)
    print(json.dumps(receipt, sort_keys=True))

if __name__ == "__main__":
    main()
