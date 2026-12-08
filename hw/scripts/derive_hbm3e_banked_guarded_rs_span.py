#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the optional RS global span shell from the exact SECDED planner.

The frozen parent remains the only checked-in span RTL. Only the bound
four-lane RS service changes; native evidence is a separate gate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys


SOURCE = (
    "VX_hbm3e_banked_guarded_secded_span_service.sv",
    "362191d2a97d78c58ceb44d479bac8ca6a2f93e7d20aa48b7691173f9cfa2566",
)
RS_PATROL = (
    "VX_hbm3e_banked_guarded_rs_patrol_service.sv",
    "353b6314206e082f11cdd77115b8229e32ab172ca3cd2abf35f6255dec654e79",
)
RS_CODEWORD = (
    "VX_hbm3e_banked_guarded_rs_codeword_top.sv",
    "b7ec9e2ad20841eae6aeea9d754d9e31156370d6dddd8f6abefe375728414102",
)
SCRUB_PATROL = (
    "VX_hbm3e_guarded_scrub_patrol.sv",
    "9a247656182afd5e1d15450271716f434cae44fa3272b519198c5ce75b0be71c",
)
OUTPUT = (
    "VX_hbm3e_banked_guarded_rs_span_service.sv",
    "374f1286db5e3ad4781e1307fbaa042c05be9ea11012ea7f44b73a8c30c88095",
)
MANIFEST = "banked-guarded-rs-span.json"

# Exact byte contexts. Reverse-order application must restore the source.
HUNKS: tuple[tuple[bytes, bytes], ...] = (
    (b"""// One trusted, aligned physical span for the four-way striped SECDED service.
// A capped run plans the first min(beats, cap) addresses, then stripes that
// plan. Lanes may finish out of address order: the plan is NOT a completed
// prefix, and only copied child receipts are evidence of completed work.
// The cycle limit and pacing apply at each child's active boundary. There is
// no group pause, stop, wall-clock deadline, interlock or rollback.
//
// Reset is coordinated with all four guards and PHYs. The installed medium
// already uses the P79 SECDED format. This is not a stock or RS binding.
module VX_hbm3e_banked_guarded_secded_span_service""",
     b"""// One trusted physical span across four already provisioned RS1 lanes.
// Reuse the exact P80 widened budget plan and its paid lane receipts.
// A capped plan is not a globally completed prefix. The once-accepted
// P82 format declaration owns admission only, not resize, authentication,
// recovery, or a change of stored format. Coordinate reset with all
// guards and PHYs. No physical Chipkill or default memory binding.
module VX_hbm3e_banked_guarded_rs_span_service"""),
    (b"""    parameter integer GUARD_DEPTH = 8,
    parameter integer CHANNEL_SLOTS = 8,
    parameter integer PHY_GENERATION_BITS = 3,
    localparam integer ALL_CLIENTS = FOREGROUND_CLIENTS + 4,
    localparam integer SLOT_BITS = (CHANNEL_SLOTS > 1 ? $clog2(CHANNEL_SLOTS) : 1),
    localparam integer TOKEN_BITS = SLOT_BITS + PHY_GENERATION_BITS
) (
    input  wire                             clk,
    input  wire                             reset,

""",
     b"""    parameter integer GUARD_DEPTH = 4,
    localparam integer ALL_CLIENTS = FOREGROUND_CLIENTS + 4
) (
    input  wire                             clk,
    input  wire                             reset,

    input  wire                             media_format_valid,
    output wire                             media_format_ready,
    input  wire [1:0]                       media_format,
    output wire [1:0]                       storage_format,
    output wire                             media_open,
    output wire                             media_format_fault,

"""),
    (b"""    output wire [TOKEN_BITS-1:0]            phy_cmd_token [4],""",
     b"""    output wire [7:0]                       phy_cmd_token [4],"""),
    (b"""    input  wire [TOKEN_BITS-1:0]            phy_cpl_token [4],""",
     b"""    input  wire [3:0]                       phy_cpl_write,
    input  wire [7:0]                       phy_cpl_token [4],"""),
    (b"""    assign span_run_ready = !reset && state_q == IDLE && !span_protocol_fault && !unexpected_receipt;""",
     b"""    // Only the real registered P82 mount opens this top's ingress. Even
    // a local BAD_SPAN depends on ownership by an actual post-mount edge.
    // Already active lane offers and owed replies have no mount gate here.
    assign span_run_ready = !reset && media_open && state_q == IDLE
                         && !span_protocol_fault && !unexpected_receipt;"""),
    (b"""    VX_hbm3e_banked_guarded_secded_patrol_service #(
        .FOREGROUND_CLIENTS(FOREGROUND_CLIENTS), .GUARD_DEPTH(GUARD_DEPTH),
        .CHANNEL_SLOTS(CHANNEL_SLOTS), .PHY_GENERATION_BITS(PHY_GENERATION_BITS)
    ) u_patrol_service (
        .clk, .reset,""",
     b"""    VX_hbm3e_banked_guarded_rs_patrol_service #(
        .FOREGROUND_CLIENTS(FOREGROUND_CLIENTS), .GUARD_DEPTH(GUARD_DEPTH)
    ) u_patrol_service (
        .clk, .reset, .media_format_valid, .media_format_ready, .media_format, .storage_format,
        .media_open, .media_format_fault,"""),
    (b"""        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,""",
     b"""        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write, .phy_cpl_token,"""),
    (b"""    assert property (@(posedge clk) disable iff (reset)
        span_rsp_valid && !span_rsp_ready |=> span_rsp_valid &&""",
     b"""    assert property (@(posedge clk) disable iff (reset)
        !media_open |-> !span_run_ready && !span_busy && !span_rsp_valid && patrol_run_valid == '0);
    assert property (@(posedge clk) disable iff (reset)
        $rose(media_open) |-> $past(media_format_valid && media_format_ready
                                    && media_format == 2'd1 && storage_format == 2'd1));
    assert property (@(posedge clk) disable iff (reset)
        media_open |=> media_open);
    assert property (@(posedge clk) disable iff (reset)
        span_rsp_valid && !span_rsp_ready |=> span_rsp_valid &&"""),
)


