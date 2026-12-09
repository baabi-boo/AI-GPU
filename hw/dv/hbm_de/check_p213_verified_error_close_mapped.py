#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Map the exact close binder and exercise accepted error tuple handling."""
import argparse
from hashlib import sha256
from pathlib import Path
import runpy

run=runpy.run_path(str(Path(__file__).with_name("check_scoped_writer_mapped_b.py")))["run"]
TOP="VX_dxa_v2_verified_export_close_bind"


def lower(yosys,source,work,active):
    label="errors" if active else "default"
    (work/(label+".sv")).symlink_to(source)
    cmd=(f"read_slang --top {TOP} -GALLOW_VERIFIED_READ_ERROR_CLOSE={int(active)} {label}.sv; "
         f"synth -top {TOP} -flatten -noabc; check -assert; write_json {label}.json")
    run([yosys,"-m","slang","-p",cmd],work,label+"-map.log")


def trace(edge,code,detail,error,corrected,*,verified_bytes=0,paid=1,unhealthy=0):
    e=0x15E09031;dst=0x300;desc=0x72;ex=0x9B;ver=0x52
    defaults={
        "reset":0,"independent_fault":0,"write_grant_live":1,"write_grant_epoch":e,
        "write_grant_base":dst,"write_grant_end":dst+64,
        "source_booked":1,"source_epoch":e,"source_base":0x240,"source_end":dst,
        "export_valid":0,"export_ready":0,"export_epoch":e,"export_desc":desc,"export_tag":ex,"export_dst":dst,
        "export_rsp_valid":0,"export_rsp_ready":0,"export_rsp_epoch":e,"export_rsp_desc":desc,
        "export_rsp_tag":ex,"export_rsp_dst":dst,"export_rsp_status":0,"export_rsp_verified_bytes":64,
        "export_rsp_write_paid":1,"export_rsp_write_status":0,"export_rsp_write_error":0,
        "export_rsp_write_corrected":0,
        "verify_valid":0,"verify_ready":0,"verify_epoch":e,"verify_desc":desc,"verify_export_tag":ex,
        "verify_tag":ver,"verify_dst":dst,
        "verify_rsp_valid":0,"verify_rsp_ready":0,"verify_rsp_epoch":e,"verify_rsp_desc":desc,
        "verify_rsp_export_tag":ex,"verify_rsp_tag":ver,"verify_rsp_dst":dst,"verify_rsp_status":code,
        "verify_rsp_verified_bytes":verified_bytes,"verify_rsp_cfg_paid":1,"verify_rsp_read_paid":paid,
        "verify_rsp_cfg_status":0,"verify_rsp_read_status":detail,"verify_rsp_read_error":error,
        "verify_rsp_read_corrected":corrected,"verify_protocol_fault":0,"close_ready":0,
    }
    edges={
        1:{"reset":1},
        2:{"export_valid":1,"export_ready":1},
        3:{"export_rsp_valid":1,"export_rsp_ready":1},
        4:{"verify_valid":1,"verify_ready":1},
        5:{"verify_rsp_valid":1},
        6:{"verify_rsp_valid":1,"verify_rsp_ready":1,"verify_protocol_fault":unhealthy},
        9:{"close_ready":1},
    }
    args=[f"sat -seq {edge}"]
    args.extend(f"-set {k} {v}" for k,v in defaults.items())
    args.extend(f"-set-at {t} {k} {v}" for t,row in edges.items() if t<=edge
                for k,v in row.items())
    return " ".join(args)


def check(y,work,label,name,inputs,properties,**flags):
    by_edge={}
    for edge,port,val in properties:
        by_edge.setdefault(edge,[]).append((port,val))
    for edge,values in by_edge.items():
        cmd=trace(edge,*inputs,**flags)+f" -prove-skip {edge-1} -verify "
        cmd+=" ".join(f"-prove {port} {val}" for port,val in values)
        output=run([y,"-p",f"read_json {label}.json; {cmd}"],work,f"{label}-{name}-t{edge}.log")
        if output.count(b"no model found: SUCCESS!")!=1:
            raise RuntimeError(f"{label}/{name} property receipt missing at edge {edge}")
    return len(properties)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("yosys","source","output"):
        p.add_argument("--"+name,type=Path,required=True)
    a=p.parse_args()
    y,root,w=map(Path.resolve,(a.yosys,a.source,a.output))
    w.mkdir(parents=True,exist_ok=False)
    run([y,"-V"],w,"tool.log",marker=b"Yosys 0.71+211 (git sha1 bc7e35f27")
    src=root/"hw/rtl/dxa/v2"/(TOP+".sv")
    lower(y,src,w,False)
    lower(y,src,w,True)
    pass_checks=[
        (5,"close_valid",0),(6,"close_valid",0),(7,"close_valid",1),
        (7,"close_epoch",0x15E09031),(7,"close_source_base",0x240),(7,"close_source_end",0x300),
        (7,"close_dest_base",0x300),(7,"close_dest_end",0x340),(8,"close_valid",1),
        (9,"close_valid",1),(10,"close_valid",0),(10,"identity_fault",0),
    ]
    results={"default":0,"errors":0}
    defaults={
        "mismatch":(1,0,0,0),"media":(2,5,1,0),"corrected":(3,0,0,1),
    }
    for name,inputs in defaults.items():
        results["default"]+=check(y,w,"default",name,inputs,[(7,"close_valid",0),(8,"identity_fault",0)])
        results["errors"]+=check(y,w,"errors",name,inputs,pass_checks)
    for label in results:
        results[label]+=check(y,w,label,"healthy",(0,0,0,0),pass_checks,verified_bytes=64)
    for name,inputs,flags,fault in (
        ("wrong-media",(2,5,0,0),{},1),
        ("no-read",(1,0,0,0),{"paid":0},1),
        ("nonzero-error-bytes",(2,5,1,0),{"verified_bytes":64},1),
        ("protocol",(5,0,0,0),{},0),
        ("independent-fault",(1,0,0,0),{"unhealthy":1},1),
    ):
        results["errors"]+=check(y,w,"errors",name,inputs,[(7,"close_valid",0),(7,"identity_fault",fault)],**flags)
    print(f"P213_VERIFIED_ERROR_MAPPED_PASS default={results['default']} opt_in={results['errors']} source_sha256={sha256(src.read_bytes()).hexdigest()}")


if __name__=="__main__":
    main()
