#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the opt-in P120 local no-wake barrier store and WSU seam.

Exact stock inputs, isolated output names and verified inverse. The original
stock arbitration, issued WCTL/TXBAR applies and phase/unlock paths stay
intact. The private typed discard adds a state-only write to the real RAM
after exclusive inspection; it is not a standard barrier operation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys


RECIPE = "p120-native-reserved-barrier-discard-v1"
MANIFEST = "reserved-barrier-discard-store.json"
# filename, SHA-256, Git blob, byte length for each old and new artifact
_SPECS = {
    "bar": (
        ("VX_bar_unit.sv",
         "1bdf82a33ed9703c03cf0da331f998f4f8b3bbc1ff8372b013f2d5f5fdb3ae96", "f6239012e335f2bb5224026f9f13938806be63fd", 15603),
        ("VX_bar_unit_reserved_discard.sv",
         "c993392d3eb809f5ccf69af7956c3f536afb386b72b774e06a45496b3a05138f", "b5d34339bc4de2a1aefdf8dc110373fd9fa72354", 24301),
    ),
    "shared": (
        ("VX_warp_shared_unit.sv",
         "f3f4ed256fb4eff50f423c4df8f4e15e8312dd93d6bb5bf2ee182bba6d44d5dd", "de5ed3db5f34c994335efde2d0ef0031b29b2686", 9120),
        ("VX_warp_shared_unit_reserved_discard.sv",
         "83522c05f2ac6cd3586989cf030ba45c25da3fa886d37ce724c92665f51ef8d1", "1f0f86c4d2a26f6c07bca624560841b0405249c8", 11871),
    ),
}

