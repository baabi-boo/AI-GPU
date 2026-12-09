#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Mount the verified third fixed register mapping without projecting a POST owner."""
import argparse
from hashlib import sha256
from pathlib import Path

BASE = "df45af1c96926665c3bc69d9841cfc4d0dd2e65b9aaeadcc9035df46178f62c3"
RESULT = "4bac29bc9fd83285ab17354bb69538296c84ba134b19b23fddf25d7fe945e610"
LO256 = b"            3'd6: return {1'b1, 16'h0120, 32'd256};        // Fixed warm-page tail LO\n"
LO384 = b"            3'd7: return {1'b1, 16'h0120, 32'd384};        // Fixed third-page tail LO\n"

def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    raw = args.source.read_bytes()
    if sha256(raw).hexdigest() != BASE or raw.count(LO256) != 1 or LO384 in raw:
        raise ValueError("unexpected fixed writer source")
    result = raw.replace(LO256, LO256 + LO384, 1)
    if (sha256(result).hexdigest() != RESULT or result.count(LO384) != 1
            or result.replace(LO384, b"", 1) != raw):
        raise ValueError("unexpected third writer result")
    with args.out.open("xb") as out:
        out.write(result)

if __name__ == "__main__":
    main()
