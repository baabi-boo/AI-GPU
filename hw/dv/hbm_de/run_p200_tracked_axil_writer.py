#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the tracked scoped AXI-Lite writer and its original fixed transport."""
import argparse
from hashlib import file_digest,sha256
import json
import os
from pathlib import Path
import re
import resource
import runpy
import shlex
import shutil
import sys

DV=Path("hw/dv/hbm_de")
R=Path("hw/rtl")
PRIOR=DV/"run_p158_tmem_i8_kpair.py"
STOCK=DV/"run_dxa_v2_guarded_descriptor_service.py"
SCOPE=Path("hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py")
TOOLS=DV/"test_dxa_v2_cta_lmem_bridge.py"
BOARD=DV/"tb_dxa_v2_guarded_descriptor_service_top.sv"
DRIVER=DV/"tb_dxa_v2_guarded_descriptor_service.cpp"
PREV_BOARD=DV/"derive_p163_descriptor_queue_board.py"
PREV_DRIVER=DV/"derive_p163_descriptor_queue_driver.py"
MID_BOARD=DV/"derive_p164_descriptor_host_ingress_board.py"
MID_DRIVER=DV/"derive_p164_descriptor_host_ingress_driver.py"
PROJ_BOARD=DV/"derive_p165_banked_descriptor_queue_board.py"
PROJ_DRIVER=DV/"derive_p165_banked_descriptor_queue_driver.py"
PKG=R/"dxa/v2/VX_dxa_v2_b2_descriptor_queue_pkg.sv"
TOP="tb_p165_banked_descriptor_queue_top"
MODEL="V"+TOP

def need(ok,detail):
    if not ok: raise ValueError(detail)

def digest(p):
    need(p.resolve(strict=True)==p and p.is_file(),f"unbound regular role {p}")
    with p.open("rb") as f: return file_digest(f,"sha256").hexdigest()

def checked(paths):
    for p,h in paths.items(): need(digest(p)==h,f"changed role {p}")

def doc(p,data):
    with p.open("x") as f: json.dump(data,f,sort_keys=True,indent=2)

def roles_for(command, obj, found):
    rows=(obj/(MODEL+"__verFiles.dat")).read_text().splitlines()
    argv=[shlex.split(x) for x in rows if x.startswith("C ")]
    need(len(argv)==1 and len(argv[0])==2 and shlex.split(argv[0][1])==list(map(str,command[1:])),
         "unexpected actual Verilator command")
    opened={}
    for line in rows:
        if not line.startswith("S "): continue
        fields=shlex.split(line)
        need(len(fields)==9 and fields[1].isdigit(),"invalid actual frontend role")
        p=Path(fields[-1])
        need(p in found and p not in opened and p.stat().st_size==int(fields[1]),"unlisted role or wrong extent")
        opened[p]=digest(p)
    need(opened==found and len(opened)==95,"source closure changed")
    return {str(p):h for p,h in opened.items()}

