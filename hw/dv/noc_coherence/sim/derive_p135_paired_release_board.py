#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Retarget the exact P133 mounted monitor to the optional paired release top."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import json

OLD = "VX_p2_clean_paired_permission_guarded_rs_soc_top"
NEW = "VX_p2_clean_paired_release_guarded_rs_soc_top"
OLD_BOARD = "tb_" + OLD.removeprefix("VX_")
NEW_BOARD = "tb_" + NEW.removeprefix("VX_")
PIN = "1c57c05069537512b77b6aacca651fe189c2412b2a88759efef45b124c2a0a4f"

def project(source):
    raw = source.read_bytes()
    if source.name != OLD_BOARD + ".sv" or sha256(raw).hexdigest() != PIN:
        raise ValueError("unexpected exact P133 mounted observation board")
    edits = (
        ("module " + OLD_BOARD + " #(", "module " + NEW_BOARD + " #("),
        ("    " + OLD + " #(", "    " + NEW + " #("),
    )
    body = raw.decode("ascii")
    for old, new in edits:
        if body.count(old) != 1 or new in body:
            raise ValueError("board retarget anchor was not unique")
        body = body.replace(old, new, 1)
    restored = body
    for old, new in reversed(edits):
        if restored.count(new) != 1:
            raise ValueError("board inverse anchor was not unique")
        restored = restored.replace(new, old, 1)
    if restored.encode("ascii") != raw:
        raise ValueError("board exact byte inverse failed")
    return body.encode("ascii")

def main():
    parser = ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    body = project(args.source)
    dst = args.out_dir / (NEW_BOARD + ".sv")
    if args.check:
        if dst.read_bytes() != body:
            raise ValueError("retargeted board differs from regenerated source")
    else:
        args.out_dir.mkdir()
        dst.write_bytes(body)
    print(json.dumps({"input": PIN, "output": sha256(body).hexdigest(), "sites": 2,
                      "inverse": True}, sort_keys=True))

if __name__ == "__main__":
    main()
