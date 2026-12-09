#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the opt-in programmable coherent route with the exact mounted model."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sys
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
STOCK_RUNNER = HERE / "run_p2_guarded_rs_single_die.py"
P152_PRODUCT_RECIPE = ROOT / "hw/scripts/derive_p2_guarded_rs_single_die_autonomous.py"
P152_BOARD_RECIPE = HERE / "derive_p152_autonomous_board.py"
P153_CADENCE_RECIPE = ROOT / "hw/scripts/derive_p153_programmable_cadence.py"
P154_PRODUCT_RECIPE = HERE / "derive_p154_programmable_coherent.py"
P154_DRIVER_RECIPE = HERE / "derive_p154_programmable_driver.py"
P152_DRIVER = HERE / "tb_p2_guarded_rs_single_die_autonomous_top.cpp"
P150_OWNER = ROOT / "hw/rtl/hbm3e/VX_hbm3e_rs_background_span_owner.sv"
EXPECTED_PROJECTED = {"product": "4033c3bf3f8037dad9d9f410fa17502e332955cc66af42e766ad56135178f5e8",
                      "board": "8b54fd591eb7d0bd75f2b020963193c4e0148de0a585a51e95a88bcd0dd632a3",
                      "driver": "501951ebae048a106ce11caa1772b428444fdd7c2aa28161c04298eb8d8e1226"}
RECIPE_PINS = {P152_PRODUCT_RECIPE: "c42622f574169f20f75fd3a52f4877edda7583e88fe3c7c5e6ebeae6dc26f6d6",
               P152_BOARD_RECIPE: "50aa661b5245b39ce64a20d4f087d8f10e8fda50a2c43dafa4e0a7f0e402e66c",
               P153_CADENCE_RECIPE: "1ce6f01d5eddab6c6b31eb5aeab95687084a1000659545e09d036810d5e73cf0",
               P154_PRODUCT_RECIPE: "afaf9ab24873f9d31f645f67e53df861c4c0c14e78a47c1344e661ce013aa6e9",
               P154_DRIVER_RECIPE: "8eeb57d2c3c3500cd0e3da830361fc2ec738116361926308395ed4ad7b6f518b",
               P150_OWNER: "6b1940a152d0888145217726703563fc9062bacdf502adc9dda930336a09386a",
               P152_DRIVER: "714c2acd9973eab64f423bf4bbad8993739e5993d546888d61cd65d493968e48"}
DIRECT = {
    "mode_sha256": "d866321f4c72fefca3e344e6cbbf587074bcd841518967ca50ebde8ed6c79812",
    "ordered_hdl_sha256": "11f6598af86f7875e863c704cb5478bcd878d6eaaa25fdd1f3e61c8f75d65136",
    "verilator_opened_ledger_sha256": "b49c2a2144ff24e7ca32fcbc4ec14a24505cddc7141f9c74efa1fd7967f7ffd8",
    "cpp_dependency_ledger_sha256": "d891fa83f9481d0d0f638ba8f56002e9b189893213169203369b38366db823d8"
}
PACKAGE = ROOT / "hw/dv/hbm_de"
LEAF_ROLE = "hw/rtl/hbm3e/VX_hbm3e_rs_patrol_window_lease.sv"
CADENCE_ROLE = "p154-cadence/VX_hbm3e_rs_background_programmable_span_owner.sv"
PRODUCT_ROLE = "p154-product/VX_p2_guarded_rs_single_die_programmable_top.sv"
BOARD_ROLE = "p154-board/tb_p2_guarded_rs_single_die_programmable_top.sv"
DRIVER_ROLE = "p154-driver/tb_p2_guarded_rs_single_die_programmable_top.cpp"
TOP = Path(BOARD_ROLE).stem
MODEL = "V" + TOP


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(cond, context):
    if not cond:
        raise ValueError(context)


