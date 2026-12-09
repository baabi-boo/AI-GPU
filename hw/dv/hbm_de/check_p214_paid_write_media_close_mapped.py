#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bounded generic checks of the exact early write-media binder, not the SoC."""
import argparse
from hashlib import sha256
from pathlib import Path
import runpy
import shlex

HISTORY={
    "check_p213_verified_error_close_mapped.py":"8bd9635ba5cc127a79f2a4b571e26c1573b86ce35b03cbd0e84176d29fc1b0e6",
    "check_scoped_writer_mapped_b.py":"e307428800f9546014e86892e6e7858a33cab8e3acc88c4b52fe08b1405bbe32",
}
TOP="VX_dxa_v2_verified_export_close_bind"


def prior(source):
    dv=source/"hw/dv/hbm_de"
    for name,expected in HISTORY.items():
        if sha256((dv/name).read_bytes()).hexdigest()!=expected:
            raise ValueError("incorrect exact prior proof helper: "+name)
    return runpy.run_path(str(dv/"check_p213_verified_error_close_mapped.py"))


def base_pins(historical_trace):
    words=shlex.split(historical_trace(0,0,0,0,0))
    args=iter(words[3:])
    defaults={}
    for opt,pin,v in zip(args,args,args):
        if opt!="-set" or pin in defaults:
            raise ValueError("invalid published P213 baseline pin ledger")
        defaults[pin]=int(v)
    assert words[:3]==["sat","-seq","0"] and len(defaults)*3==len(words)-3
    defaults.update(export_rsp_status=4,export_rsp_verified_bytes=0,
                    export_rsp_write_status=5,export_rsp_write_error=1)
    return defaults


def probe(run,y,work,label,name,base,props,overrides=None):
    flow={
        1:{"reset":1},2:{"export_valid":1,"export_ready":1},
        3:{"export_rsp_valid":1},4:{"export_rsp_valid":1},
        5:{"export_rsp_valid":1,"export_rsp_ready":1},8:{"close_ready":1},
    }
    if overrides:
        flow[5].update(overrides)
    for t,wants in props.items():
        cmd=[f"read_json {label}.json; sat -seq {t}"]
        cmd.extend(f"-set {pin} {v}" for pin,v in base.items())
        cmd.extend(f"-set-at {edge} {pin} {v}" for edge,row in flow.items() for pin,v in row.items() if edge<=t)
        cmd.append(f"-prove-skip {t-1} -verify")
        cmd.extend(f"-prove {pin} {v}" for pin,v in wants.items())
        got=run([y,"-p"," ".join(cmd)],work,f"{label}-{name}-t{t}.log")
        if got.count(b"no model found: SUCCESS!")!=1:
            raise RuntimeError("missing unique mapped terminal for "+name)
    return sum(map(len,props.values()))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("source","output","yosys"):
        p.add_argument("--"+name,type=Path,required=True)
    a=p.parse_args()
    source,w,y=map(Path.resolve,(a.source,a.output,a.yosys))
    h=prior(source)
    run=h["run"]; base=base_pins(h["trace"])
    src=source/"hw/rtl/dxa/v2"/(TOP+".sv")
    w.mkdir(parents=True,exist_ok=False)
    run([y,"-V"],w,"tool.log",marker=b"Yosys 0.71+211 (git sha1 bc7e35f27")
    counts={}
    for label,active in (("default",0),("enabled",1)):
        (w/(label+".sv")).symlink_to(src)
        cmd=(f"read_slang --top {TOP} -GALLOW_EXPORT_WRITE_MEDIA_CLOSE={active} "
             f"-GALLOW_VERIFIED_READ_ERROR_CLOSE={active} {label}.sv; "
             f"synth -top {TOP} -flatten -noabc; check -assert; write_json {label}.json")
        run([y,"-m","slang","-p",cmd],w,label+"-map.log")
        desired={3:{"close_valid":0},4:{"close_valid":0},5:{"close_valid":0},
                 6:{"close_valid":active,"identity_fault":0},8:{"close_valid":active},
                 9:{"close_valid":0,"identity_fault":0}}
        if active:
            desired[6].update(close_epoch=0x15E09031,close_source_base=0x240,close_source_end=0x300,
                              close_dest_base=0x300,close_dest_end=0x340)
            desired[7]={"close_valid":1}
        counts[label]=probe(run,y,w,label,"media",base,desired)
        counts[label]+=h["check"](y,w,label,"healthy",(0,0,0,0),
            [(5,"close_valid",0),(6,"close_valid",0),(7,"close_valid",1),
             (9,"close_valid",1),(10,"close_valid",0),(10,"identity_fault",0)],verified_bytes=64)
    for name,overrides,invalid in (
        ("no-pay",{"export_rsp_write_paid":0},1),("false-error",{"export_rsp_write_error":0},1),
        ("corrected-write",{"export_rsp_write_corrected":1},1),("native-ok",{"export_rsp_write_status":0},1),
        ("not-zero",{"export_rsp_verified_bytes":64},1),("foreign-tag",{"export_rsp_tag":0x9a},1),
        ("alias-addr",{"export_rsp_dst":"64'h100000300"},1),("changed-source",{"source_end":0x280},1),
        ("independent-fault",{"independent_fault":1},1),("protocol",{"export_rsp_status":5},0),
        ("parallel-verify",{"verify_valid":1,"verify_ready":1},1),
    ):
        counts["enabled"]+=probe(run,y,w,"enabled",name,base,{6:{"close_valid":0,"identity_fault":invalid}},overrides)
    print(f"P214_PAID_WRITE_MEDIA_MAPPED_PASS default={counts['default']} enabled={counts['enabled']} "
          f"source_sha256={sha256(src.read_bytes()).hexdigest()}")


if __name__=="__main__":
    main()
