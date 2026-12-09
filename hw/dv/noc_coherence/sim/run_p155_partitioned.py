#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reproduce the opt-in partitioned coherent patrol and its cross-row denial."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
REFERENCE = "hw/dv/noc_coherence/sim/run_p154_programmable.py"
SELECTOR = "hw/rtl/hbm3e/VX_hbm3e_rs_patrol_aperture_select.sv"
CADENCE = "p155-cadence/VX_hbm3e_rs_background_partitioned_span_owner.sv"
PROFILE = "p2_guarded_rs_single_die_partitioned"
TOP = "tb_" + PROFILE + "_top"
PRODUCT = "p155-product/VX_" + PROFILE + "_top.sv"
BOARD = "p155-board/" + TOP + ".sv"
DRIVER = "p155-driver/" + TOP + ".cpp"
DV = "hw/dv/noc_coherence/sim/"
RECIPE = {name: DV + "derive_p155_" + name + ".py" for name in
          ("aperture_cadence", "partitioned_coherent", "partitioned_driver")}
PINS = {
    REFERENCE: "7c09fd8827f6da423da25c5d266e9d0713a3cf79692409de94acf2582c94a633",
    SELECTOR: "ed44af2b6ddb9aa8d673ed78892c544b144be3183dbbc12299856beca9867705",
    RECIPE["aperture_cadence"]: "4a7de50edf7b120677b147d18c54ead8ae1b7173d61006f4fe2d1069a26782f8",
    RECIPE["partitioned_coherent"]: "b65d4b535fddfd07b0f576ecd6b6a7a103e23c9dcb5415248aebcb4325974e88",
    RECIPE["partitioned_driver"]: "b8595060c70c257763eb04ddc3f9ce7fbd3a7d323d0d72853999a35e09fadf94",
    CADENCE: "887df3e5ffd65c00faaad4d80cfdfe8da351f43e85ca721a32638d1a50bdb66b",
    PRODUCT: "984ba57e579c45690a3804fd74378ec8c4ffb170357a23a2ac3eca39b889d015",
    BOARD: "d2610670ebe7ca04761bf1c979e85e0fe8c3e8aaa580ceb6b54481aa7e25fd34",
    DRIVER: "f8f46b86025ab6b2f4812c56869aeb231d86300d3333a6779cb2b875a97d7210",
}
# Set only from the completed direct P155 scope, never from anticipated counts.
DIRECT = {
    "compiler_dependency_count": 167,
    "compiler_prerequisite_ledger_sha256": "342a74a8f70500efa540be199946c446eaefe0ad6695f858630d991be12eaccb",
    "crossing_denial_stdout_sha256": "2172cb90338830f54516771387f3860702d57fb0250cafbdba77e179f1257e76",
    "header_sha256": "15b76438fbeb05f2e5ad9fc1e2d15c46a491f3815fd5f32f0eacdc6809651998",
    "mode_sha256": "fa110bbf527e66f2656f99413efd6ee5cdea62b61ef729e863a3fffdf4de5179",
    "ordered_hdl_sha256": "3ee0c2341fd2595ba9e43fcdebc44d28e70f0d1458232918698b6f818b134225",
    "thin_member_count": 164,
    "verilator_opened_ledger_sha256": "a80775364c93a586646f6eb8444f4b61e564460214e8fa921e33080af1637c9f"
}


def require(test, why):
    if not test:
        raise ValueError(why)


def digest(path):
    require(path.resolve(strict=True) == path and path.is_file(), f"not an exact regular role: {path.name}")
    return sha256(path.read_bytes()).hexdigest()


