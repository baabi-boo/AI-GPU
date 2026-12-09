#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build and independently replay both mounted gzip128/TMEM K16 observations."""
import argparse
import ast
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
RTL=Path("hw/rtl")
TOP="tb_p159_guarded_gzip128_tmem_kpair"
MODEL="V"+TOP
REF=DV/"run_guarded_gzip_tmem_i8_tile.py"
PRIOR=DV/"run_p158_tmem_i8_kpair.py"
SCOPE=Path("hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py")
TB=DV/(TOP+".sv")
DRIVER=DV/(TOP+".cpp")
OWNER=RTL/"de/VX_de_gzip128_tmem_import_owner.sv"
TOP_RTL=RTL/"dxa/v2/VX_dxa_v2_guarded_gzip128_tmem_i8_kpair.sv"
PKG=RTL/"dxa/v2/VX_dxa_v2_tmem_shared_ports_pkg.sv"
KPAIR=RTL/"dxa/v2/VX_dxa_v2_tmem_i8_kpair_consumer.sv"
PROJ=DV/"derive_p159_stock_tmem_fixture.py"
FROM=RTL/"dxa/v2/VX_dxa_v2_guarded_gzip_tmem_top.sv"
PINS={
 PKG:"bfa1ede9e1cf6ba5db2c84e392da2d21dfb8fb014c5c33a58a2488c544c02e01",
 PROJ:"fc536cda6cc35976ec00aa0ed886eae4778ea7f061b78ba78fb427a9c8730f23",
 REF:"d4b2a3f56be3a7a7884e3f93a980ae3166ff8103bfa1d183982182eab57ea2af",
 PRIOR:"ec58eddd8a24ea90a0312a1e8b8706e83857acf1964cdd6aff57e48d5a833e61",
 SCOPE:"af2166e1ae28848c91a26a43e5ddea9bb3d80d8d368a55eabfd162f4f39c8c5f",
 OWNER:"c7bda5cc85834ced5ce34f3e6d7fc5a999c429e360e4530bc77eeb4f7eb7c14a",
 TOP_RTL:"6f169160b0f7f9deb9b8d2aadebc55809da462163cff2e40704125c6b37f01ac",
 KPAIR:"8b5d62bddea3878f41427089492469a3aca1ca09cec3637c31381cc2bff1783e",
 FROM:"8ce1e289cee5de720094d5e45b51179135bd888e5792ae430f47d9ade60426d2",
 TB:"3e96f86ac3a810eed041036bdba5aa33f9d962fd0b686aa8809175e12fe6e1aa",
 DRIVER:"0cdf6b464d7d14b5746a0482477d202b24bdd68bf5f462e83b84fc21f6ef86ac",
 DV/"p159_gzip_kpair_fixture.hpp":"4ff634b2d193a9b76af01d4b3d477c89625aedf24de6853195607d430a4830cf",
 DV/"tb_p159_gzip128_import_fault_owner.sv":"c62b6d811ebede80dda911a2fe36b802c0bbe9f7acd190711d07b9f82f6db327",
}
DIRECT={
 "kpair":"37537503b4bd1dd3c135361c5114e83eba5389b401a7bb2f1b35ff359d18b38e",
 "bad_crc":"c566c129d815cf072494299ff0260b10acea9d1a334413e6926a1576f6bc9bca",
}
DROP={"VX_de_gzip64_tmem_import_owner.sv","VX_dxa_v2_guarded_gzip_tmem_top.sv",
      "VX_dxa_v2_tmem_i8_tile_consumer.sv","VX_dxa_v2_guarded_gzip_tmem_i8_tile_top.sv"}
HDR="7ab54a21362f5c20b923523e0826315a91964e34a0742e0e22d51555e803ac54"
FIXTURE="421fcac6267f61f632ef7b879967747243bc8710f2280760c5af718997b3aed2"
GRAPH="300b4f0b4fbcb3dd52483991764c223bd76f5aed9873edeac27d1cf39db9533b"
SPLIT="63ecfe2a4381a9fb3a4fc59c4e03f9173bffdaedc8928433aad5904a680d1928"
RUNTIME="6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def"
MK="cb5f4e411dccaea1123e96fd7994c6879c38c1b3b1fdc1346bb7ef527d8aef0f"

def need(ok,why):
    if not ok: raise ValueError(why)

def digest(path):
    with path.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()

def sha(data):
    return hashlib.sha256(data).hexdigest()

def checked(want):
    for p,h in want.items():
        need(p.is_file() and not p.is_symlink() and digest(p)==h,f"source/tool role drift: {p}")

def file_log(path,data):
    with path.open("x") as f: json.dump(data,f,indent=2,sort_keys=True)