# Exact unique sites. Preserve all other bytes and reject both input drift
# and a generated artifact that cannot be restored to its stock operand.
_EDITS = {
    "bar": (
        (
            (b"module VX_bar_unit import VX_gpu_pkg::*; #(\n"
             b"    parameter `STRING INSTANCE_ID = \"\"\n"
             b") (\n"),
            (b"module VX_bar_unit_reserved_discard import VX_gpu_pkg::*; #(\n"
             b"    parameter `STRING INSTANCE_ID = \"\",\n"
             b"    parameter logic [1:0] ROLE_ID = 2'd0,\n"
             b"    parameter logic [BAR_ADDR_W-1:0] RESERVED_BAR_SLOT = '0\n"
             b") (\n"),
        ),
        (
            (b"    output wire [`VX_CFG_NUM_WARPS-1:0] unlock_mask // warps to unlock\n"
             b");\n"),
            (b"    output wire [`VX_CFG_NUM_WARPS-1:0] unlock_mask, // warps to unlock\n"
             b"\n"
             b"    input wire discard_normal_offer,\n"
             b"    input wire discard_scope_live,\n"
             b"    input wire discard_valid,\n"
             b"    output wire discard_ready,\n"
             b"    input wire [31:0] discard_group_epoch,\n"
             b"    input wire [1:0] discard_role,\n"
             b"    input wire [31:0] discard_member_seq,\n"
             b"    input wire [BAR_ADDR_W-1:0] discard_bar_slot,\n"
             b"    input wire discard_bar_phase,\n"
             b"\n"
             b"    output wire discard_ack_valid,\n"
             b"    input wire discard_ack_ready,\n"
             b"    output wire [31:0] discard_ack_group_epoch,\n"
             b"    output wire [1:0] discard_ack_role,\n"
             b"    output wire [31:0] discard_ack_member_seq,\n"
             b"    output wire [BAR_ADDR_W-1:0] discard_ack_bar_slot,\n"
             b"    output wire discard_ack_bar_phase,\n"
             b"    output wire [1:0] discard_ack_status,\n"
             b"    output wire discard_ack_state_write,\n"
             b"    output wire discard_ack_phase_unchanged,\n"
             b"    output wire discard_ack_wake,\n"
             b"\n"
             b"    output wire discard_probe_fire,\n"
             b"    output wire discard_state_fire\n"
             b");\n"),
        ),
        (
            (b"    localparam USE_GBAR = ((`VX_CFG_NUM_CORES * `VX_CFG_NUM_CLUSTERS) > 1);\n"),
            (b"    localparam USE_GBAR = ((`VX_CFG_NUM_CORES * `VX_CFG_NUM_CLUSTERS) > 1);\n"
             b"\n"
             b"    // A failed owner may request one inspect-then-write on the reserved\n"
             b"    // local slot. IDLE/ACK are independent of the original stock traffic.\n"
             b"    localparam logic [1:0] DISCARD_APPLIED = 2'd0, DISCARD_NOT_DISCARDABLE = 2'd1;\n"
             b"    typedef enum logic [1:0] {DISCARD_IDLE, DISCARD_PROBE, DISCARD_APPLY, DISCARD_ACK} discard_state_t;\n"
             b"    typedef struct packed {\n"
             b"        logic [31:0] group_epoch;\n"
             b"        logic [1:0] role;\n"
             b"        logic [31:0] member_seq;\n"
             b"        logic [BAR_ADDR_W-1:0] bar_slot;\n"
             b"        logic bar_phase;\n"
             b"    } discard_ticket_t;\n"
             b"    discard_state_t discard_state_q;\n"
             b"    discard_ticket_t discard_ticket_q;\n"
             b"    logic [1:0] discard_ack_status_q;\n"
             b"    logic discard_ack_state_write_q, discard_ack_phase_unchanged_q, discard_ack_wake_q;\n"
             b"\n"
             b"    if (USE_GBAR || NB_BITS < 1 || BAR_ADDR_W > 16\n"
             b"        || (ROLE_ID != 2'd0 && ROLE_ID != 2'd2)\n"
             b"        || int'(NB_WIDTH'(RESERVED_BAR_SLOT)) >= `VX_CFG_NUM_BARRIERS\n"
             b"        || (int'(RESERVED_BAR_SLOT) >> NB_BITS) >= `VX_CFG_NUM_WARPS) begin : g_discard_geometry\n"
             b"        initial $fatal(1, \"unsupported private reserved-barrier geometry\");\n"
             b"    end\n"),
        ),
        (
            (b"    // Barriers store\n"
             b"    wire [BAR_STATEW-1:0] store_state_rdata;\n"
             b"    wire                  store_phase_rdata;\n"
             b"    wire [BAR_ADDR_W-1:0] store_raddr = read_addr;\n"
             b"    reg [BAR_ADDR_W-1:0]  store_waddr;\n"
             b"    wire [BAR_STATEW-1:0] store_state_wdata = {mask_n, count_n, events_n};\n"
             b"    wire                  store_state_write = req_valid;\n"),
            (b"    // Barriers store\n"
             b"    wire [BAR_STATEW-1:0] store_state_rdata;\n"
             b"    wire                  store_phase_rdata;\n"
             b"    wire [BAR_ADDR_W-1:0] store_raddr = discard_probe_fire ? discard_ticket_q.bar_slot : read_addr;\n"
             b"    reg [BAR_ADDR_W-1:0]  store_waddr;\n"
             b"    wire [BAR_STATEW-1:0] store_state_wdata = discard_state_fire ? '0 : {mask_n, count_n, events_n};\n"
             b"    wire                  store_state_write = req_valid || discard_state_fire;\n"),
        ),
        (
            (b"`ifdef DBG_TRACE_PIPELINE\n"
             b"    always @(posedge clk) begin\n"),
            (b"\n"
             b"    // WSU gives every fresh ordinary offer priority. req_valid below is\n"
             b"    // the original registered apply (no READY); do not interfere with it\n"
             b"    // or with the one following registered unlock. An operation that loses\n"
             b"    // either quiet edge refuses rather than reinterpreting a newer state.\n"
             b"    wire discard_quiet = discard_scope_live && !discard_normal_offer && !req_valid\n"
             b"                      && !gbar_rsp_apply && !unlock_valid_r && active_warps == '0;\n"
             b"    wire discard_ticket_matches = discard_group_epoch != 0 && discard_member_seq != 0\n"
             b"                                 && discard_role == ROLE_ID && discard_bar_slot == RESERVED_BAR_SLOT;\n"
             b"    wire discard_snapshot_matches = store_waddr == discard_ticket_q.bar_slot\n"
             b"                                    && store_state_valid && phase_r == discard_ticket_q.bar_phase\n"
             b"                                    && events_r == EVENT_WIDTH'(1) && count_r == '0 && mask_r == '0;\n"
             b"    assign discard_ready = !reset && discard_state_q == DISCARD_IDLE;\n"
             b"    wire discard_take = discard_valid && discard_ready;\n"
             b"    assign discard_probe_fire = !reset && discard_state_q == DISCARD_PROBE && discard_quiet;\n"
             b"    assign discard_state_fire = !reset && discard_state_q == DISCARD_APPLY\n"
             b"                              && discard_quiet && discard_snapshot_matches;\n"
             b"    assign discard_ack_valid = !reset && discard_state_q == DISCARD_ACK;\n"
             b"    wire discard_ticket_t discard_ack_head = discard_ack_valid ? discard_ticket_q : '0;\n"
             b"    assign {discard_ack_group_epoch, discard_ack_role, discard_ack_member_seq,\n"
             b"            discard_ack_bar_slot, discard_ack_bar_phase} = discard_ack_head;\n"
             b"    assign discard_ack_status = discard_ack_valid ? discard_ack_status_q : '0;\n"
             b"    assign discard_ack_state_write = discard_ack_valid && discard_ack_state_write_q;\n"
             b"    assign discard_ack_phase_unchanged = discard_ack_valid && discard_ack_phase_unchanged_q;\n"
             b"    assign discard_ack_wake = discard_ack_valid && discard_ack_wake_q;\n"
             b"\n"
             b"    always_ff @(posedge clk) begin\n"
             b"        if (reset) begin\n"
             b"            discard_state_q <= DISCARD_IDLE;\n"
             b"            discard_ticket_q <= '0;\n"
             b"            discard_ack_status_q <= DISCARD_NOT_DISCARDABLE;\n"
             b"            discard_ack_state_write_q <= 1'b0;\n"
             b"            discard_ack_phase_unchanged_q <= 1'b0;\n"
             b"            discard_ack_wake_q <= 1'b0;\n"
             b"        end else begin\n"
             b"            case (discard_state_q)\n"
             b"                DISCARD_IDLE: if (discard_take) begin\n"
             b"                    discard_ticket_q <= {discard_group_epoch, discard_role, discard_member_seq,\n"
             b"                                         discard_bar_slot, discard_bar_phase};\n"
             b"                    discard_ack_status_q <= DISCARD_NOT_DISCARDABLE;\n"
             b"                    discard_ack_state_write_q <= 1'b0;\n"
             b"                    discard_ack_phase_unchanged_q <= 1'b0;\n"
             b"                    discard_ack_wake_q <= 1'b0;\n"
             b"                    discard_state_q <= (discard_ticket_matches && discard_quiet) ? DISCARD_PROBE : DISCARD_ACK;\n"
             b"                end\n"
             b"                DISCARD_PROBE: begin\n"
             b"                    discard_state_q <= discard_probe_fire ? DISCARD_APPLY : DISCARD_ACK;\n"
             b"                end\n"
             b"                DISCARD_APPLY: begin\n"
             b"                    if (discard_state_fire) begin\n"
             b"                        // This is the posedge of the one physical store\n"
             b"                        // write, not request admission or read observation.\n"
             b"                        discard_ack_status_q <= DISCARD_APPLIED;\n"
             b"                        discard_ack_state_write_q <= store_state_write\n"
             b"                                            && store_waddr == discard_ticket_q.bar_slot\n"
             b"                                            && store_state_wdata == '0;\n"
             b"                        discard_ack_phase_unchanged_q <= !store_phase_write\n"
             b"                                            && phase_r == discard_ticket_q.bar_phase;\n"
             b"                        discard_ack_wake_q <= unlock_valid_n || unlock_valid_r;\n"
             b"                    end\n"
             b"                    discard_state_q <= DISCARD_ACK;\n"
             b"                end\n"
             b"                DISCARD_ACK: if (discard_ack_valid && discard_ack_ready)\n"
             b"                    discard_state_q <= DISCARD_IDLE;\n"
             b"                default: discard_state_q <= DISCARD_IDLE;\n"
             b"            endcase\n"
             b"        end\n"
             b"    end\n"
             b"\n"
             b"`ifdef ASSERTIONS\n"
             b"    logic discard_check_probe_q, discard_check_paid_q, discard_check_hold_q;\n"
             b"    discard_ticket_t discard_check_head_q;\n"
             b"    logic [4:0] discard_check_receipt_q;\n"
             b"    always_ff @(posedge clk) begin\n"
             b"        if (reset) begin\n"
             b"            discard_check_probe_q <= 1'b0;\n"
             b"            discard_check_paid_q <= 1'b0;\n"
             b"            discard_check_hold_q <= 1'b0;\n"
             b"            discard_check_head_q <= '0;\n"
             b"            discard_check_receipt_q <= '0;\n"
             b"        end else begin\n"
             b"            if (discard_probe_fire)\n"
             b"                assert (discard_quiet && store_raddr == discard_ticket_q.bar_slot && !store_state_write);\n"
             b"            if (discard_state_fire)\n"
             b"                assert (discard_check_probe_q && discard_snapshot_matches && discard_quiet\n"
             b"                    && store_state_write && store_state_wdata == '0 && !store_phase_write\n"
             b"                    && !unlock_valid_n && !unlock_valid_r);\n"
             b"            if (discard_normal_offer || req_valid)\n"
             b"                assert (!discard_probe_fire && !discard_state_fire && store_raddr == read_addr);\n"
             b"            if (discard_ack_valid && discard_ack_status == DISCARD_APPLIED)\n"
             b"                assert (discard_check_paid_q && discard_ack_state_write\n"
             b"                    && discard_ack_phase_unchanged && !discard_ack_wake);\n"
             b"            if (discard_ack_valid && discard_ack_status == DISCARD_NOT_DISCARDABLE)\n"
             b"                assert (!discard_ack_state_write && !discard_ack_wake);\n"
             b"            if (discard_check_hold_q) begin\n"
             b"                assert (discard_ack_valid && discard_ack_head == discard_check_head_q);\n"
             b"                assert ({discard_ack_status, discard_ack_state_write,\n"
             b"                         discard_ack_phase_unchanged, discard_ack_wake} == discard_check_receipt_q);\n"
             b"            end\n"
             b"            discard_check_probe_q <= discard_probe_fire;\n"
             b"            if (discard_take || (discard_ack_valid && discard_ack_ready))\n"
             b"                discard_check_paid_q <= 1'b0;\n"
             b"            else if (discard_state_fire)\n"
             b"                discard_check_paid_q <= 1'b1;\n"
             b"            discard_check_hold_q <= discard_ack_valid && !discard_ack_ready;\n"
             b"            discard_check_head_q <= discard_ack_head;\n"
             b"            discard_check_receipt_q <= {discard_ack_status, discard_ack_state_write,\n"
             b"                                        discard_ack_phase_unchanged, discard_ack_wake};\n"
             b"        end\n"
             b"    end\n"
             b"`endif\n"
             b"\n"
             b"`ifdef DBG_TRACE_PIPELINE\n"
             b"    always @(posedge clk) begin\n"),
        ),
    ),
    "shared": (
        (
            (b"module VX_warp_shared_unit import VX_gpu_pkg::*; #(\n"
             b"    parameter `STRING INSTANCE_ID = \"\",\n"
             b"    parameter NUM_REQS = 1\n"
             b") (\n"),
            (b"module VX_warp_shared_unit_reserved_discard import VX_gpu_pkg::*; #(\n"
             b"    parameter `STRING INSTANCE_ID = \"\",\n"
             b"    parameter NUM_REQS = 1,\n"
             b"    parameter logic [1:0] ROLE_ID = 2'd0,\n"
             b"    parameter logic [BAR_ADDR_W-1:0] RESERVED_BAR_SLOT = '0\n"
             b") (\n"),
        ),
        (
            (b"    output wire             wspawn_pending\n"
             b");\n"),
            (b"    output wire             wspawn_pending,\n"
             b"\n"
             b"    input wire discard_scope_live,\n"
             b"    input wire discard_valid,\n"
             b"    output wire discard_ready,\n"
             b"    input wire [31:0] discard_group_epoch,\n"
             b"    input wire [1:0] discard_role,\n"
             b"    input wire [31:0] discard_member_seq,\n"
             b"    input wire [BAR_ADDR_W-1:0] discard_bar_slot,\n"
             b"    input wire discard_bar_phase,\n"
             b"\n"
             b"    output wire discard_ack_valid,\n"
             b"    input wire discard_ack_ready,\n"
             b"    output wire [31:0] discard_ack_group_epoch,\n"
             b"    output wire [1:0] discard_ack_role,\n"
             b"    output wire [31:0] discard_ack_member_seq,\n"
             b"    output wire [BAR_ADDR_W-1:0] discard_ack_bar_slot,\n"
             b"    output wire discard_ack_bar_phase,\n"
             b"    output wire [1:0] discard_ack_status,\n"
             b"    output wire discard_ack_state_write,\n"
             b"    output wire discard_ack_phase_unchanged,\n"
             b"    output wire discard_ack_wake,\n"
             b"\n"
             b"    output wire discard_probe_fire,\n"
             b"    output wire discard_state_fire\n"
             b");\n"
             b"    if (NUM_REQS != 1) begin : g_discard_requesters\n"
             b"        initial $fatal(1, \"private reserved-barrier discard requires one stock WCTL requester\");\n"
             b"    end\n"),
        ),
        (
            (b"    VX_bar_unit #(\n"
             b"        .INSTANCE_ID (`SFORMATF((\"%s-barrier\", INSTANCE_ID)))\n"
             b"    ) bar_unit (\n"),
            (b"    // This is fresh *ordinary* work only. The original bar_unit req_valid\n"
             b"    // independently conveys the old registered WCTL/TXBAR application.\n"
             b"    wire discard_txbar_offer;\n"
             b"`ifdef VX_CFG_EXT_DXA_ENABLE\n"
             b"    assign discard_txbar_offer = txbar_bus_if.valid;\n"
             b"`else\n"
             b"    assign discard_txbar_offer = 1'b0;\n"
             b"    initial $fatal(1, \"private reserved-barrier discard requires stock TXBAR\");\n"
             b"`endif\n"
             b"    wire discard_normal_offer = (|req_valid_in) || discard_txbar_offer;\n"
             b"\n"
             b"    VX_bar_unit_reserved_discard #(\n"
             b"        .INSTANCE_ID (`SFORMATF((\"%s-barrier\", INSTANCE_ID))),\n"
             b"        .ROLE_ID (ROLE_ID), .RESERVED_BAR_SLOT (RESERVED_BAR_SLOT)\n"
             b"    ) bar_unit (\n"),
        ),
        (
            (b"        .unlock_valid (bar_unlock_valid),\n"
             b"        .unlock_mask  (bar_unlock_mask)\n"
             b"    );\n"),
            (b"        .unlock_valid (bar_unlock_valid),\n"
             b"        .unlock_mask  (bar_unlock_mask),\n"
             b"        .discard_normal_offer(discard_normal_offer),\n"
             b"        .discard_scope_live(discard_scope_live),\n"
             b"        .discard_valid(discard_valid),\n"
             b"        .discard_ready(discard_ready),\n"
             b"        .discard_group_epoch(discard_group_epoch),\n"
             b"        .discard_role(discard_role),\n"
             b"        .discard_member_seq(discard_member_seq),\n"
             b"        .discard_bar_slot(discard_bar_slot),\n"
             b"        .discard_bar_phase(discard_bar_phase),\n"
             b"        .discard_ack_valid(discard_ack_valid),\n"
             b"        .discard_ack_ready(discard_ack_ready),\n"
             b"        .discard_ack_group_epoch(discard_ack_group_epoch),\n"
             b"        .discard_ack_role(discard_ack_role),\n"
             b"        .discard_ack_member_seq(discard_ack_member_seq),\n"
             b"        .discard_ack_bar_slot(discard_ack_bar_slot),\n"
             b"        .discard_ack_bar_phase(discard_ack_bar_phase),\n"
             b"        .discard_ack_status(discard_ack_status),\n"
             b"        .discard_ack_state_write(discard_ack_state_write),\n"
             b"        .discard_ack_phase_unchanged(discard_ack_phase_unchanged),\n"
             b"        .discard_ack_wake(discard_ack_wake),\n"
             b"        .discard_probe_fire(discard_probe_fire),\n"
             b"        .discard_state_fire(discard_state_fire)\n"
             b"    );\n"),
        ),
    ),
}


