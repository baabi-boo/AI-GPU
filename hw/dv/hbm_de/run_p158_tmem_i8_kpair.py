#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the optional stock two-row TMEM/INT8 K16 path and real upper-row UE."""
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
import subprocess
import sys

DV="hw/dv/hbm_de/"
TOP="tb_p158_tmem_i8_kpair_top"
LEAF=Path("hw/rtl/dxa/v2/VX_dxa_v2_tmem_i8_kpair_consumer.sv")
P145=Path(DV+"run_guarded_gzip_tmem_i8_tile.py")
P141=Path("hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py")
PARENT=Path("hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip_tmem_top.sv")
BANK=Path("hw/rtl/tmem/banks/VX_tmem_sram_bank.sv")
BINDER=Path(DV+"derive_p158_stock_tmem_fixture.py")
PERTURB=Path(DV+"derive_p158_upper_row_ue.py")
BOARD=Path(DV+TOP+".sv")
DRIVER=Path(DV+TOP+".cpp")
PINS={
    P145:"d4b2a3f56be3a7a7884e3f93a980ae3166ff8103bfa1d183982182eab57ea2af",
    P141:"af2166e1ae28848c91a26a43e5ddea9bb3d80d8d368a55eabfd162f4f39c8c5f",
    PARENT:"8ce1e289cee5de720094d5e45b51179135bd888e5792ae430f47d9ade60426d2",
    LEAF:"8b5d62bddea3878f41427089492469a3aca1ca09cec3637c31381cc2bff1783e",
    BINDER:"01df0c89f244185ab66b3d85242ce53bec7f3e5cc01535a9b358bd5e945e0c53",
    PERTURB:"135b67b2e60eaad3194145aefd95bc2b00b2f78bd928b93ec013b8c46b0b4ff4",
    BOARD:"88ad9a3a6062948bfb99c0c0fa07183cccff6e494a86b30454bee1fdb3750ffb",
    DRIVER:"fde91cbc8659e32c1ecec10abb84aff8483371a637a9f134b85a8632107735ac",
    Path(DV+"p158_kpair_reference.hpp"):"a5e0ab60f22d42c01373438d926906a2223755f5c61147b4c5afdfa02b7438cc",
    Path(DV+"tb_p158_kpair_fault_owner.sv"):"30b1c2422b75414f260ca6055794534b0622cae5b00070858a43fb05d4e53271",
}
DIRECT={
    "healthy":"e38b5b7f9e2685f32b4fa9fb5e2f19c8065afc5a12387c89a7c02403293f457c",
    "upper-ue":"07422b7b6ea6224ff9f1f8da80d55796184f3a3cf251a4bff2648e9f74d4eef6",
}
BINDER_SHA="ccc1cf3e4c6525a0921ccfa750643d7a84e15658c4de51bdf753f84c194d6325"
PERTURB_SHA="0baba4a8761f4a838f973ab88e0886ff776de3b22aa61f7e918ce812f318c38b"
HEADER_SHA="d1b1d93d44c23fa630170cd889f4fb5699b733c87228c87b88ceb20f73b49a68"
SPLIT_SHA="1381b269f2b6fbb914e833a6dfd105feeb0e9077c6b1334ffd8423e3dbbd46fd"
RUNTIME_SHA="6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def"
AR_SHA="f8fe09d485b40b1d47c534c96f5cbaaa9148e247aa0494c087104421f48ac5eb"
FRAGMENT_SHA="e694b178e0b040bcbe5d8e90a1d717619af90ce2abe2f256c5c384e482fda880"
GRAPH_SHA="5b6e2d1f55d7cc4de46ed186af27ca9761c22cca11484b3bb7c87d67b173b8e6"
SUPPORT=("verilated.cpp","verilated.h","verilated_config.h","verilated_funcs.h","verilated_imp.h",
         "verilated_sym_props.h","verilated_syms.h","verilated_threads.cpp","verilated_threads.h",
         "verilated_trace.h","verilated_types.h","verilatedos.h","verilatedos_c.h")
