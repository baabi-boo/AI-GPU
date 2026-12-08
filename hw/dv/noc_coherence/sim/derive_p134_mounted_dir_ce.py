#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build the P134 mounted directory CE case from exact P132 controller bytes.

Test only: perturb one actual way-0 lookup decoder operand for the named
accepted GETS. The original RAM, encoder, decoder timing, response logic
and assertions remain in place. This is not a production fault-injection pin.
"""

import argparse
import hashlib
import json
from pathlib import Path

FILENAME = "VX_l2_clean_paired_permission_dir.sv"
SOURCE_SHA = "ed8925e28096293c2c1d9c1e0b746594c2f57d76a61e1c01b5e4445fefc01152"
SOURCE_GIT = "af3233d10a0d07cc1817ce9a549e696c50c2fd6f"
OUTPUT_SHA = "a71ad88f1178db118fce3f7af0c7456208eb43b0d046509897abe3f4d7968ffc"
OUTPUT_GIT = "3dfd0a68d0524fe5b24421bf59cb2907113310a1"

ANCHOR = b".codeword_in(way_raw_cw[w]),"
REPLACEMENT = b""".codeword_in(
                (((w == 0) && (lookup_decode === 1'b1)
                    && (WINDOW_BASE === 48'h0000_0000_2000)
                    && (WINDOW_END === 48'h0000_0000_2100)
                    && (req_q.op === CMD_GETS)
                    && (req_q.id === 8'hc4)
                    && (req_q.addr === 48'h0000_0000_2040)
                    && (req_q.requester === 5'd1)
                    && (req_q.partition === 3'd1)
                    && (req_q.sector_mask === 2'b10))
                    ? (way_raw_cw[w] ^ 72'h1) : way_raw_cw[w])
            ),"""


def digests(raw: bytes) -> tuple[str, str]:
    header = f"blob {len(raw)}\0".encode("ascii")
    return hashlib.sha256(raw).hexdigest(), hashlib.sha1(header + raw).hexdigest()


def project(raw: bytes) -> tuple[bytes, dict]:
    if digests(raw) != (SOURCE_SHA, SOURCE_GIT):
        raise ValueError("input differs from the exact published P132 directory controller")
    if raw.count(ANCHOR) != 1 or REPLACEMENT in raw:
        raise ValueError("expected exactly one unprojected decoder operand")
    generated = raw.replace(ANCHOR, REPLACEMENT, 1)
    if (generated.count(REPLACEMENT) != 1 or ANCHOR in generated
            or generated.replace(REPLACEMENT, ANCHOR, 1) != raw):
        raise ValueError("one-site inverse did not recover the complete input")
    if digests(generated) != (OUTPUT_SHA, OUTPUT_GIT):
        raise ValueError("projected controller differs from the pinned variant")
    return generated, {
        "bytes": len(generated),
        "edits": 1,
        "filename": FILENAME,
        "git_blob": OUTPUT_GIT,
        "input_git_blob": SOURCE_GIT,
        "input_sha256": SOURCE_SHA,
        "inverse_verified": True,
        "mode": "mounted-lookup-ce7",
        "sha256": OUTPUT_SHA,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output_dir", nargs="?", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check == (args.output_dir is not None):
        parser.error("provide either --check or a fresh output directory")
    try:
        generated, receipt = project(args.source.read_bytes())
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