class ProjectionError(ValueError):
    """A source, result, or its reversible context differed from the pin."""


def _verify(data: bytes, pin: tuple[str, str, str, int]) -> None:
    name, sha, blob, length = pin
    actual_blob = hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data, usedforsecurity=False).hexdigest()
    if len(data) != length or hashlib.sha256(data).hexdigest() != sha or actual_blob != blob:
        raise ProjectionError(f"{name}: not the exact pinned bytes")


def _edit(data: bytes, role: str, *, inverse: bool) -> bytes:
    sites = _EDITS[role]
    for index in (reversed(range(len(sites))) if inverse else range(len(sites))):
        old, new = sites[index]
        anchor, replacement = (new, old) if inverse else (old, new)
        if anchor == replacement or data.count(anchor) != 1:
            raise ProjectionError(f"{role}: missing or ambiguous context at site {index + 1}")
        data = data.replace(anchor, replacement, 1)
    return data


def restore(projected: bytes, role: str) -> bytes:
    before, after = _SPECS[role]
    _verify(projected, after)
    original = _edit(projected, role, inverse=True)
    _verify(original, before)
    return original


def derive(original: bytes, role: str) -> bytes:
    before, after = _SPECS[role]
    _verify(original, before)
    projected = _edit(original, role, inverse=False)
    _verify(projected, after)
    if restore(projected, role) != original:
        raise ProjectionError(f"{role}: inverse did not restore exact stock input")
    return projected