def run(a):
    source,build,out,vr,ver=(Path(getattr(a,k)).resolve(strict=True) for k in
        ("source_root","build_root","out_dir","verilator_root","verilator"))
    need(not build.is_relative_to(source) and out.is_relative_to(build) and out!=build and not any(out.iterdir()),
         "requires new configured out-of-tree evidence directory")
    config=(build/"config.mk").read_text()
    need(re.search(r"^PROFILE\s*[:+?]?=\s*aigpu-b2-tile\s*$",config,re.M)
         and re.search(r"^XLEN\s*[:+?]?=\s*64\s*$",config,re.M),"not exact B2 RV64 profile")
    manifest=DV/"p200_tracked_axil_writer_manifest.json"
    need(digest(source/manifest)=="4cd9cd7ce556880a2d568afa8a83dbe01ac909a3eaa6062e9c5ea890fe7fa4c8","exact P200 source manifest changed")
    data=json.loads((source/manifest).read_text())
    evidence=data["evidence"]
    roles={Path(n):h for n,h in data["pinned_source"].items()}
    roles[manifest]=digest(source/manifest)
    script=Path(__file__).resolve().relative_to(source); roles[script]=digest(source/script)
    repo_files={source/n:h for n,h in roles.items()}
    checked(repo_files)
    legacy=runpy.run_path(str(source/STOCK))
    prior=runpy.run_path(str(source/PRIOR))
    shared=runpy.run_path(str(source/SCOPE))
    warning=legacy["stock_checker"](source/TOOLS,roles[TOOLS])
    kit=vr.parents[1]
    need(vr==kit/"share/verilator" and ver==kit/"bin/verilator","not the exact pinned tool root")
    tool_files={kit/n:h for n,h in shared["TOOL_FILES"].items()}
    support={vr/"include"/n:digest(vr/"include"/n) for n in prior["SUPPORT"]}
    support[vr/"include/verilated.mk"]=prior["MAKE_RULES_SHA"]
    need(sha256("".join(f"{h}  {p.name}\n" for p,h in support.items() if p.name!="verilated.mk").encode()).hexdigest()==prior["SUPPORT_SHA"],
         "compact runtime headers changed")
    native_files={Path(n):h for n,h in (shared["NATIVE_EXECUTABLES"]|prior["AUX_TOOLS"]).items()}
    checked(tool_files|support)
    checked({p.resolve(strict=True):h for p,h in native_files.items()})
    temp=out/"tmp"; temp.mkdir()
    env={k:os.environ[k] for k in ("PATH","HOME") if k in os.environ}
    env.update(LC_ALL="C",CCACHE_DISABLE="1",PYTHONDONTWRITEBYTECODE="1",VERILATOR_ROOT=str(vr),TMPDIR=str(temp))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    scope=shared["ScopedRun"](out,env)
    head=prior["checkout"](scope,source,roles,"before")
    need(re.match(rb"Verilator 5\.050(?:\s|$)",scope.exec("version",(ver,"--version"),out)),"wrong translator version")
    generated=out/"generated"; generated.mkdir()
    board=generated/(TOP+".sv")
    legacy_driver=generated/"p165-driver.cpp"
    prior_driver=generated/"p186-driver.cpp"
    prior_post_driver=generated/"p187-driver.cpp"
    prior_host_driver=generated/"p188-driver.cpp"
    prior_ledger_driver=generated/"p189-driver.cpp"
    prior_repeat_driver=generated/"p190-driver.cpp"
    prior_third_driver=generated/"p191-driver.cpp"
    prior_typed_driver=generated/"p192-driver.cpp"
    prior_allocator_driver=generated/"p193-driver.cpp"
    prior_fourth_driver=generated/"p194-driver.cpp"
    prior_scoped_post_driver=generated/"p195-driver.cpp"
    prior_client_driver=generated/"p196-driver.cpp"
    prior_fifth_driver=generated/"p197-driver.cpp"
    driver=generated/(TOP+".cpp")
    prev_board=generated/"p163-board.sv"; prev_driver=generated/"p163-driver.cpp"
    scope.exec("derive-parent-board",(sys.executable,"-B",source/PREV_BOARD,"--source",source/BOARD,
                            "--package",source/PKG,"--out",prev_board),generated)
    scope.exec("derive-parent-driver",(sys.executable,"-B",source/PREV_DRIVER,"--source",source/DRIVER,
                            "--out",prev_driver),generated)
    mid_board=generated/"p164-board.sv"; mid_driver=generated/"p164-driver.cpp"
    scope.exec("derive-intake-board",(sys.executable,"-B",source/MID_BOARD,"--source",prev_board,"--out",mid_board),generated)
    scope.exec("derive-intake-driver",(sys.executable,"-B",source/MID_DRIVER,"--source",prev_driver,"--out",mid_driver),generated)
    scope.exec("derive-board",(sys.executable,"-B",source/PROJ_BOARD,"--source",mid_board,"--out",board),generated)
    scope.exec("derive-driver",(sys.executable,"-B",source/PROJ_DRIVER,"--source",mid_driver,"--out",legacy_driver),generated)
    need((digest(board),digest(legacy_driver))==(evidence["legacy_board"],evidence["legacy_driver"]),
         "exact unmodified P165 inputs changed")
    projected=out/"projected"
    scope.exec("project-warm-board",(sys.executable,"-I","-S","-B",source/DV/"project_p186_metadata_warm.py",
              "--source-root",source,"--p165-board",board,"--out",projected),generated)
    scope.exec("project-warm-driver",(sys.executable,"-I","-S","-B",source/DV/"project_p186_metadata_driver.py",
              "--source",legacy_driver,"--out",prior_driver),generated)
    need(digest(prior_driver)==evidence["prior_driver"],"changed exact P186 driver")
    posted=out/"posted"; posted.mkdir()
    chooser=source/DV/"project_p200_scoped_writer_board.py"
    warm_projector=source/DV/"project_p187_warm_post.py"
    scope.exec("project-post-board-only",(sys.executable,"-I","-S","-B",chooser,"--role","warm-board",
              "--warm-projector",warm_projector,"--source",projected/(TOP+".sv"),"--out",posted/(TOP+".sv")),generated)
    scope.exec("project-post-driver",(sys.executable,"-I","-S","-B",source/DV/"project_p187_warm_post_driver.py",
              "--source",prior_driver,"--out",prior_post_driver),generated)
    need(digest(prior_post_driver)==evidence["prior_post_driver"],"changed exact P187 driver")
    scope.exec("project-warm-host",(sys.executable,"-I","-S","-B",source/DV/"project_p188_warm_host_driver.py",
              "--source",prior_post_driver,"--out",prior_host_driver),generated)
    need(digest(prior_host_driver)==evidence["prior_host_driver"],"changed exact P188 mounted host driver")
    ledger=out/"ledger"; ledger.mkdir()
    scope.exec("project-ledger-board",(sys.executable,"-I","-S","-B",
       source/DV/"project_p189_generation_ledger_board.py","--source",posted/(TOP+".sv"),
       "--out",ledger/(TOP+".sv")),generated)
    scope.exec("project-ledger-driver",(sys.executable,"-I","-S","-B",
       source/DV/"project_p189_generation_ledger_driver.py","--source",prior_host_driver,
       "--out",prior_ledger_driver),generated)
    need(digest(prior_ledger_driver)==evidence["prior_ledger_driver"],"changed exact P189 ledger driver")
    repeated=out/"repeat"; repeated.mkdir()
    scope.exec("project-repeat-lifecycle",(sys.executable,"-I","-S","-B",
       source/DV/"project_p190_lifecycle.py","--controller",
       source/R/"dxa/v2/VX_dxa_v2_b2_metadata_rollover_ctl.sv","--seed",
       projected/R/"dxa/v2/VX_dxa_v2_b2_descriptor_media_seed_owner.sv","--out",repeated),generated)
    scope.exec("project-repeat-board",(sys.executable,"-I","-S","-B",
       source/DV/"project_p190_repeat_board.py","--bank",projected/R/"dxa/v2/VX_dxa_v2_b2_banked_descriptor_queue.sv",
       "--board",ledger/(TOP+".sv"),"--out",repeated),generated)
    scope.exec("project-repeat-driver",(sys.executable,"-I","-S","-B",
       source/DV/"project_p190_repeat_driver.py","--source",prior_ledger_driver,"--out",prior_repeat_driver),generated)
    need(digest(prior_repeat_driver)==evidence["prior_repeat_driver"],"changed exact P190 repeat driver")
    third=out/"third"; third.mkdir()
    writer="VX_dxa_v2_b2_transport_axil_writer.sv"
    scope.exec("project-third-board",(sys.executable,"-I","-S","-B",
       source/DV/"project_p191_third_post_board.py","--source",repeated/(TOP+".sv"),
       "--out",third/(TOP+".sv")),generated)
    scope.exec("project-third-driver",(sys.executable,"-I","-S","-B",
       source/DV/"project_p191_third_post_driver.py","--source",prior_repeat_driver,"--out",prior_third_driver),generated)
    need(digest(prior_third_driver)==evidence["prior_third_driver"],"changed exact P191 third POST driver")
    scope.exec("project-typed-third-driver",(sys.executable,"-I","-S","-B",
       source/DV/"project_p192_typed_third_driver.py","--source",prior_third_driver,
       "--out",prior_typed_driver),generated)
    need(digest(prior_typed_driver)==evidence["prior_typed_driver"],"changed exact inherited P192 driver")
    allocator=out/"allocator"; allocator.mkdir()
    scope.exec("project-allocator-board",(sys.executable,"-I","-S","-B",
       source/DV/"project_p193_allocator_board.py","--source",third/(TOP+".sv"),
       "--out",allocator/(TOP+".sv")),generated)
    scope.exec("project-allocator-driver",(sys.executable,"-I","-S","-B",
       source/DV/"project_p193_allocator_driver.py","--source",prior_typed_driver,
       "--out",prior_allocator_driver),generated)
    need(digest(prior_allocator_driver)==evidence["prior_allocator_driver"],"changed exact P193 prospective allocator driver")
    lifecycle=out/"lifecycle";lifecycle.mkdir()
    window=out/"window";window.mkdir()
    scope.exec("project-reusable-lifecycle",(sys.executable,"-I","-S","-B",
        source/DV/"project_p194_reusable_lifecycle.py","--controller",repeated/"VX_dxa_v2_b2_metadata_rollover_ctl.sv",
        "--seed",repeated/"VX_dxa_v2_b2_descriptor_media_seed_owner.sv","--out",lifecycle),generated)
    scope.exec("project-fourth-window",(sys.executable,"-I","-S","-B",
        source/DV/"project_p194_generation_board.py","--bank",repeated/"VX_dxa_v2_b2_banked_descriptor_queue.sv",
        "--board",allocator/(TOP+".sv"),"--out",window),generated)
    scope.exec("project-fourth-driver",(sys.executable,"-I","-S","-B",
        source/DV/"project_p194_generation_driver.py","--source",prior_allocator_driver,"--out",prior_fourth_driver),generated)
    need(digest(prior_fourth_driver)==evidence["prior_fourth_driver"],"changed exact P194 reused lifecycle driver")
    scopedpost=out/"scopedpost";scopedpost.mkdir()
    scope.exec("project-scoped-post-board",(sys.executable,"-I","-S","-B",
        source/DV/"project_p195_scoped_post_board.py","--source",window/(TOP+".sv"),
        "--out",scopedpost/(TOP+".sv")),generated)
    scope.exec("project-scoped-post-driver",(sys.executable,"-I","-S","-B",
        source/DV/"project_p195_scoped_post_driver.py","--source",prior_fourth_driver,
        "--out",prior_scoped_post_driver),generated)
    need(digest(prior_scoped_post_driver)==evidence["prior_scoped_post_driver"],"changed exact P195 scoped POST driver")
    client=out/"client";client.mkdir()
    scope.exec("project-scoped-client-board",(sys.executable,"-I","-S","-B",
        source/DV/"project_p196_scoped_client_board.py","--source",scopedpost/(TOP+".sv"),
        "--out",client/(TOP+".sv")),generated)
    scope.exec("project-scoped-client-driver",(sys.executable,"-I","-S","-B",
        source/DV/"project_p196_scoped_client_driver.py","--source",prior_scoped_post_driver,
        "--out",prior_client_driver),generated)
    need(digest(prior_client_driver)==evidence["prior_client_driver"],"changed exact P196 scoped client driver")
    fifth=out/"fifth";fifth.mkdir()
    scope.exec("project-fifth-board",(sys.executable,"-I","-S","-B",
        source/DV/"project_p197_fifth_generation_board.py","--source",client/(TOP+".sv"),
        "--out",fifth/(TOP+".sv")),generated)
    scope.exec("project-fifth-driver",(sys.executable,"-I","-S","-B",
        source/DV/"project_p197_fifth_generation_driver.py","--source",prior_client_driver,
        "--out",prior_fifth_driver),generated)
    need(digest(prior_fifth_driver)==evidence["prior_fifth_driver"],"changed exact P197 fifth generation driver")
    rearmed=out/"rearmed";rearmed.mkdir()
    scope.exec("project-rearmed-board",(sys.executable,"-I","-S","-B",
        source/DV/"project_p198_rearmed_post_board.py","--source",fifth/(TOP+".sv"),
        "--out",rearmed/(TOP+".sv")),generated)
    scope.exec("project-rearmed-driver",(sys.executable,"-I","-S","-B",
        source/DV/"project_p198_rearmed_post_driver.py","--source",prior_fifth_driver,
        "--out",driver),generated)
    need(digest(driver)==evidence["driver"],"changed exact P198 same-owner rearm driver")
    selected=out/"selected"; selected.mkdir()
    scope.exec("choose-tracked-writer",(sys.executable,"-I","-S","-B",chooser,"--source",rearmed/(TOP+".sv"),
        "--out",selected/(TOP+".sv")),generated)
    stem={"selected":selected,"repository":source,"configured":build,"kit":kit,"projected":projected,"posted":posted,"ledger":ledger,"repeat":repeated,"third":third,"allocator":allocator,"lifecycle":lifecycle,"window":window,"scopedpost":scopedpost,"client":client,"fifth":fifth,"rearmed":rearmed}
    loads={stem[k]/n:h for k,n,h in data["opened"]}
    checked(loads)
    rtl=source/R
    folder=out/"mounted"; folder.mkdir(); obj=folder/"obj"
    frontier=[stem[k]/n for k,n in data["ordered"]]
    need(len(frontier)==len(set(frontier))==63,"unbound ordered HDL")
    owner_names=("VX_dxa_v2_b2_scoped_post_owner","VX_dxa_v2_b2_warm_post_owner")
    product_owners=tuple(source/R/"dxa/v2"/(n+".sv") for n in owner_names)
    for path in product_owners:
        need([p for p in frontier if p.name==path.name]==[path]
             and [p for p in loads if p.name==path.name]==[path],"POST owner is not a single tracked role")
    scoped_writer=source/R/"dxa/v2/VX_dxa_v2_b2_scoped_transport_axil_writer.sv"
    legacy_writer=source/R/"dxa/v2"/writer
    need([p for p in frontier if p.name==scoped_writer.name]==[scoped_writer]
         and [p for p in loads if p.name==scoped_writer.name]==[scoped_writer]
         and all(p.name!=writer for p in (*frontier,*loads)),"mounted writer did not bind one tracked implementation")
    cmd=[ver,"--cc","--output-split","20000","--Mdir",obj,"--assert","-Wall","-Wno-fatal",
        "--language","1800-2012","-DASSERTIONS","-DSIMULATION","-DNDEBUG","-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64",
        *(f"-I{n}" for n in (build/"hw",rtl,rtl/"mem",rtl/"libs",rtl/"cp")),
        source/"hw/unittest/verilator.vlt.in","--top-module",TOP,*frontier]
    transcript=scope.exec("translate",cmd,folder,maximum=180)
    # Stock P34 authorized exactly these five full diagnostic blocks; a new
    # warning in any new role or any alteration in a legacy block still fails.
    warning.check_stock_diagnostics(transcript.decode())
    doc(folder/"actual-opens.json",roles_for(cmd,obj,loads))
    need(digest(obj/(MODEL+".h"))==evidence["header"],"actual generated ABI changed")
    host_include=source/"sw/runtime/include/experimental"
    host_dir=source/"sw/runtime/common"
    host_objects=[]
    for name in ("dxa_le128","dxa_guarded_batch","dxa_transport_client","dxa_warm_client",
                 "dxa_third_post_client","dxa_scoped_post_client"):
        o=folder/(name+".o")
        scope.exec("compile-"+name,("/usr/bin/g++","-std=c++17","-O0","-Wall","-Wextra","-Wconversion",
                   "-Wsign-conversion","-Werror","-pedantic-errors","-I"+str(host_include),
                   "-c",host_dir/(name+".cpp"),"-o",o),folder,maximum=90)
        need(o.read_bytes().startswith(b"\x7fELF"),"not a genuine host object")
        host_objects.append(o)
    host_units={}
    for label,flags in (("strict",()),("ubsan",("-fsanitize=undefined","-fno-sanitize-recover=undefined"))):
        exe=folder/("host-"+label)
        host_names=("dxa_le128","dxa_guarded_batch","dxa_transport_client","dxa_warm_client")
        sources=tuple(host_dir/(n+".cpp") for n in host_names)
        scope.exec("compile-unit-"+label,("/usr/bin/g++","-std=c++17","-O2","-Wall","-Wextra",
                   "-Wconversion","-Wsign-conversion","-Werror","-pedantic-errors",*flags,
                   "-I"+str(host_include),source/DV/"test_dxa_warm_client.cpp",*sources,"-o",exe),folder,maximum=180)
        raw=scope.exec("unit-"+label,(exe,),folder)
        need(sha256(raw).hexdigest()==evidence["host_unit"],"host typed fixture changed")
        host_units[label]={"elf_sha256":digest(exe),"stdout_sha256":sha256(raw).hexdigest(),
                           "terminal":raw.decode().strip()}
    third_host_units={}
    for label,flags in (("strict",()),("ubsan",("-fsanitize=undefined","-fno-sanitize-recover=undefined"))):
        exe=folder/("third-host-"+label)
        names=("dxa_le128","dxa_guarded_batch","dxa_transport_client","dxa_warm_client","dxa_third_post_client")
        sources=tuple(host_dir/(n+".cpp") for n in names)
        scope.exec("compile-third-unit-"+label,("/usr/bin/g++","-std=c++17","-O2","-Wall","-Wextra",
                   "-Wconversion","-Wsign-conversion","-Werror","-pedantic-errors",*flags,
                   "-I"+str(host_include),source/DV/"test_dxa_third_post_client.cpp",*sources,"-o",exe),
                   folder,maximum=180)
        raw=scope.exec("third-unit-"+label,(exe,),folder)
        need(sha256(raw).hexdigest()==evidence["third_host_unit"],"typed third host fixture changed")
        third_host_units[label]={"elf_sha256":digest(exe),"stdout_sha256":sha256(raw).hexdigest(),
                                 "terminal":raw.decode().strip()}
    scoped_host_units={}
    for label,flags in (("strict",()),("ubsan",("-fsanitize=undefined","-fno-sanitize-recover=undefined"))):
        exe=folder/("scoped-host-"+label)
        names=("dxa_scoped_post_client",)
        sources=tuple(host_dir/(n+".cpp") for n in names)
        scope.exec("compile-scoped-unit-"+label,("/usr/bin/g++","-std=c++17","-O2","-Wall","-Wextra",
                   "-Wconversion","-Wsign-conversion","-Wshadow","-Werror","-pedantic-errors",*flags,
                   "-I"+str(host_include),source/DV/"test_dxa_scoped_post_client.cpp",*sources,"-o",exe),
                   folder,maximum=180)
        raw=scope.exec("scoped-unit-"+label,(exe,),folder)
        need(sha256(raw).hexdigest()==evidence["scoped_host_unit"],"scoped client unit evidence changed")
        scoped_host_units[label]={"elf_sha256":digest(exe),"stdout_sha256":sha256(raw).hexdigest(),
                                  "terminal":raw.decode().strip()}
    inc=vr/"include"
    scope.exec("compile-driver",("/usr/bin/g++","-std=c++17","-O0","-Wall","-Wextra","-Werror","-pedantic",
               "-I"+str(obj),"-I"+str(host_include),"-isystem",inc,"-isystem",inc/"vltstd","-c",driver,"-o","driver.o"),folder,maximum=90)
    fragment=folder/"split-no-pch.mk"; fragment.write_text(prior["FRAGMENT"])
    need(digest(fragment)==prior["FRAGMENT_SHA"],"bad split recipe")
    archive=obj/(MODEL+"__ALL.a"); runtime=obj/"libverilated.a"
    scope.exec("compile-rtl",("/usr/bin/make","-C",obj,"-j1","-f",MODEL+".mk","-f",fragment,
        "VM_DEFAULT_RULES=0","VM_PARALLEL_BUILDS=1","OBJCACHE=","CXX=/usr/bin/g++","LINK=/usr/bin/g++",
        "AR=/usr/bin/ar --thin","OPT_FAST=-O0","OPT_SLOW=-O0",archive.name,runtime.name),folder,maximum=900)
    need(not any(p.name.endswith((".gch",".pch","__ALL.cpp")) for p in obj.iterdir()),"unexpected unity/PCH")
    dependencies={}
    for name,art in (("split",archive),("runtime",runtime)):
        with art.open("rb") as f: need(f.read(8)==b"!<thin>\n","unexpected archive form")
        rows=scope.exec(name+"-members",("/usr/bin/ar","t",art.relative_to(folder)),folder)
        need(sha256(rows).hexdigest()==evidence[name],"changed actual ordered object membership")
        for x in rows.decode().splitlines():
            p=(folder/x).resolve(strict=True)
            need(p.parent==obj and p.suffix==".o" and x not in dependencies,"unbound object role")
            dependencies[x]=sha256(p.with_suffix(".d").read_bytes().replace(os.fsencode(kit),b"@kit@")).hexdigest()
    doc(folder/"compiler-dependencies.json",dependencies)
    need(digest(folder/"compiler-dependencies.json")==evidence["dependencies"],"changed actual compiler closure")
    elf=folder/MODEL
    scope.exec("link",("/usr/bin/g++","driver.o",*host_objects,archive,runtime,"-pthread","-lpthread","-latomic","-o",elf),folder)
    with elf.open("rb") as f: need(f.read(4)==b"\x7fELF" and os.access(elf,os.X_OK),"no genuine configured ELF")
    modes={}
    for name in ('fifth-post-ok', 'fifth-post-host-error', 'fifth-ok', 'fifth-media', 'fifth-read-denied', 'fifth-prior-b-error', 'fourth-post-ok', 'fourth-post-host-error', 'fourth-ok', 'fourth-media', 'fourth-read-denied', 'third-ok', 'third-host-error', 'repeat-media', 'repeat-read-denied', 'warm-media', 'warm-cmp-error', 'lost-retire-control'):
        cmd=(elf,name)
        raw=scope.exec(name,cmd,folder,maximum=90)
        h=sha256(raw).hexdigest()
        need(h==evidence["raw"][name],"fresh outcome differs from direct result")
        modes[name]={"stdout_sha256":h,"terminal":raw.decode().strip()}
    custody=shared["archive_phase"](scope,"mounted")
    unit_top="tb_p198_scoped_post_rearm_check"
    leaf=source/R/"dxa/v2/VX_dxa_v2_b2_scoped_post_rearm_check.sv"
    fixture=source/DV/(unit_top+".sv")
    iv=Path(a.iverilog).resolve(strict=True)
    oss=iv.parent.parent
    tool_roles={oss/k:h for k,h in evidence["iverilog_files"].items()}
    need(iv==oss/"bin/iverilog","Icarus launcher must belong to the pinned suite")
    checked(tool_roles)
    first=out/"isolated-verilator";first.mkdir()
    scope.exec("compile-rearm-check-native",(ver,"--binary","--timing","--assert","-Wall","--output-split","0",
       "-j","1","-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++","--Mdir",first/"obj",
       "--top-module",unit_top,leaf,fixture),first,maximum=180)
    exe=first/"obj"/("V"+unit_top)
    first_raw=scope.exec("rearm-check-native",(exe,),first)
    test_outputs={"verilator":{"executable_sha256":digest(exe),"archive":shared["archive_phase"](scope,"isolated-verilator")}}
    second=out/"isolated-icarus";second.mkdir();(second/"obj").mkdir()
    bytecode=second/"obj/tags.vvp"
    built=scope.exec("compile-rearm-check-four-state",(iv,"-g2012","-Wall","-DP198_TRUE_FOUR_STATE","-s",unit_top,
       "-o",bytecode,leaf,fixture),second,maximum=90)
    need(not built,"unexpected Icarus compile diagnostics")
    second_raw=scope.exec("rearm-check-four-state",(oss/"bin/vvp",bytecode),second)
    test_outputs["icarus"]={"executable_sha256":digest(bytecode),"archive":shared["archive_phase"](scope,"isolated-icarus")}
    for label,raw in (("verilator",first_raw),("icarus",second_raw)):
        marker=raw.decode().splitlines()[0]
        need(marker==evidence["unit_markers"][label],"changed asserted rearm-check semantic result")
        test_outputs[label].update(marker=marker,stdout_sha256=sha256(raw).hexdigest())
    miter=out/"legacy-miter"; miter.mkdir()
    original_path=miter/"original.sv"
    fixed="909498b951ccf3e65ab4c0a209ecca891fa8f5ad"
    git=("/usr/bin/git","--no-optional-locks","-C",source)
    scope.exec("legacy-gold-ancestry",(*git,"merge-base","--is-ancestor",fixed,head),miter)
    original=scope.exec("legacy-gold-read",(*git,"show",fixed+":"+str(product_owners[1].relative_to(source))),miter)
    need(sha256(original).hexdigest()==evidence["legacy_golden"]["original"],"historical fixed owner changed")
    original_path.write_bytes(original)
    legacy_out=miter/"historical"; legacy_out.mkdir()
    old_writer_rev="3ddcd43274ed290abf8ee5622b67651d0b3432c9"
    scope.exec("legacy-writer-gold-ancestry",(*git,"merge-base","--is-ancestor",old_writer_rev,head),miter)
    original_writer=legacy_out/"cold.sv"
    original_writer.write_bytes(scope.exec("legacy-writer-gold-read",(*git,"show",
        old_writer_rev+":"+str(legacy_writer.relative_to(source))),miter))
    warm=miter/writer
    scope.exec("legacy-writer-gold-warm-only",(sys.executable,"-I","-S","-B",chooser,"--role","historical-writer",
        "--warm-projector",warm_projector,"--source",original_writer,"--out",warm),miter)
    scope.exec("legacy-reference-third-only",(sys.executable,"-I","-S","-B",
        source/DV/"project_p191_post_owners.py","--owner",original_path,"--writer",warm,"--out",legacy_out),miter)
    third_gold=(legacy_out/original_path.name).read_bytes()
    need(sha256(third_gold).hexdigest()==evidence["legacy_golden"]["third"]
         and digest(legacy_out/writer)=="4bac29bc9fd83285ab17354bb69538296c84ba134b19b23fddf25d7fe945e610",
         "historical third inputs changed")
    refs=[]
    ident=owner_names[1].encode()
    for label,raw in (("default",original),("third",third_gold)):
        mod=owner_names[1]+"_ref_"+label
        marker=b"module "+ident+b" "
        need(raw.count(marker)==1,"historical owner module was ambiguous")
        ref=miter/(mod+".sv"); ref.write_bytes(raw.replace(marker,b"module "+mod.encode()+b" ",1))
        refs.append(ref)
    test_top="tb_p199_scoped_post_owner_legacy_miter"
    scope.exec("compile-legacy-owner-miter",(ver,"--binary","--timing","--assert","-DASSERTIONS","-Wall",
        "--output-split","0","-j","1","-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++",
        "--Mdir",miter/"obj","--top-module",test_top,leaf,*product_owners,*refs,source/DV/(test_top+".sv")),
        miter,maximum=180)
    miter_elf=miter/"obj"/("V"+test_top)
    miter_raw=scope.exec("legacy-owner-miter",(miter_elf,),miter)
    miter_marker=miter_raw.decode().splitlines()[0]
    need(miter_marker==evidence["legacy_miter_marker"],"legacy fixed owner equivalent samples changed")
    fixture=source/DV/(test_top+".sv")
    four=miter/"legacy.vvp"
    flags=(iv,"-g2012","-Wall","-DP199_TRUE_FOUR_STATE","-s",test_top)
    built=scope.exec("compile-legacy-miter-four",(*flags,"-o",four,leaf,*product_owners,*refs,fixture),miter)
    need(not built,"unexpected four-state miter diagnostics")
    four_raw=scope.exec("legacy-miter-four",(oss/"bin/vvp",four),miter)
    four_marker=four_raw.decode().splitlines()[0]
    need(four_marker==evidence["legacy_miter_four_marker"],"changed true four-state owner differential")
    inverse=miter/"inverse"; inverse.mkdir()
    old=product_owners[1].read_bytes()
    from_epoch=b".writer_result_epoch(booked_epoch_q)"
    to_epoch=b".writer_result_epoch(page_epoch)"
    need(old.count(from_epoch)==1 and to_epoch not in old,"inverse edit not uniquely bound")
    altered=inverse/product_owners[1].name; altered.write_bytes(old.replace(from_epoch,to_epoch,1))
    bytecode=inverse/"legacy.vvp"
    built=scope.exec("compile-legacy-epoch-inverse",(*flags,"-o",bytecode,leaf,product_owners[0],
        altered,*refs,fixture),miter)
    need(not built,"unexpected inverse miter diagnostics")
    inverse_raw=scope.exec("legacy-epoch-inverse",(oss/"bin/vvp",bytecode),miter,expected=1)
    need(evidence["legacy_inverse_fragment"].encode() in inverse_raw and b"Time: 85" in inverse_raw,
         "inverse did not fail specifically at owed old-page result readiness")
    miter_result={"marker":miter_marker,"stdout_sha256":sha256(miter_raw).hexdigest(),
                  "four_marker":four_marker,"four_stdout_sha256":sha256(four_raw).hexdigest(),
                  "four_bytecode_sha256":digest(four),"inverse_stdout_sha256":sha256(inverse_raw).hexdigest(),
                  "inverse_bytecode_sha256":digest(bytecode),
                  "elf_sha256":digest(miter_elf),"archive":shared["archive_phase"](scope,"legacy-miter")}
    writer_scope=out/"writer-units"; writer_scope.mkdir(); writer_objects=writer_scope/"obj"; writer_objects.mkdir()
    iface=rtl/"cp/VX_cp_axil_s_if.sv"
    word_plan=source/R/"dxa/v2/VX_dxa_v2_b2_qualified_tail_word_plan.sv"
    unit_flags=(ver,"--binary","--timing","--assert","-Wall","--language","1800-2012",
        "-DASSERTIONS","-DSIMULATION","-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64","-j","1",
        "-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++",
        *(f"-I{p}" for p in (build/"hw",rtl,rtl/"libs",rtl/"cp")))
    writer_units={}
    for top,marker in evidence["writer_unit_markers"].items():
        u=writer_scope/top; u.mkdir()
        unit_obj=writer_objects/top
        scope.exec("compile-"+top,(*unit_flags,"--Mdir",unit_obj,"--top-module",top,
            iface,word_plan,scoped_writer,legacy_writer,source/DV/(top+".sv")),u,maximum=180)
        unit_model=unit_obj/("V"+top)
        checks=scope.exec(top,(unit_model,),u)
        need(checks.decode().splitlines()[0]==marker,"unexpected actual writer unit")
        writer_units[top]={"marker":marker,"elf_sha256":digest(unit_model),"stdout_sha256":sha256(checks).hexdigest()}
    inv=writer_scope/"inverse"; inv.mkdir()
    good=scoped_writer.read_bytes()
    captured=b"assign result_scope_epoch = result_pair ? scope_epoch_q : '0;"
    retagged=b"assign result_scope_epoch = result_pair ? req_scope_epoch : '0;"
    need(good.count(captured)==1 and retagged not in good,"writer inverse edit not uniquely bound")
    bad=inv/scoped_writer.name; bad.write_bytes(good.replace(captured,retagged,1))
    top="tb_p200_scoped_axil_writer"
    inverse_obj=writer_objects/"inverse"
    scope.exec("compile-writer-retag-inverse",(*unit_flags,"--Mdir",inverse_obj,"--top-module",top,
        iface,word_plan,bad,source/DV/(top+".sv")),inv,maximum=180)
    trial=scope.exec("writer-retag-inverse",(inverse_obj/("V"+top),),inv,expected=1)
    need(b"[182] %Fatal:" in trial and evidence["writer_inverse_fragment"].encode() in trial
        and b"P200_SCOPED_AXIL_WRITER_PASS" not in trial,"inverse did not fail held typed receipt lineage")
    writer_units["inverse"]={"stdout_sha256":sha256(trial).hexdigest(),"source_sha256":digest(bad)}
    writer_archive=shared["archive_phase"](scope,"writer-units")
    cold=out/"cold-standalone"; cold.mkdir()
    cold_build=build/"sim/dxa_guarded"
    state=cold/"obj"; cold_exe=cold_build/"dxa-guarded-sim"
    need(not state.exists() and not cold_exe.exists(),"cold standalone must be freshly built")
    p170=runpy.run_path(str(source/DV/"run_p170_standalone_guarded_sim.py"))
    cold_tools={Path(n).resolve(strict=True):h for n,h in p170["EVIDENCE"]["extra_native"].items()}
    checked(cold_tools)
    scope.exec("compile-cold-standalone",("/usr/bin/make","--no-print-directory","-C",cold_build,
        "DXA_GUARDED_WIDE=0",f"STATE={state}",f"W16_VERILATOR={ver}",
        "CXX=/usr/bin/g++","AR=/usr/bin/ar","all"),cold,maximum=240)
    need(re.match(rb"Verilator 5\.050(?:\s|$)",(state/"version.log").read_bytes()),"cold translator version changed")
    warning.check_stock_diagnostics((state/"translate.log").read_text())
    cold_spec=source/"sim/common/dxa_guarded/rtl_sources.list"
    cold_frontier=[source/n for n in data["cold_order"]]
    need(cold_spec.read_text().splitlines()==data["cold_order"]
         and len(cold_frontier)==len(set(cold_frontier))==55,"changed cold source list")
    cold_loads={stem[k]/n:h for k,n,h in data["cold_opened"]}
    cold_obj=state/"obj"
    cold_model="VVX_dxa_guarded_sim_top"
    record=cold_obj/(cold_model+"__verFiles.dat")
    rows=record.read_text().splitlines()
    commands=[shlex.split(row) for row in rows if row.startswith("C ")]
    expected=["--cc","--output-split","20000","--Mdir",str(cold_obj),"--language","1800-2012",
        "--assert","-Wall","-Wno-fatal","-DASSERTIONS","-DSIMULATION","-DNDEBUG","-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64",
        *("-I"+str(p) for p in (build/"hw",rtl,rtl/"mem",rtl/"libs",rtl/"cp")),
        str(source/"hw/unittest/verilator.vlt.in"),"--top-module","VX_dxa_guarded_sim_top",*map(str,cold_frontier)]
    need(len(commands)==1 and len(commands[0])==2 and shlex.split(commands[0][1])==expected,
         "actual cold standalone command did not match the tracked order")
    cold_actual={}
    for row in rows:
        if not row.startswith("S "): continue
        fields=shlex.split(row); need(len(fields)==9 and fields[1].isdigit(),"invalid cold actual open")
        f=Path(fields[-1])
        need(f in cold_loads and f not in cold_actual and f.stat().st_size==int(fields[1]),"unbound cold role")
        cold_actual[f]=digest(f)
    need(cold_actual==cold_loads and len(cold_actual)==87,"cold frontend closure changed")
    need(all(f in cold_frontier and f in cold_actual for f in (word_plan,scoped_writer,legacy_writer)),
         "actual cold standalone did not open all tracked writer roles")
    doc(cold/"actual-opens.json",{str(f):h for f,h in cold_actual.items()})
    result=cold/"cli"
    cli_result=scope.exec("cold-standalone-cli",(sys.executable,"-I","-S","-B",source/DV/"test_dxa_guarded_sim_cli.py",
        "--simulator",cold_exe,"--out",result),cold,maximum=180)
    need(cli_result==b"PASS p170_standalone_guarded_sim checks=275 runs=7\n","cold real file-fed behavior changed")
    cli_files={f.name:digest(f) for f in result.iterdir()}
    p184=runpy.run_path(str(source/DV/"run_p184_standalone_modeled_ecc.py"))
    need(cli_files==p184["EVIDENCE"]["cli_files"],"cold actual file inputs or run outputs differ from ECC-era baseline")
    shutil.copyfile(cold_exe,cold/cold_exe.name)
    cold_result={"ordered_hdl":len(cold_frontier),"actual_opens":len(cold_actual),"elf_sha256":digest(cold_exe),
        "cli_marker":cli_result.decode().strip(),"cli_files":cli_files,"archive":shared["archive_phase"](scope,"cold-standalone")}
    checked(cold_tools|cold_loads)
    checked(tool_roles)
    need(prior["checkout"](scope,source,roles,"after")==head,"exact source changed after build")
    checked(repo_files|loads|tool_files|support)
    checked({p.resolve(strict=True):h for p,h in native_files.items()})
    doc(out/"summary.json",{"outcome":"pass","checkout_head":head,"steps":scope.steps,"modes":modes,
         "ordered_hdl":len(frontier),"actual_opens":len(loads),"actual_compiler_dependencies":len(dependencies),
         "binary_sha256":digest(elf),"host_objects":{p.name:digest(p) for p in host_objects},"host_units":host_units,"third_host_units":third_host_units,"scoped_host_units":scoped_host_units,"rearm_units":test_outputs,"legacy_miter":miter_result,"writer_units":writer_units,"writer_archive":writer_archive,
         "cold_standalone":cold_result,"custody":custody,"storage":{"initial_available_bytes":scope.start,
         "minimum_sampled_available_bytes":scope.min_free,"maximum_sampled_artifact_bytes":scope.peak}})
    print(f"P200 configured evidence: {out/'summary.json'}")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for n in ("source-root","build-root","out-dir","verilator","verilator-root","iverilog"): p.add_argument("--"+n,required=True)
    try: run(p.parse_args())
    except (ValueError,OSError,RuntimeError) as e:
        print(f"P200 failed: {e}",file=sys.stderr)
        raise SystemExit(1)
