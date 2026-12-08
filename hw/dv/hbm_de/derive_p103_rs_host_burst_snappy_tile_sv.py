#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind the exact P101 passive stock fixture to the P103 burst upload."""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path

OLD="dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile"
NEW="dxa_v2_rv64_guarded_role_pair_rs_host_burst_snappy_tile"
INPUT_SHA256="d01ddd8dd224c01d27183b2f13db88d9bd1b1ec64080a3df860a236a068f2c97"
OUTPUT_SHA256="26e66f1f4203bf301ddf709d245a52c66fd7bcbb085175a532af9a4836e24942"
EDITS=(
    (OLD.encode(),NEW.encode(),2),
    (b"    output wire fill_source_write_paid,\n",
     b"    output wire fill_source_write_paid,\n"
     b"    output wire [1:0] fill_source_write_paid_mask,\n"
     b"    output wire [7:0] fill_source_paid_prefix_bytes,\n",1),
    (b"    output wire lease_aw_fire,\n",
     b"    output wire lease_aw_fire,\n"
     b"    output wire lease_w_fire,\n"
     b"    output wire [25:0] lease_permit_source_beat,\n",1),
    (b"        .fill_source_write_paid,\n",
     b"        .fill_source_write_paid,\n"
     b"        .fill_source_write_paid_mask,\n"
     b"        .fill_source_paid_prefix_bytes,\n",1),
    (b"        .bind_lmem_window_end((`VX_CFG_LMEM_LOG_SIZE+1)'(416)),\n",
     b"        .bind_lmem_window_end((`VX_CFG_LMEM_LOG_SIZE+1)'(448)),\n",1),
    (b"    wire [31:0] source_base = 32'h3008;\n",
     b"    wire [31:0] source_base = 32'h3018;\n",1),
    (b"        .bind_extent(40'd6),\n",
     b"        .bind_extent(40'd9),\n",1),
    (b"        .bind_expected_bytes((`VX_CFG_LMEM_LOG_SIZE+1)'(48)),\n",
     b"        .bind_expected_bytes((`VX_CFG_LMEM_LOG_SIZE+1)'(72)),\n",1),
    (b"        .bind_input_bytes(32'd30),\n",
     b"        .bind_input_bytes(32'd70),\n",1),
    (b"    assign lease_aw_fire = u_dut.u_fill.aw_fire;\n",
     b"    assign lease_aw_fire = u_dut.u_fill.aw_fire;\n"
     b"    assign lease_w_fire = u_dut.u_fill.w_fire;\n"
     b"    assign lease_permit_source_beat = u_dut.u_fill.permit_source_beat;\n",1),
)

def apply(raw: bytes, reverse: bool=False) -> bytes:
    for a,b,n in reversed(EDITS) if reverse else EDITS:
        old,new=(b,a) if reverse else (a,b)
        if raw.count(old)!=n:
            raise ValueError(f"wrong exact passive board anchor count for {old[:50]!r}")
        raw=raw.replace(old,new)
    return raw

def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("out",type=Path)
    args=parser.parse_args()
    if args.source.name!="tb_"+OLD+"_top.sv" or not args.source.is_file() or args.source.is_symlink():
        raise ValueError("expected exact regular stock Snappy fixture")
    raw=args.source.read_bytes()
    if sha256(raw).hexdigest()!=INPUT_SHA256:
        raise ValueError("stock Snappy fixture SHA256 mismatch")
    board=apply(raw)
    if sha256(board).hexdigest()!=OUTPUT_SHA256 or apply(board,True)!=raw:
        raise ValueError("projected burst Snappy passive board or inverse mismatch")
    args.out.mkdir()
    f=args.out/("tb_"+NEW+"_top.sv")
    with f.open("xb") as fd:
        fd.write(board)
    print(OUTPUT_SHA256,f.name,len(board))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
