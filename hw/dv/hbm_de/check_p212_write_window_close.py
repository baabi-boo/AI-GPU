#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Strict native witness, binder and one-site negative controls for closeout."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import resource
import subprocess

BIND="VX_dxa_v2_verified_export_close_bind.sv"
WIT="VX_dxa_v2_p161_write_authority_witness_core.sv"
BIND_TEST="tb_verified_export_close_bind"
WIT_TEST="tb_write_authority_close_witness"


def h(f):
    return sha256(f.read_bytes()).hexdigest()


def run(cmd,cwd,log,expected=0):
    r=subprocess.run(cmd,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,check=False)
    (cwd/log).write_bytes(r.stdout)
    if r.returncode!=expected:
        raise RuntimeError(f"{log}: got {r.returncode}, expected {expected}")
    return r.stdout


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("verilator","source","configured-hw","output"):
        p.add_argument("--"+arg,type=Path,required=True)
    a=p.parse_args()
    v,source,hw,out=map(Path.resolve,(a.verilator,a.source,a.configured_hw,a.output))
    out.mkdir(parents=True,exist_ok=False)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    dv=source/"hw/dv/hbm_de"
    rtl=source/"hw/rtl"
    dxa=rtl/"dxa/v2"
    tool=run([v,"--version"],out,"tool.log").decode().strip()
    if not tool.startswith("Verilator 5.050 "):
        raise RuntimeError("expected pinned assertion simulator")
    overwrite={
        "binder_prepaid":(BIND,b"(verify_rsp_valid === 1'b1) && (verify_rsp_ready === 1'b1)",
            b"(verify_rsp_valid === 1'b1) && ((verify_rsp_ready === 1'b1) || (verify_rsp_ready === 1'b0))"),
        "witness_false_drop":(WIT,b"seen_live_q && !scope_live && !close_seen_q;",
             b"seen_live_q && !scope_live;"),
    }
    selected=(
        ("grant_default","tb_p161_hbm_result_write_grant",
         ("VX_dxa_v2_hbm_result_write_grant_core.sv","VX_dxa_v2_hbm_result_write_grant.sv"),
         "PASS p161_hbm_result_write_grant checks=106"),
        ("witness_default","tb_p162_write_authority_witness",
         (WIT,"VX_dxa_v2_p161_write_authority_witness.sv"),
         "PASS p162_write_authority_witness checks=50 scenarios=8"),
        ("binder",BIND_TEST,(BIND,),"P212_VERIFIED_EXPORT_CLOSE_BIND_PASS checks=39 cases=6"),
        ("witness",WIT_TEST,(WIT,),"P212_WRITE_AUTHORITY_WITNESS_PASS checks=17 cases=5"),
        ("binder_prepaid",BIND_TEST,(BIND,),"held reviewed report cannot authorize before original payment"),
        ("witness_false_drop",WIT_TEST,(WIT,),"actual matching paid close falsely classified as dropped authority"),
    )
    evidence={}
    for name,top,names,expected in selected:
        directory=out/name
        directory.mkdir()
        compiled={n:dxa/n for n in names}
        inverse=name in overwrite
        if inverse:
            n,old,new=overwrite[name]
            before=compiled[n].read_bytes()
            if before.count(old)!=1 or new in before:
                raise RuntimeError(f"{name}: inverse must target one distinct site")
            compiled[n]=directory/n
            compiled[n].write_bytes(before.replace(old,new))
        obj=directory/"obj"
        trial=dv/(top+".sv")
        args=[v,"--binary","--timing","--assert","-Wall","-DASSERTIONS","-DSIMULATION",
              "--output-split","0","-j","1","-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++",
              *("-I"+str(f) for f in (hw,rtl,rtl/"libs",rtl/"tcu/v2",rtl/"tmem")),
              "--Mdir",obj,"--top-module",top,*compiled.values(),trial]
        build=run(args,directory,"build.log")
        if b"%Warning" in build or b"%Error" in build:
            raise RuntimeError(f"{name}: strict frontend diagnostics")
        elf=obj/("V"+top)
        raw=run([elf],directory,"run.log",expected=(1 if inverse else 0))
        first=raw.decode().splitlines()[0]
        if (inverse and expected not in first) or (not inverse and not first.startswith(expected)):
            raise RuntimeError(f"{name}: unexpected simulation terminal")
        evidence[name]={"sources":{f.name:h(f) for f in compiled.values()},"fixture_sha256":h(trial),
                        "elf_sha256":h(elf),"terminal":first,
                        "actual_record_sha256":h(obj/(elf.name+"__verFiles.dat"))}
    (out/"receipt.json").write_text(json.dumps(evidence,sort_keys=True,indent=2)+"\n")
    print("P212_WRITE_WINDOW_FOCUSED_PASS defaults=106+50 binder=39/6 witness=17/5 inverses=2")


if __name__=="__main__":
    main()
