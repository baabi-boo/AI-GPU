#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify the opt-in timed owner over exact frozen P91/P92 with a modeled PHY."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import runpy
import shlex
import sys

DV=Path("hw/dv/hbm_de")
RTL=Path("hw/rtl/hbm3e")
SCOPE=Path("hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py")
P92=DV/"run_hbm3e_axi_banked_guarded_rs_span_top.py"
PROJECT=DV/"derive_p150_rs_autonomous_board.py"
TOP="tb_hbm3e_axi_banked_guarded_rs_autonomous_top"
PRODUCT="VX_hbm3e_axi_banked_guarded_rs_autonomous_top"
OWNER="VX_hbm3e_rs_background_span_owner"
DRIVER=DV/(TOP+".cpp")
REF=DV/"p102_rs_codeword_ref.hpp"
TARGET="wave16-hbm3e-rs-autonomous-patrol"
NATIVE_SHA={"mounted":"d96638fdca4044925814b1d8923402b594fc1f4dc15ddb7672ef7d60578c5dab","read_media_error":"dfc22d379414f05df2f01db713360bfc9a814477fe7725020e12a22a9bc43eb4"}
PINNED={
    SCOPE:"af2166e1ae28848c91a26a43e5ddea9bb3d80d8d368a55eabfd162f4f39c8c5f",
    P92:"7c8bb8089d4e5679d5f3de82b536ed96b0a6a8e3cbb0c85558167d9f3e922e2f",
    PROJECT:"2fd998c587c8cb31c9fdad3eaa887d66452ee7772a68b4a636bd2d2a6af11f1f",
    DRIVER:"b20b4edd3f21f0998e09d759ccf4aa00632cc51b7fed81bdee8629c0c66e9de1",
    REF:"f2bb9211af02e650515dfd3aba5ae386207161168029f253c98270d37e7fbe51",
    RTL/(PRODUCT+".sv"):"e446bac778863c81e9185a152fd916560793c88536d07e81f25de1acbe7254b0",
    RTL/(OWNER+".sv"):"6b1940a152d0888145217726703563fc9062bacdf502adc9dda930336a09386a",
}
BOARD_SHA="f4fff8b05d79352fdcfbf452c99df32ac69382defd670429b1ec8efb82cfb2e2"

def need(ok,message):
    if not ok:raise ValueError(message)

def digest(path):
    with path.open("rb") as s:return hashlib.file_digest(s,"sha256").hexdigest()

