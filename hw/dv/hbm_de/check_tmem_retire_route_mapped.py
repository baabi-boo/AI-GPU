#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check known paid TMEM identity survives generic synthesis and routes true heads."""
import argparse
from hashlib import sha256
from pathlib import Path
import runpy

run=runpy.run_path(str(Path(__file__).with_name("check_scoped_writer_mapped_b.py")))["run"]
TOP="VX_dxa_v2_tmem_kpair_retire_route"
OLD="b4916c331819f2d5328dac8f4188e8041c1a3e94048d08558a80239c4ce666ed"


def lower(y,root,work,label,source):
    rtl=root/"hw/rtl"
    items=(rtl/"tmem/VX_tmem_pkg.sv",rtl/"dxa/v2/VX_dxa_v2_tmem_shared_ports_pkg.sv",source)
    alias=work/label
    alias.mkdir()
    for i,path in enumerate(items):
        (alias/f"rtl{i}.sv").symlink_to(path.resolve(strict=True))
    files=" ".join(f"{label}/rtl{i}.sv" for i in range(len(items)))
    cmd=(f"read_slang --top {TOP} {files}; synth -top {TOP} -flatten -noabc; "
         f"check -assert; write_json {label}.json")
    run([y,"-m","slang","-p",cmd],work,label+"-map.log")


def trace(t,epoch=0x251,publish=0x251):
    inputs={
        "reset":0,"independent_fault":0,"import_paid_ok":0,"import_paid_tag":0xD7,
        "import_paid_epoch":epoch,"import_published":0,"import_published_epoch":publish,
        "write_retired":0,"owner_st_valid":0,"owner_st":"1260'h0","owner_ack_ready":0,
        "st_ready":0,"ack_valid":0,"ack":0,"commit":"624'h0","owner_ld_valid":0,"owner_ld":0,
        "owner_ld_rsp_ready":0,"ld_ready":0,"ld_rsp_valid":0,"ld_rsp":"539'h0",
    }
    changes={
        1:{"reset":1},
        2:{"import_paid_ok":1},
        3:{"import_published":1,"ack_valid":1},
        4:{"import_published":1},
        5:{"owner_st_valid":2,"st_ready":1},
        6:{"ack_valid":1,"owner_ack_ready":2,"ack":0xA751},
        7:{"write_retired":1,"ld_rsp_valid":1},
        8:{"write_retired":1,"ld_rsp_valid":1,"owner_ld_rsp_ready":1},
        9:{"write_retired":1},
        10:{"owner_ld_valid":2,"ld_ready":1},
        11:{"independent_fault":1},
        12:{"ld_rsp_valid":1,"ld_rsp":"539'h73","owner_ld_rsp_ready":2},
    }
    cmd=[f"sat -seq {t}"]
    cmd.extend(f"-set {port} {value}" for port,value in inputs.items())
    cmd.extend(f"-set-at {step} {port} {value}" for step,values in changes.items()
               if step<=t for port,value in values.items())
    return " ".join(cmd)


def check(y,work,label,case,props,*,epoch=0x251,publish=0x251,inverse=False):
    grouped={}
    for t,port,value in props:
        grouped.setdefault(t,[]).append((port,value))
    for t,values in grouped.items():
        args=trace(t,epoch=epoch,publish=publish)+f" -prove-skip {t-1} "
        args+=" ".join(f"-prove {port} {value}" for port,value in values)
        args+=" -falsify" if inverse else " -verify"
        text=run([y,"-p",f"read_json {label}.json; {args}"],work,f"{label}-{case}-t{t}.log")
        expect=b"model found: FAIL!" if inverse else b"no model found: SUCCESS!"
        if text.count(expect)!=1:
            raise RuntimeError(f"{label}: unexpected SAT outcome in {case} at t{t}")
    return len(props)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("yosys","source","output","pre-fix"):
        parser.add_argument("--"+name,type=Path,required=True)
    a=parser.parse_args()
    y,root,work,before=map(Path.resolve,(a.yosys,a.source,a.output,a.pre_fix))
    if sha256(before.read_bytes()).hexdigest()!=OLD:
        raise RuntimeError("incorrect previously published route")
    work.mkdir(parents=True,exist_ok=False)
    run([y,"-V"],work,"tool.log",marker=b"Yosys 0.71+211 (git sha1 bc7e35f27")
    lower(y,root,work,"before",before)
    lower(y,root,work,"fixed",root/f"hw/rtl/dxa/v2/{TOP}.sv")
    legal=[
        (3,"bound_import_epoch",0x251),(3,"bound_import_tag",0xD7),
        (3,"result_store_route",0),(3,"result_load_route",0),(3,"owner_ack_valid",1),
        (3,"route_protocol_fault",0),(4,"result_store_route",0),
        (5,"result_store_route",1),(5,"result_load_route",0),(5,"owner_st_ready",2),
        (5,"st_valid",1),(6,"owner_ack_valid",2),(6,"ack_ready",1),
        (7,"owner_ld_rsp_valid",1),(7,"ld_rsp_ready",0),(7,"result_load_route",0),
        (8,"result_load_route",0),(8,"owner_ld_rsp_valid",1),(8,"ld_rsp_ready",1),
        (9,"result_load_route",0),(10,"result_load_route",1),
        (10,"owner_ld_ready",2),(10,"ld_valid",1),
        (12,"route_protocol_fault",1),(12,"result_store_route",1),(12,"result_load_route",1),
        (12,"owner_ld_rsp_valid",2),(12,"ld_rsp_ready",1),
    ]
    reject=[(5,"route_protocol_fault",1),(5,"result_store_route",0),(10,"result_load_route",0)]
    n=check(y,work,"fixed","legal",legal)
    n+=check(y,work,"fixed","zero-epoch",reject,epoch=0)
    n+=check(y,work,"fixed","wrong-publication",reject,publish=0x252)
    old=check(y,work,"before","false-denied",[
        (3,"route_protocol_fault",1),(3,"bound_import_tag",0),(3,"bound_import_epoch",0),*reject])
    neg=check(y,work,"before","clean-reaches-result",[(5,"result_store_route",1)],inverse=True)
    print(f"TMEM_RETIRE_ROUTE_MAPPED_PASS proofs={n} prior_denial={old} causal_counterexamples={neg}")


if __name__=="__main__":
    main()
