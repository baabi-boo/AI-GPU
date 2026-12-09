#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify a programmable patrol window over exact mounted logical-RS lanes."""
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
STOCK_TOP="tb_hbm3e_axi_banked_guarded_rs_autonomous_top"
TOP="tb_hbm3e_axi_banked_guarded_rs_programmable_top"
PRODUCT="VX_hbm3e_axi_banked_guarded_rs_autonomous_top"
OWNER="VX_hbm3e_rs_background_span_owner"
DRIVER=DV/(STOCK_TOP+".cpp")
REF=DV/"p102_rs_codeword_ref.hpp"
TARGET="wave16-hbm3e-rs-programmable-patrol"
LEASE=RTL/"VX_hbm3e_rs_patrol_window_lease.sv"
CADENCE_RECIPE=Path("hw/scripts/derive_p153_programmable_cadence.py")
AXI_RECIPE=DV/"derive_p153_programmable_axi.py"
DRIVER_RECIPE=DV/"derive_p153_programmable_driver.py"
NATIVE_SHA='15e2bf421794b62537b854f761263106df936eb772d2d5dab0d3f487cd85cbd8'
PINNED={
    Path('hw/scripts/derive_p153_programmable_cadence.py'):'1ce6f01d5eddab6c6b31eb5aeab95687084a1000659545e09d036810d5e73cf0',
    DV/'derive_p153_programmable_axi.py':'b20dbf849c4f54ee436d251711f0e74f52a10eb65f6e578ca3139ca827b0428f',
    DV/'derive_p153_programmable_driver.py':'0cdc585010ebdac684747f44f9533afa0a14f8a7795abb9b27138dcc2c2e568b',
    RTL/'VX_hbm3e_rs_patrol_window_lease.sv':'833bfa254d7491038f38ab1eb6ef64aa2ecc1770dbfd42f6d65c30da6ae9bfdb',
    DV/'tb_hbm3e_rs_patrol_window_lease.sv':'5fd9ccb236fc623ca880ef5e1328277a67997ff88f04ee92aaf71043d37856c4',
    DV/'tb_hbm3e_rs_background_programmable_span_owner.sv':'e2490dc2772a10eaf80a01a91d7baa3aeae995cb6eea8fb306f5d2ba928e0edc',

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

def scope_recipe(run,label,python,recipe,args,out):
    receipt=json.loads(run.exec(label,[python,"-I","-S","-B",recipe,*args],out))
    need(receipt["inverse_verified"] is True,"unexpected programmable projection receipt")
    return receipt


def run(args):
    need(isinstance(NATIVE_SHA,str),"direct mounted result has not been sealed")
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
    p150_board=fresh/(STOCK_TOP+".sv")
    need(projection["inverse_verified"] and digest(p150_board)==BOARD_SHA,"exact P150 board projection changed")
    cadence_dir=out/"programmable-cadence"
    cadence=scope_recipe(run,"project-programmable-cadence",py,source/CADENCE_RECIPE,
        ("--stock",source/RTL/(OWNER+".sv"),"--lease",source/LEASE,"--out-dir",cadence_dir),out)
    cadence_top=cadence_dir/"VX_hbm3e_rs_background_programmable_span_owner.sv"
    need(digest(cadence_top)==cadence["sha256"]==
         "7dc6ea36650ae9fd0e77c4e5fd4deeb161718d14d7fc9b101fb0b31b80fced9a","exact programmable cadence changed")
    bridge_dir=out/"programmable-axi"
    bridge=scope_recipe(run,"project-programmable-axi",py,source/AXI_RECIPE,
        ("--stock-top",source/RTL/(PRODUCT+".sv"),"--stock-board",p150_board,
         "--cadence",cadence_top,"--out-dir",bridge_dir),out)
    product=bridge_dir/"VX_hbm3e_axi_banked_guarded_rs_programmable_top.sv"
    board=bridge_dir/(TOP+".sv")
    need(digest(product)==bridge["sha256"][product.name]==
         "0faca566c374027deff87e3ca5e74a18326ad97fcaaa8e8e4747c0c723ca7d3e"
         and digest(board)==bridge["sha256"][board.name]==
         "f14773d4a9cc7c541731d3f7a1af42222a0762f5a95181f77a28116892a4e793","exact AXI projection changed")
    driver_dir=out/"programmable-driver"
    driver_receipt=scope_recipe(run,"project-programmable-driver",py,source/DRIVER_RECIPE,
        ("--source",source/DRIVER,"--out-dir",driver_dir),out)
    driver=driver_dir/(TOP+".cpp")
    need(digest(driver)==driver_receipt["sha256"]==
         "5cfec598985bfdf6058e0b456923297ffe0544b89424b4a95a4355dcd57cf8cc","exact driver projection changed")
    ordered=[source/path for path in old["RTL"]]+[p91_top,p92_top,source/LEASE,cadence_top,product,board]
    expected={f:digest(f) for f in ordered}|tool
    need(len(ordered)==20 and len(expected)==23,"wrong actual product/board scope")
    unit_specs=(
      ("lease","tb_hbm3e_rs_patrol_window_lease",[source/LEASE],
       b"PASS p153_patrol_window_lease checks=10336 vectors=1042"),
      ("cadence","tb_hbm3e_rs_background_programmable_span_owner",[source/LEASE,cadence_top],
       b"PASS p153_programmable_cadence checks=58 rounds=3"),
    )
    unit_records={}
    for label,unit_top,modules,success in unit_specs:
        folder=out/("unit-"+label);folder.mkdir()
        unit_obj=folder/"obj"; unit_model="V"+unit_top
        args=[ver,"--cc","--exe","--main","--timing","--assert","--language","1800-2012","-Wall",
              "-DASSERTIONS","-DSIMULATION","--top-module",unit_top,"--Mdir",unit_obj,
              *modules,source/DV/(unit_top+".sv")]
        raw=run.exec(label+"-translate",args,folder,maximum=45)
        need(not re.search(rb"(?im)^\s*%(?:warning|error)",raw),"new unit frontend diagnostic")
        run.exec(label+"-build",["/usr/bin/make","-C",unit_obj,"-j1","-f",unit_model+".mk",
                 "OBJCACHE=","CXX=/usr/bin/c++","LINK=/usr/bin/c++",unit_model],folder,maximum=60)
        unit_output=run.exec(label+"-run",[unit_obj/unit_model],folder,maximum=20)
        need(unit_output.splitlines().count(success)==1,"unit proof differs from actual host oracle")
        unit_records[label]={"transcript_sha256":hashlib.sha256(unit_output).hexdigest(),
                             "elf_sha256":digest(unit_obj/unit_model)}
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
    gcc="/usr/bin/g++"; ref=source/REF
    run.exec("mounted-compile-driver",[gcc,"-std=c++17","-O0","-Wall","-Wextra","-Werror","-I"+str(obj),
        "-I"+str(ref.parent),"-isystem",kit/"include","-isystem",kit/"include/vltstd","-MMD","-MF","driver.d",
        "-c",driver,"-o","driver.o"],w)
    need(str(ref) in shlex.split((w/"driver.d").read_text()),"independent RS reference not actually read")
    run.exec("mounted-compile-rtl",["/usr/bin/make","-C",obj,"-j2","-f",model+".mk","VM_PARALLEL_BUILDS=0","OBJCACHE=",
        "CXX="+gcc,"LINK="+gcc,"OPT_FAST=-O0","OPT_SLOW=-O0"],w,maximum=300)
    exe=w/model
    run.exec("mounted-link",[gcc,"driver.o",obj/(model+"__ALL.a"),obj/"libverilated.a","-pthread","-lpthread","-latomic","-o",exe],w)
    raw=run.exec("mounted",[exe],w)
    match=re.fullmatch(rb"PASS hbm3e_axi_banked_guarded_rs_programmable_mounted((?: [a-z0-9_]+=-?\d+)+)\n",raw)
    need(match and hashlib.sha256(raw).hexdigest()==NATIVE_SHA,"exact native result drift")
    pairs=re.findall(rb" ([a-z0-9_]+)=(-?\d+)",match[1])
    counts={k.decode():int(v) for k,v in pairs}
    need(len(counts)==len(pairs),"duplicate native counters")
    result={"mounted":counts}
    need(digest(driver)==driver_receipt["sha256"],"generated immutable driver changed")
    need(all(digest(f)==h for f,h in (release|expected).items()),"bound source changed during checks")
    elf=digest(exe); archive=helpers["archive_phase"](run,"normal")
    ledger=json.loads((out/"normal.archive-sha256.json").read_bytes())
    need(ledger.get(exe.name)==elf and digest(exe)==elf,"exact archived executable mismatch")
    exe.unlink()
    summary={"outcome":"pass","scope":"two programmable logical-RS windows and original independent stock AXI reads; no physical claim",
             "unit_proofs":unit_records,"cadence_projection":cadence,"axi_projection":bridge,"driver_projection":driver_receipt,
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
    except (OSError,RuntimeError,ValueError) as err:sys.exit(f"P153 programmable mount: {err}")
if __name__=="__main__":main()