SUPPORT_SHA="ed4be96788e6ec95e063c65bbfe3ed0ca26f80398913c5c46b9739705454a171"
MAKE_RULES_SHA="cb5f4e411dccaea1123e96fd7994c6879c38c1b3b1fdc1346bb7ef527d8aef0f"
AUX_TOOLS={
    "/usr/bin/ar":AR_SHA,
    "/usr/bin/tar":"38adf50825f773d353d6bda1a7cd70c22f8877823e44821c1d2bd0a52ddc3871",
    "/usr/bin/zstd":"3db77c98f0ff3f06c6216116c57af09f3e668e0655172f9be983ee0737d2d9b0",
}
FRAGMENT="""# Preserve generated split compilation, without a binary precompiled header.
$(VK_OBJS_FAST): private P114_OPT = $(OPT_FAST)
$(VK_OBJS_SLOW): private P114_OPT = $(OPT_SLOW)
$(VK_GLOBAL_OBJS): private P114_OPT = $(OPT_GLOBAL)
$(VK_OBJS_FAST) $(VK_OBJS_SLOW) $(VK_GLOBAL_OBJS): %.o: %.cpp
	$(CXX) $(P114_OPT) $(CXXFLAGS) $(CPPFLAGS) -MF $(@:.o=.d) -MT $@ -c -o $@ $<
"""


def require(cond,why):
    if not cond:
        raise ValueError(why)


def digest_bytes(contents):
    return hashlib.sha256(contents).hexdigest()


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def regular(path):
    require(path==path.resolve(strict=True) and path.is_file(),f"unbound regular file {path}")
    return path


def inventory(source):
    tree=ast.parse((source/P145).read_bytes())
    vals={}
    for node in tree.body:
        if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name):
            n=node.targets[0].id
            if n in {"ORDERED","INPUT_SHA","IMPLICIT"}:
                require(n not in vals,"ambiguous stock manifest")
                vals[n]=ast.literal_eval(node.value)
    require(set(vals)=={"ORDERED","INPUT_SHA","IMPLICIT"},"missing stock manifest")
    subset=tuple(Path(x) for x in vals["ORDERED"]
                 if x.startswith(("hw/rtl/tmem/","hw/rtl/tcu/v2/")) or x=="hw/rtl/libs/VX_dp_ram.sv")
    require(len(subset)==len(set(subset))==62 and BANK in subset,"changed exact stock role set")
    extra={Path(x):vals["INPUT_SHA"][x] for x in vals["IMPLICIT"]}
    return subset,{**{p:vals["INPUT_SHA"][p.as_posix()] for p in subset},**extra}


def checkout(scope,source,roles,suffix):
    git=("/usr/bin/git","--no-optional-locks","-C",source,"-c","core.fsmonitor=false","-c","core.untrackedCache=false")
    assert_state=scope.exec("git-status-"+suffix,(*git,"status","--porcelain=v1","--untracked-files=no"),scope.path)
    require(not assert_state,"checkout tracked state is not clean")
    head=scope.exec("git-head-"+suffix,(*git,"rev-parse","--verify","HEAD^{commit}"),scope.path).decode().strip()
    top=scope.exec("git-root-"+suffix,(*git,"rev-parse","--show-toplevel"),scope.path).decode().strip()
    require(top==str(source) and bool(re.fullmatch(r"[0-9a-f]{40}",head)),"wrong exact checkout root or head")
    rows=scope.exec("git-index-"+suffix,(*git,"ls-files","--stage","--",*sorted(roles)),scope.path).decode().splitlines()
    found={}
    for row in rows:
        m=re.fullmatch(r"100(?:644|755) ([0-9a-f]{40}) 0\t(.+)",row)
        require(m is not None and Path(m[2]) in roles and m[2] not in found,"ambiguous tracked role")
        content=(source/m[2]).read_bytes()
        require(hashlib.sha1(f"blob {len(content)}\0".encode()+content).hexdigest()==m[1],"tracked artifact differs")
        found[m[2]]=m[1]
    require(len(found)==len(roles),"uncommitted RTL or harness role")
    return head


