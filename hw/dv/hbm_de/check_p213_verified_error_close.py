#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bounded native checks for default and paid-error write-window policy."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import resource
import runpy
import sys

run=runpy.run_path(str(Path(__file__).with_name("check_p212_write_window_close.py")))["run"]
TOP="tb_verified_export_close_bind"
OWNER="VX_dxa_v2_verified_export_close_bind.sv"


def sha(p):
    return sha256(p.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for n in ("source","verilator","output"):
        parser.add_argument("--"+n,type=Path,required=True)
    args=parser.parse_args()
    source,v,output=map(Path.resolve,(args.source,args.verilator,args.output))
    output.mkdir(parents=True,exist_ok=False)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    tool=run([v,"--version"],output,"tool.log").decode().strip()
    if not tool.startswith("Verilator 5.050 "):
        raise RuntimeError("expected pinned native simulator")
    dv=source/"hw/dv/hbm_de"
    leaf=source/"hw/rtl/dxa/v2"/OWNER
    historic=dv/(TOP+".sv")
    evidence={}
    for label,expects in (
        ("default","P212_VERIFIED_EXPORT_CLOSE_BIND_PASS checks=39 cases=6"),
        ("verified_errors","P213_VERIFIED_ERROR_CLOSE_BIND_PASS checks=60 cases=8"),
        ("missing_paid_inverse","typed error without paid read was authorized"),
    ):
        out=output/label
        out.mkdir()
        fixture=historic
        program=leaf
        if label!="default":
            fixture=out/(TOP+".sv")
            run([sys.executable,"-I","-S","-B",dv/"project_p213_verified_error_close_unit.py",
                "--source",historic,"--out",fixture],out,"projection.log")
        if label=="missing_paid_inverse":
            program=out/OWNER
            raw=leaf.read_bytes()
            needle=b"&& (verify_rsp_read_paid === 1'b1) && (clean_mismatch || matched_media || matched_corrected);"
            after=b"&& (clean_mismatch || matched_media || matched_corrected);"
            if raw.count(needle)!=1:
                raise RuntimeError("causal inverse must remove precisely one verified-error read-paid predicate")
            program.write_bytes(raw.replace(needle,after,1))
        obj=out/"obj"
        build=run([v,"--binary","--timing","--assert","-Wall","-DASSERTIONS","-DSIMULATION",
                   "--output-split","0","-j","1","-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++",
                   "--Mdir",obj,"--top-module",TOP,program,fixture],out,"build.log")
        if b"%Warning" in build or b"%Error" in build:
            raise RuntimeError(f"{label}: unexpected strict frontend diagnostic")
        exe=obj/("V"+TOP)
        raw=run([exe],out,"run.log",expected=(1 if label=="missing_paid_inverse" else 0))
        terminal=raw.decode().splitlines()[0]
        if expects not in terminal:
            raise RuntimeError(f"{label}: unexpected exact checklist outcome")
        evidence[label]={"source_sha256":sha(program),"fixture_sha256":sha(fixture),
                         "elf_sha256":sha(exe),"terminal":terminal}
    (output/"receipt.json").write_text(json.dumps(evidence,indent=2,sort_keys=True)+"\n")
    print("P213_VERIFIED_ERROR_FOCUSED_PASS default=39/6 opt_in=60/8 inverse=1")


if __name__=="__main__":
    main()
