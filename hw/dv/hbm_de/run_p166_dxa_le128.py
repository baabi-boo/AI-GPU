#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify an opt-in host codec archive and two unchanged stock RTL codecs."""
import argparse
from hashlib import file_digest,sha256
import json
from pathlib import Path
import os
import re
import resource
import runpy
import shlex
import sys

DV=Path("hw/dv/hbm_de")
RTL=Path("hw/rtl")
R=Path("sw/runtime")
TOP="tb_p166_dxa_le128_top"
MODEL="V"+TOP
PRIOR=DV/"run_p158_tmem_i8_kpair.py"
SCOPE=Path("hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py")
UNIT=DV/"test_dxa_le128_host.cpp"
ORDERED=(RTL/"dxa/v2/VX_dxa_v2_guarded_descriptor_publish.sv",
         RTL/"dxa/v2/VX_dxa_v2_guarded_descriptor_fetch.sv",DV/(TOP+".sv"))
PINNED_SOURCE={'Makefile.in': '1bf8ebca8fda23cd9295c119b5f0f53fafb8f67dc08fa116fe5e1f3b70fd6f01', 'ci/gen_config.py': 'b710a1b80c89d327adf079e61aec9f5d4f950d89342b633b6b00871e50abe165', 'configure': '645cdad95c31a959a36c795c37b2b7e4c0202f19c53093aa9067cda3ef23a0be', 'hw/dv/hbm_de/run_p158_tmem_i8_kpair.py': 'ec58eddd8a24ea90a0312a1e8b8706e83857acf1964cdd6aff57e48d5a833e61', 'hw/dv/hbm_de/tb_p166_dxa_le128.cpp': 'f98ecbb2a58e79d6a41d41dda64217bbef6dbf6cf94eddf013052e55c88b686f', 'hw/dv/hbm_de/tb_p166_dxa_le128_top.sv': 'fb2857d941cfc1ed77c4b3af73911afb380da126741537b042f98175b7a447d1', 'hw/dv/hbm_de/test_dxa_le128_host.cpp': '8e9a1ee695d6183760bf2f17f479c071e3bd62d9f422b887cb59642991b52183', 'hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py': 'af2166e1ae28848c91a26a43e5ddea9bb3d80d8d368a55eabfd162f4f39c8c5f', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_fetch.sv': '307da177338e72a2e75bf2a88fcad8731379538c7ee56b2221cd1cd42e3e7bd3', 'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_publish.sv': '8e855bd87c98fe1d05628635ccce4c7be417196e4a37f3a0809c43ddb13f6020', 'profiles/aigpu-b2-tile.json': '26cd420d56486808e8a62685e7533387103275beda82ba5b30296ac58c45d270', 'sw/runtime/Makefile': '41ad262b306ffa8711a00a4457bd8319048a16f53cccc0bcf1d0ca1927a84f51', 'sw/runtime/common/dxa_le128.cpp': 'd9308edf8e581f9536ec621f8adeefb4a437d37719e906783dd597278ca49f94', 'sw/runtime/include/experimental/dxa_le128.h': 'd6ba3ab7f3b6484175c83a5bc6e2daed15b43eed7e0c64d184f5690a773100c5'}
EVIDENCE={'header': '362091e1f693af46db3c03a3f613313a80a2bcfd953298e488b82ac93d6b4ab3', 'host': '5e8b50827955e2dc735518f9d731f1e131397ce0b19863a3ad690f2e312cdbf5', 'differential': '9421c941892f79222e91c3c2b983ca31e744f78fae6ac1a52600c980875a4bbc', 'split': 'b858ef5edff44593ce6379b3cfb99f61ff2eddc7f07a47ea18dcfb0c805f6a36', 'sim-runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'dependencies': '46775da48fccae5f9c95499876115378c9af18b820c817362800abec33aabaec'}

def need(ok,msg):
    if not ok: raise ValueError(msg)
def h(p):
    need(p==p.resolve(strict=True) and p.is_file(),f"unbound regular role {p}")
    with p.open("rb") as f:return file_digest(f,"sha256").hexdigest()
def checked(pins):
    for p,pin in pins.items():need(h(p)==pin,f"changed input {p}")
def wrote(p,data):
    with p.open("x") as f:json.dump(data,f,sort_keys=True,indent=2)

def main(a):
    need(PINNED_SOURCE is not None and EVIDENCE is not None,"P166 direct proof has not been sealed")
    src,build,root,vr,ver=(Path(getattr(a,n)).resolve(strict=True) for n in
        ("source_root","build_root","out_dir","verilator_root","verilator"))
    need(build!=src and not build.is_relative_to(src) and root.is_relative_to(build)
         and root!=build and not any(root.iterdir()),"fresh out-of-tree configured output required")
    config=(build/"config.mk").read_text()
    need(re.search(r"^PROFILE\s*[:+?]?=\s*aigpu-b2-tile\s*$",config,re.M)
         and re.search(r"^XLEN\s*[:+?]?=\s*64\s*$",config,re.M),"requires exact RV64 B2 profile")
    upstream=runpy.run_path(str(src/PRIOR)); shared=runpy.run_path(str(src/SCOPE))
    files={Path(f):sha for f,sha in PINNED_SOURCE.items()}
    this=Path(__file__).resolve().relative_to(src);files[this]=h(src/this)
    frozen={src/p:sha for p,sha in files.items()};checked(frozen)
    kit=vr.parents[1]
    need(vr==kit/"share/verilator" and ver==kit/"bin/verilator","unbound translator root")
    tools={kit/p:sha for p,sha in shared["TOOL_FILES"].items()}
    native={Path(p).resolve(strict=True):sha for p,sha in (shared["NATIVE_EXECUTABLES"]|upstream["AUX_TOOLS"]).items()}
    inc=vr/"include"
    support={inc/n:h(inc/n) for n in upstream["SUPPORT"]}
    need(sha256("".join(f"{v}  {p.name}\n" for p,v in support.items()).encode()).hexdigest()==upstream["SUPPORT_SHA"],
         "changed runtime include closure")
    support[inc/"verilated.mk"]=upstream["MAKE_RULES_SHA"]
    for role,pin in {'/usr/bin/nm': 'ddb55c0685721bf494aa2d090056b8b32a40614ad4464b305896f527d882c3c1', '/usr/bin/install': 'daa4c9bda9ae0ebc3c778b7778c2634d85674690673facea20f6984b976f4e91'}.items():
        native[Path(role).resolve(strict=True)]=pin
    checked(tools|native|support)
    t=root/"tmp";t.mkdir()
    env={k:os.environ[k] for k in ("PATH","HOME") if k in os.environ}
    env.update(LC_ALL="C",CCACHE_DISABLE="1",PYTHONDONTWRITEBYTECODE="1",VERILATOR_ROOT=str(vr),TMPDIR=str(t))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    scope=shared["ScopedRun"](root,env)
    head=upstream["checkout"](scope,src,files,"before")
    need(re.match(rb"Verilator 5\.050(?:\s|$)",scope.exec("version",(ver,"--version"),root)),"wrong translator version")

    rt=build/R
    lib=rt/"libvortex-dxa-le128.a"
    rtobj=rt/".dxa-le128/dxa_le128.o"
    need(not lib.exists() and not rtobj.exists(),"runtime artifact not a fresh build")
    need(h(rt/"Makefile")==files[R/"Makefile"],"configured runtime recipe does not match named source")
    scope.exec("runtime-archive",("/usr/bin/make","-C",rt,"-j1","dxa-le128","CXX=/usr/bin/g++","AR=/usr/bin/ar",
               "DXA_LE128_CXXFLAGS=-std=c++17 -O2 -Wall -Wextra -Werror -pedantic"),root)
    members=scope.exec("runtime-members",("/usr/bin/ar","t",lib),root)
    need(members==b"dxa_le128.o\n","unexpected packaged codec member")
    need(scope.exec("runtime-member-bytes",("/usr/bin/ar","p",lib,"dxa_le128.o"),root)==rtobj.read_bytes(),
         "archive did not package the newly built object")

    image=root/"runtime-image"
    scope.exec("runtime-install",("/usr/bin/make","-C",rt,"-j1","dxa-le128-install","CXX=/usr/bin/g++",
        "AR=/usr/bin/ar","DXA_LE128_CXXFLAGS=-std=c++17 -O2 -Wall -Wextra -Werror -pedantic",
        "DXA_LE128_INSTALLDIR="+str(image)),root)
    installed_lib=image/"lib/libvortex-dxa-le128.a"
    installed_header=image/"include/dxa_le128.h"
    need(h(installed_lib)==h(lib) and h(installed_header)==files[R/"include/experimental/dxa_le128.h"],
         "explicit optional installation differs from named archive/header")
    sym=scope.exec("runtime-symbols",("/usr/bin/nm","-g","-C","--defined-only",installed_lib),root).decode()
    exported={m[1] for m in re.finditer(r"(?m)^.* T vortex::dxa::le128::([a-z_]+)\(",sym)}
    need(exported=={"encode","decode","validate","status_name"},"unexpected codec archive public symbols")

    folder=root/"mounted";folder.mkdir();obj=folder/"obj"
    flags=("-std=c++17","-O0","-Wall","-Wextra","-Werror","-pedantic")
    pubinc="-I"+str(image/"include")
    unit=folder/"host-le128-unit"
    scope.exec("host-unit-link",("/usr/bin/g++",*flags,pubinc,src/UNIT,installed_lib,"-o",unit),folder)
    host=scope.exec("host-unit",(unit,),folder,maximum=90)
    need(sha256(host).hexdigest()==EVIDENCE["host"],"actual host unit differs from sealed independent run")
    command=(ver,"--cc","--output-split","20000","--Mdir",obj,"--assert","-Wall","-DASSERTIONS","-DSIMULATION",
             "-DNDEBUG","-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64","--language","1800-2012",
             "-I"+str(src/RTL),"-I"+str(build/"hw"),"--top-module",TOP,*(src/x for x in ORDERED))
    log=scope.exec("translate",command,folder,maximum=180)
    need(not re.search(rb"(?m)^%(Warning|Error)",log),"strict diagnostic on exact translator")
    rows=(obj/(MODEL+"__verFiles.dat")).read_text().splitlines()
    argv=[shlex.split(line) for line in rows if line.startswith("C ")]
    need(len(argv)==1 and len(argv[0])==2 and shlex.split(argv[0][1])==list(map(str,command[1:])),
         "Verilator actual invocation differs")
    expected={src/p:files[p] for p in ORDERED}
    for p in ("bin/verilator_bin","share/verilator/include/verilated_std.sv","share/verilator/include/verilated_std_waiver.vlt"):
        expected[kit/p]=tools[kit/p]
    actual={}
    for row in rows:
        if not row.startswith("S "):continue
        r=shlex.split(row);need(len(r)==9,"bad actual input record");p=Path(r[-1])
        need(p in expected and p not in actual and p.stat().st_size==int(r[1]),"unlisted actual elaboration input")
        actual[p]=h(p)
    need(actual==expected and len(actual)==6,"translator opened an unexpected source closure")
    wrote(folder/"actual-opens.json",{str(p):v for p,v in actual.items()})
    need(h(obj/(MODEL+".h"))==EVIDENCE["header"],"actual simulation ABI changed")
    scope.exec("driver",("/usr/bin/g++",*flags,pubinc,"-I"+str(obj),"-isystem",inc,"-isystem",inc/"vltstd",
                        "-c",src/(DV/(TOP[:-4]+".cpp")),"-o","driver.o"),folder)
    fragment=folder/"split-no-pch.mk";fragment.write_text(upstream["FRAGMENT"])
    need(h(fragment)==upstream["FRAGMENT_SHA"],"bad pinned split fragment")
    rtl=obj/(MODEL+"__ALL.a"); sim=obj/"libverilated.a"
    scope.exec("compile-rtl",("/usr/bin/make","-C",obj,"-j1","-f",MODEL+".mk","-f",fragment,
        "VM_DEFAULT_RULES=0","VM_PARALLEL_BUILDS=1","OBJCACHE=","CXX=/usr/bin/g++","LINK=/usr/bin/g++",
        "AR=/usr/bin/ar --thin","OPT_FAST=-O0","OPT_SLOW=-O0",rtl.name,sim.name),folder,maximum=900)
    need(not any(p.name.endswith((".gch",".pch","__ALL.cpp")) for p in obj.iterdir()),"unexpected unity or PCH build")
    deps={}
    for name,art in (("split",rtl),("sim-runtime",sim)):
        with art.open("rb") as f:need(f.read(8)==b"!<thin>\n","unsupported archive membership")
        rows=scope.exec(name+"-members",("/usr/bin/ar","t",art.relative_to(folder)),folder)
        need(sha256(rows).hexdigest()==EVIDENCE[name],"actual membership changed")
        for role in rows.decode().splitlines():
            p=(folder/role).resolve(strict=True)
            need(p.parent==obj and p.suffix==".o" and role not in deps,"unbound native object")
            deps[role]=h(p.with_suffix(".d"))
    wrote(folder/"compiler-dependencies.json",deps)
    need(len(deps)==8 and h(folder/"compiler-dependencies.json")==EVIDENCE["dependencies"],"native prerequisites changed")
    main=folder/MODEL
    scope.exec("mounted-link",("/usr/bin/g++","driver.o",installed_lib,rtl,sim,"-pthread","-lpthread","-latomic","-o",main),folder)
    evidence=scope.exec("differential",(main,),folder,maximum=90)
    need(sha256(evidence).hexdigest()==EVIDENCE["differential"],"configured actual transcript differs from direct")
    custody=shared["archive_phase"](scope,"mounted")
    need(upstream["checkout"](scope,src,files,"after")==head,"source drift")
    checked(frozen|tools|native|support)
    wrote(root/"summary.json",{"outcome":"pass","checkout_head":head,"steps":scope.steps,
        "ordered_hdl":len(ORDERED),"actual_opens":len(actual),"actual_compiler_dependencies":len(deps),
        "runtime_archive_sha256":h(lib),"runtime_object_sha256":h(rtobj),
        "installed_library_sha256":h(installed_lib),"installed_header_sha256":h(installed_header),
        "host_stdout_sha256":sha256(host).hexdigest(),"host_binary_sha256":h(unit),
        "differential_stdout_sha256":sha256(evidence).hexdigest(),"differential_binary_sha256":h(main),
        "custody":custody,"storage":{"initial_available_bytes":scope.start,
        "minimum_sampled_available_bytes":scope.min_free,"maximum_sampled_artifact_bytes":scope.peak}})
    print(f"P166 configured evidence: {root/'summary.json'}")

if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for n in ("source-root","build-root","out-dir","verilator-root","verilator"):cli.add_argument("--"+n,required=True)
    try:main(cli.parse_args())
    except (OSError,RuntimeError,ValueError) as e:
        print(f"P166 failed: {e}",file=sys.stderr)
        raise SystemExit(1)
