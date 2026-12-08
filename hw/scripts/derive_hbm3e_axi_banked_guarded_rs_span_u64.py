#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the mounted scalar plus dual-read RS topology, without changing its bases.

The private scalar engine is the exact P29 body with only the admitted guard
address cap widened by one bit. The P93 shell gains one separate scalar
port on the same mounted P91 guard. Emit checked bytes to stdout.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys


SOURCE = (
    "VX_hbm3e_axi_banked_guarded_rs_span_read_pair_top.sv",
    "32e77643e79de4800b5181ff62f4bf7945af3cbac05450b2d6fb581af79e395b",
)
RS_SPAN = (
    "VX_hbm3e_banked_guarded_rs_span_service.sv",
    "374f1286db5e3ad4781e1307fbaa042c05be9ea11012ea7f44b73a8c30c88095",
)
U64_SOURCE = (
    "VX_hbm3e_axi_u64_guarded.sv",
    "0c4b5eee51e3dbd0508f09c330d13bd68389b6e0471ba9ad5985e96e7aec48ab",
)
MOUNTED_U64 = (
    "VX_hbm3e_axi_mounted_u64_guarded.sv",
    "3dae01a02a4ba075fd32c2b06e6bd5a24a0aec3c91d7f5b3562bba367163f3c3",
)
TOP = (
    "VX_hbm3e_axi_banked_guarded_rs_span_u64_top.sv",
    "a021a6d8350e6ae627c89c1e20472fdaa4c9a4279ece14c4e4a5e40d5e4d9eb1",
)
ENGINE = (
    "VX_hbm3e_axi_u64_guarded_addr26.sv",
    "ab90e82fec3f805a42d22e2580967ff2528c9a7c965da12e98a5e1ff63fa7661",
)

_AXI_PINS = b"""
s_awvalid s_awready s_awaddr s_awid s_awlen s_awsize s_awburst s_awlock
s_wvalid s_wready s_wdata s_wstrb s_wlast
s_bvalid s_bready s_bid s_bresp
s_arvalid s_arready s_araddr s_arid s_arlen s_arsize s_arburst s_arlock
s_rvalid s_rready s_rid s_rdata s_rlast s_rresp
""".split()
_AXI_NAME = re.compile(rb"\bs_[a-z][a-z0-9_]*\b")
_AXI_FIRST = b"    input  wire                     s_awvalid,\n"
_SPAN_PORTS = b"    // One trusted span; no competing lane-local RUN or control.\n"

_HEADER = b"""// One trusted RS mount and four guarded foreground positions: bulk
// write (0), the two original bulk readers (1/2), and scalar AXI (3).
// The scalar port is independent, but all traffic uses the same striping,
// beat reservation, repair controller and physical media. AXI IDs do not
// establish order across the two host ports. No default or physical claim.
module VX_hbm3e_axi_banked_guarded_rs_span_u64_top"""

_SCALAR_DIAGNOSTICS = b"""    output wire scalar_protocol_fault,
    output wire scalar_guard_read_corrected_pulse,
    output wire scalar_guard_write_corrected_pulse,

"""

_SCALAR_BIND_HEAD = b"""    // Forward real scalar READ/WRITE returns from the same foreground guard.
    assign rsp_op[SCALAR_CLIENT] = {1'b0, fg_rsp_write[SCALAR_CLIENT]};
    VX_hbm3e_axi_mounted_u64_guarded #(
        .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS), .GUARD_TAG_BITS(GUARD_TAG_BITS)
    ) u_scalar (
        .clk, .reset, .media_open,
"""

_SCALAR_BIND_TAIL = b"""        .guard_req_valid(req_valid[SCALAR_CLIENT]), .guard_req_ready(req_ready[SCALAR_CLIENT]),
        .guard_req_op(req_op[SCALAR_CLIENT]), .guard_req_beat(req_beat[SCALAR_CLIENT]),
        .guard_req_tag(req_tag[SCALAR_CLIENT]), .guard_req_data(req_data[SCALAR_CLIENT]),
        .guard_req_strobe(req_strobe[SCALAR_CLIENT]),
        .guard_rsp_valid(rsp_valid[SCALAR_CLIENT]), .guard_rsp_ready(rsp_ready[SCALAR_CLIENT]),
        .guard_rsp_op(rsp_op[SCALAR_CLIENT]), .guard_rsp_tag(rsp_tag[SCALAR_CLIENT]),
        .guard_rsp_data(rsp_data[SCALAR_CLIENT]), .guard_rsp_corrected(rsp_corrected[SCALAR_CLIENT]),
        .guard_rsp_error(rsp_error[SCALAR_CLIENT]), .axi_protocol_fault(scalar_protocol_fault),
        .guard_read_corrected_pulse(scalar_guard_read_corrected_pulse),
        .guard_write_corrected_pulse(scalar_guard_write_corrected_pulse)
    );

"""

_ENGINE_EDITS = (
    (b"module VX_hbm3e_axi_u64_guarded #(", b"module VX_hbm3e_axi_u64_guarded_addr26 #("),
    (b"GUARD_ADDR_BITS > 25 || GUARD_TAG_BITS < 1",
     b"GUARD_ADDR_BITS > 26 || GUARD_TAG_BITS < 1"),
    (b"VX_hbm3e_axi_u64_guarded: unsupported AXI or guard geometry",
     b"VX_hbm3e_axi_u64_guarded_addr26: unsupported AXI or guard geometry"),
)