def load_context(out, args, report):
    raw=STOCK_RUNNER.read_bytes()
    require(sha(raw)=="4ccee496f585ccf666706b1a4a536b23ec2e8a6a1ec27f445cd842a7841d5e96",
            "frozen coherent build policy changed")
    old={"__file__":str(STOCK_RUNNER),"__name__":"_p154_exact_p114"}
    exec(compile(raw,str(STOCK_RUNNER),"exec",dont_inherit=True),old)
    require(old["ROOT"]==ROOT,"wrong checkout root")
    span,backing=old["read_policy"](old["SPAN"]),old["read_policy"](old["BACKING"])
    roles,paths,pins=old["inventory"](backing,span,old["release_seal"]())
    _,_,_,git,python=span.configure_tools(args)[0]
    for k,v in RECIPE_PINS.items():
        require(old["regular"](k)==k and old["digest"](k)==v,"changed named fixture source")
        role=k.relative_to(ROOT).as_posix()
        paths[role],pins[role]=k,v
    leaf=ROOT/LEAF_ROLE
    require(old["digest"](old["regular"](leaf))=="833bfa254d7491038f38ab1eb6ef64aa2ecc1770dbfd42f6d65c30da6ae9bfdb",
            "verified P153 lease changed")
    paths[LEAF_ROLE],pins[LEAF_ROLE]=leaf,old["digest"](leaf)
    runner=Path(__file__).resolve()
    paths[runner.relative_to(ROOT).as_posix()]=runner
    pins[runner.relative_to(ROOT).as_posix()]=old["digest"](runner)
    prep=out/"source"
    prep.mkdir()
    sub_report={"steps":{},"storage":{}}
    report["projection"]=sub_report
    old["PLAN"]=("git-root-before","git-head-before","git-status-before","git-index-before",
                 "configure-config","configure-types","derive-p91-span","derive-p58-addr26",
                 "derive-p58-addr26-manifest","project-p152-product","project-p152-board",
                 "project-p153-cadence","project-p154-coherent","project-p154-driver")
    gate=old["Gate"](prep,sub_report,span)
    head=old["checkout"](gate,git,paths,"before")
    report["checkout_head"]=head
    project,config,generated=old["prepare_sources"](gate,python,paths,pins,backing,span)
    def make_projection(label,recipe,args,directory,expected):
        result=gate.step(label,(python,"-B",recipe,*args,"--out-dir",directory))
        metadata=json.loads(result)
        for name,pinned in expected.items():
            path=directory/name
            require(path.resolve(strict=True)==path and old["digest"](path)==pinned,
                    "unexpected projected byte identity: "+name)
        return metadata
    prev_dir=prep/"p152-prod"
    p152_top=prev_dir/"VX_p2_guarded_rs_single_die_autonomous_top.sv"
    make_projection("project-p152-product",P152_PRODUCT_RECIPE,
                    ("--source",paths[old["PRODUCT"]],"--owner",P150_OWNER,
                     "--backing",paths[backing.PRODUCT.as_posix()]),prev_dir,
                    {p152_top.name:"7883f1643311c9663d02a1bd9c923179858e6447586d872fd7a383138d7b0f70"})
    prev_board_dir=prep/"p152-board"
    p152_board=prev_board_dir/"tb_p2_guarded_rs_single_die_autonomous_top.sv"
    make_projection("project-p152-board",P152_BOARD_RECIPE,
                    ("--source",paths[old["BOARD"]],"--product",p152_top),prev_board_dir,
                    {p152_board.name:"64eb43373952f6418716957524f4aae7d40b36f62824cfe9b42bb83d84197ddd"})
    cadence_dir=prep/"p153-cadence"
    cadence=cadence_dir/Path(CADENCE_ROLE).name
    make_projection("project-p153-cadence",P153_CADENCE_RECIPE,("--stock",P150_OWNER,"--lease",leaf),
                    cadence_dir,{cadence.name:"7dc6ea36650ae9fd0e77c4e5fd4deeb161718d14d7fc9b101fb0b31b80fced9a"})
    product_dir=prep/"p154-coherent"
    product=product_dir/Path(PRODUCT_ROLE).name
    board=product_dir/Path(BOARD_ROLE).name
    joined=make_projection("project-p154-coherent",P154_PRODUCT_RECIPE,
                           ("--stock-product",p152_top,"--stock-board",p152_board,"--cadence",cadence),product_dir,
                           {product.name:EXPECTED_PROJECTED["product"],board.name:EXPECTED_PROJECTED["board"]})
    driver_dir=prep/"p154-driver"
    driver=driver_dir/Path(DRIVER_ROLE).name
    dmeta=make_projection("project-p154-driver",P154_DRIVER_RECIPE,("--source",P152_DRIVER),driver_dir,
                          {driver.name:EXPECTED_PROJECTED["driver"]})
    require(joined["inverse_verified"] and dmeta["inverse_verified"],"projection loses frozen inverse")
    old["require"](tuple(gate.steps)==old["PLAN"],"incomplete named projection steps")
    project.postflight()
    compiled=paths|generated
    hdl={r: {"path":str(compiled[r]),"sha256":old["digest"](compiled[r])} for r in roles}
    require(old["ledger"]({r:v["sha256"] for r,v in hdl.items()},ordered=True)==old["release_seal"]()["ordered_hdl_sha256"],
            "frozen HDL configuration drift")
    _,_,inc=old["arguments"](roles,compiled,config)
    manifest={"source_roles":{r:{"path":str(p),"sha256":pins[r]} for r,p in paths.items()},
              "hdl_order":hdl,"include_roots":[str(x) for x in inc],
              "p150_owner":{"path":str(leaf),"sha256":pins[LEAF_ROLE]}}
    args.product,args.board,args.driver=product,board,driver
    manifest["cadence"]=str(cadence)
    args.product_sha256,args.board_sha256,args.driver_sha256=(EXPECTED_PROJECTED[name]
                                                           for name in ("product","board","driver"))
    args.lint_only=False
    return manifest,old,span,git,head,paths,project


