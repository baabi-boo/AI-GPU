# SPDX-License-Identifier: Apache-2.0
"""Run the standalone Wave 16-A scheduler and SECDED gates."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import time
import sys


ROOT = Path(__file__).resolve().parents[3]
SUPERVISOR = ROOT / "sw/common/dxa_process.py"
SUPERVISOR_SHA256 = hashlib.sha256(SUPERVISOR.read_bytes()).hexdigest()
RUN_LOGGED = runpy.run_path(str(SUPERVISOR))["run_logged"]
CASES = ("scheduler", "secded")
VERILATOR_DIAGNOSTIC = re.compile(r"%(?:Warning|Error|Fatal)\b", re.IGNORECASE)
COUNTERS = re.compile(
    r"PASS hbm3e_(scheduler|secded) checks=([1-9][0-9]*)"
    r"(?: requests=([1-9][0-9]*) responses=([1-9][0-9]*)"
    r" act=([1-9][0-9]*) pre=([1-9][0-9]*) rd=([1-9][0-9]*)"
    r" wr=([1-9][0-9]*) ref=([1-9][0-9]*))?"
)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(command, log, *, cwd, env, timeout):
    with log.open("w", encoding="utf-8") as handle:
        try:
            result = subprocess.run(
                command, cwd=cwd, env=env, stdout=handle, stderr=subprocess.STDOUT,
                timeout=timeout, check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(f"{log.name} timed out after {timeout} s") from error
    if result.returncode:
        raise RuntimeError(f"{log.name} exited with status {result.returncode}")
    return log.read_text(encoding="utf-8", errors="replace")


def executable(name):
    path = shutil.which(name)
    if path is None:
        raise RuntimeError(f"Tool not found or not executable: {name}")
    return str(Path(path).absolute())


def _check_slang_netlist(path):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 65536:
        return False

    def unique(pairs):
        obj = dict(pairs)
        if len(pairs) != len(obj):
            raise ValueError("duplicate Yosys netlist key")
        return obj

    try:
        design = json.loads(path.read_bytes(), object_pairs_hook=unique)
        module = design["modules"]["frontend"]
        ports = module["ports"]
        (cell,) = module["cells"].values()
        a, b, y = (ports[p]["bits"] for p in ("a", "b", "y"))
        connections = cell["connections"]
        return (set(design["modules"]) == {"frontend"} and set(ports) == {"a", "b", "y"}
                and [ports[p]["direction"] for p in ("a", "b", "y")] == ["input", "input", "output"]
                and all(type(bits) is list and len(bits) == 1 and type(bits[0]) is int and bits[0] >= 2
                        for bits in (a, b, y, *connections.values()))
                and len(set(a + b + y)) == 3 and cell["type"] == "$xor"
                and cell["port_directions"] == {"A": "input", "B": "input", "Y": "output"}
                and cell["parameters"] == {key: format(int(key.endswith("_WIDTH")), "032b")
                                           for key in ("A_WIDTH", "B_WIDTH", "Y_WIDTH", "A_SIGNED", "B_SIGNED")}
                and connections in ({"A": a, "B": b, "Y": y}, {"A": b, "B": a, "Y": y}))
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, RecursionError):
        return False


def select_slang(yosys, output, env, receipt, timeout):
    """Probe only a fixed design. Actual DUT elaboration is never retried."""
    probe = output / "slang-probe"
    probe.mkdir()
    source = probe / "frontend.sv"
    source.write_text("module frontend(input logic a, b, output logic y);\n"
                      "    always_comb y = a ^ b;\nendmodule\n", encoding="ascii")
    identity = sha256(Path(yosys))
    evidence = receipt["slang"] = {
        "executable": yosys, "executable_sha256": identity, "source_sha256": sha256(source),
        "helper_sha256": sha256(Path(__file__)), "supervisor_sha256": SUPERVISOR_SHA256,
        "attempts": {}, "selected": None,
    }
    # Keep the explicit plugin invocation where supported. A direct command
    # can also be provided by the tool itself or by a suite's auto-loader.
    for name, flags in (("plugin", ["-m", "slang"]), ("direct", [])):
        netlist = probe / f"{name}.json"
        log = probe / f"{name}.log"
        script = (f"read_slang --top frontend {source.name}; hierarchy -check -top frontend; "
                  f"proc; opt; check -assert; select -assert-count 1 t:$xor; write_json {netlist.name}")
        command = [yosys, "-Q", *flags, "-p", script]
        limit = min(timeout, 15)
        record = evidence["attempts"][name] = {
            "argv": command, "exit_code": None, "log_sha256": None, "timeout_seconds": limit, "supported": False,
        }
        # An unsupported launcher may have written into the next probe's path.
        if os.path.lexists(netlist) or os.path.lexists(log):
            record["failure"] = "output already present"
            raise RuntimeError(f"Slang {name} probe output already present")
        start = time.monotonic_ns()
        try:
            code, failure = RUN_LOGGED(command, cwd=probe, env=env, output=log, timeout=limit)
            record["exit_code"] = code
            if failure:
                raise RuntimeError(f"Slang {name} probe {failure}")
            if code < 0:
                raise RuntimeError(f"Slang {name} probe killed by signal {-code}")
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            record["failure"] = str(error)
            raise RuntimeError(str(error)) from error
        finally:
            record["elapsed_ns"] = time.monotonic_ns() - start
            if log.is_file() and not log.is_symlink():
                record["log_sha256"] = sha256(log)
        if (log.is_symlink() or sha256(source) != evidence["source_sha256"]
                or sha256(Path(yosys)) != identity or sha256(SUPERVISOR) != SUPERVISOR_SHA256):
            raise RuntimeError("Slang probe inputs or log changed")
        text = log.read_text(encoding="utf-8", errors="replace")
        if (code == 0 and "Found and reported 0 problems." in text
                and "End of script." in text and _check_slang_netlist(netlist)):
            record.update(supported=True, netlist_sha256=sha256(netlist))
    for name, record in evidence["attempts"].items():
        if sha256(probe / f"{name}.log") != record["log_sha256"]:
            raise RuntimeError(f"Slang {name} log changed during probe")
        if record["supported"]:
            netlist = probe / f"{name}.json"
            if not _check_slang_netlist(netlist) or sha256(netlist) != record["netlist_sha256"]:
                raise RuntimeError(f"Slang {name} result changed during probe")
            if evidence["selected"] is None:
                evidence.update(selected=name, flags=["-m", "slang"] if name == "plugin" else [])
    if evidence["selected"] is None:
        raise RuntimeError(f"no working read_slang frontend (plugin or direct), see {probe}")
    return evidence["flags"]


def read_counters(case, stdout):
    # Reject missing, duplicate, sparse or wrong-target records instead of
    # treating the absence of a reported failure as evidence of a pass.
    rows = [line for line in stdout.splitlines() if line.startswith("PASS ")]
    if len(rows) != 1:
        raise RuntimeError(f"{case}: expected exactly one complete counter record")
    match = COUNTERS.fullmatch(rows[0])
    if match is None or match[1] != case or (match[3] is not None) != (case == "scheduler"):
        raise RuntimeError(f"{case}: invalid counter record")
    fields = ("checks", "requests", "responses", "act", "pre", "rd", "wr", "ref")
    counters = {key: int(value) for key, value in zip(fields, match.groups()[1:]) if value is not None}
    if case == "scheduler":
        if not counters["requests"] == counters["responses"] == counters["rd"] + counters["wr"]:
            raise RuntimeError("scheduler: accepted, issued and completed test requests differ")
    return counters


def verify_leaf(case, args, output, env):
    top = f"VX_hbm3e_{case}"
    rtl = Path(f"hw/rtl/hbm3e/{top}.sv")
    bench = Path(f"hw/dv/hbm_de/tb_hbm3e_{case}.cpp")
    inputs = {str(path): sha256(ROOT / path) for path in (rtl, bench)}
    obj = output / f"{case}-obj"
    common = ["--assert", "-DASSERTIONS", "-Wall", "--top-module", top]
    binary = obj / f"V{top}"
    commands = {
        "lint": [args.verilator, "--lint-only", *common, "--Mdir", str(output / f"{case}-lint"), str(rtl)],
        "build": [
            args.verilator, "--cc", "--exe", "--build", "-j", str(args.jobs),
            "-MAKEFLAGS", "OBJCACHE=", *common, "--Mdir", str(obj), str(ROOT / rtl), str(ROOT / bench),
        ],
        "simulate": [str(binary)],
        "synthesize": [
            args.yosys, *args.slang_flags, "-p",
            f"read_slang -DSYNTHESIS --top {top} {rtl}; "
            f"hierarchy -check -top {top}; synth -top {top}; check -assert; stat",
        ],
    }
    logs = {}
    for step, command in commands.items():
        log = output / f"{case}.{step}.log"
        logs[step] = run(command, log, cwd=output if step == "simulate" else ROOT, env=env, timeout=args.timeout)
        if step != "synthesize" and VERILATOR_DIAGNOSTIC.search(logs[step]):
            raise RuntimeError(f"{log.name} contains a simulator warning or error")
    if not all(marker in logs["synthesize"] for marker in (
        "Executing SYNTH pass", "Found and reported 0 problems.", "End of script."
    )):
        raise RuntimeError(f"{case}: missing successful synthesis/check receipt")
    if any(sha256(ROOT / path) != digest for path, digest in inputs.items()):
        raise RuntimeError(f"{case}: input changed during verification; rerun against a stable snapshot")
    return {
        "outcome": "pass",
        "default_parameters": True,
        "assertions_enabled": True,
        "checks": read_counters(case, logs["simulate"]),
        "source_sha256": inputs,
        "binary_sha256": sha256(binary),
        "steps": {
            step: {"argv": command, "log_sha256": sha256(output / f"{case}.{step}.log")}
            for step, command in commands.items()
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="New or empty evidence directory")
    parser.add_argument("--verilator", default="verilator", help="Path to the pinned Verilator 5.050 wrapper")
    parser.add_argument("--yosys", default="yosys", help="Path to slang-enabled Yosys")
    parser.add_argument("--jobs", type=int, choices=(1, 2), default=1)
    parser.add_argument("--timeout", type=int, default=180, help="Per-command timeout in seconds")
    args = parser.parse_args()
    output = args.out_dir.resolve()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if output == ROOT or ROOT in output.parents:
        parser.error("--out-dir must be outside the source checkout")
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        parser.error("--out-dir is not empty; do not overwrite an existing run")
    env = dict(os.environ)
    for name in ("MAKEFLAGS", "VERILATOR_BIN"):
        env.pop(name, None)
    receipt = {
        "schema_version": 1,
        "scope": "Standalone Wave 16-A only. No integrated memory path or hardware qualification.",
        "wave_complete": False,
        "runner_sha256": sha256(Path(__file__)),
        "targets": {},
    }
    try:
        args.verilator = executable(args.verilator)
        args.yosys = executable(args.yosys)
        receipt["verilator_version"] = run(
            [args.verilator, "--version"], output / "verilator.version", cwd=ROOT, env=env, timeout=10
        ).strip()
        if not re.search(r"\bVerilator 5\.050\b", receipt["verilator_version"]):
            raise RuntimeError("Wave 16-A receipts require the project-pinned Verilator 5.050")
        receipt["yosys_version"] = run(
            [args.yosys, "-V"], output / "yosys.version", cwd=ROOT, env=env, timeout=10
        ).strip()
        args.slang_flags = select_slang(args.yosys, output, env, receipt, args.timeout)
        for case in CASES:
            receipt["targets"][case] = verify_leaf(case, args, output, env)
    except (OSError, RuntimeError) as error:
        receipt["outcome"] = "fail"
        receipt["failure"] = str(error)
        print(error, file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    path = output / "summary.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"Wave 16-A standalone {receipt['outcome'].upper()}: {path}")
    return 0 if receipt["outcome"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
