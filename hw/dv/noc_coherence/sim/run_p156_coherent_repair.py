#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rebuild the exact optional coherent repair witness and verify its native proof."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]
PREFIX="hw/dv/noc_coherence/sim/"
P155=PREFIX+"run_p155_partitioned.py"
P155_SHA="d91161e6b3cb02bed0cc646dfdeb6fff98669d4a304c5c39ee29afafaf775b81"
BOARD_RECIPE=PREFIX+"derive_p156_coherent_repair_board.py"
DRIVER_RECIPE=PREFIX+"derive_p156_coherent_repair_driver.py"
TOP="tb_p2_guarded_rs_single_die_partitioned_repair_top"
BOARD="p156-board/"+TOP+".sv"
DRIVER="p156-driver/"+TOP+".cpp"
NEW_PINS={
    BOARD_RECIPE:"3f3a1b43cc2d5e6a0d9782a99ffaf22bef35a1fb8b5a8e613fb1ef6af7bc0760",
    DRIVER_RECIPE:"d93a442f230fe291a8465a7718fb037318078bd2e74cd860825574a640b5c8cd",
    BOARD:"8553263989a23e8da4a207ac6ce55b24c11bc77530af321ca5e3bfc7b7269e72",
    DRIVER:"9ee4719f4e4f9e723087c7cb2887f1173ecaf72bcd4b43c890c8b2b843def12f",
}
# Bind only to a completed direct native execution, not predictions.
DIRECT = {
    "compiler_dependency_count": 167,
    "compiler_prerequisite_ledger_sha256": "f0c09727b096071244dbb119addf6f114b21eb43e5b652f33d888c1230f90040",
    "header_sha256": "c30dd0d2a519e6b40c178c9814a8a9251436e23296cae2a5a2709313a3e341da",
    "mode_sha256": "6167be98dbb012b143aa371d1e762b243b41a8316ec97c6e6da9f73346d4b2c8",
    "ordered_hdl_sha256": "9f83112046118cd3a3a7a1d78c60cb9863453d31829cae7fbe4ecdd83f343cbb",
    "thin_member_count": 164,
    "verilator_opened_count": 138,
    "verilator_opened_ledger_sha256": "49b95758469b158561ee0b4f5810cd757e1581fd4ee92ac97b5e7bfd2ffa54b2"
}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def digest_file(path):
    require(path.resolve(strict=True)==path and path.is_file(),"unbound regular file")
    return sha256(path.read_bytes()).hexdigest()


def stock_context(args, out, report):
    path=ROOT/P155
    require(digest_file(path)==P155_SHA,"previous published build policy changed")
    p155={"__file__":str(path),"__name__":"_p156_pinned_p155"}
    exec(compile(path.read_bytes(),str(path),"exec",dont_inherit=True),p155)
    layer=out/"ancestor"
    layer.mkdir()
    ancestor={"steps":{},"storage":{}}
    report["stock_projection"]=ancestor
    ctx=p155["load"](args,layer,ancestor)
    return p155,ctx


def derive_partitioned(p155, ancestor, out, gate, command):
    generated={role: out/role for role in (p155["CADENCE"],p155["PRODUCT"],p155["BOARD"],p155["DRIVER"])}
    generated[p155["BOARD"]]=generated[p155["PRODUCT"]].parent/generated[p155["BOARD"]].name
    args=(
      ("derive-stock-cadence","aperture_cadence","--cadence",ancestor["cadence"],"--selector",ROOT/p155["SELECTOR"],
       "--out-dir",generated[p155["CADENCE"]].parent),
      ("derive-stock-coherent","partitioned_coherent","--programmable-product",ancestor["product"],
       "--programmable-board",ancestor["board"],"--partitioned-cadence",generated[p155["CADENCE"]],
       "--out-dir",generated[p155["PRODUCT"]].parent),
      ("derive-stock-driver","partitioned_driver",ancestor["driver"],generated[p155["DRIVER"]].parent),
    )
    for label, recipe,*argv in args:
        raw=gate.step(label,(command,"-B",ROOT/p155["RECIPE"][recipe],*argv),timeout=60)
        if recipe!="partitioned_driver":
            require(json.loads(raw)["inverse_verified"] is True,"stock projection lost exact inverse")
    require(all(digest_file(path)==p155["PINS"][role] for role,path in generated.items()),"stock projection changed")
    return generated


