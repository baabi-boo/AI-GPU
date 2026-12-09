#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Choose the tracked scoped writer for exactly the previously measured board."""
import argparse
import runpy
from hashlib import sha256
from pathlib import Path

BASE = "2a2ee3146c812408f932b9d2e8f1958d936f6e35d83bc9f456144989b0087da6"
WARM_PROJECT = "0b74fdc99a4cc0028dd18233b41bfc8719fe591122c42bc951bebce6ef3c569d"
WARM_ROLES = {
    "warm-board": ("board","36861dcd0ce7afc70cc321096910e8b13e86c2ed0fb8268ae80bc0396df40a2b",
                   "de209eb87cb3b2cc4211d13c09ba6579c82561813be3fc36a578a054d469cdac"),
    "historical-writer": ("writer","a7f581cfb51ca7e4717b001fdf77d2f96484f3ca24d85fa9cf209811739a1ceb",
                          "df45af1c96926665c3bc69d9841cfc4d0dd2e65b9aaeadcc9035df46178f62c3"),
}
FIXED = b"    VX_dxa_v2_b2_transport_axil_writer warm_writer (\n"
TRACKED = (b"    VX_dxa_v2_b2_scoped_transport_axil_writer "
           b"#(.ENABLE_WARM_FIXED_KINDS(1'b1)) warm_writer (\n")

def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--role", choices=("tracked-board", *WARM_ROLES), default="tracked-board")
    parser.add_argument("--warm-projector", type=Path)
    args = parser.parse_args()
    raw = args.source.read_bytes()
    if args.role=="tracked-board":
        if args.warm_projector is not None or sha256(raw).hexdigest()!=BASE or raw.count(FIXED)!=1 or TRACKED in raw:
            raise ValueError("unexpected previously measured writer board")
        selected=raw.replace(FIXED,TRACKED,1)
        if selected.count(TRACKED)!=1 or selected.replace(TRACKED,FIXED,1)!=raw:
            raise ValueError("board writer selection not reversible")
    else:
        function,before,after=WARM_ROLES[args.role]
        if (args.warm_projector is None or sha256(args.warm_projector.read_bytes()).hexdigest()!=WARM_PROJECT
                or sha256(raw).hexdigest()!=before):
            raise ValueError("unexpected archival projector or role input")
        selected=runpy.run_path(str(args.warm_projector))[function](raw.decode()).encode()
        if sha256(selected).hexdigest()!=after:
            raise ValueError("unexpected exact archival projection")
    with args.out.open("xb") as out:
        out.write(selected)

if __name__ == "__main__":
    main()
