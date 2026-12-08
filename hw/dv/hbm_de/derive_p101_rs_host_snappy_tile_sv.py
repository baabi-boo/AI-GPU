#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the exact P96 passive board to the opt-in raw Snappy host tile."""
from hashlib import sha256
import argparse
from pathlib import Path

BASE="tb_dxa_v2_rv64_guarded_role_pair_rs_host_tile_top.sv"
BASE_SHA="ced49a5968df02b0780567ec0d61fd12a752b20267d6632fb35b900b36421826"
TARGET="tb_dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile_top.sv"
EDIT=(
    (b"module tb_dxa_v2_rv64_guarded_role_pair_rs_host_tile_top",
     b"module tb_dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile_top"),
    (b"VX_dxa_v2_rv64_guarded_role_pair_rs_host_tile #(",
     b"VX_dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile #("),
    (b".bind_codec('0)",b".bind_codec(2'd1)"),
)

def derive(raw):
    if sha256(raw).hexdigest()!=BASE_SHA:
        raise ValueError("expected exact verified P96 board")
    out=raw
    for a,b in EDIT:
        if out.count(a)!=1 or out.count(b):
            raise ValueError("unbound exact passive codec projection")
        out=out.replace(a,b,1)
    inverse=out
    for a,b in reversed(EDIT):
        if inverse.count(b)!=1:
            raise ValueError("ambiguous inverse")
        inverse=inverse.replace(b,a,1)
    if inverse!=raw:
        raise ValueError("unexpected hidden board change")
    return out

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("p96_board",type=Path);p.add_argument("out_dir",type=Path)
    a=p.parse_args()
    if a.p96_board.name!=BASE or a.p96_board.is_symlink() or not a.p96_board.is_file():
        p.error("explicit exact regular P96 board required")
    out=derive(a.p96_board.read_bytes())
    a.out_dir.mkdir(exist_ok=False)
    with (a.out_dir/TARGET).open("xb") as f:
        f.write(out)
    print(f"{sha256(out).hexdigest()} {len(out)} {TARGET}")

if __name__=="__main__":
    main()
