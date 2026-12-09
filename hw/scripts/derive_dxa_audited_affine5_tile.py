#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive an opt-in P151 narrow profile view of exact P112 stock RTL."""
import argparse
import hashlib
import json
from pathlib import Path

OLD="VX_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile"
NEW="VX_dxa_v2_rv64_guarded_role_pair_rs_audited_affine5_tile"
ORIGINAL="49ec97dd8f2b8c8232ad70d81539e8e703494d032187715ca3f04755655f9775"
START="    localparam integer BYTE_BOUND_WIDTH = ADDR_WIDTH + 1;"
END="    // Every beat is checked in its original frozen 25-bit geometry."
def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, detail):
    if not condition:
        raise ValueError(detail)

def transform(raw):
    require(sha(raw) == ORIGINAL, "exact source changed")
    s=raw.decode("ascii")
    require(s.count(START) == s.count(END) == 1, "nonunique profile boundary")
    a, b = s.index(START), s.index(END)
    require(a < b, "profile boundaries out of order")
    old=s[a:b]
    require(old.count("assign bind_profile_ok =") == 1 and old.count("offered_source_base") == 3,
            "stock grant condition changed")
    offered="    wire [31:0] offered_source_base = SOURCE_BASE[bind_slot];\n    wire [32:0] offered_source_end = {1'b0, offered_source_base} + 33'd128;\n"
    require(s.count(offered) == 1, "unexpected leased source aliases")
    repl=offered+"""
    // Only the optional tuple admitted to the unchanged source selector
    // changes here. The stock publisher, audited scoped loan and complete
    // downstream descriptor validation remain the original owners.
    VX_dxa_v2_guarded_affine5_profile #(
        .ADDR_WIDTH (ADDR_WIDTH),
        .LMEM_ADDR_WIDTH (LMEM_ADDR_WIDTH),
        .DIM_WIDTH (DIM_WIDTH)
    ) u_affine5_profile (
        .bind_lmem_base, .bind_lmem_window_base, .bind_lmem_window_end,
        .bind_rank, .bind_elem_log2, .bind_source_base, .bind_shape,
        .bind_extent, .bind_origin, .bind_strides, .bind_expected_bytes,
        .bind_oob_fill, .bind_swizzle, .bind_im2col, .bind_batch, .bind_step,
        .bind_dilation, .bind_pad, .bind_decompress, .bind_codec,
        .bind_input_bytes, .offered_source_base, .offered_source_end,
        .bind_profile_ok
    );

"""
    notes=[
        ("module "+OLD,"module "+NEW),(old,repl),
        ("// Raw Snappy-only stock pair joined to a mounted two-beat RS host fill.",
         "// Bounded rank-five affine stock pair with an audited two-beat logical RS source."),
        ("    // One paid source pair, rank-one raw Snappy, and no alternate codec.",
         "    // One paid source pair for an uncompressed rank-five affine descriptor."),
        ("    // still requires the decoder terminal and both original stock results.",
         "    // still requires the original endpoint terminal and both stock results."),
    ]
    for x,y in notes:
        require(s.count(x) == 1 and y not in s, "nonunique forward projection")
        s=s.replace(x,y,1)
    check=s
    for x,y in reversed(notes):
        require(check.count(y) == 1, "nonunique inverse projection")
        check=check.replace(y,x,1)
    require(raw == check.encode("ascii"), "projection does not restore the exact original")
    require("u_resident_select" in s and ".source_prepared(audited_source_prepared)" in s,
            "profile projection detached the source selector or audit handoff")
    return s.encode("ascii")
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",required=True,type=Path)
    parser.add_argument("--out-dir",required=True,type=Path)
    a=parser.parse_args()
    if a.source.resolve(strict=True)!=a.source or not a.source.is_file() or a.source.is_symlink():
        parser.error("supply exact absolute source path")
    if a.out_dir.exists() or a.out_dir.is_symlink():parser.error("output directory must be absent")
    out=transform(a.source.read_bytes())
    a.out_dir.mkdir()
    f=a.out_dir/(NEW+".sv")
    with f.open("xb") as x:x.write(out)
    print(json.dumps({"artifact":f.name,"source_sha256":ORIGINAL,"projected_sha256":sha(out),
        "inverse_verified":True,"edit_count":5},sort_keys=True))
if __name__=="__main__":raise SystemExit(main())
