#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Map and prove a connected, real handoff and booked-lane writer trace."""
import argparse
from hashlib import sha256
from pathlib import Path
import runpy

run=runpy.run_path(str(Path(__file__).with_name("check_scoped_writer_mapped_b.py")))["run"]
TOP="handoff_post_transport_synth_scope"
PRODUCT="VX_dxa_v2_b2_handoff_post_transport.sv"


def cells(y,root,hw,work,label,source):
    rtl=root/"hw/rtl"
    alias=work/label
    alias.mkdir()
    includes={"rtl":rtl,"cfg":hw,"libs":rtl/"libs","cp":rtl/"cp"}
    roles=[rtl/"cp/VX_cp_axil_s_if.sv",*(rtl/"dxa/v2"/name for name in (
        "VX_dxa_v2_b2_post_writer_debt_lane.sv","VX_dxa_v2_b2_warm_axil_handoff.sv",
        "VX_dxa_v2_b2_qualified_tail_word_plan.sv","VX_dxa_v2_b2_scoped_transport_axil_writer.sv",
        "VX_dxa_v2_b2_shared_post_writer.sv")),source,Path(__file__).with_name(TOP+".sv")]
    for name,path in includes.items():
        (alias/name).symlink_to(path.resolve(strict=True))
    for i,f in enumerate(roles):
        (alias/f"rtl{i}.sv").symlink_to(f.resolve(strict=True))
    inc=" ".join(f"-I{label}/{x}" for x in includes)
    files=" ".join(f"{label}/rtl{i}.sv" for i in range(len(roles)))
    cmd=(f"read_slang {inc} --top {TOP} {files}; synth -top {TOP} -flatten -noabc; "
         f"check -assert; write_json {label}.json")
    run([y,"-m","slang","-p",cmd],work,f"{label}-map.log")


def trace(t):
    default={
        "reset":0,"selected_lane":1,"req_valid":0,"fixed_kind":0b111110,"req_half_hi":0,
        "req_scope_epoch":0x412,"req_scope_base":384,"req_scope_first":448,"req_scope_last":512,
        "result_ready":1,"cold_awvalid":0,"cold_awaddr":0,"cold_wvalid":0,"cold_wdata":0,
        "cold_wstrb":15,"cold_bready":0,"cold_arvalid":0,"cold_araddr":0x1350,"cold_rready":0,
        "queue_awready":0,"queue_wready":0,"queue_bvalid":0,"queue_bresp":0,"queue_arready":1,
        "queue_rvalid":0,"queue_rdata":0x76AB3210,"queue_rresp":2,
    }
    steps={
        1:{"reset":1},
        2:{"cold_awvalid":1,"cold_awaddr":0x120,"queue_awready":1},
        3:{"cold_wvalid":1,"cold_wdata":128,"queue_wready":1},
        4:{"queue_bvalid":1},
        5:{"queue_bvalid":1,"cold_bready":1},
        6:{"cold_wvalid":1,"cold_wdata":0,"queue_wready":1},
        7:{"cold_awvalid":1,"cold_awaddr":0x124,"queue_awready":1},
        8:{"queue_bvalid":1},
        9:{"queue_bvalid":1,"cold_bready":1},
        12:{"queue_awready":1},
        13:{"queue_wready":1},
        15:{"queue_bvalid":1,"queue_bresp":2},
        16:{"queue_bvalid":1,"queue_bresp":2,"cold_arvalid":1,"cold_rready":1,"queue_rvalid":1},
        17:{"queue_bvalid":1,"queue_bresp":2,"result_ready":5},
    }
    # A persistent real scoped request arrives only once reset releases; it
    # becomes eligible at t10, after successful original HI B retirement.
    for edge in range(2,11):
        steps.setdefault(edge,{}).update(selected_lane=4,req_valid=4)
    args=[f"sat -seq {t}"]
    args.extend(f"-set {port} {value}" for port,value in default.items())
    args.extend(f"-set-at {edge} {port} {value}" for edge,row in steps.items()
                if edge<=t for port,value in row.items())
    return " ".join(args)


