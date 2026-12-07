#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the passive observer on an unmodified stock completion writer."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RTL = ROOT / "hw/rtl"
TOP = "tb_cp_b2_completion_observer"
PARTS = [
    RTL / "cp/VX_cp_pkg.sv",
    RTL / "mem/VX_mem_axi_if.sv",
    RTL / "cp/VX_cp_completion.sv",
    RTL / "cp_b2/VX_cp_b2_completion_observer.sv",
    HERE / f"{TOP}.sv",
]
CPP = HERE / "test_cp_b2_completion_observer.cpp"
SOURCES = PARTS + [CPP, HERE / "COMPLETION_OBSERVER.md", Path(__file__).resolve()]
SOURCES += [ROOT / name for name in ("configure", "VERSION", "ci/gen_config.py", "VX_config.toml",
                                    "VX_types.toml", "vortex_opae.toml", "profiles/aigpu-b2-tile.json")]
SOURCES += [RTL / name for name in ("VX_define.vh", "VX_platform.vh", "VX_scope.vh")]
FIELDS = ("checks", "cycles", "accepted", "aw", "w", "b", "paired", "reports", "errors",
          "retargets", "simultaneous", "full_debt", "blocked_offer", "aw_hold", "w_hold",
          "first_b_hold", "second_b_hold", "faults", "cancelled")
WORKLOAD = {"accepted": 14, "aw": 28, "w": 28, "b": 27, "paired": 13,
            "reports": 10, "errors": 3, "retargets": 1, "faults": 2, "cancelled": 1}
COVERAGE_MIN = {"simultaneous": 1, "full_debt": 1, "blocked_offer": 7,
                "aw_hold": 4, "w_hold": 5, "first_b_hold": 1, "second_b_hold": 1}
MIN_AVAILABLE = 10 * 2**30 + 128 * 2**20


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def executable(program):
    path = shutil.which(program)
    if path is None:
        raise RuntimeError(f"cannot resolve tool {program!r}")
    return Path(path).absolute()


