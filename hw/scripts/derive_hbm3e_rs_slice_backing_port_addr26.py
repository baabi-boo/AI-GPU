#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the frozen ordered RS slice port into the 26-bit banked aperture.

Only beat width, the widened aperture limit, and the address projection
are changed. The old ownership, response and fault logic is copied exactly
by this checked derivation; the legacy leaf remains unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys


SOURCE = (
    "VX_hbm3e_rs_slice_backing_port.sv",
    "d80d67a91c51ea6b37a0cabafac4c11206fd0069c60da753991ad530af3a99c8",
)
OUTPUT = (
    "VX_hbm3e_rs_slice_backing_port_addr26.sv",
    "ac8cfdb64d7b24b1e947be437ef3601fb4207e8079ecd50edcbc34b1198edeee",
)

_EDITS = (
    (b"// One opt-in, ordered slice endpoint for a dedicated P52 foreground port.\n",
     b"// One opt-in ordered slice endpoint for a dedicated banked RS foreground port.\n"),
    (b"// media_open is the actual monotonic P52 mount result. Coordinate reset\n",
     b"// media_open is the actual monotonic storage mount result. Coordinate reset\n"),
    (b"module VX_hbm3e_rs_slice_backing_port #(\n",
     b"module VX_hbm3e_rs_slice_backing_port_addr26 #(\n"),
    (b"    output wire [24:0]                  fg_req_beat,\n",
     b"    output wire [25:0]                  fg_req_beat,\n"),
    (b"    // P52 accepts 25 physical 64-byte beat bits. Compare an entire aligned\n"
     b"    // beat using all 48 byte bits and a carry bit before deriving that index.\n"
     b"    localparam [48:0] APERTURE_END = 49'd2147483648;\n",
     b"    // Compare the entire aligned beat using all 48 byte bits and a\n"
     b"    // carry before deriving the 26-bit index in the four-lane fabric.\n"
     b"    localparam [48:0] APERTURE_END = 49'h1_0000_0000;\n"),
    (b"    logic [24:0] beat_q;\n", b"    logic [25:0] beat_q;\n"),
    (b"                    beat_q <= request_legal ? slice_req_addr[30:6] : '0;\n",
     b"                    beat_q <= request_legal ? slice_req_addr[31:6] : '0;\n"),
    (b"        && ({1'b0, addr_q} + 49'd64) <= APERTURE_END && fg_req_beat == addr_q[30:6]);\n",
     b"        && ({1'b0, addr_q} + 49'd64) <= APERTURE_END && fg_req_beat == addr_q[31:6]);\n"),
)


class ProjectionError(ValueError):
    """Bytes are not the pinned leaf or an exact edit anchor is ambiguous."""


def _verify(data: bytes, pin: tuple[str, str]) -> None:
    if hashlib.sha256(data).hexdigest() != pin[1]:
        raise ProjectionError(f"{pin[0]}: byte digest does not match exact source")


def _apply(data: bytes, *, reverse: bool = False) -> bytes:
    order = reversed(_EDITS) if reverse else iter(_EDITS)
    for old, new in order:
        anchor, replacement = (new, old) if reverse else (old, new)
        if data.count(anchor) != 1:
            raise ProjectionError("missing or ambiguous exact projection context")
        data = data.replace(anchor, replacement, 1)
    return data


def derive(source: bytes) -> bytes:
    _verify(source, SOURCE)
    result = _apply(source)
    _verify(result, OUTPUT)
    if restore(result) != source:
        raise ProjectionError("inverse did not restore the exact legacy leaf")
    return result


def restore(result: bytes) -> bytes:
    _verify(result, OUTPUT)
    original = _apply(result, reverse=True)
    _verify(original, SOURCE)
    return original


def manifest() -> bytes:
    receipt = {
        "artifact": {"filename": OUTPUT[0], "sha256": OUTPUT[1]},
        "format_version": 1,
        "inverse_verified": True,
        "recipe": "rs-slice-backing-addr26-v1",
        "sources": dict((SOURCE,)),
    }
    return (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("ascii")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help=SOURCE[0])
    parser.add_argument("--manifest", action="store_true", help="emit validated manifest instead of RTL")
    args = parser.parse_args()
    try:
        if args.source.name != SOURCE[0] or args.source.is_symlink() or not args.source.is_file():
            raise ProjectionError(f"explicit regular input required: {SOURCE[0]}")
        result = derive(args.source.read_bytes())
    except (OSError, ProjectionError) as error:
        print(f"RS slice address projection: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(manifest() if args.manifest else result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
