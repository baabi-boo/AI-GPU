#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project one P136 test-only paired PUTS verification-decode CE.

Only the selected post-write decoder operand changes for the exact retained
d3 PUTS. Physical SRAM, encoder, decoder timing, response and safety logic
are the original P135 bytes. This file does not add a product injection pin.
"""

import argparse
import hashlib
import json
from pathlib import Path

FILENAME = "VX_l2_clean_paired_release_dir.sv"
SOURCE_SHA = "436ad330aed6875dbcc517a1f403191b79f20b79125b19ff60ca622a095687d5"
SOURCE_GIT = "516d41f03ebce7200e940bed05554d460a961e08"
OUTPUT_SHA = "8c897f7a76d65722ce461644f083a35491f9a5b28ea5bb20519a9a8c77fbd18c"
OUTPUT_GIT = "e9baff1d240a77888219d12124d2808568c6c3e2"

ANCHOR = b".codeword_in(way_raw_cw[w]),"
REPLACEMENT = b""".codeword_in(
                (((verify_decode === 1'b1) && (way_decode_in[w] === 1'b1)
                    && (WINDOW_BASE === 48'h0000_0000_2000)
                    && (WINDOW_END === 48'h0000_0000_2100)
                    && (req_q.op === CMD_PUTS)
                    && (req_q.id === 8'hd3)
                    && (req_q.addr === 48'h0000_0000_2000)
                    && (req_q.requester === 5'd1)
                    && (req_q.partition === 3'd1)
                    && (req_q.sector_mask === 2'b11))
                    ? (way_raw_cw[w] ^ 72'h1) : way_raw_cw[w])
            ),"""


def digests(raw: bytes) -> tuple[str, str]:
    header = f"blob {len(raw)}\0".encode("ascii")
    return hashlib.sha256(raw).hexdigest(), hashlib.sha1(header + raw).hexdigest()


def project(raw: bytes) -> tuple[bytes, dict]:
    if digests(raw) != (SOURCE_SHA, SOURCE_GIT):
        raise ValueError("input differs from the exact P135 paired release directory")
    if raw.count(ANCHOR) != 1 or REPLACEMENT in raw:
        raise ValueError("expected one unique original decoder operand")
    emitted = raw.replace(ANCHOR, REPLACEMENT, 1)
    if (emitted.count(REPLACEMENT) != 1 or ANCHOR in emitted
            or emitted.replace(REPLACEMENT, ANCHOR, 1) != raw):
        raise ValueError("the one-site inverse did not return the exact P135 source")
    if digests(emitted) != (OUTPUT_SHA, OUTPUT_GIT):
        raise ValueError("projected source differs from the sealed P136 variant")
    return emitted, {
        "bytes": len(emitted),
        "edits": 1,
        "filename": FILENAME,
        "git_blob": OUTPUT_GIT,
        "input_git_blob": SOURCE_GIT,
        "input_sha256": SOURCE_SHA,
        "inverse_verified": True,
        "mode": "mounted-paired-put-verify-ce",
        "sha256": OUTPUT_SHA,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("source", type=Path)
    parser.add_argument("output_dir", nargs="?", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check == (args.output_dir is not None):
        parser.error("provide either --check or a fresh output directory")
    try:
        if args.source.name != FILENAME:
            raise ValueError("incorrect P135 input basename")
        emitted, receipt = project(args.source.read_bytes())
        if args.output_dir is not None:
            args.output_dir.mkdir()
            target = args.output_dir / FILENAME
            with target.open("xb") as stream:
                stream.write(emitted)
            if target.read_bytes() != emitted:
                raise ValueError("projected file differs on byte readback")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
