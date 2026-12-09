#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rebuild and run optional P160 under a configured exact checkout."""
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
RTL=Path("hw/rtl")
SCOPE=Path("hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py")
PREV=DV/"run_p159_guarded_gzip128_tmem_kpair.py"
PRIOR=DV/"run_p158_tmem_i8_kpair.py"
BASE_BANK=RTL/"tmem/banks/VX_tmem_sram_bank.sv"
OWNER=RTL/"dxa/v2/VX_dxa_v2_tmem_i32_kpair_retire_owner.sv"
ROUTE=RTL/"dxa/v2/VX_dxa_v2_tmem_kpair_retire_route.sv"
BINDER=RTL/"dxa/v2/VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_retired.sv"
BOARD=DV/"tb_p159_guarded_gzip128_tmem_kpair.sv"
DRIVER=DV/"tb_p159_guarded_gzip128_tmem_kpair.cpp"
PROJ_BOARD=DV/"derive_p160_retire_board.py"
PROJ_DRV=DV/"derive_p160_retire_driver.py"
PROJ_MISMATCH=DV/"derive_p160_row4_clean_mismatch.py"
TOP="tb_p160_guarded_gzip128_tmem_retired"
MODEL="V"+TOP
# Sealing fills these maps exclusively from actual receipts; the template
# cannot be executed or generate an unearned progress record.
EVIDENCE={'normal': {'header': '44fdf7dd4562282cb628e24c62f022e8bf3f541a4422f3f335b232ef4ca1c89a', 'prereqs': '2ebe4ea0faaa46bd34150a6b0c8574687b7f84fb0bd79fc404fc9b5bb5b33902', 'raw': {'readback': '3c2f3de11b1174636ab3fbefced89b1c0e725516d4421829dee600c31cd43a5e', 'bad_crc': 'c1cf6e9874390ed99afe12c3dbc70057c1a4b51c1d9def7d021c12cee0e12a13'}, 'split': '160f0b2febdac27b6b8201b9b994a79ac82e4797ed970ba9793026a0598beb50', 'split_count': 135, 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'runtime_count': 2}, 'clean-mismatch': {'header': '44fdf7dd4562282cb628e24c62f022e8bf3f541a4422f3f335b232ef4ca1c89a', 'prereqs': '2ebe4ea0faaa46bd34150a6b0c8574687b7f84fb0bd79fc404fc9b5bb5b33902', 'raw': {'clean_mismatch': 'a1a9f7262a70c96c6d8c5c102341f95a9c724988df25955378049526f160f690'}, 'split': '160f0b2febdac27b6b8201b9b994a79ac82e4797ed970ba9793026a0598beb50', 'split_count': 135, 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'runtime_count': 2}, 'projected': {'board': 'be4580a625417ff330c4432e083855c9d7ebe8977fcc02b21ba0155f9a559138', 'driver': 'c804574edd72ea1c4004307aae434e99b06a9013d51050696ad665af921687d5', 'mismatch': 'f5b1616fb0c11b4b1ea546d159455f80264e9f797708146faefe1f06751265ed'}}
SOURCE_PINS={'hw/dv/hbm_de/run_p159_guarded_gzip128_tmem_kpair.py': 'f180bf2fe3bccf11320d108668a75b276dbfb4e18eb76ac4b3a5069b854007c6', 'hw/dv/hbm_de/run_p158_tmem_i8_kpair.py': 'ec58eddd8a24ea90a0312a1e8b8706e83857acf1964cdd6aff57e48d5a833e61', 'hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py': 'af2166e1ae28848c91a26a43e5ddea9bb3d80d8d368a55eabfd162f4f39c8c5f', 'hw/dv/hbm_de/p159_gzip_kpair_fixture.hpp': '4ff634b2d193a9b76af01d4b3d477c89625aedf24de6853195607d430a4830cf', 'hw/dv/hbm_de/derive_p159_stock_tmem_fixture.py': 'fc536cda6cc35976ec00aa0ed886eae4778ea7f061b78ba78fb427a9c8730f23', 'hw/dv/hbm_de/tb_p159_guarded_gzip128_tmem_kpair.sv': '3e96f86ac3a810eed041036bdba5aa33f9d962fd0b686aa8809175e12fe6e1aa', 'hw/dv/hbm_de/tb_p159_guarded_gzip128_tmem_kpair.cpp': '0cdf6b464d7d14b5746a0482477d202b24bdd68bf5f462e83b84fc21f6ef86ac', 'hw/rtl/de/VX_de_gzip128_tmem_import_owner.sv': 'c7bda5cc85834ced5ce34f3e6d7fc5a999c429e360e4530bc77eeb4f7eb7c14a', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip128_tmem_i8_kpair.sv': '6f169160b0f7f9deb9b8d2aadebc55809da462163cff2e40704125c6b37f01ac', 'hw/rtl/dxa/v2/VX_dxa_v2_tmem_shared_ports_pkg.sv': 'bfa1ede9e1cf6ba5db2c84e392da2d21dfb8fb014c5c33a58a2488c544c02e01', 'hw/rtl/dxa/v2/VX_dxa_v2_tmem_i8_kpair_consumer.sv': '8b5d62bddea3878f41427089492469a3aca1ca09cec3637c31381cc2bff1783e', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip_tmem_top.sv': '8ce1e289cee5de720094d5e45b51179135bd888e5792ae430f47d9ade60426d2', 'hw/rtl/tmem/banks/VX_tmem_sram_bank.sv': 'c9258611d58374d72e0e37102601379254dd60c3fee3550c5dae5b03b5f6728f', 'Makefile.in': 'a2400bc79998b95545d89e0162b415228d4d69b49e06173dc59cddbfa4067f2b', 'hw/rtl/dxa/v2/VX_dxa_v2_tmem_i32_kpair_retire_owner.sv': 'a30bc07295adbed165144544030f5aa0534a5f35275e72ef5bf3c4b40045bd1d', 'hw/rtl/dxa/v2/VX_dxa_v2_tmem_kpair_retire_route.sv': 'b4916c331819f2d5328dac8f4188e8041c1a3e94048d08558a80239c4ce666ed', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_retired.sv': 'f56f3cab1e654b552393dbea03f0b925b811a9dcbf289a79b50b223fd8dd61a2', 'hw/dv/hbm_de/derive_p160_retire_board.py': '43363a4fd3ce8463f876e8ef85c66775937f1bf26ddfd3770cc1c1a94a9529bb', 'hw/dv/hbm_de/derive_p160_retire_driver.py': '93a8529233ab8e0ca3db12c7827afdfad664f8e39b8d223f003029db7454f0eb', 'hw/dv/hbm_de/derive_p160_row4_clean_mismatch.py': 'e851bda33518aa60ceb4b080b608a548e64acbea0ef08ee021ee49d6b7dcf6b3', 'hw/dv/hbm_de/tb_p160_retire_route.sv': '0cbca38f06a9ba892865d6e7e530811f890f6408a865f013fc6f8e9aff366d94', 'hw/dv/hbm_de/tb_p160_kpair_retire_owner.sv': '89b870d0829ca7fecf551e879d7efb97a00f8e4ab007f21a60d6971055e5c9c2'}
MODES={"normal":(("readback",()),("bad_crc",("bad-crc",))),
       "clean-mismatch":(("clean_mismatch",("clean-mismatch",)),)}

def need(ok,why):
    if not ok: raise ValueError(why)

def dig(p):
    with p.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()

def wrote(p,data):
    with p.open("x") as f: json.dump(data,f,indent=2,sort_keys=True)

def sha(data): return hashlib.sha256(data).hexdigest()

def checked(want):
    for p,h in want.items():
        need(p.is_file() and not p.is_symlink() and dig(p)==h,f"unpinned source role {p}")

def scan_reads(path,arguments,expected):
    cmd=[]
    observed={}
    for line in path.read_text().splitlines():
        row=shlex.split(line)
        if not row: continue
        if row[0]=="C":
            need(len(row)==2,"invalid actual frontend invocation row")
            cmd.append(shlex.split(row[1]))
        elif row[0]=="S":
            p=Path(row[-1])
            need(len(row)==9 and p in expected and p not in observed and p.resolve(strict=True)==p and
                 p.stat().st_size==int(row[1]),"rolled forward unverified actual frontend role")
            observed[p]=dig(p)
    need(cmd==[list(map(str,arguments[1:]))] and observed==expected and len(observed)==90,
         "actual opened source set differs")
    return {str(p):v for p,v in observed.items()}

def verify(scope,source,build,vr,ver,prior,inputs,expect,driver,mode):
    pins=EVIDENCE[mode]
    folder=scope.path/mode; folder.mkdir()
    obj=folder/"obj"; include=vr/"include"; rtl=source/RTL
    inv=[ver,"--cc","--assert","--language","1800-2012","--x-initial","unique","--x-assign","unique",
         "-Wall","-DASSERTIONS","-DSIMULATION","-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64",
         *("-I"+str(p) for p in (build/"hw",rtl,rtl/"libs",rtl/"tmem",rtl/"tcu/v2")),
         source/"hw/unittest/verilator.vlt.in","--Mdir",obj,"--top-module",TOP,"--output-split","20000",*inputs]
    raw=scope.exec(mode+"-translate",inv,folder,maximum=180)
    need(not re.search(rb"(?im)^\s*%(?:warning|error)",raw),"native frontend diagnostic")
    wrote(folder/"actual-opens.json",scan_reads(obj/(MODEL+"__verFiles.dat"),inv,expect))
    need(dig(obj/(MODEL+".h"))==pins["header"],"unbound actual generated ABI")
    scope.exec(mode+"-compile-driver",("/usr/bin/g++","-std=c++17","-O0","-Wall","-Wextra","-Werror","-pedantic",
        "-I"+str(obj),"-I"+str(source/DV),"-isystem",include,"-isystem",include/"vltstd","-c",driver,"-o","driver.o"),folder,maximum=90)
    fragment=folder/"split-no-pch.mk"; fragment.write_text(prior["FRAGMENT"])
    need(dig(fragment)==prior["FRAGMENT_SHA"],"unbound split recipe")
    archive=obj/(MODEL+"__ALL.a"); lib=obj/"libverilated.a"
    scope.exec(mode+"-compile-rtl",("/usr/bin/make","-C",obj,"-j1","-f",MODEL+".mk","-f",fragment,
        "VM_DEFAULT_RULES=0","VM_PARALLEL_BUILDS=1","OBJCACHE=","CXX=/usr/bin/g++","LINK=/usr/bin/g++",
        "AR=/usr/bin/ar --thin","OPT_FAST=-O0","OPT_SLOW=-O0",archive.name,lib.name),folder,maximum=900)
    need(not any(p.name.endswith((".gch",".pch","__ALL.cpp")) for p in obj.iterdir()),"unexpected unity or PCH build")
    prereqs={}
    for role,arc in (("split",archive),("runtime",lib)):
        with arc.open("rb") as f: need(f.read(8)==b"!<thin>\n","wrong archive form")
        rows=scope.exec(mode+"-"+role+"-members",("/usr/bin/ar","t",arc.relative_to(folder)),folder)
        names=rows.decode().splitlines()
        need(len(names)==len(set(names))==pins[role+"_count"] and sha(rows)==pins[role],
             "actual ordered compiler membership changed")
        for name in names:
            p=(folder/name).resolve(strict=True)
            need(p.parent==obj and p.suffix==".o" and name not in prereqs,"unbound actual object dependency")
            prereqs[name]=dig(p.with_suffix(".d"))
    wrote(folder/"compiler-dependencies.json",prereqs)
    need(dig(folder/"compiler-dependencies.json")==pins["prereqs"],"native dependency graph/bytes changed")
    exe=folder/MODEL
    scope.exec(mode+"-link",("/usr/bin/g++","driver.o",archive,lib,"-pthread","-lpthread","-latomic","-o",exe),folder)
    with exe.open("rb") as f: need(f.read(4)==b"\x7fELF" and os.access(exe,os.X_OK),"no fresh executable")
    outcome={}
    for label,options in MODES[mode]:
        run=scope.exec(label,(exe,*options),folder,maximum=90)
        need(sha(run)==pins["raw"][label],"fresh case differs from actual direct verified terminal")
        outcome[label]={"stdout_sha256":sha(run),"terminal":run.decode().strip()}
    checked(expect)
    return {"ordered_hdl":len(inputs),"actual_opens":len(expect),"actual_header":pins["header"],
            "compiler_prerequisites_sha256":pins["prereqs"],"binary_sha256":dig(exe),
            "opened_ledger_sha256":dig(folder/"actual-opens.json"),"cases":outcome}

def run(a):
    need(EVIDENCE is not None and SOURCE_PINS is not None,"P160 direct observations have not been sealed")
    source,build,out,vr,ver=(Path(getattr(a,k)).resolve(strict=True) for k in
        ("source_root","build_root","out_dir","verilator_root","verilator"))
    need(not build.is_relative_to(source) and out.is_relative_to(build) and build!=out and not any(out.iterdir()),
         "fresh exact out-of-tree checkout required")
    config=(build/"config.mk").read_text()
    need(re.search(r"^PROFILE\s*[:+?]?=\s*aigpu-b2-tile\s*$",config,re.M) and
         re.search(r"^XLEN\s*[:+?]?=\s*64\s*$",config,re.M),"requires configured RV64 tile profile")
    seeds={Path(p):v for p,v in SOURCE_PINS.items()}
    checked({source/p:v for p,v in seeds.items()})
    prev=runpy.run_path(str(source/PREV)); prior=runpy.run_path(str(source/PRIOR))
    scoped=runpy.run_path(str(source/SCOPE))
    ordered,implicit,stock=prev["stock"](source)
    roles=seeds|stock
    this=Path(__file__).resolve().relative_to(source); roles[this]=dig(source/this)
    tracked={source/p:v for p,v in roles.items()}; checked(tracked)
    kit=vr.parents[1]
    need(vr==kit/"share/verilator" and ver==kit/"bin/verilator","unbound Verilator tool root")
    tools={kit/p:v for p,v in scoped["TOOL_FILES"].items()}
    native={Path(p):v for p,v in (scoped["NATIVE_EXECUTABLES"]|prior["AUX_TOOLS"]).items()}
    support={vr/"include"/p:dig(vr/"include"/p) for p in prior["SUPPORT"]}
    need(sha("".join(f"{v}  {p.name}\n" for p,v in support.items()).encode())==prior["SUPPORT_SHA"],
         "native compact support closure differs")
    support[vr/"include/verilated.mk"]=prior["MAKE_RULES_SHA"]
    checked(tools|support)
    need(all(dig(p)==v for p,v in native.items()),"native tools changed")
    tmp=out/"tmp";tmp.mkdir()
    env={k:os.environ[k] for k in ("PATH","HOME") if k in os.environ}
    env.update(LC_ALL="C",CCACHE_DISABLE="1",PYTHONDONTWRITEBYTECODE="1",VERILATOR_ROOT=str(vr),TMPDIR=str(tmp))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    scope=scoped["ScopedRun"](out,env)
    head=prior["checkout"](scope,source,roles,"before")
    need(re.match(rb"Verilator 5\.050(?:\s|$)",scope.exec("version",(ver,"--version"),out)),"wrong translator version")
    stage=out/"generated";stage.mkdir()
    board=stage/(TOP+".sv")
    driver=stage/(TOP+".cpp")
    stock_mount=stage/"p159_stock_tmem_fixture.sv"
    variant=stage/"mismatch"/BASE_BANK.name
    P=prev["PROJ"]
    F=prev["FROM"]
    for name,helper,source_path,dst,want in (
        ("bind-stock",P,F,stock_mount,prev["FIXTURE"]),
        ("derive-board",PROJ_BOARD,BOARD,board,EVIDENCE["projected"]["board"]),
        ("derive-driver",PROJ_DRV,DRIVER,driver,EVIDENCE["projected"]["driver"]),
        ("derive-mismatch",PROJ_MISMATCH,BASE_BANK,variant,EVIDENCE["projected"]["mismatch"]),
    ):
        scope.exec(name,(sys.executable,"-B",source/helper,"--source",source/source_path,"--out",dst),stage)
        need(dig(dst)==want,"wrong source-derived verify fixture")
    extra=[prev[k] for k in ("PKG","KPAIR","OWNER","TOP_RTL")]+[OWNER,ROUTE,BINDER]
    inc=vr/"include"
    base={source/p:tracked[source/p] for p in (*ordered,*implicit,*extra)}|{board:dig(board),stock_mount:dig(stock_mount)}
    base.update({p:tools[p] for p in (ver.with_name("verilator_bin"),inc/"verilated_std.sv",inc/"verilated_std_waiver.vlt")})
    result={}
    for mode in MODES:
        chosen=[source/p for p in (*ordered,*extra)]+[stock_mount,board]
        expected=dict(base)
        if mode=="clean-mismatch":
            chosen[chosen.index(source/BASE_BANK)]=variant
            del expected[source/BASE_BANK]
            expected[variant]=dig(variant)
        need(len(chosen)==len(set(chosen))==84,"unexpected ordered file roles")
        result[mode]=verify(scope,source,build,vr,ver,prior,chosen,expected,driver,mode)
        result[mode]["custody"]=scoped["archive_phase"](scope,mode)
    need(prior["checkout"](scope,source,roles,"after")==head,"exact checkout drift")
    checked(tracked|tools|support)
    need(all(dig(p)==v for p,v in native.items()),"native tools changed after proof")
    wrote(out/"summary.json",{"outcome":"pass","checkout_head":head,"steps":scope.steps,"modes":result,
          "storage":{"initial_available_bytes":scope.start,"minimum_sampled_available_bytes":scope.min_free,
                     "maximum_sampled_artifact_bytes":scope.peak}})
    print(f"P160 configured evidence: {out/'summary.json'}")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for n in ("source-root","build-root","out-dir","verilator","verilator-root"):
        p.add_argument("--"+n,required=True)
    run(p.parse_args())