def stock(source):
    vals={}
    for n in ast.parse((source/REF).read_bytes()).body:
        if isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name):
            name=n.targets[0].id
            if name in {"ORDERED","INPUT_SHA","IMPLICIT"}:
                need(name not in vals,"ambiguous tracked stock inventory")
                vals[name]=ast.literal_eval(n.value)
    need(set(vals)=={"ORDERED","INPUT_SHA","IMPLICIT"},"missing frozen inventory")
    ordered=[Path(k) for k in vals["ORDERED"] if not k.startswith("@") and Path(k).name not in DROP]
    need(len(ordered)==len(set(ordered))==75,"changed stock input scope")
    implicit=[Path(k) for k in vals["IMPLICIT"]]
    need(len(implicit)==3 and len(set(implicit))==3,"changed stock include scope")
    return ordered,implicit,{p:vals["INPUT_SHA"][p.as_posix()] for p in (*ordered,*implicit)}

def frontend(folder,argv,expected):
    rows=(folder/"obj"/(MODEL+"__verFiles.dat")).read_text().splitlines()
    calls=[shlex.split(r)[1] for r in rows if r.startswith("C ")]
    need(len(calls)==1 and shlex.split(calls[0])==list(map(str,argv[1:])),"frontend argument drift")
    seen={}
    for ln in rows:
        if not ln.startswith("S "): continue
        row=shlex.split(ln)
        p=Path(row[-1])
        need(len(row)==9 and p.is_absolute() and p.resolve(strict=True)==p and p in expected
             and p not in seen and p.stat().st_size==int(row[1]),"unbound frontend source role")
        seen[p]=digest(p)
    need(len(seen)==87 and seen==expected,"actual source list/bytes differ")
    return {str(p):h for p,h in seen.items()}

