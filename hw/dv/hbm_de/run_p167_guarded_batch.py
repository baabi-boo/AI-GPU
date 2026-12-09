#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the installed P167 host session on the frozen stock P165 board."""
import argparse
from hashlib import sha256
from pathlib import Path
import os
import re
import resource
import runpy
import shutil
import sys

DV=Path("hw/dv/hbm_de")
RT=Path("sw/runtime")
OLDER=DV/"run_p165_banked_descriptor_queue.py"
DERIVE=DV/"derive_p167_guarded_batch_driver.py"
UNIT=DV/"test_dxa_guarded_batch_host.cpp"
MODES=("normal","seed-media","read-media","bad-span","fail-second-b")
PACKS=("dxa-guarded-batch","dxa-le128")
PINNED_SOURCE={'Makefile.in': '1d23b0786948c3ed7526aaf1e31414a195a7f4c99c3f2b6aa233725cb4d86468', 'hw/dv/hbm_de/derive_p167_guarded_batch_driver.py': 'd2ef3004a27c179b32025453a3b3546a6c6864087d71ae89c45aa18688c1c65b', 'hw/dv/hbm_de/run_p165_banked_descriptor_queue.py': 'ee894bc11647234370f106e3cf6fdfe15ed47cfc9dc8d6fb8dd53781c8a65f5a', 'hw/dv/hbm_de/test_dxa_guarded_batch_host.cpp': '324b4a256739bdb3b48c9bfac02591f30d31aa48602fff13477b084c156db576', 'sw/runtime/Makefile': '637c7d46fcb4ed55507eedfb05a0c4cb4a8c8bb6cbd3bfa19a094e8b60599745', 'sw/runtime/common/dxa_guarded_batch.cpp': 'af536b1ca71eb65107f470223813b9ef1a85e94195aa535fc1e3a1af91801cc9', 'sw/runtime/common/dxa_le128.cpp': 'd9308edf8e581f9536ec621f8adeefb4a437d37719e906783dd597278ca49f94', 'sw/runtime/include/experimental/dxa_guarded_batch.h': '944efaaf6e1096c24386169463140a7f3eadec2a6c6e259f10c6255d1661753a', 'sw/runtime/include/experimental/dxa_le128.h': 'd6ba3ab7f3b6484175c83a5bc6e2daed15b43eed7e0c64d184f5690a773100c5'}
EVIDENCE={'raw': {'normal': 'bd73f884dd81e3c250c38e48dc0a44b704bd9e6a19f0c7c043a46ef87a2e79f3', 'seed-media': 'a3a8626736f3e7191150ce017e11414105478ee105d720ba548caeff1363e617', 'read-media': '5ee0de0f48ec6b96e9858e0587dcec77ae3616bbebee89525eaa446715571e15', 'bad-span': '5d5aed2ecf533134026aa6705d42e30d0ea7a8f04869a59b4e8eb5a7f7c8b4f2', 'fail-second-b': 'b2167fab790b4923333aaa8f72930011ccfcafb1f9fbc83f018accba72ce56eb'}, 'driver': '325e3fabf0423dfb453c50ee010de4820626ba42e8b2af9d6861ee1f1609ad5e', 'host': '9ee6c36799e930a7acb64efbd841661a618cc4b5366c8bdef18fe592ff2c9cc4', 'package_tools': {'/usr/bin/install': 'daa4c9bda9ae0ebc3c778b7778c2634d85674690673facea20f6984b976f4e91'}}

