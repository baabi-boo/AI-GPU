#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the P146 result-owner observation-only control (not production RTL)."""

import argparse
import hashlib
import json
from pathlib import Path

FILENAME = "VX_dxa_v2_guarded_gzip_tmem_i32_writeback_top.sv"
INPUT_SHA = "cb7e8d69f506ab4cbf57763fea2f0c723ca9e41d3e1e1b062285c179d28cebdb"
INPUT_GIT = "fdf7b305fe56ce7b9c1f6bf0e570fe8c262cec9a"
BEGIN = b"    VX_dxa_v2_tmem_i32_tile_writeback_owner u_writeback (\n"
END = b"    VX_dxa_v2_tmem_tile_router u_router (\n"
OLD = b"        .full_write_commit_valid     (owner_commit[1].valid),\n"
NEW = b"        .full_write_commit_valid     (owner_commit[1].valid & 32'hffff_ff7f),\n"


def pin(data):
    return (hashlib.sha256(data).hexdigest(),
            hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest())


def project(data):
    if pin(data) != (INPUT_SHA, INPUT_GIT):
        raise ValueError("not the exact frozen P146 production wrapper")
    if data.count(BEGIN) != 1 or data.count(END) != 1 or data.count(OLD) != 1 or NEW in data:
        raise ValueError("ambiguous result-owner input")
    i, j = data.index(BEGIN), data.index(END)
    if i >= j or data[i:j].count(OLD) != 1:
        raise ValueError("commit input is not that of the sole result owner")
    out = data[:i] + data[i:j].replace(OLD, NEW, 1) + data[j:]
    if out.count(NEW) != 1 or out.replace(NEW, OLD, 1) != data:
        raise ValueError("exact inverse could not restore the original wrapper")
    return out


def main():
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--source", type=Path, required=True)
    mode = arg.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--out-dir", type=Path)
    cfg = arg.parse_args()
    try:
        data = project(cfg.source.read_bytes())
        if cfg.out_dir is not None:
            cfg.out_dir.mkdir(parents=False, exist_ok=False)
            with (cfg.out_dir / FILENAME).open("xb") as f:
                f.write(data)
    except (ValueError, OSError) as exc:
        arg.exit(1, f"P146 result observation control: {exc}\n")
    digest, blob = pin(data)
    print(json.dumps(dict(bank=7, branch=1, bytes=len(data), edits=1, filename=FILENAME, git_blob=blob,
                          input_git_blob=INPUT_GIT, input_sha256=INPUT_SHA, inverse_verified=True, sha256=digest),
                     sort_keys=True))


if __name__ == "__main__":
    main()
