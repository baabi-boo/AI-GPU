#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify the second destination-read quarantine. Keep simulation and formal receipts separate."""

import argparse
import os
from pathlib import Path
import re
import runpy
import shutil
import sys

HERE = Path(__file__).resolve()
DV = HERE.parent
COMMON = runpy.run_path(str(DV / "run_second_source_owners.py"))
RTL = COMMON["RTL"]
OWNER = RTL / "VX_dxa_v2_second_read_failure_owner.sv"
TB = DV / "tb_second_read_failure.sv"
FORMAL = DV / "formal_second_read_failure.sv"
SEEDS = (1, 462, 398141, 2147483647)
DEPTH = 20
PROPERTIES = {
    "actual_drain", "broken_scope", "collateral_recorded", "extra_diagnosed", "original_debt",
    "actual_history", "cfg_identity", "client_identity", "debt_creation", "debt_removal",
    "drained_verify", "exact_identity", "frozen_masks", "idle_zero", "native_identity",
    "no_early_offer", "no_reopen", "no_synthetic_success", "no_unowned_gap", "one_edge_offer",
    "paid_once", "quarantine_receipt", "reset_silent", "stalled_stable", "sticky_fault",
    "unique_terminal", "verify_identity",
}
COVERS = {"tag_fault", "cfg_denied", "clean_paid", "stalled_paid", "cleanup_fault_paid", "late_completion",
          "extra_client", "extra_revoke", "extra_verify", "restored_scope"}
sha = COMMON["sha"]
tool = COMMON["tool"]


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def completion(run, name, command, enabled, seeds, cases, checks):
    for seed in seeds:
        label = f"{name}-seed-{seed}"
        log = run.command(label, [*command, f"+SEED={seed}"])
        marker = f"SECOND_READ_FAILURE_PASS enabled={enabled} seed={seed} cases={cases} checks={checks}"
        require([line for line in log.splitlines() if "PASS" in line] == [marker]
                and not re.search(r"^(?:WARNING|ERROR|FATAL):|^%(?:Warning|Error|Fatal)", log, re.M),
                f"{label}: failed or incomplete diagnostic run")
        run.steps[label]["marker"] = marker
        print(name, marker)


def simulate(run, args):
    ver = COMMON["simulation_tools"](run, args)
    run.track((OWNER, TB))
    run.lint(ver, OWNER, "ENABLE_FAILURE")

    def compile_icarus(label, enabled, owner):
        name = f"{label}-build"
        binary = run.out / (label + ".vvp")
        run.command(name, [run.iverilog, "-g2012", "-DFOUR_STATE", "-s", TB.stem,
                           f"-P{TB.stem}.ENABLE_FAILURE={enabled}", "-o", binary, owner, TB])
        run.steps[name]["vvp_sha256"] = sha(binary)
        return [run.vvp, binary]

    off = compile_icarus("off", 0, OWNER)
    completion(run, "off", off, 0, SEEDS, 2, 4)
    active = compile_icarus("four-state", 1, OWNER)
    completion(run, "four-state", active, 1, SEEDS, 80, 318)

    stock = DV / "tb_second_verify_stock_window.sv"
    verify = RTL / "VX_dxa_v2_second_guarded_result_verify_owner.sv"
    window = COMMON["STOCK"]
    run.track((stock, window, verify))
    for profile, flags, marker in (
            ("prior", [], "P242_SECOND_VERIFY_STOCK_WINDOW_PASS checks=102"),
            ("observed", ["-DDXA_READ_FAILURE", OWNER], "SECOND_READ_FAILURE_STOCK_PASS cases=32 checks=553")):
        label = "stock-" + profile
        binary = run.out / (label + ".vvp")
        run.command(label + "-build", [run.iverilog, "-g2012", "-s", stock.stem, "-o", binary,
                                       window, verify, *flags, stock])
        log = run.command(label, [run.vvp, binary])
        require([s for s in log.splitlines() if "PASS" in s] == [marker]
                and not re.search(r"^(?:WARNING|ERROR|FATAL):", log, re.M), "stock verification failed")
        run.steps[label].update(marker=marker, vvp_sha256=sha(binary))
        print(marker)

    # Ignore READY in a disposable copy. Its first stalled notification
    # must fail the named public-pin check, then rebuild the intact owner.
    anchor = "wire pay = rsp_valid && rsp_ready === 1'b1;"
    original = OWNER.read_text()
    require(original.count(anchor) == 1, "missing terminal payment expression")
    mutant = run.out / ("early_" + OWNER.name)
    mutant.write_text(original.replace(anchor, "wire pay = rsp_valid;"))
    broken = compile_icarus("early-pay", 1, mutant)
    error = run.command("mutation", [*broken, f"+SEED={SEEDS[0]}"], expect=1)
    marker = "held failure terminal changed before READY"
    require(error.count("FATAL:") == 1 and marker in error and "PASS" not in error,
            "incorrect mutation diagnosis")
    run.steps["mutation"].update(marker=marker, altered_rtl_sha256=sha(mutant))
    print("Caught intentional early payment:", marker)
    restored = compile_icarus("restored", 1, OWNER)
    completion(run, "restored", restored, 1, SEEDS[:1], 80, 318)

    obj = run.out / "obj"
    binary = obj / ("V" + TB.stem)
    flags = "OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++ OPT_FAST=-O0 OPT_SLOW=-O0 VM_PARALLEL_BUILDS=0"
    log = run.command("native-build", [ver, "--binary", "-j", "1", "-MAKEFLAGS", flags,
                                      "--timing", "--assert", "-DASSERTIONS", "--language", "1800-2012",
                                      "--top-module", TB.stem, "--Mdir", obj, OWNER, TB], timeout=180)
    require(not re.search(r"^%(?:Warning|Error|Fatal)", log, re.M), "unexpected native diagnostics")
    require(binary.read_bytes()[:4] == b"\x7fELF", "missing native ELF")
    run.steps["native-build"]["elf_sha256"] = sha(binary)
    completion(run, "assertions", [binary], 1, SEEDS, 65, 268)