def check_frontend(obj,compile_args,expected):
    rows=(obj/("V"+TOP+"__verFiles.dat")).read_text().splitlines()
    command=[shlex.split(line) for line in rows if line.startswith("C ")]
    require(len(command)==1 and len(command[0])==2 and shlex.split(command[0][1])==list(map(str,compile_args[1:])),
            "actual tool arguments differ")
    ledger={}
    for row in rows:
        if row.startswith("S "):
            fields=shlex.split(row)
            require(len(fields)==9 and fields[1].isdigit(),"invalid enumerated frontend role")
            path=regular(Path(fields[-1]))
            require(path not in ledger and path in expected and path.stat().st_size==int(fields[1]),
                    "unexpected frontend input or input extent")
            ledger[path]=digest(path)
    require(len(ledger)==71 and ledger==expected,"frontend scope changed")
    return {str(p):h for p,h in ledger.items()}


def check_prerequisites(folder,obj,kit,members):
    include=kit/"include"
    support=set()
    normalized={}
    for member in members:
        target=(folder/member).relative_to(obj)
        dep=regular((obj/target).with_suffix(".d"))
        rule,prereqs=dep.read_text().split(":",1)
        require(rule==target.as_posix(),"compiler prerequisite target mismatch")
        normalized[rule]=[]
        for role in shlex.split(prereqs.replace("\\\n"," ")):
            path=Path(role)
            if path.is_absolute():
                mounted=regular(path).relative_to(include).as_posix()
                support.add(mounted)
                normalized[rule].append("kit/"+mounted)
            else:
                require(".." not in path.parts and regular(obj/path).is_relative_to(obj),
                        "unbound generated object input")
                normalized[rule].append("obj/"+path.as_posix())
    raw=json.dumps(normalized,sort_keys=True,separators=(",",":")).encode()
    require(len(normalized)==133 and digest_bytes(raw)==GRAPH_SHA and support==set(SUPPORT),
            "compiler prerequisite graph differs from both measured direct cases")
    (folder/"compiler-prerequisites.json").write_bytes(raw)
    return GRAPH_SHA