def run(a):
    source,build,out,vr,ver=(Path(getattr(a,k)).resolve(strict=True) for k in
                             ("source_root","build_root","out_dir","verilator_root","verilator"))
    need(not build.is_relative_to(source) and out.is_relative_to(build) and out!=build
         and not any(out.iterdir()),"requires a fresh out-of-tree configuration")
    conf=(build/"config.mk").read_text()
    need(re.search(r"^PROFILE\s*[:+?]?=\s*aigpu-b2-tile\s*$",conf,re.M) and
         re.search(r"^XLEN\s*[:+?]?=\s*64\s*$",conf,re.M),"requires the RV64 tile profile")
    checked({source/p:PINS[p] for p in (REF,PRIOR,SCOPE)})
    h=runpy.run_path(str(source/SCOPE))
    old=runpy.run_path(str(source/PRIOR))
    ordered,implicit,pin=stock(source)
    pin.update(PINS)
    THIS=Path(__file__).resolve().relative_to(source)
    pin[THIS]=digest(source/THIS)
    source_pins={source/p:val for p,val in pin.items()}
    checked(source_pins)
    kit=vr.parents[1]
    need(vr==kit/"share/verilator" and ver==kit/"bin/verilator","wrong tool root")
    tools={kit/p:v for p,v in h["TOOL_FILES"].items()}
    native={Path(p):v for p,v in (h["NATIVE_EXECUTABLES"]|old["AUX_TOOLS"]).items()}
    include=vr/"include"
    support={include/k:digest(include/k) for k in old["SUPPORT"]}
    support_rows="".join(f"{v}  {p.name}\n" for p,v in support.items()).encode()
    need(sha(support_rows)==old["SUPPORT_SHA"],"compiler support closure drift")
    checked(tools|support|{include/"verilated.mk":MK})
    need(all(digest(p)==v for p,v in native.items()),"native executables changed")
    t=out/"tmp"; t.mkdir()
    env={k:os.environ[k] for k in ("PATH","HOME") if k in os.environ}
    env.update(LC_ALL="C",CCACHE_DISABLE="1",PYTHONDONTWRITEBYTECODE="1",VERILATOR_ROOT=str(vr),TMPDIR=str(t))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    scope=h["ScopedRun"](out,env)
    head=old["checkout"](scope,source,pin,"before")
    need(re.match(rb"Verilator 5\.050(?:\s|$)",scope.exec("version",(ver,"--version"),out)), "wrong native version")
    folder=out/"mounted"; folder.mkdir()
    fixture=folder/"p159_stock_tmem_fixture.sv"
    scope.exec("derive-stock",(sys.executable,"-B",source/PROJ,"--source",source/FROM,"--out",fixture),folder)
    need(digest(fixture)==FIXTURE,"wrong exact stock TMEM projection")
    selected=[source/p for p in (*ordered,PKG,KPAIR,OWNER,TOP_RTL)]+[fixture,source/TB]
    need(len(selected)==len(set(selected))==81,"incorrect ordered role extent")
    files={p:source_pins[p] for p in (*[p for p in selected if p!=fixture],*(source/p for p in implicit))}
    tools_loaded=(ver.with_name("verilator_bin"),include/"verilated_std.sv",include/"verilated_std_waiver.vlt")
    expected=files|{p:tools[p] for p in tools_loaded}|{fixture:FIXTURE}
    obj=folder/"obj"
    rtl=source/RTL
    command=[ver,"--cc","--assert","--language","1800-2012","--x-initial","unique","--x-assign","unique",
             "-Wall","-DASSERTIONS","-DSIMULATION","-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64",
             *("-I"+str(p) for p in (build/"hw",rtl,rtl/"libs",rtl/"tmem",rtl/"tcu/v2")),
             source/"hw/unittest/verilator.vlt.in","--Mdir",obj,"--top-module",TOP,"--output-split","20000",*selected]
    output=scope.exec("translate",command,folder,maximum=180)
    need(not re.search(rb"(?im)^\s*%(?:warning|error)",output),"native frontend diagnostic")
    file_log(folder/"actual-opens.json",frontend(folder,command,expected))
    need(digest(obj/(MODEL+".h"))==HDR,"generated native ABI mismatch")
    scope.exec("compile-driver",("/usr/bin/g++","-std=c++17","-O0","-Wall","-Wextra","-Werror","-pedantic",
               "-I"+str(obj),"-isystem",include,"-isystem",include/"vltstd","-c",source/DRIVER,"-o","driver.o"),folder,maximum=90)
    frag=folder/"split-no-pch.mk"; frag.write_text(old["FRAGMENT"])
    need(digest(frag)==old["FRAGMENT_SHA"],"wrong exact split recipe")
    archive=obj/(MODEL+"__ALL.a"); lib=obj/"libverilated.a"
    scope.exec("compile-rtl",("/usr/bin/make","-C",obj,"-j1","-f",MODEL+".mk","-f",frag,
        "VM_DEFAULT_RULES=0","VM_PARALLEL_BUILDS=1","OBJCACHE=","CXX=/usr/bin/g++","LINK=/usr/bin/g++",
        "AR=/usr/bin/ar --thin","OPT_FAST=-O0","OPT_SLOW=-O0",archive.name,lib.name),folder,maximum=900)
    need(not any(p.name.endswith((".gch",".pch","__ALL.cpp")) for p in obj.iterdir()),"unexpected unity or PCH recipe")
    dep={}
    for label,arc,count,hash_out in (("split",archive,136,SPLIT),("runtime",lib,2,RUNTIME)):
        with arc.open("rb") as fp: need(fp.read(8)==b"!<thin>\n","expected thin member custody")
        rows=scope.exec(label+"-members",("/usr/bin/ar","t",arc.relative_to(folder)),folder)
        members=rows.decode().splitlines()
        need(len(members)==len(set(members))==count and sha(rows)==hash_out,"changed compiler member roster")
        for name in members:
            path=(folder/name).resolve(strict=True)
            need(path.parent==obj and path.suffix==".o" and name not in dep,"unbound compiler member")
            dep[name]=digest(path.with_suffix(".d"))
    file_log(folder/"compiler-dependencies.json",dep)
    need(len(dep)==138 and digest(folder/"compiler-dependencies.json")==GRAPH,"changed actual full compiler prerequisite graph")
    exe=folder/MODEL
    scope.exec("link",("/usr/bin/g++","driver.o",archive,lib,"-pthread","-lpthread","-latomic","-o",exe),folder)
    with exe.open("rb") as f: need(f.read(4)==b"\x7fELF" and os.access(exe,os.X_OK),"missing exact executable")
    raw={}
    for k,opts in (("kpair",()),("bad_crc",("bad-crc",))):
        got=scope.exec(k,(exe,*opts),folder,maximum=90)
        need(sha(got)==DIRECT[k],f"fresh measured result differs from direct proof: {k}")
        raw[k]={"terminal":got.decode().strip(),"raw_sha256":sha(got)}
    need(old["checkout"](scope,source,pin,"after")==head,"checkout changed")
    checked(source_pins|tools|support|{include/"verilated.mk":MK,fixture:FIXTURE})
    need(all(digest(p)==v for p,v in native.items()),"native executables changed")
    proof={"outcome":"pass","checkout_head":head,"ordered_hdl":len(selected),"actual_opens":len(expected),
           "binary_sha256":digest(exe),"compiler_prerequisites_sha256":GRAPH,
           "split_archive_sha256":digest(archive),"runtime_archive_sha256":digest(lib),"cases":raw,
           "opened_ledger_sha256":digest(folder/"actual-opens.json")}
    proof["custody"]=h["archive_phase"](scope,"mounted")
    proof["steps"]=scope.steps
    proof["storage"]={"initial_available_bytes":scope.start,"minimum_sampled_available_bytes":scope.min_free,
                      "maximum_sampled_artifact_bytes":scope.peak}
    file_log(out/"summary.json",proof)
    print(f"P159 configured evidence: {out/'summary.json'}")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for n in ("source-root","build-root","out-dir","verilator","verilator-root"): p.add_argument("--"+n,required=True)
    run(p.parse_args())
