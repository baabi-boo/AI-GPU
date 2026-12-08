#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind the exact mounted AXI duplex to the exact four-lane RS span service.

Only the production top's port shell and its single backend binding change.
Emit checked bytes to stdout; a configured caller owns out-of-tree storage.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys


SOURCE = (
    "VX_hbm3e_axi_banked_guarded_rs_patrol_top.sv",
    "160114a990180f7ad8625a84f5b493a11b0c22c8cb53e0a599bb2d2ccc44e0d4",
)
RS_SPAN = (
    "VX_hbm3e_banked_guarded_rs_span_service.sv",
    "374f1286db5e3ad4781e1307fbaa042c05be9ea11012ea7f44b73a8c30c88095",
)
OUTPUT = (
    "VX_hbm3e_axi_banked_guarded_rs_span_top.sv",
    "944d3223047183d14339ef1be495663d06577014b1fb952c69274e465c3f966c",
)

SPAN_PINS = b"""
foreground_busy_hint
span_run_valid span_run_ready span_run_tag span_run_start_addr span_run_end_addr
span_run_max_attempts span_run_max_lane_cycles span_run_gap_cycles
span_busy span_protocol_fault
span_rsp_valid span_rsp_ready span_rsp_tag span_rsp_status span_rsp_start_addr
span_rsp_end_addr span_rsp_plan_end_addr span_rsp_target_mask span_rsp_launch_mask
span_rsp_receipt_mask span_rsp_total_attempted span_rsp_total_clean span_rsp_total_repaired
span_rsp_lane_status span_rsp_lane_next_addr span_rsp_lane_attempted span_rsp_lane_clean
span_rsp_lane_repaired span_rsp_lane_failed_valid span_rsp_lane_failed_addr
span_rsp_lane_port_status span_rsp_lane_elapsed_cycles
""".split()
_DECL = re.compile(
    rb"^    (?:input|output) +(?:wire|logic) +(?:\[[^]\n]+\] +)?"
    rb"([a-z][a-z0-9_]*)(?: +\[[^]\n]+\])?,\n",
    re.MULTILINE,
)

_NEW_HEADER = b"""// One mounted, guarded RS domain for ordinary AXI and trusted global patrol.
// The unchanged AW/W/B and two-credit AR/R frontends use clients 0/1.
// Span planning and the four lane receipts are owned by the existing span
// service. The actual same-beat guard orders admitted work; this is not
// a global fence. The format declaration trusts already provisioned RS1.
module VX_hbm3e_axi_banked_guarded_rs_span_top"""


class ProjectionError(ValueError):
    """Bytes are not the pinned composition or an exact patch is ambiguous."""


def _verify(data: bytes, pin: tuple[str, str]) -> None:
    if hashlib.sha256(data).hexdigest() != pin[1]:
        raise ProjectionError(f"{pin[0]}: byte digest does not match exact source")


def _one(data: bytes, anchor: bytes) -> int:
    if data.count(anchor) != 1:
        raise ProjectionError("missing or ambiguous exact projection context")
    return data.index(anchor)


def _between(data: bytes, first: bytes, after: bytes) -> bytes:
    start, end = _one(data, first), _one(data, after)
    if end <= start:
        raise ProjectionError("unexpected exact projection context order")
    return data[start:end]


