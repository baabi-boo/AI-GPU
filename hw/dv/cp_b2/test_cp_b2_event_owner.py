#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the optional two-client event owner with the unchanged legacy event RTL."""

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
OWNER = RTL / "cp_b2/VX_cp_b2_event_owner.sv"
STOCK = [RTL / name for name in ("cp/VX_cp_pkg.sv", "mem/VX_mem_axi_if.sv",
                                 "libs/VX_rr_arbiter.sv", "cp/VX_cp_event_unit.sv")]
TOP = "tb_cp_b2_event_owner"
BENCH = HERE / f"{TOP}.sv"
CPP = HERE / "test_cp_b2_event_owner.cpp"
COUNTS = {"checks": 10029, "accepted": 76, "writes": 76, "acks": 75, "stock_done": 75,
          "responses": 74, "held_offer": 20, "held_axi_b": 81, "held_rsp": 25,
          "reset_cancelled": 1, "reset_pending": 1}
SOURCES = [OWNER, BENCH, CPP, HERE / "README.md", Path(__file__).resolve(), *STOCK]
SOURCES += [ROOT / name for name in ("configure", "VERSION", "ci/gen_config.py", "VX_config.toml",
                                    "VX_types.toml", "vortex_opae.toml", "profiles/aigpu-b2-tile.json")]
SOURCES += [RTL / name for name in ("VX_define.vh", "VX_platform.vh", "VX_scope.vh")]
SOURCES += [RTL / name for name in ("libs/VX_demux.sv", "libs/VX_onehot_encoder.sv")]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def executable(program):
    path = shutil.which(program)
    if path is None:
        raise RuntimeError(f"cannot resolve tool {program!r}")
    return str(Path(path).absolute())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path,
                        help="new or empty directory outside the source tree")
    parser.add_argument("--verilator", default="verilator", help="pinned Verilator 5.050 executable")
    parser.add_argument("--yosys", default="yosys", help="Yosys with Slang")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        parser.error("--out-dir must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    verilator, yosys = executable(args.verilator), executable(args.yosys)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    for setting in ("VERILATOR_BIN", "MAKEFLAGS"):
        env.pop(setting, None)

    config = out / "configured"
    config.mkdir()
    hashes = {str(path.relative_to(ROOT)): digest(path) for path in SOURCES}
    steps = {}

    def run(label, argv, cwd=out):
        command = [str(arg) for arg in argv]
        log = out / f"{label}.log"
        with log.open("wb") as handle:
            done = subprocess.run(command, cwd=cwd, env=env, stdout=handle,
                                  stderr=subprocess.STDOUT, timeout=180, check=False)
        stdout = log.read_text(encoding="utf-8", errors="replace")
        if done.returncode:
            raise RuntimeError(f"{label} returned {done.returncode}; see {log}")
        if label in ("lint", "build") and re.search(r"%(?:Warning|Error|Fatal)\b", stdout):
            raise RuntimeError(f"strict {label} emitted a diagnostic; see {log}")
        steps[label] = {"argv": command, "returncode": done.returncode, "log_sha256": digest(log)}
        return stdout

    vv = run("verilator", [verilator, "--version"]).strip()
    if not re.match(r"Verilator 5\.050(?:\s|$)", vv):
        raise RuntimeError("this receipt requires pinned Verilator 5.050")
    yv = run("yosys", [yosys, "-V"]).strip()
    run("configure", [ROOT / "configure", "--xlen=64", "--profile=aigpu-b2-tile",
                      "--osversion=ubuntu/focal"], cwd=config)
    includes = [f"-I{config / 'hw'}", f"-I{RTL}", f"-I{RTL / 'libs'}", f"-I{RTL / 'interfaces'}"]
    arch = ["-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64"]
    base = [verilator, "--language", "1800-2012", "-DSIMULATION", "-DASSERTIONS", *arch,
            "--assert", "-Wall", *includes, "--top-module", TOP, *STOCK, OWNER, BENCH]
    binary = out / "test_cp_b2_event_owner"
    headers = {name: digest(config / "hw" / name) for name in ("VX_config.vh", "VX_types.vh")}

    run("lint", [*base, "--lint-only", "--Mdir", out / "lint"])
    run("build", [*base, "--cc", "--exe", "--build", "--Mdir", out / "obj",
                  "-j", "1", "-MAKEFLAGS", "OBJCACHE=", "-o", binary, "-CFLAGS", "-std=c++17", CPP])
    manifest = out / "obj" / f"V{TOP}__verFiles.dat"
    loaded = {Path(shlex.split(row)[-1]).resolve()
              for row in manifest.read_text().splitlines() if row.startswith("S ")}
    if not {OWNER, BENCH, *STOCK}.issubset(loaded):
        raise RuntimeError("Verilator manifest omitted a stock or test input")
    if any(str(path.relative_to(ROOT)) not in hashes for path in loaded if path.is_relative_to(ROOT)):
        raise RuntimeError("untracked repository RTL input in Verilator manifest")
    loaded_inputs = {str(path): digest(path) for path in sorted(loaded)}
    stdout = run("test", [binary])
    wanted = "PASS cp_b2_event_owner" + "".join(f" {key}={n}" for key, n in COUNTS.items())
    if stdout.splitlines() != [wanted]:
        raise RuntimeError(f"missing or contradictory event-owner counts; see {out / 'test.log'}")

    top_synth = "VX_cp_b2_event_owner"
    slang = ["read_slang", "-DSYNTHESIS", *arch, *includes, "--top", top_synth, STOCK[0], STOCK[2], OWNER]
    command = (
        " ".join(shlex.quote(str(arg)) for arg in slang)
        + f"; synth -top {top_synth}; check -assert; stat"
    )
    synth = run("synthesis", [yosys, "-m", "slang", "-Q", "-T", "-p", command])
    if "Found and reported 0 problems." not in synth:
        raise RuntimeError("missing generic owner synthesis structural check")
    if hashes != {str(path.relative_to(ROOT)): digest(path) for path in SOURCES}:
        raise RuntimeError("source changed during event-owner verification")
    if headers != {name: digest(config / "hw" / name) for name in headers}:
        raise RuntimeError("configured headers changed during event-owner verification")

    receipt = {
        "schema": 1,
        "scope": "Standalone two-client EVENT_SIGNAL ownership and unchanged legacy event unit over modeled AXI",
        "verilator": vv,
        "yosys": yv,
        "generic_owner_synthesis": "PASS",
        "source_sha256": hashes,
        "generated_header_sha256": headers,
        "verilator_input_sha256": loaded_inputs,
        "verilator_manifest_sha256": digest(manifest),
        "verilated_binary_sha256": digest(binary),
        "counts": COUNTS,
        "steps": steps,
    }
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(wanted)
    print(f"Verified result: {out / 'summary.json'}")


if __name__ == "__main__":
    main()