def verify_native(gate,ctx,files,hdl,top,driver,expected,case_specs):
    p154,plan,old,span,git,head,tracked,project,commands,tools,toolpins,_,_=ctx
    verilator,_,cxx,_,_=commands
    out=gate.out
    pins=old["stamp"](files)
    hdl_hash=old["ledger"]({key:pins[key] for key in hdl},ordered=True)
    require(hdl_hash==expected["ordered_hdl_sha256"],"ordered HDL differs from measured direct scope")
    gate.report.update(ordered_hdl_sha256=hdl_hash,staged_inputs_sha256=pins,tool_sha256=toolpins)
    gate.step("verilator-version",(verilator,"--version"),timeout=10,
              exact_stdout=sha256((span.VERILATOR_VERSION+"\n").encode()).hexdigest())
    common=("--language","1800-2012",*old["ASSERTIONS"],"-Wall","-Wno-fatal",*old["XLEN_MACROS"],
            "-y",ROOT/"hw/rtl/libs","+libext+.sv",*("-I"+p for p in plan["include_roots"]),"--top-module",top)
    ordered=tuple(files[key] for key in hdl)
    diagnostics=lambda raw:old["frontend_warnings"](raw,files,pins,span.no_diagnostics)
    gate.step("lint",(verilator,*common,"--lint-only","--Mdir","lint.obj",*ordered),
              timeout=120,parser=diagnostics,limit=old["TRANSLATION_CAP"])
    pkg=ROOT/"hw/dv/hbm_de"
    trans=("--cc","--exe","--output-split","20000",*common,"--Mdir","obj","-CFLAGS",
           old["NATIVE_CFLAGS"]+" -I"+str(pkg),*ordered,files[driver])
    gate.step("translate",(verilator,*trans),timeout=120,parser=diagnostics,limit=old["TRANSLATION_CAP"])
    obj,model=out/"obj","V"+top
    paths={role:files[role] for role in (*hdl,*old["IMPLICIT"])}
    open_pins={role:pins[role] for role in paths}
    for name,value in span.VERILATOR_OPENED.items():
        role="verilator/"+name
        paths[role],open_pins[role]=tools[role],value
    require(len(paths)==expected["verilator_opened_count"],"unexpected exact frontend opens")
    raw=old["regular"](obj/(model+"__verFiles.dat")).read_text()
    opens=p154["all_opens"](raw,trans,paths,open_pins,old["digest"])
    open_digest=old["ledger"](opens)
    require(open_digest==expected["verilator_opened_ledger_sha256"],"actual native source opens drifted")
    gate.report.update(verilator_opened_inputs=opens,verilator_opened_ledger_sha256=open_digest)
    vr=verilator.parent.parent/"share/verilator/include"
    gate.step("driver-syntax",(cxx,"-std=c++17","-Wall","-Wextra","-Werror","-fsyntax-only","-I"+str(obj),
                              "-I"+str(pkg),"-isystem",vr,"-isystem",vr/"vltstd",files[driver]),timeout=60)
    groups=old["class_sources"]((obj/(model+"_classes.mk")).read_text())
    binary,watched=old["compile_graph"](gate,obj,commands,files,tools,groups,expected)
    sealed=old["stamp"](watched)
    for name,arguments,digest in case_specs:
        gate.step(name,(binary,*arguments),timeout=90,exact_stdout=digest)
    require(old["stamp"](watched)==sealed and old["stamp"](files)==pins and span.fingerprints(tools)==toolpins,
            "source, tool or object drifted through native execution")