def load(args, out, report):
    p154_path = ROOT / REFERENCE
    source = p154_path.read_bytes()
    require(p154_path.resolve(strict=True) == p154_path and sha256(source).hexdigest() == PINS[REFERENCE],
            "published P154 build policy changed")
    p154 = {"__file__": str(p154_path), "__name__": "_p155_pinned_p154"}
    exec(compile(source, str(p154_path), "exec", dont_inherit=True), p154)
    ancestor_out = out / "ancestors"
    ancestor_out.mkdir()
    ancestor = {"steps": {}, "storage": {}}
    report["ancestor_projection"] = ancestor
    old_args = SimpleNamespace(verilator=args.verilator, make=args.make)
    plan, old, span, git, head, tracked, project = p154["load_context"](ancestor_out, old_args, ancestor)
    require(head == ancestor["checkout_head"], "P154 ancestor checkout mismatch")
    commands, tools, pins = span.configure_tools(args)
    originals = {role: ROOT / role for role in (REFERENCE, SELECTOR, *RECIPE.values())}
    require(all(digest(path) == PINS[role] for role, path in originals.items()), "named P155 source changed")
    tracked = tracked | originals | {Path(__file__).relative_to(ROOT).as_posix(): Path(__file__)}
    for role, (absolute, expected) in old["HOST_ADDITIONS"].items():
        tool = Path(absolute)
        require(span.executable(role) == tool, f"unexpected compiler tool {role}")
        tools[role], pins[role] = tool, expected
    for role, expected in old["AUX_RUNTIME"].items():
        tools[role] = old["regular"](commands[0].parent.parent / role.removeprefix("verilator/"))
        pins[role] = expected
    require(span.fingerprints(tools) == pins, "changed native tool fingerprints")
    inherited = {key: Path(value["path"]) for key, value in plan["source_roles"].items()}
    p154_derived = {key: Path(value) for key, value in
                    (("cadence", plan["cadence"]), ("product", old_args.product),
                     ("board", old_args.board), ("driver", old_args.driver))}
    inherited_pins = {role: data["sha256"] for role, data in plan["source_roles"].items()}
    require(old["stamp"](inherited) == inherited_pins, "ancestor input mutated")
    p154_expected = p154["EXPECTED_PROJECTED"] | {"cadence": "7dc6ea36650ae9fd0e77c4e5fd4deeb161718d14d7fc9b101fb0b31b80fced9a"}
    require(all(digest(path) == p154_expected[key] for key, path in p154_derived.items()),
            "ancestor projection changed")
    return p154, plan, old, span, git, head, tracked, project, commands, tools, pins, inherited, p154_derived


