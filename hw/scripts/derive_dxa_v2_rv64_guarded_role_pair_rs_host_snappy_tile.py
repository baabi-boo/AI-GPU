#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the exact P96 mounted host tile to its raw Snappy-only entry.

The verified P96 product remains the LZ4 entry. This optional product uses
the same protected host upload, descriptor, owned stock tile and completion
paths, but admits codec 1. Its RTL is emitted to stdout, never over a source.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys


SOURCE = (
    "VX_dxa_v2_rv64_guarded_role_pair_rs_host_tile.sv",
    "714f63a2451e90f344f727e0eec833b37ee3a67b0d9c439b15950c6ed5792730",
    49439,
)
OUTPUT = (
    "VX_dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile.sv",
    "bde375d3993d9a851798d7896fb4f31706de4fcf3f0c954882cc0aa7ea5c5aec",
    49444,
)

_HEADER = b"""// One actual mounted RS host-fill domain and two private stock RV64 roles.
// c0..3 retain the protected bulk/scalar pool, c4 writes metadata, c5
// fetches it, c6 reads the paid payload. Stock I/D and tagged transport
// proofs are board-owned. No global fence, default route, or physical claim.
module VX_dxa_v2_rv64_guarded_role_pair_rs_host_tile import VX_gpu_pkg::*, VX_dxa_pkg::*;"""
_SNAPPY_HEADER = b"""// Raw Snappy-only mounted RS host-fill for two private stock RV64 roles.
// c0..3 retain the protected bulk/scalar pool, c4 writes metadata, c5
// fetches it, c6 reads the paid payload. Stock I/D and tagged transport
// proofs are board-owned. No global fence, default route, or physical claim.
module VX_dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile import VX_gpu_pkg::*, VX_dxa_pkg::*;"""

_EDITS = (
    (_HEADER, _SNAPPY_HEADER),
    (
        b"    // This entry point accepts one paid source beat and the rank-one raw\n"
        b"    // LZ4 descriptor profile. The native P32 decoder still validates the\n"
        b"    // descriptor it actually re-reads; a host-ready flag never replaces it.\n",
        b"    // One paid source beat, rank-one raw Snappy, and no alternate codec.\n"
        b"    // P32 checks the actual re-read descriptor. Post-admission success\n"
        b"    // still requires the decoder terminal and both original stock results.\n",
    ),
    (
        b"        && bind_decompress && bind_codec == 0 && !bind_im2col && bind_swizzle == 0\n",
        b"        && bind_decompress && bind_codec == 2'd1 && !bind_im2col && bind_swizzle == 0\n",
    ),
)


class ProjectionError(ValueError):
    """A source, derived artifact, or supposedly exact anchor has drifted."""


def _verify(data: bytes, pin: tuple[str, str, int]) -> None:
    if len(data) != pin[2] or hashlib.sha256(data).hexdigest() != pin[1]:
        raise ProjectionError(f"{pin[0]}: bytes do not match the pinned artifact")


def _replace(data: bytes, before: bytes, after: bytes) -> bytes:
    if data.count(before) != 1:
        raise ProjectionError("missing or ambiguous exact projection anchor")
    return data.replace(before, after, 1)


def restore(result: bytes) -> bytes:
    """Recover exactly the source of a byte-exact generated variant."""
    _verify(result, OUTPUT)
    source = result
    for before, after in reversed(_EDITS):
        source = _replace(source, after, before)
    _verify(source, SOURCE)
    return source


def derive(source: bytes) -> bytes:
    _verify(source, SOURCE)
    result = source
    for before, after in _EDITS:
        result = _replace(result, before, after)
    if restore(result) != source:
        raise ProjectionError("inverse did not recover the exact P96 top")
    return result


def manifest() -> bytes:
    receipt = {
        "artifact": {"filename": OUTPUT[0], "sha256": OUTPUT[1]},
        "format_version": 1,
        "inverse_verified": True,
        "recipe": "stock-pair-rs-host-snappy-v1",
        "sources": {SOURCE[0]: SOURCE[1]},
    }
    return (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("ascii")


def _load(path: Path) -> bytes:
    if path.name != SOURCE[0] or path.is_symlink() or not path.is_file():
        raise ProjectionError(f"explicit regular input required: {SOURCE[0]}")
    with path.open("rb") as file:
        return file.read(SOURCE[2] + 1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help=SOURCE[0])
    parser.add_argument("--manifest", action="store_true", help="emit validated manifest instead of RTL")
    args = parser.parse_args()
    try:
        result = derive(_load(args.source))
    except (OSError, ProjectionError) as error:
        print(f"stock pair RS host Snappy projection: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(manifest() if args.manifest else result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