def verify_native(scope,source,folder,kit,ver,inputs,expected,mode):
    cpp=source/DRIVER
    out=folder/"obj"
    model="V"+TOP
    rtl=source/"hw/rtl"
    compile_args=[ver,"--cc","--assert","--language","1800-2012","--x-initial","unique","--x-assign","unique",
                  "-Wall","-DASSERTIONS","-DSIMULATION","-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64",
                  *("-I"+str(p) for p in (rtl,rtl/"libs",rtl/"tmem",rtl/"tcu/v2")),
                  source/"hw/unittest/verilator.vlt.in","--Mdir",out,"--top-module",TOP,
                  "--output-split","20000",*inputs]
    raw=scope.exec(mode+"-translate",compile_args,folder,maximum=180)
    require(not re.search(rb"(?im)^\s*%(?:warning|error)",raw),"strict frontend diagnostic")
    ledger=check_frontend(out,compile_args,expected)
    (folder/"actual-opens.json").write_text(json.dumps(ledger,indent=2)+"\n")
    require(digest(out/(model+".h"))==HEADER_SHA,"actual ABI differs from direct native proof")
    inc=kit/"include"
    scope.exec(mode+"-compile-driver",("/usr/bin/g++","-std=c++17","-O0","-Wall","-Wextra","-Werror",
               "-I"+str(out),"-isystem",inc,"-isystem",inc/"vltstd","-c",cpp,"-o","driver.o"),folder,maximum=60)
    fragment=folder/"split-no-pch.mk"
    require(digest_bytes(FRAGMENT.encode())==FRAGMENT_SHA,"changed exact split build recipe")
    fragment.write_text(FRAGMENT)
    scope.exec(mode+"-compile-rtl",("/usr/bin/make","-C",out,"-j1","-f",model+".mk","-f",fragment,
               "VM_DEFAULT_RULES=0","VM_PARALLEL_BUILDS=1","OBJCACHE=","CXX=/usr/bin/g++","LINK=/usr/bin/g++",
               "AR=/usr/bin/ar --thin","OPT_FAST=-O0","OPT_SLOW=-O0",model+"__ALL.a","libverilated.a"),folder,maximum=900)
    require(not any(p.suffix in (".gch",".pch") or p.name.endswith("__ALL.cpp") for p in out.iterdir()),
            "unexpected PCH/unity model")
    archive=out/(model+"__ALL.a")
    runtime=out/"libverilated.a"
    member_roles=[]
    for item,h,c,n in ((archive,SPLIT_SHA,131,"split-members"),(runtime,RUNTIME_SHA,2,"runtime-members")):
        with item.open("rb") as f:
            require(f.read(8)==b"!<thin>\n","unexpected archive type")
        items=scope.exec(mode+"-"+n,("/usr/bin/ar","t",item.relative_to(folder)),folder)
        rows=items.decode().splitlines()
        require(digest_bytes(items)==h and len(rows)==len(set(rows))==c,"actual split member order or count changed")
        require(all((folder/row).is_file() and (folder/Path(row).with_suffix(".d")).is_file() for row in rows),
                "missing produced object or dependency file")
        member_roles.extend(rows)
    prereq_sha=check_prerequisites(folder,out,kit,member_roles)
    exe=folder/model
    scope.exec(mode+"-link",("/usr/bin/g++","driver.o",archive,runtime,"-pthread","-lpthread","-latomic","-o",exe),folder)
    with exe.open("rb") as f:
        require(f.read(4)==b"\x7fELF" and os.access(exe,os.X_OK),"missing fresh executable ELF")
    argv=(exe,"upper-ue") if mode=="upper-ue" else (exe,)
    run=scope.exec(mode+"-simulate",argv,folder,maximum=90)
    require(digest_bytes(run)==DIRECT[mode],"fresh native measured outcome differs from direct")
    require(all(digest(Path(p))==h for p,h in ledger.items()),"scoped source drift through native run")
    return {"result":run.decode().strip(),"ordered_hdl":len(inputs),"actual_opens":len(ledger),
            "binary_sha256":digest(exe),"split_archive_sha256":digest(archive),"runtime_archive_sha256":digest(runtime),
            "opened_ledger_sha256":digest(folder/"actual-opens.json"),"compiler_prerequisites_sha256":prereq_sha,
            "raw_sha256":DIRECT[mode]}


