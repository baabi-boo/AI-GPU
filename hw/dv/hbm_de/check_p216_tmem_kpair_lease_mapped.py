#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bounded checks of a generic map of the actual fixed TMEM lease owner."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy

TOP="VX_dxa_v2_tmem_kpair_lease"
RUNNER_PIN="e307428800f9546014e86892e6e7858a33cab8e3acc88c4b52fe08b1405bbe32"


def packed(*fields):
    value=bits=0
    for width,field in fields:
        if not 0<=field<(1<<width):
            raise ValueError("unrepresentable stock field")
        value=(value<<width)|field
        bits+=width
    return f"{bits}'h{value:x}"


def rsp(status,region=1,cols=64):
    return packed((1,1),(3,status),(4,region),(9,0),(10,cols),(9,0))


REQ=packed((1,0),(4,1),(9,0),(10,64),(8,32),(2,0),(1,0),(5,2))
ENTRY=packed((1,1),(1,0),(1,0),(4,1),(9,0),(10,64),(8,32),(2,0),(5,2),(16,3))
COOKIE="32'h1e2a0bea"
BASE={
    "reset":0,"independent_fault":0,"prepare_valid":0,"prepare_id":COOKIE,"prepare_rsp_ready":0,
    "stock_alloc_ready":0,"stock_alloc_rsp":0,"stock_query_valid":0,"stock_query_entry":0,
}
FLOW={
    1:{"reset":1},
    2:{"prepare_valid":1},
    4:{"stock_alloc_ready":1},
    5:{"stock_alloc_rsp":rsp(0)},
    7:{"stock_alloc_ready":1},
    8:{"stock_alloc_rsp":rsp(0),"stock_query_valid":1,"stock_query_entry":ENTRY},
    11:{"prepare_rsp_ready":1},
}


def run_case(run,y,w,name,props,edits=None):
    flow={t:dict(row) for t,row in FLOW.items()}
    for edge,row in (edits or {}).items():
        flow.setdefault(edge,{}).update(row)
    for t,pins in props.items():
        cmd=[f"read_json lease.json; sat -seq {t}"]
        cmd.extend(f"-set {pin} {val}" for pin,val in BASE.items())
        cmd.extend(f"-set-at {edge} {pin} {val}" for edge,row in sorted(flow.items())
                   for pin,val in row.items() if edge<=t)
        cmd.append(f"-prove-skip {t-1} -verify")
        cmd.extend(f"-prove {pin} {val}" for pin,val in pins.items())
        raw=run([y,"-p"," ".join(cmd)],w,f"{name}-t{t}.log")
        if raw.count(b"no model found: SUCCESS!")!=1:
            raise RuntimeError("missing mapped proof marker for "+name)
    return sum(map(len,props.values()))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("source","lease","output","yosys"):
        p.add_argument("--"+name,type=Path,required=True)
    a=p.parse_args()
    source,lease,w,y=map(Path.resolve,(a.source,a.lease,a.output,a.yosys))
    pkg=source/"hw/rtl/tmem/VX_tmem_pkg.sv"
    runner=source/"hw/dv/hbm_de/check_scoped_writer_mapped_b.py"
    if sha256(runner.read_bytes()).hexdigest()!=RUNNER_PIN:
        raise ValueError("unexpected historical mapped proof helper")
    run=runpy.run_path(str(runner))["run"]
    w.mkdir(parents=True,exist_ok=False)
    (w/"stock_pkg.sv").symlink_to(pkg)
    (w/"lease.sv").symlink_to(lease)
    run([y,"-V"],w,"tool.log",marker=b"Yosys 0.71+211 (git sha1 bc7e35f27")
    run([y,"-m","slang","-p",
         f"read_slang --top {TOP} stock_pkg.sv lease.sv; synth -top {TOP} -flatten -noabc; "
         "check -assert; write_json lease.json"],w,"map.log")
    top=json.loads((w/"lease.json").read_text())["modules"][TOP]
    widths={n:len(v["bits"]) for n,v in top["ports"].items()}
    assert {k:widths[k] for k in ("stock_alloc_req","stock_alloc_rsp","stock_query_entry")}=={
        "stock_alloc_req":40,"stock_alloc_rsp":36,"stock_query_entry":57}
    matched={3:{"stock_alloc_valid":1,"stock_alloc_op":0,"stock_alloc_req":REQ},
             5:{"stock_alloc_valid":0,"allocation_live":0},6:{"stock_alloc_valid":1,"stock_alloc_op":2},
             9:{"prepare_rsp_valid":1,"prepare_rsp_id":COOKIE,"prepare_rsp_status":0,
                "prepare_rsp_stock_seen":3,"allocation_live":0},
             10:{"prepare_rsp_valid":1,"prepare_rsp_status":0,"prepare_rsp_stock_seen":3,"allocation_live":0},
             11:{"allocation_live":0},12:{"allocation_live":1,"prepare_rsp_valid":0,"lease_protocol_fault":0}}
    total=run_case(run,y,w,"matched",matched)
    for name,at,edits,want in (
        ("query-hidden",9,{8:{"stock_query_valid":0}},
         {"prepare_rsp_valid":1,"prepare_rsp_status":3,"prepare_rsp_stock_seen":1,"allocation_live":0}),
        ("query-empty",9,{8:{"stock_alloc_rsp":rsp(5,cols=0),"stock_query_entry":0}},
         {"prepare_rsp_valid":1,"prepare_rsp_status":2,"prepare_rsp_stock_seen":3,"allocation_live":0}),
        ("overlap",6,{5:{"stock_alloc_rsp":rsp(4)}},
         {"prepare_rsp_valid":1,"prepare_rsp_status":1,"prepare_rsp_stock_seen":1,"stock_alloc_valid":0}),
        ("foreign-alloc",6,{5:{"stock_alloc_rsp":rsp(0,region=2)}},
         {"prepare_rsp_valid":1,"prepare_rsp_status":3,"prepare_rsp_stock_seen":0,"allocation_live":0}),
        ("fault-before-offer",3,{3:{"independent_fault":1}},
         {"stock_alloc_valid":0,"lease_protocol_fault":1}),
        ("fault-earlier-hold",4,{4:{"independent_fault":1}},
         {"stock_alloc_valid":1,"stock_alloc_op":0,"lease_protocol_fault":1}),
        ("fault-sampled-drain",6,{4:{"independent_fault":1}},
         {"prepare_rsp_status":3,"prepare_rsp_stock_seen":1,"stock_alloc_valid":0}),
        ("fault-at-public-pay",12,{11:{"independent_fault":1}},
         {"allocation_live":0,"prepare_rsp_valid":0,"lease_protocol_fault":1}),
        ("fault-after-live",13,{12:{"independent_fault":1}},
         {"allocation_live":1,"prepare_ready":0,"stock_alloc_valid":0,"lease_protocol_fault":1}),
    ):
        total+=run_case(run,y,w,name,{at:want},edits)
    print(f"P216_TMEM_KPAIR_LEASE_MAPPED_PASS checks={total} source_sha256={sha256(lease.read_bytes()).hexdigest()}")


if __name__=="__main__":
    main()
