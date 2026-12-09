#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Strict true-stock allocator proof, plus two exact one-site negative controls."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import resource
import runpy

TOP="tb_tmem_kpair_lease_stock"
LEASE="VX_dxa_v2_tmem_kpair_lease.sv"
RUNNER_PIN="8f7d493b5404d19c370a7ae87a8fb249b9fd45590bd205ab11b378f165870bfc"
CONTROLS={
    "no-query-valid":(
        b"&& (stock_query_valid === 1'b1) && (stock_query_entry === FIXED_REGION);",
        b"&& (stock_query_entry === FIXED_REGION);",
        "hidden real QUERY was credited without the owned evidence",
    ),
    "no-public-pay":(
        b"prepare_rsp_valid && (prepare_rsp_ready === 1'b1)",
        b"prepare_rsp_valid && ((prepare_rsp_ready === 1'b1) || (prepare_rsp_status == PREP_OK))",
        "healthy setup receipt lost typed ownership or became an early lease",
    ),
}


def h(f):
    return sha256(f.read_bytes()).hexdigest()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ("source","configured","output","verilator"):
        p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args()
    source,config,w,v=map(Path.resolve,(a.source,a.configured,a.output,a.verilator))
    helper=source/"hw/dv/hbm_de/check_p212_write_window_close.py"
    if h(helper)!=RUNNER_PIN:
        raise ValueError("unexpected strict native subprocess helper")
    run=runpy.run_path(str(helper))["run"]
    rtl=source/"hw/rtl"
    lease=rtl/"dxa/v2"/LEASE
    tb=source/"hw/dv/hbm_de"/(TOP+".sv")
    stock=(rtl/"tmem/VX_tmem_pkg.sv",rtl/"tmem/ctrl/VX_tmem_allocator.sv")
    w.mkdir(parents=True,exist_ok=False)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    tool=run([v,"--version"],w,"tool.log")
    if not tool.startswith(b"Verilator 5.050 "):
        raise RuntimeError("expected the pinned simulator")
    receipts={}
    for kind in ("stock",*CONTROLS):
        dst=w/kind; dst.mkdir()
        design=lease
        if kind in CONTROLS:
            before,after,_=CONTROLS[kind]
            data=lease.read_bytes()
            if data.count(before)!=1:
                raise ValueError("expected exactly one causal edit: "+kind)
            design=dst/LEASE
            design.write_bytes(data.replace(before,after,1))
        obj=dst/"obj"
        got=run([v,"--binary","--timing","--assert","--language","1800-2012","--x-initial","unique",
                 "--x-assign","unique","-Wall","-DASSERTIONS","-DSIMULATION","-DVX_CFG_XLEN=64",
                 "-DVX_CFG_XLEN_64",*(f"-I{d}" for d in (config,rtl,rtl/"libs",rtl/"tmem")),
                 source/"hw/unittest/verilator.vlt.in","--top-module",TOP,"--Mdir",obj,
                 "--output-split","0","-j","1","-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++",
                 *stock,design,tb],dst,"build.log")
        if b"%Warning" in got or b"%Error" in got:
            raise RuntimeError(kind+": unexpected native diagnostic")
        exe=obj/("V"+TOP)
        line=run([exe],dst,"run.log",expected=int(kind in CONTROLS)).decode().splitlines()[0]
        if kind in CONTROLS:
            if CONTROLS[kind][2] not in line:
                raise RuntimeError(kind+": the control was not causal")
        elif line!="P216_TMEM_KPAIR_LEASE_STOCK_PASS cases=7 checks=69":
            raise RuntimeError("unexpected exact stock proof result")
        receipts[kind]={"lease_sha256":h(design),"fixture_sha256":h(tb),"elf_sha256":h(exe),"terminal":line}
    (w/"receipt.json").write_text(json.dumps({
        "stock":{str(f.relative_to(source)):h(f) for f in stock},
        "trials":receipts,
    },indent=2,sort_keys=True)+"\n")
    print("P216_TMEM_KPAIR_STOCK_NATIVE_PASS cases=7 checks=69 inverses=2")


if __name__=="__main__":
    main()
