#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the optional programmable wrapper and passive board from P150."""
import argparse
import hashlib
import json
from pathlib import Path

HOST="hbm3e_axi_banked_guarded_rs_autonomous_top"
NEW="hbm3e_axi_banked_guarded_rs_programmable_top"
TOP_PIN="e446bac778863c81e9185a152fd916560793c88536d07e81f25de1acbe7254b0"
BOARD_PIN="f4fff8b05d79352fdcfbf452c99df32ac69382defd670429b1ec8efb82cfb2e2"
CADENCE_PIN="7dc6ea36650ae9fd0e77c4e5fd4deeb161718d14d7fc9b101fb0b31b80fced9a"

def sha(data): return hashlib.sha256(data).hexdigest()

def transform(raw,pin,edits):
    if sha(raw)!=pin: raise ValueError("source pin mismatch")
    t=raw.decode("ascii")
    for a,b in edits:
        if t.count(a)!=1: raise ValueError(f"unbound anchor {a!r}")
        t=t.replace(a,b,1)
    reverse=t
    for a,b in reversed(edits):
        if reverse.count(b)!=1: raise ValueError("projection cannot be uniquely reversed")
        reverse=reverse.replace(b,a,1)
    if reverse.encode("ascii")!=raw: raise ValueError("exact P150 inverse failed")
    return t.encode("ascii")

def main():
    cli=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for f in ("stock-top","stock-board","cadence","out-dir"):
        cli.add_argument("--"+f,type=Path,required=True)
    a=cli.parse_args()
    if sha(a.cadence.read_bytes())!=CADENCE_PIN: raise ValueError("programmed cadence pin mismatch")
    ab="""    input wire [31:0] arm_epoch,
"""
    io="""        .arm_epoch                   (arm_epoch),
"""
    top=transform(a.stock_top.read_bytes(),TOP_PIN,[
      ("module VX_"+HOST,"module VX_"+NEW),
      (ab,ab+"    input wire [32:0] arm_start_addr,\n    input wire [32:0] arm_end_addr,\n"),
      ("    VX_hbm3e_rs_background_span_owner #(\n        .WINDOW_BASE (WINDOW_BASE),\n        .WINDOW_END (WINDOW_END),",
       "    VX_hbm3e_rs_background_programmable_span_owner #(\n        .APERTURE_BASE (WINDOW_BASE),\n        .APERTURE_END (WINDOW_END),"),
      (io,io+"        .arm_start_addr              (arm_start_addr),\n        .arm_end_addr                (arm_end_addr),\n")])
    ab="    input  wire [31:0] arm_epoch,\n"
    io="        .arm_epoch,\n"
    board=transform(a.stock_board.read_bytes(),BOARD_PIN,[
      ("module tb_"+HOST,"module tb_"+NEW),
      ("    VX_"+HOST+" #(.GUARD_DEPTH(4)) u_dut (","    VX_"+NEW+" #(.GUARD_DEPTH(4)) u_dut ("),
      (ab,ab+"    input  wire [32:0] arm_start_addr,\n    input  wire [32:0] arm_end_addr,\n"),
      (io,io+"        .arm_start_addr,\n        .arm_end_addr,\n")])
    a.out_dir.mkdir(exist_ok=False)
    artifacts={"VX_"+NEW+".sv":top,"tb_"+NEW+".sv":board}
    for name,body in artifacts.items(): (a.out_dir/name).write_bytes(body)
    print(json.dumps({"inverse_verified":True,"sha256":{name:sha(body) for name,body in artifacts.items()}},sort_keys=True))

if __name__=="__main__":
    main()
