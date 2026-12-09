#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind the optional pause owner to the exact coherent P155 maintenance path."""
import argparse
from hashlib import sha256
from pathlib import Path

SCOPE_PRODUCT = "984ba57e579c45690a3804fd74378ec8c4ffb170357a23a2ac3eca39b889d015"
SCOPE_BOARD = "d2610670ebe7ca04761bf1c979e85e0fe8c3e8aaa580ceb6b54481aa7e25fd34"
SCOPE_CADENCE = "90ff9b22fc00519835057dc710d72755085da6bd6493c2c2f596e56c87121d6b"
SCOPE_OWNER = "2ded87a3a52fce7323c3910504dd1c9ece0989f040d6b167b7a0d65b0a678bba"
OLD = "p2_guarded_rs_single_die_partitioned_top"
NEW = "p2_guarded_rs_single_die_paused_top"
OLDPORT = "    input wire [31:0] disable_epoch,\n"
PORTS = """    input wire pause_valid,
    output wire pause_ready,
    input wire [31:0] pause_epoch,
    input wire resume_valid,
    output wire resume_ready,
    input wire [31:0] resume_epoch,
    output wire paused,
    output wire [31:0] paused_epoch,
"""
OLDCONN = "        .disable_epoch,\n"
CONNECT = """        .pause_valid, .pause_ready, .pause_epoch,
        .resume_valid, .resume_ready, .resume_epoch,
        .paused, .paused_epoch,
"""


def sh(data):
    return sha256(data).hexdigest()


def project(raw, expected, sites):
    if sh(raw) != expected:
        raise ValueError("frozen coherent source drifted")
    data = raw.decode("ascii")
    for a, b in sites:
        if data.count(a) != 1:
            raise ValueError("ambiguous optional paused wiring anchor")
        data = data.replace(a, b, 1)
    original = data
    for a, b in reversed(sites):
        if original.count(b) != 1:
            raise ValueError("ambiguous reverse optional paused wiring")
        original = original.replace(b, a, 1)
    if original.encode("ascii") != raw:
        raise ValueError("wiring changed a frozen route")
    return data.encode("ascii")


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("stock-product","stock-board","paused-cadence","pause-owner","out-dir"):
        p.add_argument("--"+name,type=Path,required=True)
    a = p.parse_args()
    if sh(a.paused_cadence.read_bytes()) != SCOPE_CADENCE or sh(a.pause_owner.read_bytes()) != SCOPE_OWNER:
        raise ValueError("wrong exact pause cadence or owner")
    product = project(a.stock_product.read_bytes(),SCOPE_PRODUCT,(
        ("module VX_"+OLD, "module VX_"+NEW), (OLDPORT, OLDPORT+PORTS),
        (OLDCONN, OLDCONN+CONNECT),
        ("    VX_hbm3e_rs_background_partitioned_span_owner #(",
         "    VX_hbm3e_rs_background_paused_span_owner #("),
    ))
    board = project(a.stock_board.read_bytes(),SCOPE_BOARD,(
        ("module tb_"+OLD,"module tb_"+NEW),
        ("    VX_"+OLD+" u_dut (","    VX_"+NEW+" u_dut ("),
        (OLDPORT,OLDPORT+PORTS),(OLDCONN,OLDCONN+CONNECT),
    ))
    a.out_dir.mkdir(exist_ok=False)
    for name, blob in (("VX_"+NEW+".sv",product),("tb_"+NEW+".sv",board)):
        (a.out_dir/name).write_bytes(blob)
        print(sh(blob),name)


if __name__ == "__main__":
    main()