def run(args,out,report):
    require(isinstance(DIRECT,dict),"measured direct native proof has not been sealed")
    p155,ctx=stock_context(args,out,report)
    p154,plan,old,span,git,head,tracked,project,commands,tools,toolpins,files,ancestor=ctx
    overlays={key:ROOT/key for key in (P155,BOARD_RECIPE,DRIVER_RECIPE)}
    require(all(digest_file(overlays[key])==NEW_PINS[key] for key in (BOARD_RECIPE,DRIVER_RECIPE)),"repair recipe changed")
    path=Path(__file__).resolve()
    tracked=tracked|overlays|{path.relative_to(ROOT).as_posix():path}
    before=tuple("git-"+kind+"-before" for kind in ("root","head","status","index"))
    after=tuple("git-"+kind+"-after" for kind in ("root","head","status","index"))
    stages=(*before,"derive-stock-cadence","derive-stock-coherent","derive-stock-driver","derive-repair-board","derive-repair-driver",
            "verilator-version","lint","translate","driver-syntax","compile-split","list-thin-archive","simulate-mounted",*after)
    old.update(TOP=TOP,MODEL="V"+TOP,DRIVER=DRIVER,PLAN=stages)
    gate=old["Gate"](out,report,span)
    require(old["checkout"](gate,git,tracked,"before")==head,"source changed before repair proof")
    report["checkout_head"]=head
    root=out/"derived"
    root.mkdir()
    original=derive_partitioned(p155,ancestor,root,gate,commands[4])
    board,driver=root/BOARD,root/DRIVER
    gate.step("derive-repair-board",(commands[4],"-B",overlays[BOARD_RECIPE],"--source",original[p155["BOARD"]],
                                   "--out-dir",board.parent))
    gate.step("derive-repair-driver",(commands[4],"-B",overlays[DRIVER_RECIPE],"--source",original[p155["DRIVER"]],
                                    "--out-dir",driver.parent))
    require(tuple(digest_file(f) for f in (board,driver))==(NEW_PINS[BOARD],NEW_PINS[DRIVER]),"repair source drifted")
    order=tuple(plan["hdl_order"])
    require(order[-2:]==(old["PRODUCT"],old["BOARD"]),"changed stock coherent mount")
    files=files|tracked|original|{role:Path(plan["hdl_order"][role]["path"]) for role in order[:-2]}|{BOARD:board,DRIVER:driver}
    hdl=(*order[:-2],p154["LEAF_ROLE"],p155["SELECTOR"],p155["CADENCE"],p155["PRODUCT"],BOARD)
    require(len(hdl)==len(set(hdl))==120,"incorrect repair ordered HDL")
    ancestor_pins=old["stamp"](ancestor)
    verify_native(gate,ctx,files,hdl,TOP,DRIVER,DIRECT,(("simulate-mounted",(),DIRECT["mode_sha256"]),))
    require(old["checkout"](gate,git,tracked,"after")==head and tuple(gate.steps)==stages and
            old["stamp"](ancestor)==ancestor_pins,"incomplete or stale proof")
    project.postflight()


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--out-dir",required=True,type=Path)
    p.add_argument("--verilator",default="verilator")
    p.add_argument("--make",default="make")
    args=p.parse_args()
    out=args.out_dir.resolve()
    require(out.is_dir() and not out.is_relative_to(ROOT) and not any(out.iterdir()),"expected empty out-of-tree directory")
    report={"target":"wave16-p2-guarded-rs-repair","steps":{},"storage":{}}
    try:
        run(args,out,report)
    except (KeyError,ValueError,OSError,RuntimeError) as e:
        report.update(outcome="fail",detail=str(e))
    else:
        report["outcome"]="pass"
    (out/"summary.json").write_text(json.dumps(report,indent=2)+"\n")
    print(f"P156 mounted evidence: {out/'summary.json'}")
    return int(report["outcome"]!="pass")


if __name__=="__main__":
    raise SystemExit(main())