def _edits(axi_patrol: bytes, rs_span: bytes) -> tuple[tuple[bytes, bytes], ...]:
    _verify(axi_patrol, SOURCE)
    _verify(rs_span, RS_SPAN)

    old_header = _between(
        axi_patrol,
        b"// Opt-in duplex aligned, unlocked, 64-byte INCR AXI over the four\n",
        b" #(\n    parameter integer AXI_ADDR_BITS = 48,\n",
    )
    old_ports = _between(
        axi_patrol,
        b"    // Lane-local byte interval, with independent run, control and receipt.\n",
        b"    // Unchanged RS codeword PHY ABI: lane-local token and exact direction.\n",
    )
    span_ports = _between(
        rs_span,
        b"    input  wire [3:0]                       foreground_busy_hint,\n",
        b"    output wire [3:0]                       phy_cmd_valid,\n",
    )
    if _DECL.findall(span_ports) != SPAN_PINS:
        raise ProjectionError("unexpected RS span port order or shape")
    flag = b"    output logic                            span_protocol_fault,\n"
    _one(span_ports, flag)
    span_ports = span_ports.replace(
        flag, b"    output wire                             span_protocol_fault,\n", 1,
    )

    old_links = _between(
        axi_patrol,
        b"        .foreground_busy_hint,\n",
        b"        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,\n",
    )
    span_links = b"".join(b"        ." + name + b",\n" for name in SPAN_PINS)
    return (
        (old_header, _NEW_HEADER),
        (old_ports, b"    // One trusted span; no competing lane-local RUN or control.\n" + span_ports),
        (b"    output wire axi_write_protocol_fault,\n",
         b"    output wire [3:0]                       patrol_protocol_fault,\n"
         b"    output wire axi_write_protocol_fault,\n"),
        (b"VX_hbm3e_axi_banked_guarded_rs_patrol_top: unsupported AXI geometry",
         b"VX_hbm3e_axi_banked_guarded_rs_span_top: unsupported AXI geometry"),
        (b"    VX_hbm3e_banked_guarded_rs_patrol_service #(\n",
         b"    VX_hbm3e_banked_guarded_rs_span_service #(\n"),
        (old_links, span_links),
        (b"        .guard_protocol_fault, .lane_guard_protocol_fault, .router_protocol_fault\n    );",
         b"        .guard_protocol_fault, .lane_guard_protocol_fault, .router_protocol_fault,\n"
         b"        .patrol_protocol_fault\n    );"),
    )


def _apply(data: bytes, edits: tuple[tuple[bytes, bytes], ...], *, reverse: bool = False) -> bytes:
    order = reversed(edits) if reverse else iter(edits)
    for old, new in order:
        search, replacement = (new, old) if reverse else (old, new)
        _one(data, search)
        data = data.replace(search, replacement, 1)
    return data


def derive(axi_patrol: bytes, rs_span: bytes) -> bytes:
    edits = _edits(axi_patrol, rs_span)
    result = _apply(axi_patrol, edits)
    _verify(result, OUTPUT)
    if _apply(result, edits, reverse=True) != axi_patrol:
        raise ProjectionError("inverse did not restore the exact AXI source")
    return result


def restore(result: bytes, axi_patrol: bytes, rs_span: bytes) -> bytes:
    """Validate the artifact and undo only the pinned shell substitutions."""
    _verify(result, OUTPUT)
    source = _apply(result, _edits(axi_patrol, rs_span), reverse=True)
    _verify(source, SOURCE)
    return source


def manifest() -> bytes:
    receipt = {
        "artifact": {"filename": OUTPUT[0], "sha256": OUTPUT[1]},
        "format_version": 1,
        "inverse_verified": True,
        "recipe": "axi-banked-rs-span-v1",
        "sources": dict((SOURCE, RS_SPAN)),
    }
    return (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("ascii")


def _load(path: Path, pin: tuple[str, str]) -> bytes:
    if path.name != pin[0] or path.is_symlink() or not path.is_file():
        raise ProjectionError(f"explicit regular input required: {pin[0]}")
    return path.read_bytes()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help=SOURCE[0])
    parser.add_argument("--rs-span", type=Path, required=True, help=RS_SPAN[0])
    parser.add_argument("--manifest", action="store_true", help="emit validated manifest instead of RTL")
    args = parser.parse_args()
    try:
        result = derive(_load(args.source, SOURCE), _load(args.rs_span, RS_SPAN))
    except (OSError, ProjectionError) as error:
        print(f"RS AXI span projection: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(manifest() if args.manifest else result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