def run(a):
    source,build,out=(Path(p).resolve(strict=True) for p in (a.source_root,a.build_root,a.out_dir))
    kit=Path(a.verilator_root).resolve(strict=True)
    ver=regular(Path(a.verilator).resolve(strict=True))
    require(not build.is_relative_to(source) and out.is_relative_to(build) and out!=build and not any(out.iterdir()),
            "fresh out-of-tree configuration and output required")
    conf=(build/"config.mk").read_text()
    require(re.search(r"^PROFILE\s*[:+?]?=\s*aigpu-b2-tile\s*$",conf,re.M) and
            re.search(r"^XLEN\s*[:+?]?=\s*64\s*$",conf,re.M),"requires configured RV64 aigpu-b2-tile")
    require(digest(regular(source/P141))==PINS[P141] and digest(regular(source/P145))==PINS[P145],
            "frozen stock gate policy drift")
    helpers=runpy.run_path(str(source/P141))
    order,stock_pins=inventory(source)
    roles={**stock_pins,**PINS}
    self=Path(__file__).resolve()
    roles[self.relative_to(source)]=digest(self)
    require(all(digest(regular(source/role))==h for role,h in roles.items()),"tracked input drift")
    toolroot=kit.parents[1]
    toolpins={toolroot/k:h for k,h in helpers["TOOL_FILES"].items()}
    native={Path(p):h for p,h in (helpers["NATIVE_EXECUTABLES"]|AUX_TOOLS).items()}
    headers={kit/"include"/name:digest(regular(kit/"include"/name)) for name in SUPPORT}
    support_lines="".join(f"{h}  {p.name}\n" for p,h in headers.items()).encode()
    require(digest_bytes(support_lines)==SUPPORT_SHA,"compiler runtime support changed")
    rules=regular(kit/"include/verilated.mk")
    require(kit==toolroot/"share/verilator" and ver==toolroot/"bin/verilator" and
            digest(rules)==MAKE_RULES_SHA and all(digest(regular(p))==h for p,h in toolpins.items())
            and all(digest(p)==h for p,h in native.items()),"native tool or rule drift")
    tmp=out/"tmp"
    tmp.mkdir()
    env={k:os.environ[k] for k in ("PATH","HOME") if k in os.environ}
    env.update(CCACHE_DISABLE="1",LC_ALL="C",PYTHONDONTWRITEBYTECODE="1",VERILATOR_ROOT=str(kit),TMPDIR=str(tmp))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    scope=helpers["ScopedRun"](out,env)
    head=checkout(scope,source,roles,"before")
    raw=scope.exec("verilator-version",(ver,"--version"),out)
    require(bool(re.match(rb"Verilator 5\.050(?:\s|$)",raw)),"unexpected Verilator version")
    derived=out/"generated";derived.mkdir()
    binder=derived/"stock-tmem/p158_stock_tmem_fixture.sv"
    ue=derived/"upper-ue"/BANK.name
    scope.exec("derive-stock-tmem",(sys.executable,"-B",source/BINDER,"--source",source/PARENT,"--out-dir",binder.parent),out)
    scope.exec("derive-upper-ue",(sys.executable,"-B",source/PERTURB,"--source",source/BANK,"--out-dir",ue.parent),out)
    require(digest(regular(binder))==BINDER_SHA and digest(regular(ue))==PERTURB_SHA,"wrong exact generated fixture")
    base={source/k:v for k,v in stock_pins.items()}|{source/LEAF:PINS[LEAF],binder:BINDER_SHA,source/BOARD:PINS[BOARD]}
    loaded=(ver.with_name("verilator_bin"),kit/"include/verilated_std.sv",kit/"include/verilated_std_waiver.vlt")
    base.update({p:toolpins[p] for p in loaded})
    results={}
    for mode in ("healthy","upper-ue"):
        folder=out/mode;folder.mkdir()
        selected=tuple((ue if mode=="upper-ue" and p==BANK else source/p) for p in order)+(source/LEAF,binder,source/BOARD)
        expected=dict(base)
        if mode=="upper-ue":
            del expected[source/BANK]
            expected[ue]=PERTURB_SHA
        results[mode]=verify_native(scope,source,folder,kit,ver,selected,expected,mode)
        results[mode]["custody"]=helpers["archive_phase"](scope,mode)
    require(checkout(scope,source,roles,"after")==head and
            all(digest(source/role)==h for role,h in roles.items()) and
            all(digest(p)==h for p,h in (toolpins|native|headers|{rules:MAKE_RULES_SHA}).items()),
            "checkout/tool drift through both modes")
    receipt={"outcome":"pass","checkout_head":head,"cases":results,"steps":scope.steps,
             "storage":{"initial_available_bytes":scope.start,"minimum_sampled_available_bytes":scope.min_free,
                        "maximum_sampled_artifact_bytes":scope.peak}}
    (out/"summary.json").write_text(json.dumps(receipt,indent=2)+"\n")
    print(f"P158 configured evidence: {out/'summary.json'}")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for n in ("source-root","build-root","out-dir","verilator","verilator-root"):
        p.add_argument("--"+n,required=True)
    run(p.parse_args())
