#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Join the qualified two-beat host owner to the exact stock Snappy tile.

The P102 allocator, write filters and accumulated proof are reused rather
than replicated. Only the original guarded payload client's two-beat
aperture and the exact lender width change on the stock side. The checked
optional RTL and manifest go to stdout; no repository source is written.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys


STOCK = (
    "VX_dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile.sv",
    "bde375d3993d9a851798d7896fb4f31706de4fcf3f0c954882cc0aa7ea5c5aec",
    49444,
)
BURST = (
    "VX_hbm3e_axi_banked_guarded_rs_span_u64_fill_burst_top.sv",
    "f4b7291be214cb20f39907d1d0bbf8c50079ad35ac102d08c2fbad3404184454",
    30198,
)
LOAN_BIND = (
    "VX_dxa_v2_guarded_host_loan_pair_bind.sv",
    "ebb6d9c749ee7dd2e8e3791af440c5a569f5db0b452c06f2a8e66ee0e00e35cc",
    14309,
)
BURST_OWNER = (
    "VX_dxa_v2_guarded_host_fill_burst_owner.sv",
    "4113fc5f768ad6d6099945933ec62253bae115dcad1063214c1e63adeccfcda6",
    15880,
)
BURST_FILTER = (
    "VX_hbm3e_guarded_exchange_burst_write_filter.sv",
    "c1e2282a37c82aac17e626a4139b63f0b74f918bea49ffa9279adec276d31432",
    8810,
)
TOP = (
    "VX_dxa_v2_rv64_guarded_role_pair_rs_host_burst_snappy_tile.sv",
    "13944145ca69b17c7fc62b82c188cc0783379372e544ea96ee79e1b991eca3d1",
    50341,
)
BINDER = (
    "VX_dxa_v2_guarded_host_loan_pair_bind_src128.sv",
    "df3d3d36f91db519bfd3abcc6e5f5128c7e02b1922f9966df1ff1622e0a1bc07",
    14327,
)

_POOL = (b"    localparam logic [32:0] SOURCE_END = ", b"    wire bulk_req_valid, bulk_req_ready, ")
_PAYMENTS = (
    b"    output wire                    fill_source_write_paid,\n",
    b"    output wire                    fill_source_b_paid,\n",
)
_WRITE_PATH = (
    b"    wire permit_source_fill, bulk_fill_capture;\n",
    b"    // No new span can write either reserved window.",
)
_BARE_GUARD_REPLY = re.compile(rb"(?<![\w.])rsp_(valid|ready)\b")
_GUARD_REPLY = re.compile(rb"(?<![\w.])guard_rsp_(valid|ready)\b")
_LOAN_INSTANCE = b"    VX_dxa_v2_guarded_host_loan_pair_bind #(\n"
_WIDE_LOAN_INSTANCE = b"    VX_dxa_v2_guarded_host_loan_pair_bind_src128 #(\n"

_BINDER_EDITS = (
    (_LOAN_INSTANCE.lstrip(), _WIDE_LOAN_INSTANCE.lstrip()),
    (
        b"    localparam logic [32:0] SOURCE_END = {1'b0, SOURCE_BASE} + 33'd64;\n"
        b"    localparam bit SHAPE_OK = JOB_BITS >= 1 && COUNT_WIDTH >= 1 && COUNT_WIDTH <= 32\n"
        b"                           && SOURCE_BASE[5:0] == 0 && SOURCE_END <= 33'h08000_0000;\n",
        b"    localparam logic [32:0] SOURCE_END = {1'b0, SOURCE_BASE} + 33'd128;\n"
        b"    localparam bit SHAPE_OK = JOB_BITS >= 1 && COUNT_WIDTH >= 1 && COUNT_WIDTH <= 32\n"
        b"                           && SOURCE_BASE[6:0] == 0 && SOURCE_END <= 33'h08000_0000;\n",
    ),
    (
        b'"VX_dxa_v2_guarded_host_loan_pair_bind: invalid loan geometry"',
        b'"VX_dxa_v2_guarded_host_loan_pair_bind_src128: invalid loan geometry"',
    ),
    (
        b"    // This current conclusion is independent of P95 READY/result/fault.\n"
        b"    // It may safely close the lender's existing release check even on\n"
        b"    // its decisive edge. Loan-side violations only feed back after a\n"
        b"    // clock, since P95's loan VALID itself depends on transport health.\n",
        b"    // This current conclusion is independent of lender READY/result/fault.\n"
        b"    // It may safely close the lender's existing release check even on\n"
        b"    // its decisive edge. Loan-side violations only feed back after a\n"
        b"    // clock, since the lender's loan VALID depends on transport health.\n",
    ),
)


