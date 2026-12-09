#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the trusted P168 transport on the unchanged stock P165 product mount."""
import argparse
from hashlib import sha256
from pathlib import Path
import os
import re
import resource
import runpy
import shlex
import shutil
import sys

DV=Path("hw/dv/hbm_de")
RT=Path("sw/runtime")
OLDER=DV/"run_p165_banked_descriptor_queue.py"
BASE_DRIVER=DV/"derive_p167_guarded_batch_driver.py"
DERIVE_BOARD=DV/"derive_p168_guarded_transport_board.py"
DERIVE_DRIVER=DV/"derive_p168_guarded_transport_driver.py"
UNIT=DV/"tb_p168_transport_axil_writer.sv"
RTL_DXA=Path("hw/rtl/dxa/v2")
PKG=RTL_DXA/"VX_dxa_v2_b2_guarded_transport_pkg.sv"
WRITER=RTL_DXA/"VX_dxa_v2_b2_transport_axil_writer.sv"
TRANSPORT=RTL_DXA/"VX_dxa_v2_b2_guarded_host_transport.sv"
MODES=("normal","seed-media","read-media","bad-span","fail-second-b","bad-command","late-stop","setup-stop")
PACKS=("dxa-guarded-batch","dxa-le128")
PINNED_SOURCE={'Makefile.in': '0708c98530af3651a9c11871343646dc443b4bea6278d39f5a89e67aa34f003f', 'hw/dv/hbm_de/derive_p167_guarded_batch_driver.py': 'd2ef3004a27c179b32025453a3b3546a6c6864087d71ae89c45aa18688c1c65b', 'hw/dv/hbm_de/derive_p168_guarded_transport_board.py': 'e83110613974e5eee0d52b0774597249fb31ee2d1605228b85008a1c050f2e30', 'hw/dv/hbm_de/derive_p168_guarded_transport_driver.py': '03ba6c3b07e026bb18e526e33dbc604161707785c3b88fe893301ff3bde08570', 'hw/dv/hbm_de/p168_axil_writer_synth_scope.sv': 'a176b7d29590a6aa815edc9a7f8c3bc08e7b8896e16472d12c3308cd3d70c611', 'hw/dv/hbm_de/run_p165_banked_descriptor_queue.py': 'ee894bc11647234370f106e3cf6fdfe15ed47cfc9dc8d6fb8dd53781c8a65f5a', 'hw/dv/hbm_de/tb_p168_transport_axil_writer.sv': '5d00a7061cf8edecaaa38c135438c698ec882016273be196aed4db7db3d5e7c2', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_guarded_host_transport.sv': '34ddf77fe3e3f2ac81e09b4d44222329e8398e429807c1eabc734ff7a68170b4', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_guarded_transport_pkg.sv': '39890d2989378e5169f71a84b5f7bee308c45a44344df4520423e8379ead1407', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_transport_axil_writer.sv': 'a7f581cfb51ca7e4717b001fdf77d2f96484f3ca24d85fa9cf209811739a1ceb', 'sw/runtime/Makefile': '637c7d46fcb4ed55507eedfb05a0c4cb4a8c8bb6cbd3bfa19a094e8b60599745', 'sw/runtime/common/dxa_guarded_batch.cpp': 'af536b1ca71eb65107f470223813b9ef1a85e94195aa535fc1e3a1af91801cc9', 'sw/runtime/common/dxa_le128.cpp': 'd9308edf8e581f9536ec621f8adeefb4a437d37719e906783dd597278ca49f94', 'sw/runtime/include/experimental/dxa_guarded_batch.h': '944efaaf6e1096c24386169463140a7f3eadec2a6c6e259f10c6255d1661753a', 'sw/runtime/include/experimental/dxa_le128.h': 'd6ba3ab7f3b6484175c83a5bc6e2daed15b43eed7e0c64d184f5690a773100c5'}
EVIDENCE={'raw': {'normal': 'de3fe1bb269c7d4ec8f7eba8b8c34ed26b95a00f46edf4edb7dc7c09f9b51f70', 'seed-media': '87e5698857ca77035230ddce67ad5c492908abbf7f1437d4fc305ca4c07fe637', 'read-media': 'e45dbee9d829b8dc9c3893768ed92a733a09db5514b696db23c43c792f373bec', 'bad-span': '3709c8019456fcd673b986eb424b8befb5ade7bd799d236e45a834d10c0a9100', 'fail-second-b': 'f58c77fd954866087e7e5d9eb9470c590f52df3c9f9dd3d8085d0f47451fb487', 'bad-command': 'bb9aaa7901060c4c34db990cfb39908b9ad1f00a95311b7eebf8daf1b12d25a6', 'late-stop': 'e1d3e95cb34d96d0721476dc6b0743784985ae9e4ca4b833276429388d778b8d', 'setup-stop': '76002b3fef2ff2f46fa5e134876252cbde3f6b87b4a4ec5a1d3dffaa7baa1bd4'}, 'board': 'a591ff2ec2f733765b2ea08447d10f796cc85ef07ed3e7224ea9296962dd0d67', 'driver': 'b3fc3980c63c24800d8cace60542c4c298acad4a0e26b2a85a7c43d45532376d', 'header': '6bfbfff903209248ad1d8f969c214bf9a885d61e9fa8cf064eb83b7ed0748e13', 'split': '7d5852a1741555c2d5c8185ae23fd63fc112886e60aca99d6b0cbe8c56af67f7', 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'dependencies': '2babe562df2a3e20d59883ab037dde5eac1ddd885a82e0a984fac16725ff6340', 'unit_terminal': '659f6a34f2f624b5c7623a0a50268847c8af12af7034735fe33514c6da41c5df', 'package_tools': {'/usr/bin/install': 'daa4c9bda9ae0ebc3c778b7778c2634d85674690673facea20f6984b976f4e91'}}

def actual_opens(cmd,obj,model,expected,digest,need):
    rows=(obj/(model+"__verFiles.dat")).read_text().splitlines()
    argv=[shlex.split(row) for row in rows if row.startswith("C ")]
    need(len(argv)==1 and len(argv[0])==2 and shlex.split(argv[0][1])==list(map(str,cmd[1:])),
         "actual elaboration argv differs")
    opened={}
    for row in rows:
        if not row.startswith("S "):continue
        fields=shlex.split(row)
        need(len(fields)==9 and fields[1].isdigit(),"invalid actual frontend role")
        path=Path(fields[-1])
        need(path in expected and path not in opened and path.stat().st_size==int(fields[1]),
             "unbound elaboration file")
        opened[path]=digest(path)
    need(opened==expected and len(opened)==85,"source closure changed")
    return {str(p):h for p,h in opened.items()}

def run(a):
    source,build,out,vr,ver=(Path(getattr(a,k)).resolve(strict=True) for k in
        ("source_root","build_root","out_dir","verilator_root","verilator"))
    if PINNED_SOURCE is None or EVIDENCE is None:
        raise ValueError("unsealed P168 run")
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
    past={n:prior_run[n] for n in ("OPENED","ORDERED","STOCK","PRIOR","SCOPE","TOOLS",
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
    unit_name="tb_p168_transport_axil_writer"
    unit_dir=out/"writer-unit"; unit_dir.mkdir(); unit_obj=unit_dir/"obj"
    rtl=source/past["R"]
    unit_hdl=(rtl/"cp/VX_cp_axil_s_if.sv",source/WRITER,source/UNIT)
    unit_args=(ver,"--binary","--timing","--assert","-Wall","--language","1800-2012","--Mdir",unit_obj,
        "-DASSERTIONS","-DSIMULATION","-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64","-j","1",
        "-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++",
        "-I"+str(build/"hw"),"-I"+str(rtl),"--top-module",unit_name,*unit_hdl)
    unit_log=scope.exec("build-writer-unit",unit_args,unit_dir,maximum=240)
    need(not re.search(rb"(?m)^%(Warning|Error)",unit_log),"diagnostic in strict writer pin fixture")
    unit_elf=unit_obj/("V"+unit_name)
    unit_binary_sha256=digest(unit_elf)
    unit_raw=scope.exec("writer-unit",(unit_elf,),unit_dir,maximum=90)
    unit_pass=[row for row in unit_raw.splitlines() if row.startswith(b"PASS p168_transport_axil_writer ")]
    need(len(unit_pass)==1 and sha256(unit_pass[0]).hexdigest()==EVIDENCE["unit_terminal"],
         "configured isolated writer terminal differs from direct")

    g=out/"generated"; g.mkdir()
    top="tb_p168_guarded_host_transport_top"; model="V"+top
    board=g/(top+".sv"); mounted_driver=g/"tb_p168_guarded_transport.cpp"
    gen=(
        ("derive-parent-board",past["PREV_BOARD"],("--source",source/past["BOARD"],"--package",source/past["PKG"]),g/"p163-board.sv"),
        ("derive-parent-driver",past["PREV_DRIVER"],("--source",source/past["DRIVER"]),g/"p163-driver.cpp"),
        ("derive-intake-board",past["MID_BOARD"],("--source",g/"p163-board.sv"),g/"p164-board.sv"),
        ("derive-intake-driver",past["MID_DRIVER"],("--source",g/"p163-driver.cpp"),g/"p164-driver.cpp"),
        ("derive-stock-board",past["PROJ_BOARD"],("--source",g/"p164-board.sv"),g/"p165-board.sv"),
        ("derive-stock-driver",past["PROJ_DRIVER"],("--source",g/"p164-driver.cpp"),g/"p165-driver.cpp"),
        ("derive-stock-submission",BASE_DRIVER,("--source",g/"p165-driver.cpp"),g/"p167-driver.cpp"),
        ("derive-board",DERIVE_BOARD,("--source",g/"p165-board.sv"),board),
        ("derive-mounted-driver",DERIVE_DRIVER,("--source",g/"p167-driver.cpp"),mounted_driver),
    )
    for step,path,args,dest in gen:
        scope.exec(step,(sys.executable,"-B",source/path,*args,"--out",dest),g)
    stock=past["EVIDENCE"]
    need((digest(g/"p165-board.sv"),digest(g/"p165-driver.cpp"),digest(board),digest(mounted_driver))==
         (stock["board"],stock["driver"],EVIDENCE["board"],EVIDENCE["driver"]),
         "updated proof did not preserve exact stock projections or current board/driver")

    stem={"repository":source,"configured":build,"kit":kit,"generated":g}
    loads={stem[k]/n:h for k,n,h in past["OPENED"] if k!="generated"}
    loads.update({source/n:roles[n] for n in (PKG,WRITER,TRANSPORT)})
    loads[board]=EVIDENCE["board"]
    checked(loads)
    folder=out/"mounted"; folder.mkdir(); obj=folder/"obj"
    frontier=[stem[k]/n for k,n in past["ORDERED"] if k=="repository"]
    frontier.extend((source/PKG,source/WRITER,source/TRANSPORT,board))
    need(len(frontier)==len(set(frontier))==53,"unexpected ordered HDL")
    cmd=[ver,"--cc","--output-split","20000","--Mdir",obj,"--assert","-Wall","-Wno-fatal",
        "--language","1800-2012","-DASSERTIONS","-DSIMULATION","-DNDEBUG","-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64",
        *(f"-I{n}" for n in (build/"hw",rtl,rtl/"mem",rtl/"libs",rtl/"cp")),
        source/"hw/unittest/verilator.vlt.in","--top-module",top,*frontier]
    transcript=scope.exec("translate",cmd,folder,maximum=180)
    warn.check_stock_diagnostics(transcript.decode())
    doc(folder/"actual-opens.json",actual_opens(cmd,obj,model,loads,digest,need))
    need(digest(obj/(model+".h"))==EVIDENCE["header"],"frozen model ABI changed")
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
        need(sha256(members).hexdigest()==EVIDENCE[name],"changed ordered object membership")
        for role in members.decode().splitlines():
            p=(folder/role).resolve(strict=True)
            need(p.parent==obj and p.suffix==".o" and role not in deps,"unbound model object role")
            deps[role]=digest(p.with_suffix(".d"))
    closure=folder/"compiler-dependencies.json";doc(closure,deps)
    need(len(deps)==29 and digest(closure)==EVIDENCE["dependencies"],"changed model compiler closure")
    elf=folder/model
    scope.exec("link",("/usr/bin/g++","driver.o",*libs,archive,runtime,"-pthread","-lpthread","-latomic","-o",elf),folder)
    modes={}
    for name in MODES:
        raw=scope.exec(name,(elf,name),folder,maximum=90)
        h=sha256(raw).hexdigest()
        need(h==EVIDENCE["raw"][name],"configured mounted process differs from direct "+name)
        modes[name]={"stdout_sha256":h,"terminal":raw.decode().strip()}
    custody=shared["archive_phase"](scope,"mounted")
    writer_custody=shared["archive_phase"](scope,"writer-unit")
    import json
    unit_ledger=json.loads((out/"writer-unit.archive-sha256.json").read_text())
    need(unit_ledger.get("obj/"+unit_elf.name)==unit_binary_sha256,
         "verified writer archive did not retain the exact executed ELF")
    need(prior["checkout"](scope,source,roles,"after")==head,"exact source changed after build")
    checked(repo_files|loads|tool_files|support|native_files)
    doc(out/"summary.json",{"outcome":"pass","checkout_head":head,"steps":scope.steps,"modes":modes,
        "ordered_hdl":len(frontier),"actual_opens":len(loads),"actual_compiler_dependencies":len(deps),
        "client_dependencies_sha256":digest(folder/"driver.d"),"binary_sha256":digest(elf),
         "writer_unit_stdout_sha256":sha256(unit_raw).hexdigest(),
        "writer_unit_terminal":unit_pass[0].decode(),"writer_unit_binary_sha256":unit_binary_sha256,
        "writer_unit_custody":writer_custody,"packages":packages,
        "custody":custody,"storage":{"initial_available_bytes":scope.start,
        "minimum_sampled_available_bytes":scope.min_free,"maximum_sampled_artifact_bytes":scope.peak}})
    print(f"P168 configured evidence: {out/'summary.json'}")

if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for n in ("source-root","build-root","out-dir","verilator","verilator-root"): cli.add_argument("--"+n,required=True)
    try:run(cli.parse_args())
    except (ValueError,RuntimeError,OSError) as exc:
        print(f"P168 failed: {exc}",file=sys.stderr)
        raise SystemExit(1)