class ProjectionError(ValueError):
    """Bytes are not the pinned integration or a patch anchor is ambiguous."""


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


def _apply(data: bytes, edits: tuple[tuple[bytes, bytes], ...], *, reverse: bool = False) -> bytes:
    order = reversed(edits) if reverse else iter(edits)
    for old, new in order:
        search, replacement = (new, old) if reverse else (old, new)
        _one(data, search)
        data = data.replace(search, replacement, 1)
    return data


def _top_edits(source: bytes, rs_span: bytes, mounted_u64: bytes) -> tuple[tuple[bytes, bytes], ...]:
    for data, pin in ((source, SOURCE), (rs_span, RS_SPAN), (mounted_u64, MOUNTED_U64)):
        _verify(data, pin)
    old_header = _between(
        source,
        b"// One mounted RS domain, a single AXI writer and two different live read IDs.\n",
        b" #(\n    parameter integer AXI_ADDR_BITS = 48,\n",
    )
    bulk_ports = _between(source, _AXI_FIRST, _SPAN_PORTS)
    mounted_ports = _between(
        mounted_u64, _AXI_FIRST,
        b"    output wire                        guard_req_valid,\n",
    )
    if mounted_ports != bulk_ports or _AXI_NAME.findall(bulk_ports) != _AXI_PINS:
        raise ProjectionError("scalar and bulk AXI port shapes differ")
    scalar_ports = _AXI_NAME.sub(lambda m: b"s64_" + m[0][2:], bulk_ports)
    scalar_links = b"".join(b"        ." + pin + b"(s64_" + pin[2:] + b"),\n" for pin in _AXI_PINS)
    memory = b"    VX_hbm3e_banked_guarded_rs_span_service #(\n"
    end = b"\x60endif\nendmodule\n"
    return (
        (old_header, _HEADER),
        (b"    localparam integer FOREGROUND_CLIENTS = 3,\n",
         b"    localparam integer FOREGROUND_CLIENTS = 4,\n"),
        (bulk_ports,
         bulk_ports + b"    // Independent, naturally aligned 64-bit host port.\n"
         + scalar_ports + _SCALAR_DIAGNOSTICS),
        (b"VX_hbm3e_axi_banked_guarded_rs_span_read_pair_top: unsupported AXI geometry",
         b"VX_hbm3e_axi_banked_guarded_rs_span_u64_top: unsupported AXI geometry"),
        (b"    localparam integer WRITE_CLIENT = 0, FIRST_READ_CLIENT = 1;\n",
         b"    localparam integer WRITE_CLIENT = 0, FIRST_READ_CLIENT = 1;\n"
         b"    localparam integer SCALAR_CLIENT = 3;\n"),
        (memory, _SCALAR_BIND_HEAD + scalar_links + _SCALAR_BIND_TAIL + memory),
        (b".fg_req_write(3'b001)",
         b".fg_req_write({req_op[SCALAR_CLIENT] == 2'd1, 3'b001})"),
        (end,
         b"    assert property (@(posedge clk) disable iff (reset)\n"
         b"        req_valid[SCALAR_CLIENT] |-> req_op[SCALAR_CLIENT] inside {2'd0, 2'd1});\n" + end),
    )


def derive(
    source: bytes, rs_span: bytes, u64_source: bytes, mounted_u64: bytes,
) -> tuple[bytes, bytes]:
    _verify(u64_source, U64_SOURCE)
    edits = _top_edits(source, rs_span, mounted_u64)
    top = _apply(source, edits)
    engine = _apply(u64_source, _ENGINE_EDITS)
    _verify(top, TOP)
    _verify(engine, ENGINE)
    if _apply(top, edits, reverse=True) != source or restore_engine(engine) != u64_source:
        raise ProjectionError("inverse did not restore both frozen inputs")
    return top, engine


def restore_top(top: bytes, source: bytes, rs_span: bytes, mounted_u64: bytes) -> bytes:
    _verify(top, TOP)
    original = _apply(top, _top_edits(source, rs_span, mounted_u64), reverse=True)
    _verify(original, SOURCE)
    return original


def restore_engine(engine: bytes) -> bytes:
    _verify(engine, ENGINE)
    original = _apply(engine, _ENGINE_EDITS, reverse=True)
    _verify(original, U64_SOURCE)
    return original


def manifest() -> bytes:
    receipt = {
        "artifacts": dict((TOP, ENGINE)),
        "format_version": 1,
        "inverse_verified": True,
        "recipe": "axi-banked-rs-span-bulk-and-u64-v1",
        "sources": dict((SOURCE, RS_SPAN, U64_SOURCE, MOUNTED_U64)),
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
    parser.add_argument("--u64-source", type=Path, required=True, help=U64_SOURCE[0])
    parser.add_argument("--mounted-u64", type=Path, required=True, help=MOUNTED_U64[0])
    parser.add_argument("--emit", choices=("top", "engine", "manifest"), default="top",
                        help="choose the checked binary stdout artifact")
    args = parser.parse_args()
    try:
        top, engine = derive(
            _load(args.source, SOURCE), _load(args.rs_span, RS_SPAN),
            _load(args.u64_source, U64_SOURCE), _load(args.mounted_u64, MOUNTED_U64),
        )
    except (OSError, ProjectionError) as error:
        print(f"RS AXI bulk/scalar projection: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write({"top": top, "engine": engine, "manifest": manifest()}[args.emit])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
