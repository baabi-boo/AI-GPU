#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Actual P152 contextual RTL and native preflight from pinned sources."""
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
PROD_RECIPE = ROOT / "hw/scripts/derive_p2_guarded_rs_single_die_autonomous.py"
BOARD_RECIPE = HERE / "derive_p152_autonomous_board.py"
TRACKED_DRIVER = HERE / "tb_p2_guarded_rs_single_die_autonomous_top.cpp"
EXPECTED_PROJECTED = {"product": "7883f1643311c9663d02a1bd9c923179858e6447586d872fd7a383138d7b0f70",
                      "board": "64eb43373952f6418716957524f4aae7d40b36f62824cfe9b42bb83d84197ddd",
                      "driver": "714c2acd9973eab64f423bf4bbad8993739e5993d546888d61cd65d493968e48"}
RECIPE_PINS = {PROD_RECIPE: "c42622f574169f20f75fd3a52f4877edda7583e88fe3c7c5e6ebeae6dc26f6d6",
               BOARD_RECIPE: "50aa661b5245b39ce64a20d4f087d8f10e8fda50a2c43dafa4e0a7f0e402e66c", TRACKED_DRIVER: EXPECTED_PROJECTED["driver"]}
DIRECT = {
    "ordered_hdl_sha256": "7eee25934d2224967c4a8376949e53cd95fa0cef6e4f323317d50ae03681d5f7",
    "verilator_opened_ledger_sha256": "e26b4223850b346b8977cffe268f524aec3fcd822455b98afa2429880669c637",
    "cpp_dependency_ledger_sha256": "5ad95f8683a54156beb68b9715e4f732261b31ea6c31a5c3401b992be0dea2a0",
    "mode_sha256": "b08964c1ee418758064f68c26497854507972a80a7d769689273d88f2a086692"
}
PACKAGE = ROOT / "hw/dv/hbm_de"
LEAF_ROLE = "hw/rtl/hbm3e/VX_hbm3e_rs_background_span_owner.sv"
PRODUCT_ROLE = "p152-product/VX_p2_guarded_rs_single_die_autonomous_top.sv"
BOARD_ROLE = "p152-board/tb_p2_guarded_rs_single_die_autonomous_top.sv"
DRIVER_ROLE = "p152-driver/tb_p2_guarded_rs_single_die_autonomous_top.cpp"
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
    old={"__file__":str(STOCK_RUNNER),"__name__":"_p152_exact_p114"}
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
    require(old["digest"](old["regular"](leaf))=="6b1940a152d0888145217726703563fc9062bacdf502adc9dda930336a09386a",
            "verified P150 cadence changed")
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
                 "derive-p58-addr26-manifest","project-p152-product","project-p152-board")
    gate=old["Gate"](prep,sub_report,span)
    head=old["checkout"](gate,git,paths,"before")
    report["checkout_head"]=head
    project,config,generated=old["prepare_sources"](gate,python,paths,pins,backing,span)
    product_dir=prep/"p152-prod"
    product_json=gate.step("project-p152-product",(python,"-B",PROD_RECIPE,"--source",paths[old["PRODUCT"]],
                           "--owner",leaf,"--backing",paths[backing.PRODUCT.as_posix()],"--out-dir",product_dir))
    product=product_dir/Path(PRODUCT_ROLE).name
    require(json.loads(product_json) and old["digest"](product)==EXPECTED_PROJECTED["product"],
            "compiled product projector result changed")
    board_dir=prep/"p152-board"
    board_json=gate.step("project-p152-board",(python,"-B",BOARD_RECIPE,"--source",paths[old["BOARD"]],
                         "--product",product,"--out-dir",board_dir))
    board=board_dir/Path(BOARD_ROLE).name
    board_meta=json.loads(board_json)
    require(board_meta["inverse"] is True and board_meta["edit_sites"]==5
            and board_meta["board_sha256"]==old["digest"](board)==EXPECTED_PROJECTED["board"],
            "compiled passive board projector result changed")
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
    args.product,args.board,args.driver=product,board,TRACKED_DRIVER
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
    require(digest_file(files[LEAF_ROLE]) == input_pins[LEAF_ROLE], "frozen P150 owner changed")
    source_order = list(manifest["hdl_order"])
    require(tuple(source_order[-2:]) == (old["PRODUCT"], old["BOARD"]), "unexpected wrapper/board tail")
    for role in source_order[:-2]:
        item = manifest["hdl_order"][role]
        files[role] = Path(item["path"])
        input_pins[role] = item["sha256"]
    hdl = (*source_order[:-2], LEAF_ROLE, PRODUCT_ROLE, BOARD_ROLE)
    require(len(hdl) == len(set(hdl)) == 118, "unexpected ordered HDL roles")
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
    require(len(active_paths) == 136, "unexpected total open roles")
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
    report = {"target":"wave16-p2-guarded-rs-autonomous","steps":{},"storage":{}}
    try:
        run(args,out,report)
    except (KeyError,ValueError,OSError,RuntimeError) as e:
        report.update(outcome="fail", detail=str(e))
        print(e,file=sys.stderr)
    else:
        report["outcome"] = "pass"
    (out/"summary.json").write_text(json.dumps(report,indent=2)+"\n")
    print(f"P152 mounted evidence: {out / 'summary.json'}")
    return int(report["outcome"]!="pass")


if __name__=="__main__":
    sys.exit(main())