def run(a):
    source,build,out,vr,ver=(Path(getattr(a,k)).resolve(strict=True) for k in
        ("source_root","build_root","out_dir","verilator_root","verilator"))
    if PINNED_SOURCE is None or EVIDENCE is None:
        raise ValueError("unsealed P167 run")
    stock_runner=source/OLDER
    if (stock_runner.resolve(strict=True)!=stock_runner or not stock_runner.is_file()
        or sha256(stock_runner.read_bytes()).hexdigest()!=PINNED_SOURCE[OLDER.as_posix()]):
        raise ValueError("unbound stock runner")
    prior_run=runpy.run_path(str(stock_runner))
    need=prior_run["need"]; digest=prior_run["digest"]; checked=prior_run["checked"]; doc=prior_run["doc"]
    need(not build.is_relative_to(source) and out.is_relative_to(build) and out!=build and not any(out.iterdir()),
         "requires new configured out-of-tree evidence directory")
    cfg=(build/"config.mk").read_text()
    need(re.search(r"^PROFILE\s*[:+?]?=\s*aigpu-b2-tile\s*$",cfg,re.M)
         and re.search(r"^XLEN\s*[:+?]?=\s*64\s*$",cfg,re.M),"requires exact RV64 B2 profile")

    roles={Path(n):h for n,h in prior_run["PINNED_SOURCE"].items()}
    roles.update({Path(n):h for n,h in PINNED_SOURCE.items()})
    script=Path(__file__).resolve().relative_to(source); roles[script]=digest(source/script)
    repo_files={source/n:h for n,h in roles.items()}
    checked(repo_files)
    past={n:prior_run[n] for n in ("TOP","MODEL","OPENED","ORDERED","STOCK","PRIOR","SCOPE","TOOLS",
                                  "EVIDENCE","PREV_BOARD","PREV_DRIVER","MID_BOARD","MID_DRIVER","PROJ_BOARD",
                                  "PROJ_DRIVER","BOARD","DRIVER","PKG","R")}
    legacy=runpy.run_path(str(source/past["STOCK"]))
    prior=runpy.run_path(str(source/past["PRIOR"]))
    shared=runpy.run_path(str(source/past["SCOPE"]))
    warn=legacy["stock_checker"](source/past["TOOLS"],roles[past["TOOLS"]])
    kit=vr.parents[1]
    need(vr==kit/"share/verilator" and ver==kit/"bin/verilator","not exact pinned frontend")
    tool_files={kit/n:h for n,h in shared["TOOL_FILES"].items()}
    inc=vr/"include"
    support={inc/n:digest(inc/n) for n in prior["SUPPORT"]}
    need(sha256("".join(f"{h}  {p.name}\n" for p,h in support.items()).encode()).hexdigest()==prior["SUPPORT_SHA"],
         "changed translator support closure")
    support[inc/"verilated.mk"]=prior["MAKE_RULES_SHA"]
    native_files={Path(n).resolve(strict=True):h for n,h in
                  (shared["NATIVE_EXECUTABLES"]|prior["AUX_TOOLS"]|EVIDENCE["package_tools"]).items()}
    checked(tool_files|support|native_files)
    tmp=out/"tmp"; tmp.mkdir()
    env={"HOME":os.environ["HOME"]} if "HOME" in os.environ else {}
    env.update(PATH="/usr/bin:/bin",LC_ALL="C",CCACHE_DISABLE="1",PYTHONDONTWRITEBYTECODE="1",
               VERILATOR_ROOT=str(vr),TMPDIR=str(tmp))
    need(shutil.which("install",path=env["PATH"])=="/usr/bin/install","unbound package installer")
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    scope=shared["ScopedRun"](out,env)
    head=prior["checkout"](scope,source,roles,"before")
    need(re.match(rb"Verilator 5\.050(?:\s|$)",scope.exec("version",(ver,"--version"),out)),"wrong translator version")

    rt=build/RT; image=out/"runtime-image"
    need(digest(rt/"Makefile")==roles[RT/"Makefile"],"unbound configured runtime recipe")
    clean=[image]
    for name in PACKS:
        clean.extend((rt/f"libvortex-{name}.a",rt/("."+name)/(name.replace("-","_")+".o")))
    need(all(not p.exists() and not p.is_symlink() for p in clean),"runtime was not fresh")
    make=("/usr/bin/make","-C",rt,"-j1")
    compiler=("CXX=/usr/bin/g++","AR=/usr/bin/ar","VORTEX_HOME="+str(source),
        "DXA_LE128_CXXFLAGS=-std=c++17 -O2 -Wall -Wextra -Werror -pedantic",
        "DXA_BATCH_CXXFLAGS=-std=c++17 -O2 -Wall -Wextra -Wconversion -Wsign-conversion -Werror -pedantic-errors")
    scope.exec("runtime-package",(*make,"dxa-guarded-batch",*compiler),out)
    scope.exec("runtime-install",(*make,"dxa-guarded-batch-install",*compiler,"DXA_BATCH_INSTALLDIR="+str(image)),out)
    packages={}
    for name in PACKS:
        member=name.replace("-","_")+".o"
        lib_name="libvortex-"+name+".a"
        archive=rt/lib_name
        built=rt/("."+name)/member
        staged=image/"lib"/lib_name
        hdr=image/"include"/(name.replace("-","_")+".h")
        hdr_role=RT/"include/experimental"/hdr.name
        need(scope.exec(name+"-members",("/usr/bin/ar","t",staged),out)==(member+"\n").encode(),
             "unexpected optional archive member")
        need(scope.exec(name+"-object",("/usr/bin/ar","p",staged,member),out)==built.read_bytes()
             and digest(archive)==digest(staged) and digest(hdr)==roles[hdr_role],"installed package differs")
        packages[name]={"member":member,"object_sha256":digest(built),"archive_sha256":digest(staged),
                        "header_sha256":digest(hdr)}
    libs=tuple(image/"lib"/("libvortex-"+n+".a") for n in PACKS)
    flags=("-std=c++17","-O0","-Wall","-Wextra","-Werror","-pedantic")
    include="-I"+str(image/"include")
    unit=out/"host-batch-unit"
    scope.exec("compile-host",("/usr/bin/g++",*flags,include,source/UNIT,*libs,"-o",unit),out,maximum=90)
    host=scope.exec("host-unit",(unit,),out,maximum=90)
    need(sha256(host).hexdigest()==EVIDENCE["host"],"configured host-only unit differs from direct")

    g=out/"generated"; g.mkdir()
    top=past["TOP"]; model=past["MODEL"]
    board=g/(top+".sv"); p165_driver=g/(top+".cpp")
    mounted_driver=g/"tb_p167_guarded_batch.cpp"
    gen=(
        ("derive-parent-board",past["PREV_BOARD"],("--source",source/past["BOARD"],"--package",source/past["PKG"]),g/"p163-board.sv"),
        ("derive-parent-driver",past["PREV_DRIVER"],("--source",source/past["DRIVER"]),g/"p163-driver.cpp"),
        ("derive-intake-board",past["MID_BOARD"],("--source",g/"p163-board.sv"),g/"p164-board.sv"),
        ("derive-intake-driver",past["MID_DRIVER"],("--source",g/"p163-driver.cpp"),g/"p164-driver.cpp"),
        ("derive-board",past["PROJ_BOARD"],("--source",g/"p164-board.sv"),board),
        ("derive-base-driver",past["PROJ_DRIVER"],("--source",g/"p164-driver.cpp"),p165_driver),
        ("derive-mounted-driver",DERIVE,("--source",p165_driver),mounted_driver),
    )
    for step,path,args,dest in gen:
        scope.exec(step,(sys.executable,"-B",source/path,*args,"--out",dest),g)
    stock=past["EVIDENCE"]
    need((digest(board),digest(p165_driver),digest(mounted_driver))==
         (stock["board"],stock["driver"],EVIDENCE["driver"]),"driver or frozen board projection drifted")

    stem={"repository":source,"configured":build,"kit":kit,"generated":g}
    loads={stem[k]/n:h for k,n,h in past["OPENED"]}
    checked(loads)
    rtl=source/past["R"]
    folder=out/"mounted"; folder.mkdir(); obj=folder/"obj"
    frontier=[stem[k]/n for k,n in past["ORDERED"]]
    need(len(frontier)==len(set(frontier))==50,"unexpected ordered HDL")
    cmd=[ver,"--cc","--output-split","20000","--Mdir",obj,"--assert","-Wall","-Wno-fatal",
        "--language","1800-2012","-DASSERTIONS","-DSIMULATION","-DNDEBUG","-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64",
        *(f"-I{n}" for n in (build/"hw",rtl,rtl/"mem",rtl/"libs",rtl/"cp")),
        source/"hw/unittest/verilator.vlt.in","--top-module",top,*frontier]
    transcript=scope.exec("translate",cmd,folder,maximum=180)
    warn.check_stock_diagnostics(transcript.decode())
    doc(folder/"actual-opens.json",prior_run["roles_for"](cmd,obj,loads))
    need(digest(obj/(model+".h"))==stock["header"],"frozen model ABI changed")
    scope.exec("compile-driver",("/usr/bin/g++",*flags,include,"-I"+str(obj),"-isystem",inc,"-isystem",inc/"vltstd",
               "-MMD","-MF","driver.d","-c",mounted_driver,"-o","driver.o"),folder,maximum=90)
    user_deps=(folder/"driver.d").read_text().replace("\\\n"," ").split()
    expected_user={str(mounted_driver),str(obj/(model+".h"))}
    expected_user.update(str(image/"include"/(n.replace("-","_")+".h")) for n in PACKS)
    need(user_deps and user_deps[0]=="driver.o:" and set(user_deps[1:])==expected_user,
         "mounted native client used an unexpected project include")
    frag=folder/"split-no-pch.mk"; frag.write_text(prior["FRAGMENT"])
    need(digest(frag)==prior["FRAGMENT_SHA"],"bad split recipe")
    archive=obj/(model+"__ALL.a"); runtime=obj/"libverilated.a"
    scope.exec("compile-rtl",("/usr/bin/make","-C",obj,"-j1","-f",model+".mk","-f",frag,
        "VM_DEFAULT_RULES=0","VM_PARALLEL_BUILDS=1","OBJCACHE=","CXX=/usr/bin/g++","LINK=/usr/bin/g++",
        "AR=/usr/bin/ar --thin","OPT_FAST=-O0","OPT_SLOW=-O0",archive.name,runtime.name),folder,maximum=900)
    need(not any(p.name.endswith((".gch",".pch","__ALL.cpp")) for p in obj.iterdir()),"unexpected unity/PCH")
    deps={}
    for name,art in (("split",archive),("runtime",runtime)):
        with art.open("rb") as f:need(f.read(8)==b"!<thin>\n","unexpected archive form")
        members=scope.exec(name+"-members",("/usr/bin/ar","t",art.relative_to(folder)),folder)
        need(sha256(members).hexdigest()==stock[name],"changed ordered object membership")
        for role in members.decode().splitlines():
            p=(folder/role).resolve(strict=True)
            need(p.parent==obj and p.suffix==".o" and role not in deps,"unbound model object role")
            deps[role]=digest(p.with_suffix(".d"))
    closure=folder/"compiler-dependencies.json";doc(closure,deps)
    need(len(deps)==29 and digest(closure)==stock["dependencies"],"changed model compiler closure")
    elf=folder/model
    scope.exec("link",("/usr/bin/g++","driver.o",*libs,archive,runtime,"-pthread","-lpthread","-latomic","-o",elf),folder)
    modes={}
    for name in MODES:
        raw=scope.exec(name,(elf,name),folder,maximum=90)
        h=sha256(raw).hexdigest()
        need(h==EVIDENCE["raw"][name],"configured mounted process differs from direct "+name)
        modes[name]={"stdout_sha256":h,"terminal":raw.decode().strip()}
    custody=shared["archive_phase"](scope,"mounted")
    need(prior["checkout"](scope,source,roles,"after")==head,"exact source changed after build")
    checked(repo_files|loads|tool_files|support|native_files)
    doc(out/"summary.json",{"outcome":"pass","checkout_head":head,"steps":scope.steps,"modes":modes,
        "ordered_hdl":len(frontier),"actual_opens":len(loads),"actual_compiler_dependencies":len(deps),
        "client_dependencies_sha256":digest(folder/"driver.d"),"binary_sha256":digest(elf),
        "host_sha256":sha256(host).hexdigest(),"host_binary_sha256":digest(unit),"packages":packages,
        "custody":custody,"storage":{"initial_available_bytes":scope.start,
        "minimum_sampled_available_bytes":scope.min_free,"maximum_sampled_artifact_bytes":scope.peak}})
    print(f"P167 configured evidence: {out/'summary.json'}")

if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for n in ("source-root","build-root","out-dir","verilator","verilator-root"): cli.add_argument("--"+n,required=True)
    try:run(cli.parse_args())
    except (ValueError,RuntimeError,OSError) as exc:
        print(f"P167 failed: {exc}",file=sys.stderr)
        raise SystemExit(1)
