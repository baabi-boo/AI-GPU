# SPDX-License-Identifier: Apache-2.0
"""Cold gates for the shared native HBM beat guard and its guarded RTL top."""

import argparse
import difflib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from run_w16_a import ROOT, VERILATOR_DIAGNOSTIC, executable, run, select_slang, sha256

HBM = Path("hw/rtl/hbm3e")
DV = Path("hw/dv/hbm_de")
TOP = "VX_hbm3e_beat_guard"
FORMAL = "formal_hbm3e_beat_guard"
GUARD = HBM / f"{TOP}.sv"
HARNESS = DV / f"{FORMAL}.sv"
BENCH = DV / "tb_hbm3e_beat_guard.cpp"
COMPOSE = DV / "run_hbm_guarded_top.sh"
FILES = (GUARD, HARNESS, BENCH, COMPOSE, DV / "run_w16_guard.py", DV / "run_w16_a.py",
         DV / "tb_hbm3e_guarded_top.cpp", *(HBM / f"VX_hbm3e_{name}.sv" for name in (
             "scheduler", "secded", "controller", "guarded_top")))
DEPTH = 31
COVERS = {"repaired_case": DEPTH, "rejected_case": DEPTH,
          "unrelated_progress": 9, "quarantined_case": DEPTH}
MUTANTS = {
    "early_release": ("wire reply_finish = reply_match && !reply_rewrite;", "wire reply_finish = reply_match;"),
    "rewrite_invalid": ("wire reply_rewrite = !reply_is_write && !reply_bad\n", "wire reply_rewrite = !reply_is_write\n"),
    "retire_malformed": ("wire reply_match = live_reply && !malformed_echo;", "wire reply_match = live_reply;"),
}
EXPECTED = {
    "hbm3e_beat_guard": {"checks": 8793, "requests": 186, "native_reads": 141,
                         "native_writes": 129, "overlapping_beats": 237},
    "hbm3e_guarded_top": {"checks": 2578, "terminal_responses": 14,
                          "phy_returns_ch0": 10, "phy_returns_ch1": 6, "corrected_scrubs": 1},
}
DIAGNOSTIC = re.compile(r"^\s*(?:ERROR|Assertion failed)\b", re.I | re.M)


def counters(name, stdout):
    expected = EXPECTED[name]
    rows = [line for line in stdout.splitlines() if re.match(r"\s*(?:PASS|FAIL)\b", line, re.I)]
    wanted = f"PASS {name} " + " ".join(f"{key}={value}" for key, value in expected.items())
    if rows != [wanted] or DIAGNOSTIC.search(stdout) or VERILATOR_DIAGNOSTIC.search(stdout):
        raise RuntimeError(f"{name}: malformed, contradictory or unexpected score record")
    return dict(expected)


