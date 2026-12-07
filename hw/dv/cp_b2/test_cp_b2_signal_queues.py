#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the opt-in two-queue CP EVENT_SIGNAL composition against modeled AXI."""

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
TOP = "tb_cp_b2_signal_queues"
BENCH = HERE / f"{TOP}.sv"
CPP = HERE / "test_cp_b2_signal_queues.cpp"
PARTS = [RTL / path for path in (
    "cp/VX_cp_pkg.sv", "cp/VX_cp_axil_s_if.sv", "cp/VX_cp_engine_bid_if.sv",
    "mem/VX_mem_axi_if.sv", "libs/VX_rr_arbiter.sv", "cp/VX_cp_axil_regfile.sv",
    "cp/VX_cp_unpack.sv", "cp/VX_cp_fetch.sv", "cp/VX_cp_engine.sv", "cp/VX_cp_event_unit.sv",
    "cp/VX_cp_completion.sv", "cp_b2/VX_cp_b2_event_owner.sv", "cp_b2/VX_cp_b2_signal_queues.sv",
)]
SOURCES = [BENCH, CPP, *PARTS, Path(__file__).resolve(), HERE / "SIGNAL_QUEUES.md"]
SOURCES += [ROOT / path for path in ("configure", "VERSION", "ci/gen_config.py", "VX_config.toml",
                                    "VX_types.toml", "vortex_opae.toml", "profiles/aigpu-b2-tile.json")]
SOURCES += [RTL / path for path in ("VX_define.vh", "VX_platform.vh", "VX_scope.vh",
                                   "libs/VX_demux.sv", "libs/VX_onehot_encoder.sv")]
EXPECTED = {
    "checks": 1883, "control_writes": 22, "ring_reads": 8, "event_acks": 8, "completion_acks": 16,
    "event_b_holds": 49, "completion_b_holds": 12, "retired_q0": 4, "retired_q1": 4,
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", required=True, type=Path,
                    help="new or empty directory outside the source tree")
    ap.add_argument("--verilator", default="verilator", help="pinned Verilator 5.050 executable")
    args = ap.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        ap.error("--out-dir must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        ap.error("--out-dir must be empty")
    verilator = shutil.which(args.verilator)
    if verilator is None:
        ap.error(f"cannot resolve Verilator {args.verilator}")
    verilator = Path(verilator).absolute()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    for key in ("VERILATOR_BIN", "MAKEFLAGS"):
        env.pop(key, None)
    config = out / "configured"
    config.mkdir()
    hashes = {str(p.relative_to(ROOT)): digest(p) for p in SOURCES}
    steps = {}

    def run(label, argv, cwd=out):
        cmd = [str(p) for p in argv]
        log = out / f"{label}.log"
        with log.open("wb") as f:
            result = subprocess.run(cmd, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT,
                                    check=False, timeout=180)
        stdout = log.read_text(encoding="utf-8", errors="replace")
        if result.returncode or (label in ("lint", "build") and re.search(r"%(?:Warning|Error|Fatal)\b", stdout)):
            raise RuntimeError(f"{label} did not pass cleanly; see {log}")
        steps[label] = {"argv": cmd, "returncode": result.returncode, "log_sha256": digest(log)}
        return stdout

    version = run("verilator", [verilator, "--version"]).strip()
    if not re.match(r"Verilator 5\.050(?:\s|$)", version):
        raise RuntimeError("this receipt requires pinned Verilator 5.050")
    run("configure", [ROOT / "configure", "--xlen=64", "--profile=aigpu-b2-tile",
                      "--osversion=ubuntu/focal"], cwd=config)
    headers = {n: digest(config / "hw" / n) for n in ("VX_config.vh", "VX_types.vh")}
    base = [verilator, "--language", "1800-2012", "-DSIMULATION", "-DASSERTIONS",
            "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64", "--assert", "-Wall",
            f"-I{config / 'hw'}", f"-I{RTL}", f"-I{RTL / 'libs'}",
            "--top-module", TOP, *PARTS, BENCH]
    binary = out / "test_cp_b2_signal_queues"
    run("lint", [*base, "--lint-only", "--Mdir", out / "lint"])
    run("build", [*base, "--cc", "--exe", "--build", "--Mdir", out / "obj", "-j", "1",
                  "-MAKEFLAGS", "OBJCACHE=", "-o", binary, "-CFLAGS", "-std=c++17", CPP])
    manifest = out / "obj" / f"V{TOP}__verFiles.dat"
    loaded = {Path(shlex.split(row)[-1]).resolve()
              for row in manifest.read_text().splitlines() if row.startswith("S ")}
    if not {BENCH, *PARTS}.issubset(loaded):
        raise RuntimeError("Verilator manifest omitted an explicit input")
    if any(str(p.relative_to(ROOT)) not in hashes for p in loaded if p.is_relative_to(ROOT)):
        raise RuntimeError("untracked repository input in Verilator manifest")
    actual_inputs = {str(p): digest(p) for p in sorted(loaded)}
    record = "PASS cp_b2_signal_queues" + "".join(f" {n}={v}" for n, v in EXPECTED.items())
    if run("test", [binary]).splitlines() != [record]:
        raise RuntimeError(f"missing or contradictory CP counts; see {out / 'test.log'}")
    if hashes != {str(p.relative_to(ROOT)): digest(p) for p in SOURCES}:
        raise RuntimeError("source changed during CP verification")
    if headers != {n: digest(config / "hw" / n) for n in headers}:
        raise RuntimeError("generated headers changed during CP verification")
    receipt = {
        "schema": 1,
        "scope": "Opt-in two legacy doorbells to real EVENT_SIGNAL and completion RTL with split modeled AXI",
        "verilator": version,
        "source_sha256": hashes,
        "generated_header_sha256": headers,
        "verilator_input_sha256": actual_inputs,
        "verilator_manifest_sha256": digest(manifest),
        "binary_sha256": digest(binary),
        "counts": EXPECTED,
        "steps": steps,
    }
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(record)
    print(f"Verified result: {out / 'summary.json'}")


if __name__ == "__main__":
    main()
