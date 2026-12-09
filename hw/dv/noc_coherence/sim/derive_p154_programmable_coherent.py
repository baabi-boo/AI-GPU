#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Attach the exact programmable cadence to the frozen optional coherent route."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

OLD="p2_guarded_rs_single_die_autonomous_top"
NEW="p2_guarded_rs_single_die_programmable_top"
PRODUCT="7883f1643311c9663d02a1bd9c923179858e6447586d872fd7a383138d7b0f70"
BOARD="64eb43373952f6418716957524f4aae7d40b36f62824cfe9b42bb83d84197ddd"
CADENCE="7dc6ea36650ae9fd0e77c4e5fd4deeb161718d14d7fc9b101fb0b31b80fced9a"

def digest(x): return sha256(x).hexdigest()

def transform(raw,pin,edits):
    if digest(raw)!=pin: raise ValueError("not the exact frozen projection")
    t=raw.decode("ascii")
    for a,b in edits:
        if t.count(a)!=1: raise ValueError(f"unbound exact anchor: {a!r}")
        t=t.replace(a,b,1)
    back=t
    for a,b in reversed(edits):
        if back.count(b)!=1: raise ValueError("ambiguous inverse")
        back=back.replace(b,a,1)
    if back.encode("ascii")!=raw: raise ValueError("exact inverse differs")
    return t.encode("ascii")

def main():
    cli=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for x in ("stock-product","stock-board","cadence","out-dir"):
        cli.add_argument("--"+x,type=Path,required=True)
    a=cli.parse_args()
    if digest(a.cadence.read_bytes())!=CADENCE: raise ValueError("wrong programmable cadence")
    arm="    input wire [31:0] arm_epoch,\n"
    connect="        .arm_epoch,\n"
    epochs=(arm,arm+"    input wire [32:0] arm_start_addr,\n    input wire [32:0] arm_end_addr,\n")
    controls=(connect,connect+"        .arm_start_addr,\n        .arm_end_addr,\n")
    top=transform(a.stock_product.read_bytes(),PRODUCT,[
        ("module VX_"+OLD,"module VX_"+NEW),epochs,controls,
        ("""    VX_hbm3e_rs_background_span_owner #(
        .WINDOW_BASE(33'h000002440), .WINDOW_END(33'h000002500),""",
         """    VX_hbm3e_rs_background_programmable_span_owner #(
        .APERTURE_BASE(33'h000002440), .APERTURE_END(33'h000002500),
        .LEASE_MAX_BEATS(27'd3),""")])
    board=transform(a.stock_board.read_bytes(),BOARD,[
        ("module tb_"+OLD,"module tb_"+NEW),epochs,controls,
        ("    VX_"+OLD+" u_dut (","    VX_"+NEW+" u_dut ("),
        ("    output wire paid_run_valid,\n", "    output wire paid_run_valid,\n"
         "    output wire [32:0] paid_run_start_addr,\n"
         "    output wire [32:0] paid_run_end_addr,\n"
         "    output wire [26:0] paid_run_max_attempts,\n"),
        ("    assign paid_run_valid = u_dut.stock_span_run_valid;\n",
         "    assign paid_run_valid = u_dut.stock_span_run_valid;\n"
         "    assign paid_run_start_addr = u_dut.stock_span_run_start_addr;\n"
         "    assign paid_run_end_addr = u_dut.stock_span_run_end_addr;\n"
         "    assign paid_run_max_attempts = u_dut.stock_span_run_max_attempts;\n")])
    artifacts={"VX_"+NEW+".sv":top,"tb_"+NEW+".sv":board}
    a.out_dir.mkdir(exist_ok=False)
    for name,data in artifacts.items(): (a.out_dir/name).write_bytes(data)
    print(json.dumps({"inverse_verified":True,"product_sha256":PRODUCT,"board_sha256":BOARD,
                      "cadence_sha256":CADENCE,"derived_sha256":{n:digest(b) for n,b in artifacts.items()}},sort_keys=True))

if __name__=="__main__":
    main()
