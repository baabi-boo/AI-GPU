#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive an opt-in P2 response owner for paired 64-byte sector records.

The frozen owner remains the legacy lower-sector source. The generated leaf
changes only its module name and the admission alignment. Home, partition,
whole-beat aperture checks and the original typed response/debt paths are
unchanged. This derivation does not enable a stock or default route.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys


SOURCE = (
    "VX_hbm3e_p2_response_owner.sv",
    "26bafa5331514eb590594d5da18601410c7237d191a9f5ca5f5808d017938f25",
)
OUTPUT = (
    "VX_hbm3e_p2_paired_sector_response_owner.sv",
    "5ad8296b57bfbb506b65ca3aadbb6301f63538b596673da172fd86e57b0b4835",
)
SOURCE_BYTES = 14109
_EDITS = (
    (
        b"module VX_hbm3e_p2_response_owner import VX_p2_coh_bridge_pkg::*; #(\n",
        b"module VX_hbm3e_p2_paired_sector_response_owner import VX_p2_coh_bridge_pkg::*; #(\n",
    ),
    (
        b"            && home_slice == SLICE_INDEX && p2_req_in[s].addr[6:0] == 0\n",
        b"            && home_slice == SLICE_INDEX && p2_req_in[s].addr[5:0] == 0\n",
    ),
)


class ProjectionError(ValueError):
    """The source or projected bytes do not satisfy the frozen recipe."""


def _verify(data: bytes, pin: tuple[str, str]) -> None:
    if hashlib.sha256(data).hexdigest() != pin[1]:
        raise ProjectionError(f"{pin[0]}: byte digest does not match the pinned input")


def _apply(data: bytes, *, reverse: bool = False) -> bytes:
    edits = reversed(_EDITS) if reverse else iter(_EDITS)
    for original, projected in edits:
        anchor, replacement = (projected, original) if reverse else (original, projected)
        if data.count(anchor) != 1 or replacement in data:
            raise ProjectionError("exact projection context is absent or ambiguous")
        data = data.replace(anchor, replacement, 1)
    return data


def derive(source: bytes) -> bytes:
    """Return the exact projection, proving an inverse for this input."""
    _verify(source, SOURCE)
    result = _apply(source)
    if restore(result) != source:
        raise ProjectionError("inverse did not reproduce the frozen source")
    return result


def restore(result: bytes) -> bytes:
    """Recover the original only from a byte-exact projected leaf."""
    _verify(result, OUTPUT)
    original = _apply(result, reverse=True)
    _verify(original, SOURCE)
    return original


def manifest() -> bytes:
    """Describe the recipe; the CLI emits this only after derive succeeds."""
    receipt = {
        "artifact": {"filename": OUTPUT[0], "sha256": OUTPUT[1]},
        "format_version": 1,
        "inverse_verified": True,
        "recipe": "p2-paired-sector-response-owner-v1",
        "replacement_sites": len(_EDITS),
        "sources": {SOURCE[0]: SOURCE[1]},
    }
    return (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("ascii")


def _read_source(path: Path) -> bytes:
    if path.name != SOURCE[0] or not path.is_file() or path.resolve(strict=True) != path.absolute():
        raise ProjectionError(f"explicit regular non-aliased source required: {SOURCE[0]}")
    with path.open("rb") as stream:
        return stream.read(SOURCE_BYTES + 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help=SOURCE[0])
    parser.add_argument("--manifest", action="store_true", help="emit the validated recipe manifest instead of RTL")
    args = parser.parse_args(argv)
    try:
        result = derive(_read_source(args.source))
    except (OSError, ProjectionError) as error:
        print(f"P2 paired-sector response-owner projection: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(manifest() if args.manifest else result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
