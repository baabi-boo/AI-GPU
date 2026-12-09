#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compile connected AXI-Lite handoff/typed writer and a one-site guard control."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import resource
import shlex
import subprocess

TOP="tb_handoff_post_transport"
PRODUCT="VX_dxa_v2_b2_handoff_post_transport.sv"
FRAGMENT=b"(warm_route === 1'b1) ? selected_lane : 3'b000"


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def exec_checked(args,out,log,allowed=(0,)):
    result=subprocess.run(args,cwd=out,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,check=False)
    (out/log).write_bytes(result.stdout)
    if result.returncode not in allowed:
        raise RuntimeError(f"{log}: unexpected command return {result.returncode}")
    return result.stdout


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for i in ("verilator","source","configured-hw","output"):
        parser.add_argument("--"+i,type=Path,required=True)
    p=parser.parse_args()
    ver,src,hw,work=map(Path.resolve,(p.verilator,p.source,p.configured_hw,p.output))
    work.mkdir(parents=True,exist_ok=False)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    ver_text=exec_checked([ver,"--version"],work,"tool.log").decode().strip()
    if not ver_text.startswith("Verilator 5.050 "):
        raise RuntimeError("unexpected pinned Verilator version")
    rtl=src/"hw/rtl"
    dxa=rtl/"dxa/v2"
    dv=src/"hw/dv/hbm_de"
    product=dxa/PRODUCT
    files=(rtl/"cp/VX_cp_axil_s_if.sv",*(dxa/f"VX_dxa_v2_b2_{n}.sv" for n in (
        "post_writer_debt_lane","warm_axil_handoff","qualified_tail_word_plan",
        "scoped_transport_axil_writer","shared_post_writer")),
        product,dv/(TOP+".sv"))
    data=product.read_bytes()
    if data.count(FRAGMENT)!=1:
        raise RuntimeError("expected exactly one route guard")
    exact={}
    verification=(("normal",True),("bypass",False))
    for tag,healthy in verification:
        out=work/tag
        out.mkdir()
        leaf=product
        if not healthy:
            leaf=out/PRODUCT
            leaf.write_bytes(data.replace(FRAGMENT,b"selected_lane"))
        cmd=tuple(leaf if f==product else f for f in files)
        obj=out/"obj"
        layout=(ver,"--binary","--timing","--assert","-Wall","-DASSERTIONS","-DSIMULATION",
                "--output-split","0","-j","1","-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++",
                *("-I"+str(x) for x in (hw,rtl,rtl/"libs",rtl/"cp")),
                "--Mdir",obj,"--top-module",TOP,*cmd)
        build=exec_checked(layout,out,"build.log")
        if b"%Warning" in build or b"%Error" in build:
            raise RuntimeError(f"{tag}: diagnostics in strict native build")
        record=obj/("V"+TOP+"__verFiles.dat")
        opened={}
        for line in record.read_text().splitlines():
            if line.startswith("S "):
                q=Path(shlex.split(line)[-1]).resolve(strict=True)
                if q in opened or not q.is_file():
                    raise RuntimeError(f"{tag}: unexpected opened file")
                opened[q]=digest(q)
        if len(opened)!=16 or any(f not in opened for f in cmd):
            raise RuntimeError(f"{tag}: native HDL role closure changed")
        elf=obj/("V"+TOP)
        raw=exec_checked([elf],out,"run.log",(0,) if healthy else (1,))
        success=b"HANDOFF_POST_TRANSPORT_PASS checks=40 lockout=14 wrong_return=4 books=1 pays=1"
        counter=b"warm live request was admitted without the paid original handoff"
        if healthy and raw.splitlines()[0]!=success:
            raise RuntimeError("unexpected connected stimulus outcome")
        if not healthy and (counter not in raw or success in raw):
            raise RuntimeError("guard inverse did not fail causally")
        exact[tag]={"leaf_sha256":digest(leaf),"asserted_elf_sha256":digest(elf),
                    "actual_inputs":{str(k):v for k,v in opened.items()},
                    "opened_file_sha256":digest(record),"proof_terminal":raw.decode().splitlines()[0]}
    (work/"receipt.json").write_text(json.dumps({"tool":ver_text,"measured":exact},sort_keys=True,indent=2)+"\n")
    print("HANDOFF_POST_DIRECTED_PASS checks=40 lockout=14 wrong_return=4 books=1 pays=1 inverse=1")


if __name__=="__main__":
    main()
