#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the optional two-AR mounted RS top from exact P92, P91 and P93 bytes.

The old width/address checks, mount, writer, span and PHY are reused.
Only the AXI read owner and its additional foreground link differ.
Emit checked bytes to stdout; the caller owns the out-of-tree artifact.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys


SOURCE = (
    "VX_hbm3e_axi_banked_guarded_rs_span_top.sv",
    "944d3223047183d14339ef1be495663d06577014b1fb952c69274e465c3f966c",
)
RS_SPAN = (
    "VX_hbm3e_banked_guarded_rs_span_service.sv",
    "374f1286db5e3ad4781e1307fbaa042c05be9ea11012ea7f44b73a8c30c88095",
)
READ_PAIR = (
    "VX_hbm3e_axi_guarded_read_pair.sv",
    "8ccf524882decffae41c5019389951a1fe3b95d1c2dd0eec6fa58b47c350846f",
)
OUTPUT = (
    "VX_hbm3e_axi_banked_guarded_rs_span_read_pair_top.sv",
    "32e77643e79de4800b5181ff62f4bf7945af3cbac05450b2d6fb581af79e395b",
)

_HEADER = b"""// One mounted RS domain, a single AXI writer and two different live read IDs.
// Keep the exact trusted span and physical ownership. Foreground client 0
// writes; clients 1 and 2 each own an independent ordered read engine.
// The AXI profile remains aligned, unlocked, full-beat INCR. No global
// fence, media authentication, default routing or physical qualification.
module VX_hbm3e_axi_banked_guarded_rs_span_read_pair_top"""

_TRANSPORT = b"""    localparam integer WRITE_CLIENT = 0, FIRST_READ_CLIENT = 1;
    wire [FOREGROUND_CLIENTS-1:0] req_valid, req_ready, rsp_valid, rsp_ready, rsp_corrected, rsp_error;
    wire [1:0] req_op [FOREGROUND_CLIENTS], rsp_op [FOREGROUND_CLIENTS];
    wire [ADDR_BITS-1:0] req_beat [FOREGROUND_CLIENTS];
    wire [GUARD_TAG_BITS-1:0] req_tag [FOREGROUND_CLIENTS], rsp_tag [FOREGROUND_CLIENTS];
    wire [DATA_BITS-1:0] req_data [FOREGROUND_CLIENTS], rsp_data [FOREGROUND_CLIENTS];
    wire [BEAT_BYTES-1:0] req_strobe [FOREGROUND_CLIENTS];
"""

_PAIR_LINK = b"""    // One dedicated foreground client per reader, with the full lower
    // tag and actual returned direction preserved on each path.
    wire [FOREGROUND_CLIENTS-1:0] fg_rsp_write;
    assign rsp_op[WRITE_CLIENT] = {1'b0, fg_rsp_write[WRITE_CLIENT]};
    wire [1:0] pair_req_valid, pair_req_ready, pair_rsp_valid, pair_rsp_ready;
    wire [1:0] pair_rsp_corrected, pair_rsp_error;
    wire [1:0] pair_req_op [2], pair_rsp_op [2];
    wire [ADDR_BITS-1:0] pair_req_beat [2];
    wire [GUARD_TAG_BITS-1:0] pair_req_tag [2], pair_rsp_tag [2];
    wire [DATA_BITS-1:0] pair_req_data [2], pair_rsp_data [2];
    wire [BEAT_BYTES-1:0] pair_req_strobe [2];
    for (genvar r = 0; r < 2; ++r) begin : g_read_link
        localparam integer CLIENT = FIRST_READ_CLIENT + r;
        assign req_valid[CLIENT] = pair_req_valid[r];
        assign pair_req_ready[r] = req_ready[CLIENT];
        assign req_op[CLIENT] = pair_req_op[r];
        assign req_beat[CLIENT] = pair_req_beat[r];
        assign req_tag[CLIENT] = pair_req_tag[r];
        assign req_data[CLIENT] = pair_req_data[r];
        assign req_strobe[CLIENT] = pair_req_strobe[r];
        assign pair_rsp_valid[r] = rsp_valid[CLIENT];
        assign rsp_ready[CLIENT] = pair_rsp_ready[r];
        assign rsp_op[CLIENT] = {1'b0, fg_rsp_write[CLIENT]};
        assign pair_rsp_op[r] = rsp_op[CLIENT];
        assign pair_rsp_tag[r] = rsp_tag[CLIENT];
        assign pair_rsp_data[r] = rsp_data[CLIENT];
        assign pair_rsp_corrected[r] = rsp_corrected[CLIENT];
        assign pair_rsp_error[r] = rsp_error[CLIENT];
`ifndef SYNTHESIS
        assert property (@(posedge clk) disable iff (reset)
            req_valid[CLIENT] |-> req_op[CLIENT] == 2'd0
                && req_data[CLIENT] == '0 && req_strobe[CLIENT] == '0);
`endif
    end

    // One external AR/R, with two independent owned read contexts.
"""

_PAIR_PORTS = b"""        .guard_req_valid(pair_req_valid), .guard_req_ready(pair_req_ready),
        .guard_req_op(pair_req_op), .guard_req_beat(pair_req_beat),
        .guard_req_tag(pair_req_tag), .guard_req_data(pair_req_data), .guard_req_strobe(pair_req_strobe),
        .guard_rsp_valid(pair_rsp_valid), .guard_rsp_ready(pair_rsp_ready),
        .guard_rsp_op(pair_rsp_op), .guard_rsp_tag(pair_rsp_tag), .guard_rsp_data(pair_rsp_data),
        .guard_rsp_corrected(pair_rsp_corrected), .guard_rsp_error(pair_rsp_error),
        .axi_protocol_fault(axi_read_protocol_fault), .read_drained(axi_read_drained),
        .read_corrected_pulse(axi_read_corrected_pulse)
    );

    // Corrected RMW is a lower terminal observation, not a B handshake.
"""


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


