#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check that the mapped handoff can earn and use a warm write route."""
import argparse
from hashlib import sha256
from pathlib import Path

import runpy

run = runpy.run_path(str(Path(__file__).with_name('check_scoped_writer_mapped_b.py')))['run']

TOP = "p187_warm_axil_handoff_synth_scope"
ROLE = "hw/rtl/dxa/v2/VX_dxa_v2_b2_warm_axil_handoff.sv"
BASE = "b890155ff8a1335f992a319718a799dd4e4ba0cdef1a236788e1e69949422162"


def map_boundary(yosys, root, hw_build, work, label, source):
    alias = work / label
    alias.mkdir()
    roles = {
        "bus.sv": root / "hw/rtl/cp/VX_cp_axil_s_if.sv",
        "handoff.sv": source,
        "boundary.sv": root / f"hw/dv/hbm_de/{TOP}.sv",
    }
    for name, f in roles.items():
        (alias / name).symlink_to(f.resolve(strict=True))
    (alias / 'rtl').symlink_to(root / 'hw/rtl')
    (alias / 'configured').symlink_to(hw_build)
    files = " ".join(f"{label}/{n}" for n in roles)
    cmd = (f"read_slang -I{label}/configured -I{label}/rtl --top {TOP} {files}; synth -top {TOP} -flatten -noabc; "
           f"check -assert; write_json {label}.json")
    run([yosys, "-m", "slang", "-p", cmd], work, label+"-map.log")


def stimulus(edge, hi_status):
    base = {
        "reset":0, "cold_awvalid":0, "cold_awaddr":0, "cold_wvalid":0,
        "cold_wdata":0, "cold_wstrb":15, "cold_bready":0, "cold_arvalid":0,
        "cold_araddr":0x2340, "cold_rready":1, "warm_awvalid":0, "warm_awaddr":0x120,
        "warm_wvalid":0, "warm_wdata":256, "warm_wstrb":15, "warm_bready":1,
        "warm_arvalid":0, "warm_rready":0, "queue_awready":1, "queue_wready":1,
        "queue_bvalid":0, "queue_bresp":0, "queue_arready":1, "queue_rvalid":0,
        "queue_rdata":0x13579BDF, "queue_rresp":2,
    }
    # LO takes AW then W; HI takes W then AW. B is held for one full edge
    # on each, and only the exact original HI B can change route.
    edges = {
        1:{"reset":1},
        2:{"cold_awvalid":1,"cold_awaddr":0x120},
        3:{"cold_wvalid":1,"cold_wdata":128},
        4:{"queue_bvalid":1},
        5:{"queue_bvalid":1,"cold_bready":1},
        6:{"cold_wvalid":1,"cold_wdata":0},
        7:{"cold_awvalid":1,"cold_awaddr":0x124},
        8:{"queue_bvalid":1,"queue_bresp":hi_status},
        9:{"queue_bvalid":1,"queue_bresp":hi_status,"cold_bready":1},
        10:{"warm_awvalid":1,"warm_wvalid":1,"cold_arvalid":1,"queue_rvalid":1},
        11:{"queue_bvalid":1},
    }
    args = [f"sat -seq {edge} -set-init-undef -set-def-inputs"]
    args.extend(f"-set {k} {v}" for k,v in base.items())
    args.extend(f"-set-at {t} {k} {v}" for t,row in edges.items() if t <= edge
                for k,v in row.items())
    return " ".join(args)


def check(yosys, work, label, code, expected, *, inverse=False):
    queries = [stimulus(edge, code) + f" -prove-skip {edge-1} -prove {port} {value}" +
               (" -falsify" if inverse else " -verify") for edge,port,value in expected]
    log = run([yosys, "-p", f"read_json {label}.json; " + "; ".join(queries)],
              work, f"{label}-hi{code}.log")
    phrase = b"model found: FAIL!" if inverse else b"no model found: SUCCESS!"
    if log.count(phrase) != len(expected):
        raise RuntimeError(f"{label}: missing exact mapped proof receipts")
    return len(expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("yosys","source","configured-hw","output","pre-fix"):
        parser.add_argument("--"+name,type=Path,required=True)
    args = parser.parse_args()
    y, work, root, before = (p.resolve() for p in
                            (args.yosys,args.output,args.source,args.pre_fix))
    if sha256(before.read_bytes()).hexdigest() != BASE:
        raise RuntimeError("incorrect archived pre-fix source")
    work.mkdir(parents=True,exist_ok=False)
    run([y,"-V"],work,"tool.log",marker=b"Yosys 0.71+211 (git sha1 bc7e35f27")
    map_boundary(y,root,args.configured_hw.resolve(),work,"before",before)
    map_boundary(y,root,args.configured_hw.resolve(),work,"fixed",root/ROLE)
    pass_edges = [
        *[(edge,"warm_route",0) for edge in range(2,10)],
        (2,"queue_awaddr",0x120), (2,"queue_awvalid",1), (2,"cold_awready",1),
        (3,"queue_wvalid",1),(3,"queue_wdata",128),(3,"cold_wready",1),
        (4,"cold_bvalid",1),(4,"queue_bready",0),(5,"queue_bready",1),
        (6,"queue_wvalid",1),(6,"queue_wdata",0),(7,"queue_awaddr",0x124),
        (7,"queue_awvalid",1),(8,"cold_bvalid",1),(8,"queue_bready",0),
        (9,"queue_bready",1),(9,"cold_bvalid",1),(9,"protocol_fault",0),
        (10,"warm_route",1),(10,"protocol_fault",0),(10,"queue_awvalid",1),
        (10,"queue_awaddr",0x120),(10,"queue_wvalid",1),(10,"queue_wdata",256),
        (10,"warm_awready",1),(10,"warm_wready",1),(10,"cold_awready",0),
        (10,"queue_arvalid",1),(10,"queue_araddr",0x2340),(10,"cold_arready",1),
        (10,"queue_rready",1),(10,"cold_rvalid",1),(10,"cold_rdata",0x13579BDF),
        (10,"cold_rresp",2),(10,"warm_rvalid",0),(11,"warm_route",1),
        (11,"cold_bvalid",0),(11,"warm_bvalid",1),(11,"queue_bready",1),
    ]
    positive = check(y,work,"fixed",0,pass_edges)
    for code in (1,2,3):
        positive += check(y,work,"fixed",code,[
            (8,"queue_bready",0),(8,"cold_bresp",code),(9,"queue_bready",1),
            (10,"warm_route",0),(10,"protocol_fault",0),
        ])
    negative = check(y,work,"before",0,[(10,"warm_route",1)],inverse=True)
    print(f"WARM_HANDOFF_MAPPED_PASS proofs={positive} prefixed_counterexamples={negative}")


if __name__ == "__main__":
    main()