def run(args, out, report):
    require(isinstance(DIRECT, dict), "direct integrated evidence is not sealed")
    p154, ctx, old, span, git, head, tracked, project, commands, tools, pins, files, ancestor = load(args, out, report)
    before = [f"git-{x}-before" for x in ("root", "head", "status", "index")]
    after = [f"git-{x}-after" for x in ("root", "head", "status", "index")]
    stages = (*before, "project-cadence", "project-coherent", "project-driver", "verilator-version",
              "lint", "translate", "driver-syntax", "compile-split", "list-thin-archive",
              "simulate-mounted", "simulate-crossing-denial", *after)
    old.update(TOP=TOP, MODEL="V"+TOP, DRIVER=DRIVER, PLAN=stages)
    gate = old["Gate"](out, report, span)
    require(old["checkout"](gate, git, tracked, "before") == head, "source identity changed before P155")
    report["checkout_head"] = head
    root = out / "derived"
    root.mkdir()
    generated = {role: root / role for role in (CADENCE, PRODUCT, BOARD, DRIVER)}
    # The coherent projector emits product and passive board together.
    generated[BOARD] = generated[PRODUCT].parent / generated[BOARD].name
    project_commands = (
        ("project-cadence", "aperture_cadence", "--cadence", ancestor["cadence"],
         "--selector", ROOT / SELECTOR, "--out-dir", generated[CADENCE].parent),
        ("project-coherent", "partitioned_coherent", "--programmable-product", ancestor["product"],
         "--programmable-board", ancestor["board"], "--partitioned-cadence", generated[CADENCE],
         "--out-dir", generated[PRODUCT].parent),
        ("project-driver", "partitioned_driver", ancestor["driver"], generated[DRIVER].parent),
    )
    for stage, recipe, *argv in project_commands:
        raw = gate.step(stage, (commands[4], "-B", ROOT / RECIPE[recipe], *argv), timeout=60)
        if recipe != "partitioned_driver":
            require(json.loads(raw)["inverse_verified"] is True, "projector lost exact inverse")

    require(all(digest(path) == PINS[role] for role, path in generated.items()), "generated role drifted")
    stock_order = tuple(ctx["hdl_order"])
    require(stock_order[-2:] == (old["PRODUCT"], old["BOARD"]), "changed stock coherent order")
    files.update(tracked)
    files.update({role: Path(ctx["hdl_order"][role]["path"]) for role in stock_order[:-2]})
    files.update(generated)
    lease = p154["LEAF_ROLE"]
    hdl = (*stock_order[:-2], lease, SELECTOR, CADENCE, PRODUCT, BOARD)
    bound = old["stamp"](files)
    ancestor_pin = old["stamp"](ancestor)
    require(len(set(hdl)) == len(hdl) == 120, "unexpected HDL role count")
    ledger = old["ledger"]({role: bound[role] for role in hdl}, ordered=True)
    require(ledger == DIRECT["ordered_hdl_sha256"], "ordered HDL differs from measured direct scope")
    report.update(ordered_hdl_sha256=ledger, staged_inputs_sha256=bound, tool_sha256=pins)
    verilator, _, cxx, _, _ = commands
    gate.step("verilator-version", (verilator, "--version"), timeout=10,
              exact_stdout=sha256((span.VERILATOR_VERSION + "\n").encode()).hexdigest())
    inc = ctx["include_roots"]
    common = ("--language", "1800-2012", *old["ASSERTIONS"], "-Wall", "-Wno-fatal",
              *old["XLEN_MACROS"], "-y", ROOT / "hw/rtl/libs", "+libext+.sv",
              *("-I" + p for p in inc), "--top-module", TOP)
    ordered = tuple(files[role] for role in hdl)
    diagnostics = lambda raw: old["frontend_warnings"](raw, files, bound, span.no_diagnostics)
    gate.step("lint", (verilator,*common,"--lint-only","--Mdir","lint.obj",*ordered),
              timeout=120,parser=diagnostics,limit=old["TRANSLATION_CAP"])
    pkg = ROOT / "hw/dv/hbm_de"
    trans = ("--cc","--exe","--output-split","20000",*common,"--Mdir","obj","-CFLAGS",
             old["NATIVE_CFLAGS"]+" -I"+str(pkg),*ordered,files[DRIVER])
    gate.step("translate", (verilator,*trans),timeout=120,parser=diagnostics,limit=old["TRANSLATION_CAP"])
    obj, model = out / "obj", "V"+TOP
    opened = {role: files[role] for role in (*hdl,*old["IMPLICIT"])}
    open_pins = {role: bound[role] for role in opened}
    for key, value in span.VERILATOR_OPENED.items():
        role = "verilator/" + key
        opened[role], open_pins[role] = tools[role], value
    require(len(opened)==138, "unexpected exact frontend open count")
    raw = old["regular"](obj/(model+"__verFiles.dat")).read_text()
    opened_ledger = p154["all_opens"](raw, trans, opened, open_pins, old["digest"])
    opens_hash = old["ledger"](opened_ledger)
    require(opens_hash == DIRECT["verilator_opened_ledger_sha256"], "actual frontend opens drifted")
    report.update(verilator_opened_inputs=opened_ledger,verilator_opened_ledger_sha256=opens_hash)
    vr = verilator.parent.parent/"share/verilator/include"
    gate.step("driver-syntax",(cxx,"-std=c++17","-Wall","-Wextra","-Werror","-fsyntax-only",
                              "-I"+str(obj),"-I"+str(pkg),"-isystem",vr,"-isystem",vr/"vltstd",files[DRIVER]), timeout=60)
    groups = old["class_sources"]((obj/(model+"_classes.mk")).read_text())
    binary, watched = old["compile_graph"](gate,obj,commands,files,tools,groups,DIRECT)
    exact = old["stamp"](watched)
    gate.step("simulate-mounted",(binary,),timeout=90,exact_stdout=DIRECT["mode_sha256"])
    gate.step("simulate-crossing-denial",(binary,"crossing-denied"),timeout=90,
              exact_stdout=DIRECT["crossing_denial_stdout_sha256"])
    require(old["checkout"](gate,git,tracked,"after")==head and tuple(gate.steps)==stages,
            "checkout changed or incomplete proof")
    require(old["stamp"](watched)==exact and old["stamp"](files)==bound and old["stamp"](ancestor)==ancestor_pin
            and span.fingerprints(tools)==pins, "source, tool, or object changed across native execution")
    project.postflight()


def main():
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument("--out-dir",type=Path,required=True)
    parser.add_argument("--verilator",default="verilator")
    parser.add_argument("--make",default="make")
    args=parser.parse_args()
    out=args.out_dir.resolve()
    require(out.is_dir() and not out.is_relative_to(ROOT) and not any(out.iterdir()), "expected empty out-of-tree directory")
    report={"target":"wave16-p2-guarded-rs-partitioned","steps":{},"storage":{}}
    try:
        run(args,out,report)
    except (KeyError,ValueError,OSError,RuntimeError) as exc:
        report.update(outcome="fail",detail=str(exc))
    else:
        report["outcome"]="pass"
    (out/"summary.json").write_text(json.dumps(report,indent=2)+"\n")
    print(f"P155 mounted evidence: {out/'summary.json'}")
    return int(report["outcome"]!="pass")


if __name__=="__main__":
    raise SystemExit(main())