def check(y,work,label,props,inverse=False):
    by_edge={}
    for t,port,value in props:
        by_edge.setdefault(t,[]).append((port,value))
    for t,row in by_edge.items():
        cmd=trace(t)+f" -prove-skip {t-1} "
        cmd+=" ".join(f"-prove {port} {value}" for port,value in row)
        cmd+=" -falsify" if inverse else " -verify"
        log=run([y,"-p",f"read_json {label}.json; "+cmd],work,f"{label}-t{t}.log")
        expected=b"model found: FAIL!" if inverse else b"no model found: SUCCESS!"
        if log.count(expected)!=1:
            raise RuntimeError(f"{label}: incorrect proof marker at t{t}")
    return len(props)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ("yosys","source","configured-hw","output"):
        parser.add_argument("--"+arg,type=Path,required=True)
    args=parser.parse_args()
    y,root,hw,work=map(Path.resolve,(args.yosys,args.source,args.configured_hw,args.output))
    source=root/"hw/rtl/dxa/v2"/PRODUCT
    work.mkdir(parents=True,exist_ok=False)
    run([y,"-V"],work,"tool.log",marker=b"Yosys 0.71+211 (git sha1 bc7e35f27")
    known=b"(warm_route === 1'b1) ? selected_lane : 3'b000"
    old=source.read_bytes()
    if old.count(known)!=1:
        raise RuntimeError("expected one registered-route guard")
    inverted=work/PRODUCT
    inverted.write_bytes(old.replace(known,b"selected_lane"))
    cells(y,root,hw,work,"normal",source)
    cells(y,root,hw,work,"bypass",inverted)
    expected=[
        *[(t,p,0) for t in range(2,10) for p in ("book_fire","req_ready","warm_route","debt_lane")],
        (2,"queue_awvalid",1),(2,"queue_awaddr",0x120),
        (3,"queue_wvalid",1),(3,"queue_wdata",128),(4,"queue_bready",0),(5,"queue_bready",1),
        (6,"queue_wdata",0),(7,"queue_awaddr",0x124),(8,"queue_bready",0),(9,"queue_bready",1),
        (10,"warm_route",1),(10,"req_ready",4),(10,"book_fire",1),
        (11,"debt_lane",4),(11,"book_fire",0),
        (12,"queue_awvalid",1),(12,"queue_awaddr",0x120),
        (12,"queue_wvalid",1),(12,"queue_wdata",512),(12,"queue_wstrb",15),(12,"warm_wready",0),
        (13,"queue_awvalid",0),(13,"queue_wvalid",1),(13,"warm_wready",1),
        (14,"writer_taken",1),(14,"taken",4),(14,"taken_scope_epoch",0x412),(14,"taken_scope_last",512),
        *[(t,port,value) for t in (15,16,17) for port,value in (
            ("queue_bready",int(t==17)),("release_fire",int(t==17)),("result_valid",4),("result_bresp",2),
            ("result_scope_epoch",0x412),("result_scope_last",512),("cold_bvalid",0))],
        (16,"queue_arvalid",1),(16,"queue_araddr",0x1350),(16,"cold_arready",1),
        (16,"cold_rvalid",1),(16,"cold_rresp",2),(16,"cold_rdata",0x76AB3210),
        (17,"debt_lane",4),
        (18,"writer_idle",1),(18,"debt_lane",0),(18,"writer_fault",0),(18,"handoff_fault",0),
        (18,"warm_route",1),(18,"result_valid",0),
    ]
    n=check(y,work,"normal",expected)
    v=check(y,work,"bypass",[(2,"book_fire",0)],inverse=True)
    print(f"HANDOFF_POST_MAPPED_PASS proofs={n} causal_counterexamples={v} source_sha256={sha256(old).hexdigest()}")


if __name__=="__main__":
    main()
