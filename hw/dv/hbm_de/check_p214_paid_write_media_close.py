#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run the actual optional WRITE_MEDIA binder and both causal controls."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import resource
import runpy
import sys

TOP="tb_verified_export_close_bind"
OWNER="VX_dxa_v2_verified_export_close_bind.sv"
RUNNER_PIN="8f7d493b5404d19c370a7ae87a8fb249b9fd45590bd205ab11b378f165870bfc"
CONTROLS={
    "no_native_pay":(
        b"(export_rsp_write_paid === 1'b1) && (export_rsp_write_status === 3'd5)",
        b"(export_rsp_write_status === 3'd5)",
        "WRITE_MEDIA without the paid native write was accepted",
    ),
    "no_report_accept":(
        b"(export_rsp_valid === 1'b1) && (export_rsp_ready === 1'b1)",
        b"(export_rsp_valid === 1'b1) && ((export_rsp_ready === 1'b1) || (ALLOW_EXPORT_WRITE_MEDIA_CLOSE && (export_rsp_status === 3'd4)))",
        "held WRITE_MEDIA report was not paid",
    ),
}


def digest(f):
    return sha256(f.read_bytes()).hexdigest()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("source","output","verilator"):
        p.add_argument("--"+name,type=Path,required=True)
    a=p.parse_args()
    source,output,v=map(Path.resolve,(a.source,a.output,a.verilator))
    dv=source/"hw/dv/hbm_de"
    helper=dv/"check_p212_write_window_close.py"
    if digest(helper)!=RUNNER_PIN:
        raise ValueError("unexpected native evidence helper")
    run=runpy.run_path(str(helper))["run"]
    owner=source/"hw/rtl/dxa/v2"/OWNER
    output.mkdir(parents=True,exist_ok=False)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    tool=run([v,"--version"],output,"tool.log").decode().strip()
    if not tool.startswith("Verilator 5.050 "):
        raise RuntimeError("expected pinned native simulator")
    evidence={}
    for label in ("default","enabled",*CONTROLS):
        work=output/label
        work.mkdir()
        design=owner
        fixture=work/(TOP+".sv")
        project=[sys.executable,"-I","-S","-B",dv/"project_p214_paid_write_media_close_unit.py",
                 "--source",dv/(TOP+".sv"),"--out",fixture]
        if label!="default":
            project+=["--enable"]
        run(project,work,"projection.log")
        if label in CONTROLS:
            old,new,_=CONTROLS[label]
            raw=owner.read_bytes()
            if raw.count(old)!=1:
                raise ValueError(f"{label}: expected one causal edit site")
            design=work/OWNER
            design.write_bytes(raw.replace(old,new,1))
        obj=work/"obj"
        b=run([v,"--binary","--timing","--assert","-Wall","-DASSERTIONS","-DSIMULATION",
               "--output-split","0","-j","1","-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++",
               "--top-module",TOP,"--Mdir",obj,design,fixture],work,"build.log")
        if b"%Warning" in b or b"%Error" in b:
            raise RuntimeError(f"{label}: unexpected strict frontend diagnostic")
        exe=obj/("V"+TOP)
        stdout=run([exe],work,"run.log",expected=int(label in CONTROLS))
        terminal=stdout.decode().splitlines()[0]
        if label in CONTROLS:
            if CONTROLS[label][2] not in terminal:
                raise RuntimeError(f"{label}: wrong cause for the negative result")
        else:
            shape="1 checks=51 cases=12" if label=="enabled" else "0 checks=7 cases=1"
            if terminal!="P214_PAID_WRITE_MEDIA_CLOSE_PASS enabled="+shape:
                raise RuntimeError(f"{label}: unexpected exact test result")
        evidence[label]={"source_sha256":digest(design),"fixture_sha256":digest(fixture),
                         "elf_sha256":digest(exe),"terminal":terminal}
    (output/"receipt.json").write_text(json.dumps(evidence,indent=2,sort_keys=True)+"\n")
    print("P214_PAID_WRITE_MEDIA_FOCUSED_PASS default=7/1 enabled=51/12 inverses=2")


if __name__=="__main__":
    main()