class ProjectionError(ValueError):
    """The eligible source, result, or a unique byte anchor has drifted."""


def _verify(raw: bytes, pin: tuple[str, str, int]) -> None:
    if len(raw) != pin[2] or hashlib.sha256(raw).hexdigest() != pin[1]:
        raise ProjectionError(f"{pin[0]}: expected pinned bytes")


def _one(raw: bytes, anchor: bytes) -> int:
    if not anchor or raw.count(anchor) != 1:
        raise ProjectionError(f"missing or ambiguous projection context: {anchor[:65]!r}")
    return raw.index(anchor)


def _between(raw: bytes, first: bytes, following: bytes) -> bytes:
    start, end = _one(raw, first), _one(raw, following)
    if start >= end:
        raise ProjectionError("projection contexts are not in their original order")
    return raw[start:end]


def _replace(raw: bytes, before: bytes, after: bytes) -> bytes:
    a = _one(raw, before)
    return raw[:a] + after + raw[a + len(before):]


def _apply(raw: bytes, edits: tuple[tuple[bytes, bytes], ...], *, reverse: bool = False) -> bytes:
    for before, after in reversed(edits) if reverse else edits:
        a, b = (after, before) if reverse else (before, after)
        raw = _replace(raw, a, b)
    return raw


def _writer(burst: bytes) -> bytes:
    """Borrow the full P102 writer path, with only the stock seam rewired."""
    original = _between(burst, *_WRITE_PATH)
    if _GUARD_REPLY.search(original):
        raise ProjectionError("the P102 body uses reserved stock guard names")
    body, renamed = _BARE_GUARD_REPLY.subn(rb"guard_rsp_\1", original)
    if renamed != 6:
        raise ProjectionError("unexpected inherited writer return connections")
    edits = (
        (
            b"    wire fill_transport_fault = axi_write_protocol_fault || (|exchange_filter_protocol_fault)\n",
            b"    wire fill_transport_fault = loan_adapter_transport_fault\n"
            b"                             || axi_write_protocol_fault || (|exchange_filter_protocol_fault)\n",
        ),
        (
            b"        .bind_valid(fill_bind_valid), .bind_ready(fill_bind_ready), .bind_epoch(fill_bind_epoch),\n",
            b"        .bind_valid(p95_bind_valid), .bind_ready(p95_bind_ready), .bind_epoch(p95_bind_epoch),\n",
        ),
    )
    result = _apply(body, edits)
    restored, undone = _GUARD_REPLY.subn(rb"rsp_\1", _apply(result, edits, reverse=True))
    if undone != renamed or restored != original:
        raise ProjectionError("stock wiring did not preserve the exact P102 writer path")
    return result