def manifest() -> bytes:
    def describe(item):
        name, digest, blob, size = item
        return {"filename": name, "sha256": digest, "git_blob": blob, "bytes": size}

    report = {
        "format_version": 1,
        "recipe": RECIPE,
        "inverse_verified": True,
        "roles": {role: {"source": describe(before), "artifact": describe(after),
                         "edit_sites": len(_EDITS[role])}
                  for role, (before, after) in _SPECS.items()},
    }
    return (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("ascii")


def _read(path: Path, role: str) -> bytes:
    name, _, _, length = _SPECS[role][0]
    if path.name != name or path.resolve(strict=True) != path.absolute() or not path.is_file():
        raise ProjectionError(f"expected canonical input {name}")
    with path.open("rb") as stream:
        return stream.read(length + 1)


_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _reject_checkout(directory: int) -> None:
    try:
        marker = os.stat(".git", dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return
    message = "output must be outside Git checkouts/worktrees"
    if not stat.S_ISDIR(marker.st_mode):
        raise ProjectionError(message)
    check = os.open(".git", _DIR, dir_fd=directory)
    try:
        found = os.fstat(check)
        if (found.st_dev, found.st_ino) != (marker.st_dev, marker.st_ino):
            raise ProjectionError(message)
        # Ignore only inert sandbox marker directories without Git identity.
        for name in ("HEAD", "objects", "refs", "commondir", "gitdir", "config", "index"):
            try:
                os.stat(name, dir_fd=check, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise ProjectionError(message)
    finally:
        os.close(check)


def _write_fresh(path: Path, artifacts: dict[str, bytes]) -> None:
    absolute = path.absolute()
    if absolute.anchor != "/" or ".." in absolute.parts or not absolute.name:
        raise ProjectionError("output must name a fresh non-aliased directory")
    fd = os.open("/", _DIR)
    try:
        _reject_checkout(fd)
        for name in absolute.parts[1:-1]:
            child = os.open(name, _DIR, dir_fd=fd)
            os.close(fd)
            fd = child
            _reject_checkout(fd)
        os.mkdir(absolute.name, mode=0o700, dir_fd=fd)
        out = os.open(absolute.name, _DIR, dir_fd=fd)
        try:
            for name, body in artifacts.items():
                handle = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o644, dir_fd=out)
                with os.fdopen(handle, "wb") as stream:
                    stream.write(body)
        finally:
            os.close(out)
    finally:
        os.close(fd)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bar-source", type=Path, required=True, help=_SPECS["bar"][0][0])
    parser.add_argument("--shared-source", type=Path, required=True, help=_SPECS["shared"][0][0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="verify projection/inverse and report without writing")
    mode.add_argument("--out-dir", type=Path, help="fresh output directory outside Git checkouts")
    args = parser.parse_args(argv)
    try:
        artifacts = {_SPECS[role][1][0]: derive(_read(path, role), role)
                     for role, path in (("bar", args.bar_source), ("shared", args.shared_source))}
        receipt = manifest()
        if args.out_dir is not None:
            _write_fresh(args.out_dir, {**artifacts, MANIFEST: receipt})
    except (OSError, ProjectionError) as error:
        print(f"P120 reserved barrier: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(receipt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