def verify(output, args, env, receipt):
    def step(name, cmd, *, cwd=output, no_simulator_diagnostics=False, counterexample=False):
        log = output / f"{name}.log"
        log.parent.mkdir(exist_ok=True, parents=True)
        if counterexample:
            with log.open("w", encoding="utf-8") as stream:
                result = subprocess.run(cmd, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                        timeout=args.timeout, check=False)
            stdout = log.read_text(encoding="utf-8", errors="replace")
            if (result.returncode != 1 or "SAT proof finished - model found: FAIL!" not in stdout
                    or "Called with -verify and proof did fail" not in stdout):
                raise RuntimeError(f"{log.name}: no real counterexample for deliberately faulty RTL")
        else:
            stdout = run(cmd, log, cwd=cwd, env=env, timeout=args.timeout)
        if no_simulator_diagnostics and VERILATOR_DIAGNOSTIC.search(stdout):
            raise RuntimeError(f"{log.name} has a simulator warning or error")
        receipt["steps"][name] = {"argv": cmd, "log_sha256": sha256(log),
                                  "outcome": "expected_counterexample" if counterexample else "pass"}
        return stdout

    def y(name, script, *, cwd=output, slang=False, counterexample=False):
        flags = slang_flags if slang else []
        return step(name, [yosys, "-Q", "-T", *flags, "-p", script], cwd=cwd, counterexample=counterexample)

    def formal_elaborate(case, rtl, cwd):
        # Slang's Yosys command does not unquote source names. Use the sealed
        # local filenames so checkout/evidence paths may contain spaces.
        rtl_path = os.path.relpath(rtl, cwd)
        harness_path = os.path.relpath(formal_dir / HARNESS.name, cwd)
        y(f"{case}/elab", f"read_slang -D SYNTHESIS --top {FORMAL} {rtl_path} "
          f"{harness_path}; prep -top {FORMAL}; flatten; memory_map; "
          "async2sync; chformal -lower; select -assert-any t:$assert; opt -fast; write_rtlil design.il",
          cwd=cwd, slang=True)

    verilator, yosys = executable(args.verilator), executable(args.yosys)
    receipt["verilator"] = step("verilator_version", [verilator, "--version"]).strip()
    if not re.match(r"Verilator 5\.050\b", receipt["verilator"]):
        raise RuntimeError("Wave 16 guard receipts require the project-pinned Verilator 5.050")
    receipt["yosys"] = step("yosys_version", [yosys, "-V"]).strip()
    slang_flags = select_slang(yosys, output, env, receipt, args.timeout)
    inputs = {str(path): sha256(ROOT / path) for path in FILES}
    receipt["source_sha256"] = inputs
    obj = output / "guard.obj"
    binary = obj / f"V{TOP}"
    v = [verilator, "-Wall", "--assert", "--top-module", TOP, str(ROOT / GUARD)]
    step("guard.lint", [*v, "--lint-only"], no_simulator_diagnostics=True)
    step("guard.build", [*v, "--cc", "--exe", "--build", "-j", "1", "-MAKEFLAGS", "OBJCACHE=",
         "--Mdir", str(obj), str(ROOT / BENCH)], no_simulator_diagnostics=True)
    sim = step("guard.simulate", [str(binary)], no_simulator_diagnostics=True)
    receipt["targets"]["standalone"] = {"counters": counters("hbm3e_beat_guard", sim),
                                          "binary_sha256": sha256(binary)}

    # Unlike the SAT recipe below, this runs generic mapping of the default guard.
    synth = y("guard.synthesize", f"read_slang -D SYNTHESIS --top {TOP} {GUARD}; "
              f"synth -top {TOP}; check -assert; stat", cwd=ROOT, slang=True)
    if not all(mark in synth for mark in ("Executing SYNTH pass", "Found and reported 0 problems.")):
        raise RuntimeError("missing generic guard synthesis and structural check receipt")

    case = "formal"
    formal_dir = output / case
    formal_dir.mkdir()
    for path in (GUARD, HARNESS):
        snapshot = formal_dir / path.name
        snapshot.write_bytes((ROOT / path).read_bytes())
        if sha256(snapshot) != inputs[str(path)]:
            raise RuntimeError(f"{path}: formal snapshot differs from original input hash")
    formal_elaborate(case, formal_dir / GUARD.name, formal_dir)
    proof = f"read_rtlil design.il; sat -seq {DEPTH} -set-assumes -prove-asserts -verify -show-ports"
    if "SAT proof finished - no model found: SUCCESS!" not in y("formal/proof", proof, cwd=formal_dir):
        raise RuntimeError("missing successful bounded guard proof result")
    receipt["formal"] = {"bound": DEPTH, "covers": {}, "mutants": {}}
    for name, depth in COVERS.items():
        result = y(f"formal/{name}", f"read_rtlil design.il; sat -seq {depth} -set-assumes "
                   f"-set-at {depth} {name} 1 -show {name}", cwd=formal_dir)
        witness = re.compile(rf"^\s*{depth}\s+\\{re.escape(name)}\s+1\s+1\s+1\s*$", re.M)
        if "SAT solving finished - model found:" not in result or not witness.search(result):
            raise RuntimeError(f"{name}: cover was not reached in a concrete model")
        receipt["formal"]["covers"][name] = depth

    original = (formal_dir / GUARD.name).read_text(encoding="utf-8")
    for name, (anchor, replacement) in MUTANTS.items():
        if original.count(anchor) != 1:
            raise RuntimeError(f"{name}: missing or ambiguous mutation anchor")
        cwd = formal_dir / name
        cwd.mkdir()
        patched = original.replace(anchor, replacement)
        mutant = cwd / GUARD.name
        mutant.write_text(patched, encoding="utf-8")
        diff = difflib.unified_diff(original.splitlines(keepends=True), patched.splitlines(keepends=True),
                                    fromfile=str(GUARD), tofile=GUARD.name)
        (cwd / "mutation.diff").write_text("".join(diff), encoding="utf-8")
        ycase = f"formal/{name}"
        formal_elaborate(ycase, mutant, cwd)
        y(f"{ycase}/proof", proof, cwd=cwd, counterexample=True)
        receipt["formal"]["mutants"][name] = {"rtl_sha256": sha256(mutant),
                                                "diff_sha256": sha256(cwd / "mutation.diff")}

    step("guarded_composition", ["bash", str(ROOT / COMPOSE), verilator, str(output)])
    children = list(output.glob("guarded-top.*"))
    if len(children) != 1 or not children[0].is_dir():
        raise RuntimeError("missing unique guarded native composition result")
    child = children[0]
    names = ("lint.log", "build.log", "sim.log", "result.json")
    for name in names[:-1]:
        if VERILATOR_DIAGNOSTIC.search((child / name).read_text(encoding="utf-8")):
            raise RuntimeError(f"guarded composition {name} has a simulator diagnostic")
    result = counters("hbm3e_guarded_top", (child / "sim.log").read_text(encoding="utf-8"))
    if json.loads((child / "result.json").read_text(encoding="utf-8")) != result:
        raise RuntimeError("guarded native composition records disagree")
    receipt["targets"]["guarded_composition"] = {"counters": result,
        "binary_sha256": sha256(child / "obj/VVX_hbm3e_guarded_top"),
        "artifact_dir": child.name, "log_sha256": {name: sha256(child / name) for name in names}}
    if any(sha256(ROOT / path) != digest for path, digest in inputs.items()):
        raise RuntimeError("guard verification inputs changed during the run")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-dir", required=True, type=Path)
    p.add_argument("--verilator", default="verilator")
    p.add_argument("--yosys", default="yosys")
    p.add_argument("--timeout", default=240, type=int, help="Per-command limit in seconds")
    args = p.parse_args()
    output = args.out_dir.resolve()
    if output.is_relative_to(ROOT) or args.timeout <= 0:
        p.error("requires out-of-tree --out-dir and positive --timeout")
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        p.error("out-dir must be empty")
    env = os.environ.copy()
    for var in ("VERILATOR_BIN", "MAKEFLAGS"):
        env.pop(var, None)
    receipt = {"schema_version": 1, "wave_complete": False, "steps": {}, "targets": {}}
    try:
        verify(output, args, env, receipt)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure=str(error))
        print(error, file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    path = output / "summary.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"Wave 16 guard {receipt['outcome'].upper()}: {path}")
    return 0 if receipt["outcome"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