def _top_edits(stock: bytes, burst: bytes) -> tuple[tuple[bytes, bytes], ...]:
    return (
        (
            b"// Raw Snappy-only mounted RS host-fill for two private stock RV64 roles.\n",
            b"// Raw Snappy-only stock pair joined to a mounted two-beat RS host fill.\n",
        ),
        (
            b"module " + STOCK[0][:-3].encode("ascii") + b" import VX_gpu_pkg::*, VX_dxa_pkg::*;",
            b"module " + TOP[0][:-3].encode("ascii") + b" import VX_gpu_pkg::*, VX_dxa_pkg::*;",
        ),
        (_between(stock, *_POOL), _between(burst, *_POOL)),
        (_between(stock, *_PAYMENTS), _between(burst, *_PAYMENTS)),
        (_between(stock, *_WRITE_PATH), _writer(burst)),
        (
            b"    // One paid source beat, rank-one raw Snappy, and no alternate codec.\n",
            b"    // One paid source pair, rank-one raw Snappy, and no alternate codec.\n",
        ),
        (
            b"        wire bound_scope = d == 0 ? full_meta_write\n"
            b"                        : (read_shape && (d == 1 ? in_metadata : key == SOURCE_BEAT));\n",
            b"        wire in_source = key >= SOURCE_BEAT && {1'b0, key} < {1'b0, SOURCE_BEAT} + 27'd2;\n"
            b"        wire bound_scope = d == 0 ? full_meta_write\n"
            b"                        : (read_shape && (d == 1 ? in_metadata : in_source));\n",
        ),
        (_LOAN_INSTANCE, _WIDE_LOAN_INSTANCE),
    )


def restore_top(result: bytes, stock: bytes, burst: bytes) -> bytes:
    _verify(result, TOP)
    _verify(stock, STOCK)
    _verify(burst, BURST)
    restored = _apply(result, _top_edits(stock, burst), reverse=True)
    _verify(restored, STOCK)
    return restored


def restore_binder(result: bytes) -> bytes:
    _verify(result, BINDER)
    restored = _apply(result, _BINDER_EDITS, reverse=True)
    _verify(restored, LOAN_BIND)
    return restored


def derive(stock: bytes, burst: bytes, loan_bind: bytes,
           burst_owner: bytes, burst_filter: bytes) -> tuple[bytes, bytes]:
    for raw, pin in ((stock, STOCK), (burst, BURST), (loan_bind, LOAN_BIND),
                     (burst_owner, BURST_OWNER), (burst_filter, BURST_FILTER)):
        _verify(raw, pin)
    top = _apply(stock, _top_edits(stock, burst))
    binder = _apply(loan_bind, _BINDER_EDITS)
    if restore_top(top, stock, burst) != stock or restore_binder(binder) != loan_bind:
        raise ProjectionError("unable to restore the exact old stock or lender source")
    return top, binder


def manifest() -> bytes:
    receipt = {
        "artifacts": {pin[0]: pin[1] for pin in (TOP, BINDER)},
        "format_version": 1,
        "inverse_verified": True,
        "recipe": "stock-pair-rs-host-burst-snappy-v1",
        "sources": {pin[0]: pin[1] for pin in (STOCK, BURST, LOAN_BIND, BURST_OWNER, BURST_FILTER)},
    }
    return (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("ascii")


def _load(path: Path, pin: tuple[str, str, int]) -> bytes:
    if path.name != pin[0] or path.is_symlink() or not path.is_file():
        raise ProjectionError(f"explicit regular input required: {pin[0]}")
    with path.open("rb") as file:
        return file.read(pin[2] + 1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock", type=Path, required=True, help=STOCK[0])
    parser.add_argument("--burst", type=Path, required=True, help=BURST[0])
    parser.add_argument("--loan-bind", type=Path, required=True, help=LOAN_BIND[0])
    parser.add_argument("--burst-owner", type=Path, required=True, help=BURST_OWNER[0])
    parser.add_argument("--burst-filter", type=Path, required=True, help=BURST_FILTER[0])
    parser.add_argument("--emit", choices=("top", "loan-bind", "manifest"), default="top")
    args = parser.parse_args()
    try:
        top, binder = derive(
            _load(args.stock, STOCK), _load(args.burst, BURST), _load(args.loan_bind, LOAN_BIND),
            _load(args.burst_owner, BURST_OWNER), _load(args.burst_filter, BURST_FILTER),
        )
    except (OSError, ProjectionError) as error:
        print(f"stock pair RS host burst Snappy projection: {error}", file=sys.stderr)
        return 2
    output = top if args.emit == "top" else binder if args.emit == "loan-bind" else manifest()
    sys.stdout.buffer.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