def all_opens(raw, command, paths, pins, digest_file):
    rows = raw.splitlines()
    require([row for row in rows if row.startswith("C ")] ==
            ['C "' + " ".join(map(str, command)) + '"'], "different actual translation argv")
    inverse = {str(p): role for role, p in paths.items()}
    require(len(inverse) == len(paths), "aliased source roles")
    result = {}
    for line in rows:
        if not line.startswith("S "):
            continue
        row = shlex.split(line)
        require(len(row) == 9 and row[0] == "S" and all(x.isdecimal() for x in row[1:7])
                and row[-1] in inverse, "unbound source input")
        role = inverse[row[-1]]
        path = paths[role]
        require(role not in result and path.stat().st_size == int(row[1]) and digest_file(path) == pins[role],
                f"changed or repeated input: {role}")
        result[role] = pins[role]
    require(result.keys() == paths.keys(), "actual frontend dropped a pinned source")
    return result


def run(args, out, report):
    require(isinstance(DIRECT,dict),"measured direct evidence has not been sealed")
    manifest,old,span,git,head,tracked,project=load_context(out,args,report)
    digest_file = old["digest"]
    files = {role: Path(v["path"]) for role, v in manifest["source_roles"].items()}
    input_pins = {role: v["sha256"] for role, v in manifest["source_roles"].items()}
    require(old["stamp"](files) == input_pins, "original tracked source pins changed")
    for role, path, expected in ((PRODUCT_ROLE, args.product, args.product_sha256),
                                 (BOARD_ROLE, args.board, args.board_sha256),
                                 (DRIVER_ROLE, args.driver, args.driver_sha256)):
        if path is None and role == DRIVER_ROLE and args.lint_only:
            continue
        require(path is not None and path.is_absolute() and path.resolve(strict=True) == path
                and path.name == Path(role).name and digest_file(path) == expected,
                f"expected exact regular {role}")
        files[role], input_pins[role] = path, expected
    leaf = manifest["p150_owner"]
    files[LEAF_ROLE] = Path(leaf["path"])
    input_pins[LEAF_ROLE] = leaf["sha256"]
    require(digest_file(files[LEAF_ROLE]) == input_pins[LEAF_ROLE], "frozen P153 lease changed")
    source_order = list(manifest["hdl_order"])
    require(tuple(source_order[-2:]) == (old["PRODUCT"], old["BOARD"]), "unexpected wrapper/board tail")
    for role in source_order[:-2]:
        item = manifest["hdl_order"][role]
        files[role] = Path(item["path"])
        input_pins[role] = item["sha256"]
    files[CADENCE_ROLE]=Path(manifest["cadence"])
    input_pins[CADENCE_ROLE]="7dc6ea36650ae9fd0e77c4e5fd4deeb161718d14d7fc9b101fb0b31b80fced9a"
    hdl = (*source_order[:-2], LEAF_ROLE, CADENCE_ROLE, PRODUCT_ROLE, BOARD_ROLE)
    require(len(hdl) == len(set(hdl)) == 119, "unexpected ordered HDL roles")
    require(old["stamp"](files) == input_pins, "missing pinned physical input")

    commands, tools, tool_pins = span.configure_tools(SimpleNamespace(verilator=args.verilator, make=args.make))
    verilator, make, cxx, _, _ = commands
    for role, (absolute, expected) in old["HOST_ADDITIONS"].items():
        path = Path(absolute)
        require(span.executable(role) == path, f"changed host program {role}")
        tools[role], tool_pins[role] = path, expected
    for role, expected in old["AUX_RUNTIME"].items():
        path = old["regular"](verilator.parent.parent / role.removeprefix("verilator/"))
        tools[role], tool_pins[role] = path, expected
    require(span.fingerprints(tools) == tool_pins, "changed tool fingerprints")
    report.update(staged_inputs_sha256=input_pins, tool_sha256=tool_pins,
                  ordered_hdl_sha256=old["ledger"]({k: input_pins[k] for k in hdl}, ordered=True))
    old.update(TOP=TOP, MODEL=MODEL, DRIVER=DRIVER_ROLE,
               PLAN=("verilator-version", "lint") if args.lint_only else
                    ("verilator-version", "lint", "translate", "driver-syntax", "compile-split", "list-thin-archive", "simulate-mounted",
                     "git-root-after","git-head-after","git-status-after","git-index-after"))
    gate = old["Gate"](out, report, span)
    report["plan"] = list(old["PLAN"])
    require(gate.step("verilator-version", (verilator, "--version"), timeout=10) == span.VERILATOR_VERSION+"\n",
            "pinned Verilator version mismatch")
    inc = manifest["include_roots"]
    common = ("--language", "1800-2012", *old["ASSERTIONS"], "-Wall", "-Wno-fatal",
              *old["XLEN_MACROS"], "-y", ROOT / "hw/rtl/libs", "+libext+.sv", *("-I" + path for path in inc),
              "--top-module", TOP)
    positions = tuple(files[k] for k in hdl)
    checker = lambda raw: old["frontend_warnings"](raw, files, input_pins, span.no_diagnostics)
    lint = (*common, "--lint-only", "--Mdir", "lint.obj", *positions)
    gate.step("lint", (verilator, *lint), timeout=120, parser=checker, limit=old["TRANSLATION_CAP"])
    if args.lint_only:
        require(old["stamp"](files) == input_pins, "changed after contextual lint")
        return
    flags = old["NATIVE_CFLAGS"] + " -I" + str(PACKAGE)
    trans = ("--cc", "--exe", "--output-split", "20000", *common, "--Mdir", "obj", "-CFLAGS", flags,
             *positions, files[DRIVER_ROLE])
    gate.step("translate", (verilator, *trans), timeout=120, parser=checker, limit=old["TRANSLATION_CAP"])
    obj = out / "obj"
    verfiles = old["regular"](obj / (MODEL+"__verFiles.dat"))
    active_paths = {role: files[role] for role in (*hdl,*old["IMPLICIT"])}
    active_pins = {role: input_pins[role] for role in active_paths}
    for k, v in span.VERILATOR_OPENED.items():
        role = "verilator/"+k
        active_paths[role], active_pins[role] = tools[role], v
    require(len(active_paths) == 137, "unexpected total open roles")
    opens = all_opens(verfiles.read_text(), trans, active_paths, active_pins, digest_file)
    report["verilator_opened_inputs"] = opens
    report["verilator_opened_ledger_sha256"] = old["ledger"](opens)
    vr = verilator.parent.parent / "share/verilator/include"
    gate.step("driver-syntax", (cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-fsyntax-only",
                               "-I"+str(obj), "-I"+str(PACKAGE), "-isystem", vr,
                               "-isystem", vr/"vltstd", files[DRIVER_ROLE]), timeout=60)
    groups = old["class_sources"]((obj / (MODEL+"_classes.mk")).read_text())
    report["split_class_groups"] = groups
    model = old["model_files"](obj, groups)
    before = old["stamp"](model)
    makefile = out / "split-no-pch.mk"
    require(sha(old["MAKE_FRAGMENT"].encode()) == old["MAKE_FRAGMENT_SHA256"], "changed no-PCH recipe")
    makefile.write_text(old["MAKE_FRAGMENT"])
    require(not list(obj.glob("*.verilator_deplist.tmp")), "preexisting archive accumulator")
    ar = tools["ar"]
    argv = (make, "-j1", "-f", MODEL+".mk", "-f", makefile, "VM_DEFAULT_RULES=0",
            "VM_PARALLEL_BUILDS=1", "OBJCACHE=", "CXX="+str(cxx), "LINK="+str(cxx), "AR="+str(ar)+" --thin",
            MODEL+"__ALL.a", MODEL)
    raw = gate.step("compile-split", argv, cwd=obj, timeout=1200)
    compiled = []
    for line in raw.splitlines():
        if line.startswith(str(cxx)+" "):
            words = shlex.split(line)
            if "-c" in words:
                require("-MMD" in words and "-std=c++17" in words and words.count("-o")==1,
                        "unexpected C++ compile recipe")
                compiled.append(words[words.index("-o")+1])
    names = [*groups["fast"], *groups["slow"], *groups["global"],TOP]
    require(len(compiled) == len(set(compiled)) == len(names) and set(compiled) == {n+".o" for n in names},
            "missing separate C++ source compilation")
    require(not any(p.suffix in (".gch",".pch") or p.name.endswith("__ALL.cpp") for p in obj.iterdir())
            and old["stamp"](model) == before and not list(obj.glob("*.verilator_deplist.tmp")), "changed model sources")
    seen = gate.step("list-thin-archive", (ar,"t",MODEL+"__ALL.a"), cwd=obj, timeout=30).splitlines()
    binary, archive = (old["regular"](obj/name) for name in (MODEL,MODEL+"__ALL.a"))
    with archive.open("rb") as f:
        require(f.read(8) == b"!<thin>\n" and seen == [n+".o" for n in groups["fast"]+groups["slow"]],
                "unexpected split archive membership")
    with binary.open("rb") as f:
        require(f.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "not executable ELF")
    deps, dep_hash, used = old["dependency_rows"](obj, groups, files, tools)
    report.update(cpp_dependencies=deps, cpp_dependency_ledger_sha256=dep_hash,
                  binary_sha256=digest_file(binary), thin_archive_sha256=digest_file(archive))
    watched = {**model, **used, "binary":binary, "archive":archive, "makefile":makefile}
    bound = old["stamp"](watched)
    text = gate.step("simulate-mounted", (binary,), timeout=90)
    require(text.count("PASS "+TOP.removeprefix("tb_").removesuffix("_top"))==1,
            "missing or ambiguous mounted observation")
    require(old["checkout"](gate,git,tracked,"after")==head and tuple(gate.steps) == old["PLAN"] and old["stamp"](watched) == bound and old["stamp"](files) == input_pins
            and span.fingerprints(tools) == tool_pins, "source changed after receipt")
    report["mode_sha256"] = sha(text.encode())
    require(report["mode_sha256"]==DIRECT["mode_sha256"] and
            report["ordered_hdl_sha256"]==DIRECT["ordered_hdl_sha256"] and
            report["verilator_opened_ledger_sha256"]==DIRECT["verilator_opened_ledger_sha256"] and
            report["cpp_dependency_ledger_sha256"]==DIRECT["cpp_dependency_ledger_sha256"],
            "fresh mounted proof differs from measured direct scope")
    project.postflight()


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--out-dir",type=Path,required=True)
    cli.add_argument("--verilator",default="verilator")
    cli.add_argument("--make",default="make")
    args=cli.parse_args()
    out=args.out_dir.resolve()
    require(out.is_dir() and not out.is_relative_to(ROOT) and not any(out.iterdir()),
            "output must be an empty directory outside the checkout")
    report = {"target":"wave16-p2-guarded-rs-programmable","steps":{},"storage":{}}
    try:
        run(args,out,report)
    except (KeyError,ValueError,OSError,RuntimeError) as e:
        report.update(outcome="fail", detail=str(e))
        print(e,file=sys.stderr)
    else:
        report["outcome"] = "pass"
    (out/"summary.json").write_text(json.dumps(report,indent=2)+"\n")
    print(f"P154 mounted evidence: {out / 'summary.json'}")
    return int(report["outcome"]!="pass")


if __name__=="__main__":
    sys.exit(main())
