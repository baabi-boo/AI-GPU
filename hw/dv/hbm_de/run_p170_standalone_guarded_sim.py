#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind actual P170 standalone build, file-fed runs, and helper receipts."""
import argparse
from hashlib import file_digest,sha256
import json
from pathlib import Path
import os
import re
import resource
import runpy
import shlex
import shutil
import sys

DV=Path("hw/dv/hbm_de")
SIM=Path("sim/common/dxa_guarded")
RT=Path("sw/runtime")
OLD=DV/"run_p165_banked_descriptor_queue.py"
UNIT=DV/"test_dxa_guarded_sim_media.cpp"
PINS={'Makefile.in': 'cc4baa8c791e96fdb3188631fc7c61bc81cefdf10f8f5d4271518c21f143ecd9', 'hw/dv/hbm_de/run_p165_banked_descriptor_queue.py': 'ee894bc11647234370f106e3cf6fdfe15ed47cfc9dc8d6fb8dd53781c8a65f5a', 'hw/dv/hbm_de/test_dxa_guarded_sim_cli.py': '7f0aa7c1d18467fbdd8c5e0d3c288213a3b62a5e538f02a70ddbd9ca94dbb601', 'hw/dv/hbm_de/test_dxa_guarded_sim_media.cpp': '29d8971ab534602bfee9e88b7097f18ad7867f0ddd2a6bab4239c29e7714c508', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_guarded_host_transport.sv': '34ddf77fe3e3f2ac81e09b4d44222329e8398e429807c1eabc734ff7a68170b4', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_guarded_transport_pkg.sv': '39890d2989378e5169f71a84b5f7bee308c45a44344df4520423e8379ead1407', 'hw/rtl/dxa/v2/VX_dxa_v2_b2_transport_axil_writer.sv': 'a7f581cfb51ca7e4717b001fdf77d2f96484f3ca24d85fa9cf209811739a1ceb', 'sim/Makefile': '642cb74b3bded56042f3004cf2ddc4fabd568e27baa9c3c8d9e08a955c73d0e8', 'sim/common/dxa_guarded/VX_dxa_guarded_sim_top.sv': '22692f27bb32409931cfada660c8c5844045a48d3a8cb88c404560710db733c3', 'sim/common/dxa_guarded/dxa_guarded_completion_store.cpp': 'd4a84e502120816144b5460f23679b48dfda6ac3781fbd194ad9fab2eb1e1262', 'sim/common/dxa_guarded/dxa_guarded_completion_store.h': 'f0835c0e5dc5ef207ecec6349a4be6a16a35d0ba6298f58de0c658f2487c1c18', 'sim/common/dxa_guarded/dxa_guarded_sim_main.cpp': '0e47e3ee70fdf3c17cfdfe545690ecd8f2e3c53f28bc347538bebba68822bd73', 'sim/common/dxa_guarded/dxa_guarded_sim_runner.cpp': '780b78d11ee3c6c43e0d837d016d8ba41e583ea51dc527d60ff7b664c0a11e43', 'sim/common/dxa_guarded/dxa_guarded_sim_runner.h': 'c4b1277c661e02ac06063d33113625dac3f55ba0713a3ad49f14d4bc12642f9d', 'sim/common/dxa_guarded/dxa_hbm_phy_media.cpp': 'ff5f4a7895fa97b10cd3ee739fea292867811ec55e181a4774e6091bdf499d5b', 'sim/common/dxa_guarded/dxa_hbm_phy_media.h': '9f16d57c74b10ea1aee76e764ec772549597bcb36ad34e49abb579765068b220', 'sim/common/dxa_guarded/rtl_sources.list': '3f559a095c3c5bc34e4cdb0907c74e453e5797fcff4eb45c8331a48a621da484', 'sim/common/dxa_guarded/split_no_pch.mk': '928adb4948b96b9c6f4b61d5a9e539993cde3a441611b1ea7c215af4fe028fac', 'sim/dxa_guarded/Makefile': 'b0c9a83ac0f6322cecbb8709401790431160c1a5a0c880b958193560b8a188a6', 'sw/runtime/Makefile': 'ceb0bb48e16a702cb74919d8dde993cccc6736325a9d6a041efceaab5ec8479d', 'sw/runtime/common/dxa_guarded_batch.cpp': 'af536b1ca71eb65107f470223813b9ef1a85e94195aa535fc1e3a1af91801cc9', 'sw/runtime/common/dxa_le128.cpp': 'd9308edf8e581f9536ec621f8adeefb4a437d37719e906783dd597278ca49f94', 'sw/runtime/common/dxa_transport_client.cpp': '3b13d2b52edada91098020ee1a6cd1b90ae0146e10c3733ba2d08e58995915b1', 'sw/runtime/include/experimental/dxa_guarded_batch.h': '944efaaf6e1096c24386169463140a7f3eadec2a6c6e259f10c6255d1661753a', 'sw/runtime/include/experimental/dxa_le128.h': 'd6ba3ab7f3b6484175c83a5bc6e2daed15b43eed7e0c64d184f5690a773100c5', 'sw/runtime/include/experimental/dxa_transport_client.h': '1e4ac5b1b9a25632d73b343955c43ab986080c864db9a8512804a154a4c5ef4f'}
EVIDENCE={'cli_files': {'help.stderr': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855', 'help.stdout': '5352fab8bfc0bc09f2a789bb6d451109b25aa378508d7f70e8c65e2285019593', 'oversize-payload.stderr': '667c3c750d24a99d0c78e3ff85c9f3a78f7a3570dbc12f7bfb94667f8ff8ad28', 'oversize-payload.stdout': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855', 'short-payload.stderr': '7c524339841056393698c228e2f2eac675c9b2c29d4ff67e8d5803d0bea59359', 'short-payload.stdout': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855', 'too-long.payload': 'e743d6195ff2f42282e101f9471874e8df79dc05a69ca20abf22015d48d28c6c', 'short.payload': '462d751439d622d54d6b695be2c0ed0a63b713c064a243c7a43b752174d3bd67', 'malformed-le128.stderr': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855', 'malformed-le128.stdout': 'e36096beaaee682ef2b03544fdd3dc9d955bfc768b247893b05df6bc401b4978', 'malformed.le128': 'fc47d756ee2cc570c43b79ede56c4c879fda36ba0f5ff946d8e1922aa9b1dae0', 'good-wire-bad-span.stderr': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855', 'good-wire-bad-span.stdout': 'a49a1cea073965faf3d9b12fad1653db2d49284b8fcb1d2a9c80856b7cbddb4f', 'sample-1.stderr': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855', 'sample-1.stdout': 'd4a6eb001386468458a2aacf3ac547995891c13d44c68a03d6f8db20b0ee0a9c', 'b1.payload': '589ec36e80da7ce3c23e44d4396baf8608c2cae97fa4cff71adb720a0f63bea5', 'a1.payload': '930b11855fac7decbec118deab5ca4298e831fb6df9149c734418459c8ac1b7b', 'sample-0.stderr': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855', 'sample-0.stdout': '9f1b28427e5dff51e4ab801a8cfc37efffcc6c43d5238eb018644cdec2a6dde9', 'b0.payload': 'e64d1c1f11df4d0849988085c788d4ff56f7a18e506ea83242731e2f653513c5', 'a0.payload': '6f2e6f3f58784ea6a45a873594023ea5a6ea16851485d2561c8452ab518bc65d', 'valid-bad-span.le128': '13a7c0b0340ca6ed8e0c605f536519a931aa46b8781a465d8ba9fa157066a8db', 'b.le128': '1cdb2009b86ae2130c817e15de0eba198c128e8904d815b6741398e9a238b04e', 'a.le128': '13a7c0b0340ca6ed8e0c605f536519a931aa46b8781a465d8ba9fa157066a8db'}, 'header': 'b045364494a5e7f4f6c9eb1c1e0db76c757f78d31f171da4f64b335028b82f1d', 'split': '2aa63ed9bbef7a34e88da2ce4252eccb20e0c215e66f6ff4ac93e371f1c0c2f3', 'runtime': '6a314dce780bb6e8686981ae5a0c597c3cca685f9c4296cd040c52ab262c1def', 'deps': 'ba8a9c937781bd3f7a508eff95cfeafdb3bca8ba0d4c5ac4c2887ad162859b19', 'unit': '421492c6ebe5fac3d2a5ca4e2106a63ba16b42b306bad5cfaf8cf66bc4285122', 'extra_native': {'/usr/bin/install': 'daa4c9bda9ae0ebc3c778b7778c2634d85674690673facea20f6984b976f4e91', '/usr/bin/xargs': '5f8c5f3f051d73fbeeae248e1d3e819e5feeb1b0265b903385193a2b183ab370', '/usr/bin/realpath': '43708156c6862ae153685c621c4b9c601ae3f77fefa737cf2f47f3a0f5afaf24', '/usr/bin/grep': 'bd6686bf7a650a9717fd7e73fdb07dc63b70547a1da41bce093c56df937a66eb', '/usr/bin/mv': '7db4661c6397fe5fd5ba6837692aa5adb7dce1efc656369d7b08dfd6ece525a0', '/usr/bin/cat': '8a5c20c3400a4058a487cd806111cc5138ef4d0fbc6714ff67c9432e38c2705a', '/usr/bin/touch': 'b6936efadcd64198cb2f62578bdc4dad5699fd5af8129b7606367c98767a3c4d', '/usr/bin/find': '91b75e72c495e68dd6aab198c2fd6c458fd51a2dc361045ee31f8e657417de26', '/usr/bin/mkdir': 'bd3d9b36a1cc1c63b8dca7967003f4e5b0bb8556c87cbb7c1916aa358bf3f053', '/usr/bin/mktemp': '61f09af83b1ccbd744d424ba5ad19b2af4edb5ad67c367cc092f58422b7bbb7c'}}
MODEL="VVX_dxa_guarded_sim_top"
PACKS=("dxa-transport-client","dxa-guarded-batch","dxa-le128")
OBJ_NAMES=("dxa_guarded_sim_runner","dxa_guarded_sim_main","dxa_hbm_phy_media","dxa_guarded_completion_store")

def need(ok,message):
    if not ok: raise ValueError(message)

def h(f):
    need(f.resolve(strict=True)==f and f.is_file(),f"unbound regular role {f}")
    with f.open("rb") as fd:return file_digest(fd,"sha256").hexdigest()

def doc(f,value):
    with f.open("x") as fd:json.dump(value,fd,sort_keys=True,indent=2)

def checked(pins):
    for p,digest in pins.items():need(h(p)==digest,f"changed role {p}")

def run(a,*,pins=PINS,evidence=EVIDENCE,extension=None):
    src,build,out,ver=(Path(getattr(a,k)).resolve(strict=True) for k in ("source_root","build_root","out_dir","verilator"))
    need(pins is not None and evidence is not None,"unsealed P170 receipt")
    need(not build.is_relative_to(src) and out.is_relative_to(build) and out!=build and not any(out.iterdir()),
         "requires a fresh configured evidence directory")
    need(h(src/OLD)==pins[OLD.as_posix()],"unbound inherited runner")
    stock=runpy.run_path(str(src/OLD))
    roles={Path(n):v for n,v in (stock["PINNED_SOURCE"]|pins).items()}
    helper=Path(__file__).resolve()
    roles.setdefault(helper.relative_to(src),h(helper))
    if extension is not None:
        wrapper=extension["runner"]
        roles[wrapper.relative_to(src)]=h(wrapper)
    bound={src/p:v for p,v in roles.items()}
    checked(bound)
    prior=runpy.run_path(str(src/stock["PRIOR"]))
    shared=runpy.run_path(str(src/stock["SCOPE"]))
    cfg=(build/"config.mk").read_text()
    need(re.search(r"^PROFILE\s*[:+?]?=\s*aigpu-b2-tile\s*$",cfg,re.M) and
         re.search(r"^XLEN\s*[:+?]?=\s*64\s*$",cfg,re.M),"requires exact RV64 B2 profile")
    kit=ver.parents[1]; vr=kit/"share/verilator"; inc=vr/"include"
    need(ver==kit/"bin/verilator","wrong bound toolkit")
    kit_pins={kit/n:v for n,v in shared["TOOL_FILES"].items()}
    support={inc/n:h(inc/n) for n in prior["SUPPORT"]}
    need(sha256("".join(f"{v}  {p.name}\n" for p,v in support.items()).encode()).hexdigest()==prior["SUPPORT_SHA"],
         "unexpected inherited compiler support")
    support[inc/"verilated.mk"]=prior["MAKE_RULES_SHA"]
    native={Path(n).resolve(strict=True):v for n,v in
        (shared["NATIVE_EXECUTABLES"]|prior["AUX_TOOLS"]|evidence["extra_native"]).items()}
    checked(kit_pins|support|native)

    app=build/"sim/dxa_guarded"; state=app/".dxa-guarded-sim"; model_dir=state/"obj"
    image=state/"runtime-image"; elf=app/"dxa-guarded-sim"
    need(h(app/"Makefile")==roles[Path("sim/dxa_guarded/Makefile")],"unbound configured simulator makefile")
    need(h(build/RT/"Makefile")==roles[RT/"Makefile"],"unbound configured runtime makefile")
    wide_spec=extension.get("wide_model") if extension is not None else None
    wstate=app/".dxa-guarded-sim-wide"; welf=app/"dxa-guarded-sim-wide"
    need(not any(p.exists() or p.is_symlink() for p in
                (state,elf,wstate,welf,*(build/RT/("libvortex-"+n+".a") for n in PACKS))),"non-fresh optional build")
    tmp=out/"tmp"; tmp.mkdir()
    env={"PATH":"/usr/bin:/bin","HOME":os.environ["HOME"]} if "HOME" in os.environ else {"PATH":"/usr/bin:/bin"}
    env.update(LC_ALL="C",CCACHE_DISABLE="1",PYTHONDONTWRITEBYTECODE="1",TMPDIR=str(tmp),VERILATOR_ROOT=str(vr))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))

    class NamedScope(shared["ScopedRun"]):
        def sample(self,deadline):
            super().sample(deadline)
            work=sum(p.stat().st_size for p in app.rglob("*") if p.is_file())
            need(work<192<<20,"standalone app artifact limit")
            self.app_peak=max(getattr(self,"app_peak",0),work)
    scope=NamedScope(out,env)
    head=prior["checkout"](scope,src,roles,"before")
    target="wave16-dxa-guarded-sim-test" if extension is None else extension["target"]
    jobs="-j8" if wide_spec is not None else "-j1"
    log=scope.exec("cli-entry",("/usr/bin/make","-C",build,jobs,target,
        "W16_VERILATOR="+str(ver),"CXX=/usr/bin/g++","AR=/usr/bin/ar"),out,maximum=480)
    if wide_spec is not None:
        need(log.count(b"-j1 wave16-dxa-guarded-sim-wide wave16-dxa-payload-image-sim-test ")==1,
             "wide/default host archive builds must be serialized")
    def cli_evidence(marker,artifact,expected,area=app):
        need(log.splitlines().count(marker)==1,"missing exact public CLI verification "+target)
        destinations=re.findall(rb"^"+re.escape(artifact)+rb": (.*)$",log,re.M)
        need(len(destinations)==1,"ambiguous CLI evidence path")
        cases=Path(os.fsdecode(destinations[0]))
        need(cases.resolve(strict=True)==cases and cases.is_relative_to(area) and cases.name=="results",
             "unbound CLI directory")
        roles={p.name:h(p) for p in cases.iterdir()}
        need(roles==expected,"fresh file inputs or actual CLI receipts differ")
        return cases,roles
    cases,test_inputs=cli_evidence(b"PASS p170_standalone_guarded_sim checks=275 runs=7",
        b"P170 command-line artifacts",evidence["cli_files"])
    size_cases=size_inputs=None
    if extension is not None:
        size_cases,size_inputs=cli_evidence(extension["marker"],extension["artifact"],extension["cli_files"])
        need(size_cases!=cases,"distinct CLI test directories required")
    snappy_cases=snappy_inputs=None
    if extension is not None and "snappy" in extension:
        probe=extension["snappy"]
        snappy_cases,snappy_inputs=cli_evidence(probe["marker"],probe["artifact"],probe["files"])
        need(snappy_cases not in {cases,size_cases},"aliased simulator CLI suites")
    tool_cases={}
    if extension is not None and "tool_tests" in extension:
        runtime=build/RT
        for group,spec in extension["tool_tests"].items():
            area=runtime/spec["area"]
            # The test creates an exclusive mktemp directory. Require both
            # the prescribed parent prefix and exact independently measured bytes.
            parent_candidates=[p for p in runtime.iterdir() if p.name.startswith(area.name+".")]
            need(len(parent_candidates)==1,"ambiguous descriptor-tool test directory")
            tool_cases[group]=cli_evidence(spec["marker"],spec["artifact"],spec["files"],parent_candidates[0])
        need(len({c[0] for c in tool_cases.values()})==len(tool_cases),"aliased descriptor-tool CLI results")
    need(re.match(rb"Verilator 5\.050(?:\s|$)",(state/"version.log").read_bytes()),"wrong actual translator")
    legacy=runpy.run_path(str(src/stock["STOCK"]))
    warn=legacy["stock_checker"](src/stock["TOOLS"],roles[stock["TOOLS"]])
    need(len(warn.check_stock_diagnostics((state/"translate.log").read_text()))==5,
         "diagnostic set differs")
    frontier=[src/n for n in (src/SIM/"rtl_sources.list").read_text().splitlines()]
    inherited=[src/n for k,n in stock["ORDERED"] if k=="repository"]
    need(frontier[:49]==inherited and len(frontier)==len(set(frontier))==53,"unexpected explicit HDL order")
    roots={"repository":src,"configured":build,"kit":kit}
    opened={roots[k]/n:v for k,n,v in stock["OPENED"] if k!="generated"}
    opened.update({p:roles[p.relative_to(src)] for p in frontier[49:]})
    if wide_spec is not None:
        # P181 owns exactly these previously-pinned endpoints. Historical
        # replay uses the older checkout and still requires its old bytes.
        for name in ("descriptor_host_ingress","guarded_descriptor_queue",
                     "host_descriptor_queue","banked_descriptor_queue"):
            role=Path("hw/rtl/dxa/v2")/("VX_dxa_v2_b2_"+name+".sv")
            need(src/role in opened and role in roles,"unknown stock profile endpoint")
            opened[src/role]=roles[role]
    records=(model_dir/(MODEL+"__verFiles.dat")).read_text().splitlines()
    commands=[shlex.split(row) for row in records if row.startswith("C ")]
    need(len(commands)==1 and len(commands[0])==2,"ambiguous actual command")
    argv=shlex.split(commands[0][1])
    model_flags=["--cc","--output-split","20000","--Mdir",str(model_dir),"--language","1800-2012",
                 "--assert","-Wall","-Wno-fatal","-DASSERTIONS","-DSIMULATION","-DNDEBUG",
                 "-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64",
                 *("-I"+str(p) for p in (build/"hw",src/"hw/rtl",src/"hw/rtl/mem",src/"hw/rtl/libs",src/"hw/rtl/cp")),
                 str(src/"hw/unittest/verilator.vlt.in"),"--top-module","VX_dxa_guarded_sim_top",*map(str,frontier)]
    need(argv==model_flags,"measured standalone options differ")
    actual={}
    for line in records:
        if not line.startswith("S "):continue
        f=shlex.split(line); need(len(f)==9 and f[1].isdigit(),"bad actual open row")
        p=Path(f[-1]);need(p in opened and p not in actual and p.stat().st_size==int(f[1]),"unbound standalone open")
        actual[p]=h(p)
    need(actual==opened and len(actual)==85,"wrong actual frontend closure")
    need(h(model_dir/(MODEL+".h"))==evidence["header"],"generated stock shim ABI drift")
    need(not any(p.name.endswith((".gch",".pch","__ALL.cpp")) for p in model_dir.iterdir()),"unexpected unity/PCH")

    package={}
    archives=[]
    for name in PACKS:
        source_header=RT/"include/experimental"/(name.replace("-","_")+".h")
        hdr=image/"include"/source_header.name
        libname="libvortex-"+name+".a"
        lib=image/"lib"/libname
        member=name.replace("-","_")+".o"
        archive_src=build/RT/libname
        obj=build/RT/("."+name)/member
        need(scope.exec(name+"-members",("/usr/bin/ar","t",lib),out)==(member+"\n").encode(),"extra archive member")
        need(scope.exec(name+"-object",("/usr/bin/ar","p",lib,member),out)==obj.read_bytes(),"archive object mismatch")
        need(h(lib)==h(archive_src) and h(hdr)==roles[source_header],"installed package drift")
        package[name]={"archive_sha256":h(lib),"header_sha256":h(hdr),"object_sha256":h(obj)}
        archives.append(str(lib))
    cmdline=[shlex.split(row.decode()) for row in log.replace(b"\\\n",b" ").splitlines()
             if b"-o \"dxa-guarded-sim.tmp\"" in row and b"-latomic" in row]
    expected=["/usr/bin/g++",*(str(state/(n+".o")) for n in OBJ_NAMES),*archives,
              str(model_dir/(MODEL+"__ALL.a")),str(model_dir/"libverilated.a"),
              "-pthread","-lpthread","-latomic","-o","dxa-guarded-sim.tmp"]
    need(cmdline==[expected],"actual link did not consume exact installed archives and simulator objects")
    tool_details={}
    if tool_cases:
        runtime=build/RT
        tool=runtime/"dxa-le128"
        tool_state=runtime/".dxa-le128-tool"
        parts=("dxa_le128_tool_main","dxa_le128_tool")
        tool_args=[shlex.split(row.decode()) for row in log.splitlines()
                   if (str(tool)+".tmp").encode() in row and row.startswith(b"/usr/bin/g++ ")]
        codec=(runtime/"libvortex-dxa-le128.a")
        need(tool_args==[["/usr/bin/g++",*(str(tool_state/(n+".o")) for n in parts),
                         str(codec),"-o",str(tool)+".tmp"]],
             "descriptor tool did not link exactly the host codec and its two objects")
        need(h(codec)==package["dxa-le128"]["archive_sha256"],"descriptor tool codec differs from installed simulator codec")
        header_base=src/RT/"include/experimental"
        tool_src=src/RT/"tools/dxa_le128"
        tool_deps={}
        for n in parts:
            dep=tool_state/(n+".d")
            primary=dep.read_text().replace(chr(92)+chr(10)," ").splitlines()[0].split()
            # GCC -MP adds empty rules after the real compile dependency row.
            target=str(tool_state/(n+".o"))+":"
            need(primary[0]==target and primary[1]==str(tool_src/(n+".cpp")),"wrong descriptor tool compilation")
            found=set(primary[2:])
            want={str(tool_src/"dxa_le128_tool.h")}
            if n=="dxa_le128_tool":want.add(str(header_base/"dxa_le128.h"))
            need(found==want,"unexpected descriptor tool C++ dependency scope "+n)
            tool_deps[n]=h(dep)
        unit_spec=extension["tool_unit"]
        unit_src=src/unit_spec["source"]
        need(unit_src.relative_to(src) in roles,"unbound descriptor-tool source unit")
        cli_unit=out/"descriptor-tool-unit"
        scope.exec("descriptor-tool-unit-link",("/usr/bin/g++","-std=c++17","-O2","-Wall","-Wextra",
            "-Wconversion","-Wsign-conversion","-Werror","-pedantic-errors",
            "-I"+str(tool_src),"-I"+str(header_base),unit_src,tool_state/"dxa_le128_tool.o",
            codec,"-o",cli_unit),out,maximum=90)
        cli_unit_stdout=scope.exec("descriptor-tool-unit",(cli_unit,),out,maximum=90)
        need(sha256(cli_unit_stdout).hexdigest()==unit_spec["stdout_sha256"],"descriptor-tool unit differs from independent receipt")
        tool_details={"tool_binary_sha256":h(tool),"tool_consumer_dependency_sha256":tool_deps,
                      "tool_cli_file_sha256":{n:fields[1] for n,fields in tool_cases.items()},
                      "tool_unit_stdout_sha256":sha256(cli_unit_stdout).hexdigest(),"tool_unit_binary_sha256":h(cli_unit)}
        extra_receipts={}
        for label,spec in extension.get("additional_tool_units",{}).items():
            extra_source=src/spec["source"]
            need(re.fullmatch(r"[a-z0-9-]+",label) and extra_source.relative_to(src) in roles,
                 "unbound extra descriptor-tool unit")
            extra=out/("descriptor-tool-"+label+"-unit")
            scope.exec(label+"-tool-unit-link",("/usr/bin/g++","-std=c++17","-O2","-Wall","-Wextra",
                "-Wconversion","-Wsign-conversion","-Werror","-pedantic-errors",
                "-I"+str(tool_src),"-I"+str(header_base),extra_source,tool_state/"dxa_le128_tool.o",
                codec,"-o",extra),out,maximum=90)
            receipt=scope.exec(label+"-tool-unit",(extra,),out,maximum=90)
            digest=sha256(receipt).hexdigest()
            need(digest==spec["stdout_sha256"],"extra descriptor-tool unit differs from independent receipt")
            extra_receipts[label]={"stdout_sha256":digest,"binary_sha256":h(extra)}
        if extra_receipts:
            tool_details["additional_tool_units"]=extra_receipts
    wide_details={}
    wide_cases=None
    wmodel=wstate/"obj"
    if wide_spec is not None:
        wide_cases,wide_files=cli_evidence(wide_spec["marker"],wide_spec["artifact"],wide_spec["files"])
        need(wide_cases.parent.parent==app and wide_cases.parent.name.startswith("wide-test."),
             "unexpected wide fixture directory")
        need(re.match(rb"Verilator 5\.050(?:\s|$)",(wstate/"version.log").read_bytes()),
             "wrong actual wide translator")
        need(len(warn.check_stock_diagnostics((wstate/"translate.log").read_text()))==5,
             "wide diagnostics differ")
        wf=(wmodel/(MODEL+"__verFiles.dat")).read_text().splitlines()
        wc=[shlex.split(line) for line in wf if line.startswith("C ")]
        need(len(wc)==1 and len(wc[0])==2,"ambiguous wide translation")
        wa=list(model_flags)
        wa[wa.index(str(model_dir))]=str(wmodel)
        wa.insert(wa.index("VX_dxa_guarded_sim_top")+1,"-GWIDE_LMEM_WINDOW=1'b1")
        literal="-GWIDE_LMEM_WINDOW=1'b1"
        need(wc[0][1].count(" "+literal+" ")==1,"missing or ambiguous explicit wide profile")
        # Verilator's .dat prints argument spelling but no shell quoting.
        normalized=wc[0][1].replace(literal,chr(34)+literal+chr(34),1)
        need(shlex.split(normalized)==wa,"unexpected wide translation argv")
        wopened={}
        for line in wf:
            if not line.startswith("S "):continue
            fields=shlex.split(line)
            need(len(fields)==9 and fields[1].isdigit(),"bad actual wide open row")
            role=Path(fields[-1])
            need(role in opened and role not in wopened and role.stat().st_size==int(fields[1]),
                 "unbound wide model open")
            wopened[role]=h(role)
        need(wopened==opened and len(wopened)==85,"wide translation source closure drift")
        need(h(wmodel/(MODEL+".h"))==wide_spec["header"],"wide ABI drift")
        need(not any(p.name.endswith((".gch",".pch","__ALL.cpp")) for p in wmodel.iterdir()),
             "unexpected wide unity/PCH")
        wimage=wstate/"runtime-image"
        wlib=[]
        for name in PACKS:
            lib=wimage/"lib"/("libvortex-"+name+".a")
            hdr=wimage/"include"/(name.replace("-","_")+".h")
            need(h(lib)==package[name]["archive_sha256"] and h(hdr)==package[name]["header_sha256"],
                 "wide installed package differs")
            wlib.append(str(lib))
        wlink=[shlex.split(line.decode()) for line in log.splitlines()
               if b'-o "dxa-guarded-sim-wide.tmp"' in line and b"-latomic" in line]
        we=[str(wstate/(n+".o")) for n in OBJ_NAMES]
        need(wlink==[["/usr/bin/g++",*we,*wlib,str(wmodel/(MODEL+"__ALL.a")),str(wmodel/"libverilated.a"),
                      "-pthread","-lpthread","-latomic","-o","dxa-guarded-sim-wide.tmp"]],
             "wide executable not linked to its own model and exact archives")
        wdeps={}
        for role,name in (("split",MODEL+"__ALL.a"),("runtime","libverilated.a")):
            raw=scope.exec("wide-"+role+"-members",("/usr/bin/ar","t","obj/"+name),wstate)
            need(sha256(raw).hexdigest()==wide_spec[role],"actual wide members differ")
            for member in raw.decode().splitlines():
                obj=(wstate/member).resolve(strict=True)
                need(obj.parent==wmodel and member not in wdeps and obj.suffix==".o","unbound wide object recipe")
                wdeps[member]=h(obj.with_suffix(".d"))
        need(len(wdeps)==wide_spec["objects"] and
             sha256(json.dumps(wdeps,sort_keys=True,indent=2).encode()).hexdigest()==wide_spec["deps"],
             "wide model compile dependencies differ")
        wcpp={}
        for part,obj in zip(OBJ_NAMES,we,strict=True):
            cmd=[shlex.split(line.decode()) for line in log.splitlines()
                 if ("-o \""+obj+"\"").encode() in line and line.startswith(b"/usr/bin/g++ ")]
            need(len(cmd)==1 and cmd[0].count("-DVX_DXA_WIDE_LMEM_WINDOW")==1 and
                 "-I"+str(wmodel) in cmd[0] and cmd[0][-3:]==[str(src/SIM/(part+".cpp")),"-o",obj],
                 "unbound wide C++ profile")
            d=wstate/(part+".d")
            fields=d.read_text().replace(chr(92)+chr(10)," ").split()
            old=(state/(part+".d")).read_text().replace(chr(92)+chr(10)," ").split()
            need(fields[:2]==[obj+":",str(src/SIM/(part+".cpp"))] and
                 set(fields[2:])=={v.replace(str(state),str(wstate),1) if v.startswith(str(state)+"/") else v for v in old[2:]},
                 "wide C++ consumer include closure drift")
            wcpp[part]=h(d)
        wide_details={"wide_model":{"binary_sha256":h(welf),"header_sha256":wide_spec["header"],
            "files":wide_files,"objects":wide_spec["objects"],"opened":85,"compile_roles":wdeps,
            "consumer_dependencies":wcpp}}
    media_details={}
    media_cases=media_unit=None
    media_spec=extension.get("media_injected") if extension is not None else None
    if media_spec is not None:
        need(wide_cases is not None,"modeled media fault proof requires the exact wide profile")
        media_cases,media_files=cli_evidence(media_spec["marker"],media_spec["artifact"],media_spec["files"])
        need(media_cases.parent.parent==app and media_cases.parent.name.startswith("read-error-test."),
             "unexpected modeled fault fixture directory")
        fixture_check=media_cases.parent/"fixture-check.log"
        need(fixture_check.read_bytes()==wide_spec["marker"]+b"\n","modeled fault inputs were not exercised")
        copies=("a.le128","a.payload","b.le128","b.payload")
        need(all(media_files[n]==wide_details["wide_model"]["files"][n] and
                 h(media_cases.parent/"fixtures"/n)==media_files[n] for n in copies),
             "fault controls changed the exact authored payload or descriptor")
        u=src/media_spec["source"]
        need(u.relative_to(src) in roles,"unbound media injection unit")
        media_unit=out/"media-injected-unit"
        scope.exec("media-injected-unit-link",("/usr/bin/g++","-std=c++17","-O2","-Wall","-Wextra",
            "-Wconversion","-Wsign-conversion","-Werror","-pedantic-errors","-I"+str(src/SIM),
            u,state/"dxa_hbm_phy_media.o","-o",media_unit),out,maximum=90)
        stdout=scope.exec("media-injected-unit",(media_unit,),out,maximum=90)
        digest=sha256(stdout).hexdigest()
        need(digest==media_spec["stdout_sha256"],"media injection unit differs from exact direct receipt")
        media_details={"media_injected":{"files":media_files,"unit_stdout_sha256":digest,
            "unit_binary_sha256":h(media_unit),"fixture_run_sha256":h(fixture_check)}}
    completion_details={}
    completion_cases=completion_unit=None
    completion_spec=extension.get("completion_injected") if extension is not None else None
    if completion_spec is not None:
        need(wide_cases is not None,"modeled completion fault proof requires the exact wide profile")
        completion_cases,completion_files=cli_evidence(completion_spec["marker"],completion_spec["artifact"],completion_spec["files"])
        need(completion_cases.parent.parent==app and completion_cases.parent.name.startswith("completion-error-test."),
             "unexpected modeled fault fixture directory")
        fixture_check=completion_cases.parent/"fixture-check.log"
        need(fixture_check.read_bytes()==wide_spec["marker"]+b"\n","modeled fault inputs were not exercised")
        copies=("a.le128","a.payload","b.le128","b.payload")
        need(all(completion_files[n]==wide_details["wide_model"]["files"][n] and
                 h(completion_cases.parent/"fixtures"/n)==completion_files[n] for n in copies),
             "fault controls changed the exact authored payload or descriptor")
        u=src/completion_spec["source"]
        need(u.relative_to(src) in roles,"unbound completion injection unit")
        completion_unit=out/"completion-injected-unit"
        scope.exec("completion-injected-unit-link",("/usr/bin/g++","-std=c++17","-O2","-Wall","-Wextra",
            "-Wconversion","-Wsign-conversion","-Werror","-pedantic-errors","-I"+str(src/SIM),
            u,state/"dxa_guarded_completion_store.o","-o",completion_unit),out,maximum=90)
        stdout=scope.exec("completion-injected-unit",(completion_unit,),out,maximum=90)
        digest=sha256(stdout).hexdigest()
        need(digest==completion_spec["stdout_sha256"],"completion injection unit differs from exact direct receipt")
        completion_details={"completion_injected":{"files":completion_files,"unit_stdout_sha256":digest,
            "unit_binary_sha256":h(completion_unit),"fixture_run_sha256":h(fixture_check)}}
    payload_exe=None
    if extension is not None and "payload_builder" in extension:
        spec=extension["payload_builder"]
        runtime=build/RT
        payload_exe=runtime/"dxa-payload-image"
        payload_state=runtime/".dxa-payload-image"
        payload_src=src/RT/"tools/dxa_payload_image"
        parts=("dxa_payload_image_main","dxa_payload_image")
        argv=[shlex.split(row.decode()) for row in log.splitlines()
              if (str(payload_exe)+".tmp").encode() in row and row.startswith(b"/usr/bin/g++ ")]
        need(argv==[["/usr/bin/g++",*(str(payload_state/(n+".o")) for n in parts),
                    "-o",str(payload_exe)+".tmp"]],
             "payload builder must link only its own objects")
        includes={}
        for n in parts:
            f=payload_state/(n+".d")
            line=f.read_text().replace(chr(92)+chr(10)," ").splitlines()[0].split()
            need(line==[str(payload_state/(n+".o"))+":",str(payload_src/(n+".cpp")),
                        str(payload_src/"dxa_payload_image.h")],"unbound payload builder dependency "+n)
            includes[n]=h(f)
        u=src/spec["source"]
        need(u.relative_to(src) in roles,"unbound payload builder unit")
        unit=out/"payload-image-unit"
        scope.exec("payload-image-unit-link",("/usr/bin/g++","-std=c++17","-O2","-Wall","-Wextra",
            "-Wconversion","-Wsign-conversion","-Werror","-pedantic-errors","-I"+str(payload_src),
            u,payload_state/"dxa_payload_image.o","-o",unit),out,maximum=90)
        stdout=scope.exec("payload-image-unit",(unit,),out,maximum=90)
        digest=sha256(stdout).hexdigest()
        need(digest==spec["stdout_sha256"],"payload-image unit differs from independent receipt")
        tool_details["payload_builder"]={"binary_sha256":h(payload_exe),"consumer_dependency_sha256":includes,
                                         "unit_stdout_sha256":digest,"unit_binary_sha256":h(unit)}
    deps={}
    for name,objarchive in (("split",model_dir/(MODEL+"__ALL.a")),("runtime",model_dir/"libverilated.a")):
        raw=scope.exec(name+"-members",("/usr/bin/ar","t",objarchive.relative_to(state)),state)
        need(sha256(raw).hexdigest()==evidence[name],"different actual native members")
        for role in raw.decode().splitlines():
            p=(state/role).resolve(strict=True)
            need(p.parent==model_dir and role not in deps and p.suffix==".o","unbound model recipe role")
            deps[role]=h(p.with_suffix(".d"))
    need(len(deps)==29 and sha256(json.dumps(deps,sort_keys=True,indent=2).encode()).hexdigest()==evidence["deps"],
         "different model compilation prerequisites")

    consumer_roles={}
    for n in OBJ_NAMES:
        d=state/(n+".d")
        fields=d.read_text().replace("\\\n"," ").split()
        need(fields[0]==str(state/(n+".o"))+":" and fields[1]==str(src/SIM/(n+".cpp")),
             "wrong actual C++ compile entry")
        found=set(fields[2:])
        expected={str(src/SIM/(n+".h"))}
        if n=="dxa_guarded_sim_main":
            expected={str(src/SIM/"dxa_guarded_sim_runner.h")}
        if n in {"dxa_guarded_sim_runner","dxa_guarded_sim_main"}:
            expected.update(str(image/"include"/(name.replace("-","_")+".h")) for name in PACKS)
            expected.add(str(src/SIM/"dxa_hbm_phy_media.h"))
        if n=="dxa_guarded_sim_runner":
            expected.update((str(model_dir/(MODEL+".h")),str(src/SIM/"dxa_guarded_completion_store.h")))
        need(found==expected,"unexpected actual C++ include closure "+n)
        consumer_roles[n]=h(d)

    unit=out/"sim-media-unit"
    scope.exec("unit-link",("/usr/bin/g++","-std=c++17","-O0","-Wall","-Wextra","-Wconversion",
        "-Wsign-conversion","-Werror","-pedantic-errors","-I"+str(src/SIM),src/UNIT,
        state/"dxa_hbm_phy_media.o",state/"dxa_guarded_completion_store.o","-o",unit),out,maximum=90)
    unit_log=scope.exec("unit",(unit,),out,maximum=90)
    need(sha256(unit_log).hexdigest()==evidence["unit"],"actual helper unit differs from direct")
    proof=out/"cli-proof"; proof.mkdir()
    for f in sorted(cases.iterdir()): shutil.copy2(f,proof/f.name)
    if size_cases is not None:
        scoped=proof/"size-cases"; scoped.mkdir()
        for f in sorted(size_cases.iterdir()): shutil.copy2(f,scoped/f.name)
    if snappy_cases is not None:
        scoped=proof/"snappy-cases"; scoped.mkdir()
        for f in sorted(snappy_cases.iterdir()): shutil.copy2(f,scoped/f.name)
    if tool_cases:
        shutil.copy2(build/RT/"dxa-le128",proof/"dxa-le128")
        for label,(directory,_) in tool_cases.items():
            scoped=proof/("tool-"+label); scoped.mkdir()
            for f in sorted(directory.iterdir()): shutil.copy2(f,scoped/f.name)
    if payload_exe is not None:
        shutil.copy2(payload_exe,proof/"dxa-payload-image")
    shutil.copy2(elf,proof/"dxa-guarded-sim")
    need(h(proof/"dxa-guarded-sim")==h(elf),"wrong archive ELF")
    doc(proof/"read-roles.json",{str(p):v for p,v in actual.items()})
    doc(proof/"compile-roles.json",{"model":deps,"consumer":consumer_roles})
    for name in ("translate.log","compile-rtl.log","split.members.log","runtime.members.log"):
        shutil.copy2(state/name,proof/name)
    # Retain the fresh model's real translation, object and dependency
    # bytes in the verified archive. Removing the scoped obj after archive
    # does not affect the already linked executable or the separate unit.
    model_dir.rename(proof/"obj")
    need(h(proof/"obj"/(MODEL+".h"))==evidence["header"],"object custody lost the actual ABI")
    if wide_cases is not None:
        wr=proof/"wide"; wr.mkdir()
        for f in sorted(wide_cases.iterdir()):shutil.copy2(f,wr/f.name)
        for name in ("translate.log","compile-rtl.log","split.members.log","runtime.members.log"):
            shutil.copy2(wstate/name,wr/name)
        shutil.copy2(welf,wr/welf.name)
        need(h(wr/welf.name)==wide_details["wide_model"]["binary_sha256"],"wide linker custody broken")
        wmodel.rename(wr/"obj")
        need(h(wr/"obj"/(MODEL+".h"))==wide_spec["header"],"wide object custody broken")
    if media_cases is not None:
        fr=proof/"media-injected";fr.mkdir()
        for f in sorted(media_cases.iterdir()):shutil.copy2(f,fr/f.name)
        shutil.copy2(media_cases.parent/"fixture-check.log",fr/"fixture-check.log")
        shutil.copy2(media_unit,fr/media_unit.name)
        need(h(fr/media_unit.name)==media_details["media_injected"]["unit_binary_sha256"],
             "modeled fault unit custody failed")
    if completion_cases is not None:
        fr=proof/"completion-injected";fr.mkdir()
        for f in sorted(completion_cases.iterdir()):shutil.copy2(f,fr/f.name)
        shutil.copy2(completion_cases.parent/"fixture-check.log",fr/"fixture-check.log")
        shutil.copy2(completion_unit,fr/completion_unit.name)
        need(h(fr/completion_unit.name)==completion_details["completion_injected"]["unit_binary_sha256"],
             "modeled fault unit custody failed")
    receipt=shared["archive_phase"](scope,"cli-proof")
    need(prior["checkout"](scope,src,roles,"after")==head,"configured snapshot diverged")
    checked(bound|kit_pins|support|native)
    doc(out/"summary.json",{"outcome":"pass","checkout_head":head,"steps":scope.steps,
        "ordered_hdl":53,"actual_opens":85,"actual_compiler_dependencies":len(deps),
        "consumer_dependency_sha256":consumer_roles,"binary_sha256":h(elf),"cli_file_sha256":test_inputs,
        **({"size_cli_file_sha256":size_inputs} if size_inputs is not None else {}),
        **({"snappy_cli_file_sha256":snappy_inputs} if snappy_inputs is not None else {}),
        **tool_details,**wide_details,**media_details,**completion_details,
        "helper_unit_stdout_sha256":sha256(unit_log).hexdigest(),"helper_unit_binary_sha256":h(unit),
        "packages":package,"custody":receipt,"storage":{"initial_available_bytes":scope.start,
        "minimum_sampled_available_bytes":scope.min_free,"maximum_sampled_artifact_bytes":scope.peak,
        "maximum_sampled_app_bytes":scope.app_peak}})
    milestone="P170" if extension is None else extension["milestone"]
    print(f"{milestone} configured evidence: {out/'summary.json'}")

if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for n in ("source-root","build-root","out-dir","verilator"):cli.add_argument("--"+n,required=True)
    try:run(cli.parse_args())
    except (OSError,RuntimeError,ValueError) as exc:
        print(f"P170 failed: {exc}",file=sys.stderr)
        raise SystemExit(1)