def run(args):
    source=Path(args.source_root)
    need(source.resolve(strict=True)==source and digest(source/SCOPE)==PINNED[SCOPE]
         and digest(source/P92)==PINNED[P92],"source root or frozen gate changed")
    helpers=runpy.run_path(str(source/SCOPE)); old=runpy.run_path(str(source/P92))
    identity=helpers["root_path"]
    source,build,out=(identity(x,directory=True) for x in (args.source_root,args.build_root,args.out_dir))
    ver=identity(args.verilator); kit=identity(args.verilator_root,directory=True)
    need(out.is_relative_to(build) and out!=build and not build.is_relative_to(source)
         and out.parent.name==TARGET and not any(out.iterdir()),"fresh configured output required")
    cfg=(build/"config.mk").read_text()
    need(re.search(r"^PROFILE\s*[:?+]?=\s*aigpu-b2-tile\s*$",cfg,re.M)
         and re.search(r"^XLEN\s*[:?+]?=\s*64\s*$",cfg,re.M)
         and (build/"hw/VX_types.vh").is_file() and (build/"hw/VX_config.vh").is_file(),"wrong build profile")
    pins={identity(source/path):sha for path,sha in (old["FROZEN_PINS"]|old["NEW_PINS"]|PINNED).items()}
    tool={
        identity(ver.parent/"verilator_bin"):helpers["TOOL_FILES"]["bin/verilator_bin"],
        identity(kit/"include/verilated_std.sv"):helpers["TOOL_FILES"]["share/verilator/include/verilated_std.sv"],
        identity(kit/"include/verilated_std_waiver.vlt"):helpers["TOOL_FILES"]["share/verilator/include/verilated_std_waiver.vlt"],
    }
    release=pins|tool|{ver:helpers["TOOL_FILES"]["bin/verilator"]}
    need(all(digest(f)==h for f,h in release.items()),"tracked source or tool changed")
    need(all(digest(Path(f))==h for f,h in helpers["NATIVE_EXECUTABLES"].items()),"compiler/make changed")
    for item in ("verilated.cpp","verilated_threads.cpp"):
        need(digest(kit/"include"/item)==helpers["TOOL_FILES"][f"share/verilator/include/{item}"],"runtime changed")
    t=out/"tmp";t.mkdir()
    env={k:os.environ[k] for k in ("HOME","PATH") if k in os.environ}
    env.update(VERILATOR_ROOT=str(kit),CCACHE_DISABLE="1",LC_ALL="C",PYTHONDONTWRITEBYTECODE="1",TMPDIR=str(t))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    run=helpers["ScopedRun"](out,env)
    py=sys.executable
    version=run.exec("verilator-version",[ver,"--version"],out)
    need(re.match(rb"Verilator 5\.050(?:\s|$)",version),"wrong simulator")
    p91=out/"p91"
    p91_raw=run.exec("project-p91-product",[py,"-I","-S","-B",source/old["P91_PRODUCT_GENERATOR"],
        "--source",source/old["P80_PRODUCT"],"--rs-patrol",source/old["RS_PATROL"],
        "--rs-codeword",source/old["RS_CODEWORD"],"--scrub-patrol",source/old["SCRUB_PATROL"],"--out-dir",p91],out)
    p91_top=p91/old["P91_PRODUCT_NAME"]
    need(hashlib.sha256(p91_raw).hexdigest()==old["P91_PRODUCT_INVERSE_SHA256"]
         and json.loads(p91_raw)["inverse_verified"] and digest(p91_top)==old["P91_PRODUCT_SHA256"],"P91 inverse proof changed")
    p92_cmd=[py,"-I","-S","-B",source/old["PRODUCT_GENERATOR"],"--source",source/old["P90_PRODUCT"],"--rs-span",p91_top]
    p92_raw=run.exec("project-p92-product",p92_cmd,out)
    p92_receipt=run.exec("p92-product-inverse",p92_cmd+["--manifest"],out)
    need(hashlib.sha256(p92_raw).hexdigest()==old["PRODUCT_SHA256"]
         and hashlib.sha256(p92_receipt).hexdigest()==old["PRODUCT_INVERSE_SHA256"]
         and json.loads(p92_receipt)["inverse_verified"],"P92 inverse proof changed")
    p92_top=out/old["PRODUCT_NAME"];p92_top.write_bytes(p92_raw)

    def ancestor(label,script,files,name,key):
        dest=out/name
        raw=run.exec(label,[py,"-I","-S","-B",source/script,*files,dest],out)
        role,sha,stdout=old["FIXTURE_PROJECTIONS"][key]
        need(hashlib.sha256(raw).hexdigest()==stdout and digest(dest/role)==sha,"old fixture drift")
        return dest/role
    b90=ancestor("project-p90-board",old["P90_SV_GENERATOR"],[source/old["P83_BOARD"]],"p90-board","p90_sv")
    b91=ancestor("project-p91-board",old["P91_SV_GENERATOR"],[source/old["P80_BOARD"]],"p91-board","p91_sv")
    b92=ancestor("project-p92-board",old["SV_GENERATOR"],[b90,b91],"p92-board","p92_sv")
    fresh=out/"generated-board"
    projection=json.loads(run.exec("project-p150-board",[py,"-I","-S","-B",source/PROJECT,
                                                          "--source",b92,"--out-dir",fresh],out))
    board=fresh/(TOP+".sv")
    need(projection["inverse_verified"] and digest(board)==BOARD_SHA,"exact P150 board projection changed")
    ordered=[source/path for path in old["RTL"]]+[p91_top,p92_top,source/RTL/(OWNER+".sv"),source/RTL/(PRODUCT+".sv"),board]
    expected={f:digest(f) for f in ordered}|tool
    need(len(ordered)==19 and len(expected)==22,"wrong exact product/board scope")
    w=out/"normal";w.mkdir();obj=w/"obj";model="V"+TOP
    argv=[ver,"--cc","--language","1800-2012","-DSIMULATION","-DASSERTIONS","--assert","-Wall",
          "--top-module",TOP,"--output-split","20000","--Mdir",obj,*ordered]
    raw=run.exec("mounted-translate",argv,w,maximum=120)
    need(not re.search(rb"(?im)^\s*%(?:warning|error)",raw),"unexpected strict frontend diagnostic")
    rows=(obj/(model+"__verFiles.dat")).read_text().splitlines()
    entries=[shlex.split(row) for row in rows if row.startswith("C ")]
    need(len(entries)==1 and len(entries[0])==2 and shlex.split(entries[0][1])==list(map(str,argv[1:])),
         "actual simulation command changed")
    actual={}
    for row in rows:
        if not row.startswith("S "):continue
        path=(w/shlex.split(row)[-1]).resolve(strict=True)
        need(path not in actual,"duplicate compiler input")
        actual[path]=digest(path)
    need(actual==expected,"actual Verilator inputs not bound")
    (w/"recorded-inputs.json").write_text(json.dumps({str(k):h for k,h in sorted(actual.items())},indent=2)+"\n")
    gcc="/usr/bin/g++"; driver=source/DRIVER; ref=source/REF
    run.exec("mounted-compile-driver",[gcc,"-std=c++17","-O0","-Wall","-Wextra","-Werror","-I"+str(obj),
        "-I"+str(ref.parent),"-isystem",kit/"include","-isystem",kit/"include/vltstd","-MMD","-MF","driver.d",
        "-c",driver,"-o","driver.o"],w)
    need(str(ref) in shlex.split((w/"driver.d").read_text()),"independent RS reference not actually read")
    run.exec("mounted-compile-rtl",["/usr/bin/make","-C",obj,"-j2","-f",model+".mk","VM_PARALLEL_BUILDS=0","OBJCACHE=",
        "CXX="+gcc,"LINK="+gcc,"OPT_FAST=-O0","OPT_SLOW=-O0"],w,maximum=300)
    exe=w/model
    run.exec("mounted-link",[gcc,"driver.o",obj/(model+"__ALL.a"),obj/"libverilated.a","-pthread","-lpthread","-latomic","-o",exe],w)
    result={}
    for mode,switches in (("mounted",()),("read_media_error",("--read-media-error",))):
        raw=run.exec(mode,[exe,*switches],w)
        match=re.fullmatch(rb"PASS hbm3e_axi_banked_guarded_rs_autonomous_"+mode.encode()+rb"((?: [a-z0-9_]+=-?\d+)+)\n",raw)
        need(match and hashlib.sha256(raw).hexdigest()==NATIVE_SHA[mode],"exact native result drift")
        pairs=re.findall(rb" ([a-z0-9_]+)=(-?\d+)",match[1])
        result[mode]={k.decode():int(v) for k,v in pairs}
        need(len(result[mode])==len(pairs),"duplicate native counters")
    need(all(digest(f)==h for f,h in (release|expected).items()),"bound source changed during checks")
    elf=digest(exe); archive=helpers["archive_phase"](run,"normal")
    ledger=json.loads((out/"normal.archive-sha256.json").read_bytes())
    need(ledger.get(exe.name)==elf and digest(exe)==elf,"exact archived executable mismatch")
    exe.unlink()
    summary={"outcome":"pass","scope":"bounded autonomous logical-RS model with independent stock AXI traffic, no physical claim",
             "inverse_p91":json.loads(p91_raw),"inverse_p92":json.loads(p92_receipt),"fixture_receipt":projection,
             "proofs":{"normal":{"actual_frontend_roles":len(actual),"native_archive_member":exe.name,
                                "native_elf_sha256":elf,"outcomes":result,**archive}},
             "minimum_free_bytes":run.min_free,"peak_output_bytes":run.peak}
    (out/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for n in ("source-root","build-root","out-dir","verilator","verilator-root"):
        parser.add_argument("--"+n,required=True)
    try:run(parser.parse_args())
    except (OSError,RuntimeError,ValueError) as err:sys.exit(f"P150 autonomous mount: {err}")
if __name__=="__main__":main()
