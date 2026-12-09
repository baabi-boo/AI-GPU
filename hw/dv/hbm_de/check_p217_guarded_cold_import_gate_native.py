#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Strict native checks and one causal control on the exact cold import gate."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import resource
import runpy

TOP="tb_guarded_cold_import_gate"
GATE="VX_dxa_v2_guarded_cold_import_gate.sv"
RUNNER_PIN="8f7d493b5404d19c370a7ae87a8fb249b9fd45590bd205ab11b378f165870bfc"
PREPARED=b"wire boot_evidence = (source_open === 1'b1) && (source_protocol_fault === 1'b0)"
EARLY=b"wire boot_evidence = ((source_open === 1'b1) || boot_terminal_q) && (source_protocol_fault === 1'b0)"


def h(f):
    return sha256(f.read_bytes()).hexdigest()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ("source","output","verilator"):
        p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args()
    source,w,v=map(Path.resolve,(a.source,a.output,a.verilator))
    helper=source/"hw/dv/hbm_de/check_p212_write_window_close.py"
    if h(helper)!=RUNNER_PIN:
        raise ValueError("unexpected historical native proof helper")
    run=runpy.run_path(str(helper))["run"]
    gate=source/"hw/rtl/dxa/v2"/GATE
    fixture=source/"hw/dv/hbm_de"/(TOP+".sv")
    w.mkdir(parents=True,exist_ok=False)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    tool=run([v,"--version"],w,"tool.log")
    if not tool.startswith(b"Verilator 5.050 "):
        raise RuntimeError("expected the pinned simulator")
    evidence={}
    for kind in ("normal","early-open"):
        d=w/kind; d.mkdir()
        design=gate
        if kind=="early-open":
            data=gate.read_bytes()
            if data.count(PREPARED)!=1:
                raise ValueError("causal control must alter one source-open predicate")
            design=d/GATE
            design.write_bytes(data.replace(PREPARED,EARLY,1))
        obj=d/"obj"
        got=run([v,"--binary","--timing","--assert","-Wall","-DASSERTIONS","--output-split","0","-j","1",
                 "-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++",
                 "--top-module",TOP,"--Mdir",obj,design,fixture],d,"build.log")
        if b"%Warning" in got or b"%Error" in got:
            raise RuntimeError("unexpected strict native frontend diagnostic")
        exe=obj/("V"+TOP)
        raw=run([exe],d,"run.log",expected=int(kind=="early-open"))
        terminal=raw.decode().splitlines()[0]
        if kind=="normal":
            if terminal!="P217_GUARDED_COLD_IMPORT_GATE_PASS cases=8 checks=34":
                raise RuntimeError("new exact native gate checklist outcome")
        elif "paid boot reply bypassed the later source-open approval" not in terminal:
            raise RuntimeError("wrong causal negative failure")
        evidence[kind]={"source_sha256":h(design),"fixture_sha256":h(fixture),
                        "elf_sha256":h(exe),"terminal":terminal}
    (w/"receipt.json").write_text(json.dumps(evidence,indent=2,sort_keys=True)+"\n")
    print("P217_GUARDED_COLD_IMPORT_GATE_NATIVE_PASS cases=8 checks=34 inverses=1")


if __name__=="__main__":
    main()
