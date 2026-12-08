#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project one P132 DV-only fault at way 0's real ECC decoder input.

Each variant is a separate model source, never a production controller edit.
The physical RAM pins, raw readback, valid timing, decoder, assertions, and
controller/receipt logic stay byte-identical outside that one connection.
"""

import argparse
import hashlib
import json
from pathlib import Path
from typing import NamedTuple

FILENAME = "VX_l2_clean_paired_permission_dir.sv"
SOURCE_SHA = "ed8925e28096293c2c1d9c1e0b746594c2f57d76a61e1c01b5e4445fefc01152"
SOURCE_GIT = "af3233d10a0d07cc1817ce9a549e696c50c2fd6f"
ANCHOR = b"            .clk, .reset, .valid_in(way_decode_in[w]), .codeword_in(way_raw_cw[w]),\n"


class Variant(NamedTuple):
    stage: str
    operand: str
    sha256: str
    git_blob: str


VARIANTS = {
    "lookup-ce": Variant(
        "lookup_decode", "(way_raw_cw[w] ^ 72'h1)",
        "f99ee9d526194b3d62a34b210383fdcfa71e0659d132e96edda19e35189eb280",
        "41878252697d5075c229e1b368a2ccb4e1da084d",
    ),
    "lookup-ue": Variant(
        "lookup_decode", "(way_raw_cw[w] ^ 72'h3)",
        "5ebdb61d73afa1b58d966a9c1f71da25b146cf4bb28b8c8bd77e9b6e9fd6cdd4",
        "524c7167e206a0bd012535337ad7b2d1ca0d90ef",
    ),
    # Stock Hsiao-valid codeword for a semantically bad 0x8050 row:
    # the low half is live without any low reader. This is not a data-bit flip
    # and must not itself produce an ECC CE or UE.
    "lookup-shape": Variant(
        "lookup_decode", "72'h7f_0000_0000_0000_8050",
        "060ea2c9dcd5f2559d1f5a4d29b95b3a4da4852500f37a507b10d23c5f259b3f",
        "b9a4273916c31864f38f17e927faa99d16d0c62d",
    ),
    "verify-ce": Variant(
        "verify_decode", "(way_raw_cw[w] ^ 72'h1)",
        "394f1ba8acfb74666965832acff87272996dff13c97697be390a32c03178e1bf",
        "7df44f377c1a375bfb2853183719b139bf17d991",
    ),
}


def digests(raw: bytes) -> tuple[str, str]:
    header = f"blob {len(raw)}\0".encode("ascii")
    return hashlib.sha256(raw).hexdigest(), hashlib.sha1(header + raw).hexdigest()


def project(raw: bytes, mode: str) -> tuple[bytes, dict]:
    if digests(raw) != (SOURCE_SHA, SOURCE_GIT):
        raise ValueError("input differs from the exact P132 controller R2")
    spec = VARIANTS[mode]
    replacement = (
        "            .clk, .reset, .valid_in(way_decode_in[w]),\n"
        f"            .codeword_in(((w == 0) && {spec.stage})\n"
        f"                ? {spec.operand} : way_raw_cw[w]),\n"
    ).encode("ascii")
    if raw.count(ANCHOR) != 1 or replacement in raw:
        raise ValueError("expected one unique original decoder-input site")
    generated = raw.replace(ANCHOR, replacement, 1)
    if (generated.count(replacement) != 1 or ANCHOR in generated
            or generated.replace(replacement, ANCHOR, 1) != raw):
        raise ValueError("the one-site inverse did not return the exact original")
    if digests(generated) != (spec.sha256, spec.git_blob):
        raise ValueError("generated variant does not match the pinned bytes")
    return generated, {
        "bytes": len(generated),
        "edits": 1,
        "filename": FILENAME,
        "git_blob": spec.git_blob,
        "input_git_blob": SOURCE_GIT,
        "input_sha256": SOURCE_SHA,
        "inverse_verified": True,
        "mode": mode,
        "sha256": spec.sha256,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=tuple(VARIANTS))
    parser.add_argument("source", type=Path)
    parser.add_argument("output_dir", nargs="?", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check == (args.output_dir is not None):
        parser.error("provide either --check or a fresh output directory")
    try:
        generated, receipt = project(args.source.read_bytes(), args.mode)
        if args.output_dir is not None:
            args.output_dir.mkdir()
            dest = args.output_dir / FILENAME
            with dest.open("xb") as stream:
                stream.write(generated)
            if dest.read_bytes() != generated:
                raise ValueError("projected file differs on byte readback")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