def checked_counts(stdout):
    row = re.fullmatch("PASS cp_b2_completion_observer" +
                       "".join(fr" {f}=(0|[1-9][0-9]*)" for f in FIELDS) + "\n", stdout)
    if row is None:
        raise RuntimeError("missing, malformed or contradictory observer receipt")
    c = dict(zip(FIELDS, map(int, row.groups())))
    if any(c[k] != n for k, n in WORKLOAD.items()):
        raise RuntimeError("observer receipt does not match the armed scenarios")
    if any(not n <= c[k] <= c["cycles"] for k, n in COVERAGE_MIN.items()):
        raise RuntimeError("observer receipt lacks required stall/debt/overlap evidence")
    if not (c["aw"] + c["w"] + c["b"] <= c["cycles"] <= 12000 and
            5 * c["cycles"] <= c["checks"] <= 64 * c["cycles"] and
            c["simultaneous"] <= c["paired"] and c["full_debt"] <= c["accepted"] and
            c["first_b_hold"] + c["second_b_hold"] + c["b"] <= c["cycles"]):
        raise RuntimeError("internally inconsistent observer receipt")
    return c


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path,
                        help="new or empty directory outside the source tree")
    parser.add_argument("--verilator", default="verilator", help="pinned Verilator 5.050 executable")
    parser.add_argument("--yosys", help="optional pinned Yosys 0.71+211 with Slang (coarse structural only)")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        parser.error("--out-dir must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    verilator = executable(args.verilator)
    yosys = executable(args.yosys) if args.yosys else None
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", CCACHE_DISABLE="1")
    for setting in ("VERILATOR_BIN", "MAKEFLAGS", "MFLAGS"):
        env.pop(setting, None)
    tmp = out / "tmp"
    tmp.mkdir()
    env["TMPDIR"] = str(tmp)
    config = out / "configured"
    config.mkdir()
    hashes = {str(p.relative_to(ROOT)): digest(p) for p in SOURCES}
    steps = {}

    def run(label, argv, cwd=out):
        fs = os.statvfs(out)
        free = fs.f_bavail * fs.f_frsize
        if free < MIN_AVAILABLE:
            raise RuntimeError(f"insufficient workspace headroom before {label}: {free} available bytes")
        command = [str(arg) for arg in argv]
        log = out / f"{label}.log"
        with log.open("wb") as handle:
            result = subprocess.run(command, cwd=cwd, env=env, stdout=handle,
                                    stderr=subprocess.STDOUT, timeout=180, check=False)
        stdout = log.read_text(encoding="utf-8", errors="replace")
        if result.returncode:
            raise RuntimeError(f"{label} returned {result.returncode}; see {log}")
        if label in ("lint", "build") and re.search(r"%(?:Warning|Error|Fatal)\b", stdout):
            raise RuntimeError(f"strict {label} emitted a diagnostic; see {log}")
        steps[label] = {"argv": command, "cwd": str(cwd), "returncode": result.returncode,
                        "log_sha256": digest(log), "available_before_bytes": free}
        return stdout

    version = run("verilator", [verilator, "--version"]).strip()
    if not re.match(r"Verilator 5\.050(?:\s|$)", version):
        raise RuntimeError("this receipt requires pinned Verilator 5.050")
    run("configure", [ROOT / "configure", "--xlen=64", "--profile=aigpu-b2-tile",
                      "--osversion=ubuntu/focal"], cwd=config)
    arch = ["-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64"]
    includes = [f"-I{config / 'hw'}", f"-I{RTL}"]
    headers = {name: digest(config / "hw" / name) for name in ("VX_config.vh", "VX_types.vh")}
    base = [verilator, "--language", "1800-2012", "-DSIMULATION", "-DASSERTIONS", *arch, *includes,
            "--assert", "-Wall", "--top-module", TOP, *PARTS]
    binary = out / "test_cp_b2_completion_observer"
    run("lint", [*base, "--lint-only", "--Mdir", out / "lint"])
    run("build", [*base, "--cc", "--exe", "--build", "--output-split", "0", "--Mdir", out / "obj",
                  "-j", "1", "-MAKEFLAGS", "OBJCACHE=", "-o", binary, "-CFLAGS", "-std=c++17", CPP])
    if list((out / "obj").glob("*.gch")):
        raise RuntimeError("focused closure must not generate PCH caches")
    manifest = out / "obj" / f"V{TOP}__verFiles.dat"
    loaded = {Path(shlex.split(row)[-1]).resolve()
              for row in manifest.read_text().splitlines() if row.startswith("S ")}
    if not set(PARTS).issubset(loaded):
        raise RuntimeError("Verilator manifest omitted a stock or test input")
    if any(str(p.relative_to(ROOT)) not in hashes for p in loaded if p.is_relative_to(ROOT)):
        raise RuntimeError("untracked repository RTL input in Verilator manifest")
    loaded_hashes = {str(p): digest(p) for p in sorted(loaded)}
    stdout = run("test", [binary])
    counts = checked_counts(stdout)

    structural = "not run"
    if yosys:
        yv = run("yosys", [yosys, "-V"]).strip()
        if not re.match(r"Yosys 0\.71\+211(?:\s|$)", yv):
            raise RuntimeError("this structural receipt requires pinned Yosys 0.71+211")
        script = shlex.join(map(str, ["read_slang", "-DSYNTHESIS", *arch, *includes, "--top", TOP, *PARTS]))
        script += f"; hierarchy -check -top {TOP}; proc; opt -fast; check -assert; stat -width"
        log = run("structural", [yosys, "-m", "slang", "-Q", "-T", "-p", script])
        problems = re.findall(r"Found and reported (\d+) problems\.", log)
        if not problems or any(x != "0" for x in problems) or f"=== {TOP} ===" not in log:
            raise RuntimeError("missing matching structural zero-problem check")
        structural = {"result": "PASS", "scope": "coarse structural lowering of modeled writer and tap",
                      "yosys": yv}
    if hashes != {str(p.relative_to(ROOT)): digest(p) for p in SOURCES}:
        raise RuntimeError("source changed during completion-observer verification")
    if headers != {name: digest(config / "hw" / name) for name in headers}:
        raise RuntimeError("configured headers changed during completion-observer verification")
    if loaded_hashes != {str(p): digest(p) for p in sorted(loaded)}:
        raise RuntimeError("parsed inputs changed during completion-observer verification")
    record = {"schema": 1, "scope": "passive terminal watermark on dedicated modeled stock completion AXI",
              "verilator": version, "structural": structural, "counts": counts, "source_sha256": hashes,
              "generated_header_sha256": headers, "verilator_input_sha256": loaded_hashes,
              "manifest_sha256": digest(manifest), "binary_sha256": digest(binary), "steps": steps}
    (out / "summary.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(stdout, end="")


if __name__ == "__main__":
    main()