def bounded_proof(run, args, files, profiles, depth, properties, covers, assumptions, *, packed_state=True):
    """Synthesize each requested leaf and check a complete named assertion and cover inventory."""
    yosys = tool(args.yosys)
    z3 = tool(args.z3)
    smtbmc = tool(str(yosys.with_name("yosys-smtbmc")))
    search_path = str(z3.parent) + os.pathsep + os.environ["PATH"]
    require(Path(shutil.which("z3", path=search_path) or "").resolve() == z3, "solver path mismatch")
    for label, exe, option, pattern in (
            ("yosys", yosys, "-V", r"Yosys 0\.69 "),
            ("z3", z3, "--version", r"Z3 version 4\.13\.3 ")):
        log = run.command(label, [exe, option])
        require(re.match(pattern, log), f"unexpected {label} version")
        run.steps[label]["tool_sha256"] = sha(exe)
    run.track(files)
    # read_slang consumes literal strings. Use digest-checked copies with
    # simple names so the synthesis scripts never interpolate user paths.
    for path in files:
        target = run.out / path.name
        shutil.copyfile(path, target)
        require(sha(target) == sha(path), f"copy differs: {path}")

    def execute(name, script):
        recipe = run.out / (name + ".ys")
        recipe.write_text(script)
        log = run.command(name, [yosys, "-Q", "-T", "-s", recipe])
        require("Found and reported 0 problems." in log and "ERROR:" not in log,
                f"{name}: missing structural check")
        run.steps[name]["script_sha256"] = sha(recipe)

    for profile, owner, parameter in profiles:
        execute("synth-" + profile, f"""read_slang --threads 1 --top {owner.stem} {parameter}-DSYNTHESIS {owner.name}
hierarchy -check -top {owner.stem}
prep -top {owner.stem}
select -assert-none t:$dlatch*
check -assert
stat
synth -top {owner.stem}
check -assert
stat
""")
    top = files[-1].stem
    names = " ".join(path.name for path in files)
    state = "-stbv " if packed_state else ""
    logic = "QF_BV" if packed_state else "QF_UFBV"
    execute("formal-elaborate", f"""read_slang --threads 1 --top {top} {names}
prep -flatten -top {top}
check -assert
async2sync
dffunmap
opt_clean
check -assert
write_smt2 {state}-wires design.smt2
""")
    model = run.out / "design.smt2"
    text = model.read_text()
    stage = run.steps["formal-elaborate"]
    stage.update(smt2_sha256=sha(model), smtbmc_sha256=sha(smtbmc))
    for kind, labels in (("assert", properties), ("cover", covers), ("assume", assumptions)):
        actual = re.findall(rf"^; yosys-smt2-{kind} [0-9]+ (\S+)$", text, re.M)
        require(sorted(actual) == sorted(labels), f"unexpected {kind} population: {actual}")
        stage[kind] = sorted(actual)
    command = [smtbmc, "-s", "z3", "--logic", logic, "--noprogress", "--presat", "-t", str(depth)]
    for mode, options in (("safety", ["--dump-vcd", "failure.vcd"]),
                          ("reachability", ["-c", "--dump-vcd", "reached%.vcd"])):
        log = run.command(mode, [*command, *options, model], search_path=search_path, timeout=360)
        require(log.rstrip().endswith("Status: PASSED") and "Solver: z3" in log, f"{mode}: invalid solver log")
        run.steps[mode]["depth"] = depth
        if mode == "safety":
            for kind in ("assumptions", "assertions"):
                steps = re.findall(rf"Checking {kind} in step ([0-9]+)\.\.", log)
                require(list(map(int, steps)) == list(range(depth)), f"{mode}: incomplete {kind} checks")
        else:
            reached = re.findall(r"Reached cover statement in step ([0-9]+) at " + top + r": (\S+)", log)
            require(sorted(name for _, name in reached) == sorted(covers), "missing reachable cover")
            vcd = {p.name: sha(p) for p in run.out.glob("reached*.vcd") if p.stat().st_size}
            require(len(vcd) == len(covers), "missing cover witness")
            run.steps[mode].update(reached={k: int(n) for n, k in reached}, traces=vcd)


def formal(run, args):
    profiles = (("default", OWNER, ""), ("enabled", OWNER, "-G ENABLE_FAILURE=1 "))
    bounded_proof(run, args, (OWNER, FORMAL), profiles, DEPTH, PROPERTIES, COVERS, {"initial_reset"})
    print(f"Z3 bounded safety at depth {DEPTH}, {len(PROPERTIES)} assertions, {len(COVERS)} covers, initial reset only")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--formal", action="store_true", help="run bounded checks and synthesis")
    for exe in ("iverilog", "vvp", "verilator", "yosys", "z3"):
        parser.add_argument("--" + exe, default=exe)

    def check(run, args):
        (formal if args.formal else simulate)(run, args)

    return COMMON["run_suite"](parser, "Second read failure", HERE, check)


if __name__ == "__main__":
    sys.exit(main())