class ProjectionError(ValueError):
    """The requested projection is not exact or the output is unsafe."""


def _verify(data: bytes, pin: tuple[str, str]) -> None:
    if hashlib.sha256(data).hexdigest() != pin[1]:
        raise ProjectionError(f"{pin[0]}: byte digest does not match exact source")


def _project(data: bytes, reverse: bool = False) -> bytes:
    order = reversed(HUNKS) if reverse else iter(HUNKS)
    for original, result in order:
        search, replace = (result, original) if reverse else (original, result)
        if data.count(search) != 1:
            raise ProjectionError("missing or ambiguous exact projection context")
        data = data.replace(search, replace, 1)
    return data


def derive(source: bytes, rs_patrol: bytes, rs_codeword: bytes, scrub_patrol: bytes) -> bytes:
    for data, pin in zip(
        (source, rs_patrol, rs_codeword, scrub_patrol),
        (SOURCE, RS_PATROL, RS_CODEWORD, SCRUB_PATROL),
    ):
        _verify(data, pin)
    result = _project(source)
    if restore(result) != source:
        raise ProjectionError("inverse did not restore the original span bytes")
    return result


def restore(result: bytes) -> bytes:
    _verify(result, OUTPUT)
    source = _project(result, reverse=True)
    _verify(source, SOURCE)
    return source


def manifest() -> bytes:
    data = {
        "artifact": {"filename": OUTPUT[0], "sha256": OUTPUT[1]},
        "format_version": 1,
        "inverse_verified": True,
        "recipe": "banked-rs-span-v1",
        "sources": dict((SOURCE, RS_PATROL, RS_CODEWORD, SCRUB_PATROL)),
    }
    return (json.dumps(data, ensure_ascii=True, indent=2, sort_keys=True) + "\n").encode("ascii")


def _load(path: Path, pin: tuple[str, str]) -> bytes:
    if path.name != pin[0] or path.is_symlink() or not path.is_file():
        raise ProjectionError(f"explicit regular input required: {pin[0]}")
    return path.read_bytes()


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _reject_checkout(fd: int) -> None:
    try:
        marker = os.stat(".git", dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    rejection = "output must be outside Git checkouts and worktrees"
    if not stat.S_ISDIR(marker.st_mode):
        raise ProjectionError(rejection)
    child = os.open(".git", _DIR_FLAGS, dir_fd=fd)
    try:
        opened = os.fstat(child)
        if (opened.st_dev, opened.st_ino) != (marker.st_dev, marker.st_ino):
            raise ProjectionError(rejection)
        # An inert sandbox stub can lack all Git identity metadata.
        # A real marker or any ambiguous identity entry fails closed.
        for identity in ("HEAD", "objects", "refs", "commondir", "gitdir", "config", "index"):
            try:
                os.stat(identity, dir_fd=child, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise ProjectionError(rejection)
    finally:
        os.close(child)


def _write_fresh(out_dir: Path, result: bytes, receipt: bytes) -> None:
    dest = out_dir if out_dir.is_absolute() else Path.cwd() / out_dir
    if dest.anchor != "/" or not dest.name or ".." in dest.parts:
        raise ProjectionError("output must name a fresh absolute or local directory")
    parent = os.open("/", _DIR_FLAGS)
    try:
        _reject_checkout(parent)
        for component in dest.parts[1:-1]:
            child = os.open(component, _DIR_FLAGS, dir_fd=parent)
            os.close(parent)
            parent = child
            _reject_checkout(parent)
        os.mkdir(dest.name, mode=0o700, dir_fd=parent)
        output = os.open(dest.name, _DIR_FLAGS, dir_fd=parent)
        try:
            for name, data in ((OUTPUT[0], result), (MANIFEST, receipt)):
                fd = os.open(
                    name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o644, dir_fd=output,
                )
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
        finally:
            os.close(output)
    finally:
        os.close(parent)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help=SOURCE[0])
    parser.add_argument("--rs-patrol", type=Path, required=True, help=RS_PATROL[0])
    parser.add_argument("--rs-codeword", type=Path, required=True, help=RS_CODEWORD[0])
    parser.add_argument("--scrub-patrol", type=Path, required=True, help=SCRUB_PATROL[0])
    parser.add_argument("--out-dir", type=Path, required=True, help="fresh out-of-tree directory")
    args = parser.parse_args()
    try:
        result = derive(
            _load(args.source, SOURCE), _load(args.rs_patrol, RS_PATROL),
            _load(args.rs_codeword, RS_CODEWORD), _load(args.scrub_patrol, SCRUB_PATROL),
        )
        receipt = manifest()
        _write_fresh(args.out_dir, result, receipt)
    except (OSError, ProjectionError) as error:
        print(f"RS span projection: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(receipt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