def _replace(data: bytes, old: bytes, new: bytes) -> bytes:
    _one(data, old)
    return data.replace(old, new, 1)


def _edits(source: bytes, rs_span: bytes, read_pair: bytes) -> tuple[tuple[bytes, bytes], ...]:
    for data, pin in ((source, SOURCE), (rs_span, RS_SPAN), (read_pair, READ_PAIR)):
        _verify(data, pin)

    old_header = _between(
        source,
        b"// One mounted, guarded RS domain for ordinary AXI and trusted global patrol.\n",
        b" #(\n    parameter integer AXI_ADDR_BITS = 48,\n",
    )
    old_transport = _between(
        source,
        b"    localparam integer WRITE_CLIENT = 0, READ_CLIENT = 1;\n",
        b"    wire writer_inactive_arready, writer_inactive_rvalid, writer_inactive_rlast;\n",
    )
    old_reader = _between(
        source,
        b"    // Only this reader owns the public AR/R channel.\n",
        b"    assign axi_rmw_corrected_pulse = ",
    )
    read_host_binding = _between(
        old_reader,
        b"    VX_hbm3e_axi_guarded_read_ahead #(\n",
        b"        .guard_req_valid(req_valid[READ_CLIENT]),",
    )
    read_host_binding = _replace(
        read_host_binding, b"VX_hbm3e_axi_guarded_read_ahead", b"VX_hbm3e_axi_guarded_read_pair",
    )
    read_host_binding = _replace(read_host_binding, b") u_read (\n", b") u_read_pair (\n")
    return (
        (old_header, _HEADER),
        (b"    localparam integer ALL_CLIENTS = 6\n",
         b"    localparam integer FOREGROUND_CLIENTS = 3,\n"
         b"    localparam integer ALL_CLIENTS = FOREGROUND_CLIENTS + 4\n"),
        (b"    output wire axi_read_protocol_fault,\n",
         b"    output wire [1:0] axi_read_protocol_fault,\n"),
        (b"    output wire axi_read_corrected_pulse,\n",
         b"    output wire [1:0] axi_read_corrected_pulse,\n"),
        (b"VX_hbm3e_axi_banked_guarded_rs_span_top: unsupported AXI geometry",
         b"VX_hbm3e_axi_banked_guarded_rs_span_read_pair_top: unsupported AXI geometry"),
        (old_transport, _TRANSPORT),
        (old_reader, _PAIR_LINK + read_host_binding + _PAIR_PORTS),
        (b"        .FOREGROUND_CLIENTS(2), .GUARD_DEPTH(GUARD_DEPTH)\n",
         b"        .FOREGROUND_CLIENTS(FOREGROUND_CLIENTS), .GUARD_DEPTH(GUARD_DEPTH)\n"),
        (b".fg_req_write(2'b01)", b".fg_req_write(3'b001)"),
        (b"    assert property (@(posedge clk) disable iff (reset)\n"
         b"        req_valid[READ_CLIENT] |-> req_op[READ_CLIENT] == 2'd0\n"
         b"            && req_data[READ_CLIENT] == '0 && req_strobe[READ_CLIENT] == '0);\n"
         b"\x60endif\nendmodule\n", b"\x60endif\nendmodule\n"),
    )


def _apply(data: bytes, edits: tuple[tuple[bytes, bytes], ...], *, reverse: bool = False) -> bytes:
    order = reversed(edits) if reverse else iter(edits)
    for old, new in order:
        search, replacement = (new, old) if reverse else (old, new)
        data = _replace(data, search, replacement)
    return data


def derive(source: bytes, rs_span: bytes, read_pair: bytes) -> bytes:
    edits = _edits(source, rs_span, read_pair)
    result = _apply(source, edits)
    _verify(result, OUTPUT)
    if _apply(result, edits, reverse=True) != source:
        raise ProjectionError("inverse did not restore the exact P92 top")
    return result


def restore(result: bytes, source: bytes, rs_span: bytes, read_pair: bytes) -> bytes:
    _verify(result, OUTPUT)
    parent = _apply(result, _edits(source, rs_span, read_pair), reverse=True)
    _verify(parent, SOURCE)
    return parent


def manifest() -> bytes:
    receipt = {
        "artifact": {"filename": OUTPUT[0], "sha256": OUTPUT[1]},
        "format_version": 1,
        "inverse_verified": True,
        "recipe": "axi-banked-rs-span-read-pair-v1",
        "sources": dict((SOURCE, RS_SPAN, READ_PAIR)),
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
    parser.add_argument("--read-pair", type=Path, required=True, help=READ_PAIR[0])
    parser.add_argument("--manifest", action="store_true", help="emit validated manifest instead of RTL")
    args = parser.parse_args()
    try:
        result = derive(
            _load(args.source, SOURCE), _load(args.rs_span, RS_SPAN), _load(args.read_pair, READ_PAIR)
        )
    except (OSError, ProjectionError) as error:
        print(f"RS AXI span read-pair projection: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(manifest() if args.manifest else result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
