#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""One modeled DXA -> guarded native HBM and real stock CTA LMEM composition."""

import argparse
import json
import os
from pathlib import Path
import re
import resource
import shlex
import shutil
import signal
import subprocess
import sys
import time

sys.dont_write_bytecode = True
from test_dxa_v2_cta_lmem_bridge import (  # Same stock diagnostic trust boundary.
    STOCK_FILES, STRICT_STOCK_LOG_SHA256, check_stock_diagnostics, digest,
)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RTL = ROOT / "hw/rtl"
TOP = "tb_dxa_v2_hbm_cta_lmem"
CPP = HERE / f"{TOP}.cpp"
PARTS = [RTL / p for p in ("VX_gpu_pkg.sv", "mem/VX_mem_bus_if.sv", "mem/VX_lsu_mem_if.sv",
                          "mem/VX_lmem_engine.sv", "mem/VX_lmem_unit.sv")]
PARTS += [RTL / f"dxa/v2/VX_dxa_v2_{n}.sv" for n in
          ("tensor_map", "de_feed", "engine", "lmem_store", "top", "hbm_read", "hbm", "cta_lmem_bridge")]
PARTS += [RTL / f"de/VX_de_{n}.sv" for n in ("lz_parser", "deflate_parser", "top")]
PARTS += [RTL / f"hbm3e/VX_hbm3e_{n}.sv" for n in
          ("scheduler", "secded", "controller", "beat_guard", "guarded_top")]
PARTS += [HERE / f"{TOP}.sv"]
SOURCES = PARTS + [CPP, Path(__file__).resolve(), HERE / "test_dxa_v2_cta_lmem_bridge.py"]
SOURCES += [ROOT / n for n in ("configure", "VERSION", "ci/gen_config.py", "VX_config.toml",
                              "VX_types.toml", "vortex_opae.toml", "profiles/aigpu-b2-tile.json")]
SOURCES += [RTL / n for n in ("VX_define.vh", "VX_platform.vh", "VX_scope.vh")]
FIELDS = ("checks", "cycles", "cases", "byte_reads", "guard_reads", "guard_returns",
          "phy_reads", "phy_returns", "phy_writes", "row_requests", "dma_writes",
          "bank_strobes", "commits", "written_bytes", "cta0", "cta1", "cta2",
          "seed_stores", "readbacks", "causal_reads", "split_phy_hold", "expect_hold",
          "grant_hold", "commit_hold", "done_hold")
COUNTS = {
    "cases": 2, "byte_reads": 8, "guard_reads": 9, "guard_returns": 9,
    "phy_reads": 9, "phy_returns": 9, "phy_writes": 0, "row_requests": 18, "dma_writes": 18,
    "bank_strobes": 18, "commits": 18, "written_bytes": 56, "cta0": 9, "cta1": 0,
    "cta2": 9, "seed_stores": 384, "readbacks": 770, "causal_reads": 2,
}
COVER = {"split_phy_hold": 3, "expect_hold": 8, "grant_hold": 18, "commit_hold": 8, "done_hold": 8}
FLOOR = 10 * 2**30
START = FLOOR + 256 * 2**20
ABORT = FLOOR + 128 * 2**20
LIMIT = 128 * 2**20


def counters(text):
    result = re.fullmatch("PASS dxa_v2_hbm_cta_lmem" +
                          "".join(fr" {key}=(0|[1-9][0-9]*)" for key in FIELDS) + "\n", text)
    if result is None:
        raise RuntimeError("expected one complete, uncontradicted result")
    rows = dict(zip(FIELDS, map(int, result.groups())))
    if any(rows[k] != v for k, v in COUNTS.items()):
        raise RuntimeError("result changed a fixed independently counted workload quantity")
    if not (rows["seed_stores"] + rows["readbacks"] <= rows["cycles"] <= 30000 and
            rows["readbacks"] * 33 <= rows["checks"] <= rows["cycles"] * 64 and
            all(n <= rows[k] <= rows["cycles"] for k, n in COVER.items())):
        raise RuntimeError("missing stall witness or impossible readback/cycle accounting")
    return rows


def available(path):
    info = os.statvfs(path)
    return info.f_bavail * info.f_frsize


def allocated(path):
    count = 0
    for file in path.rglob("*"):
        try:
            count += file.lstat().st_blocks * 512
        except FileNotFoundError:
            pass  # The compiler can unlink its own transient entries.
    return count


def stop(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="new or empty directory outside the checkout")
    parser.add_argument("--verilator", default="verilator", help="pinned Verilator 5.050")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        parser.error("output directory must be outside checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("output directory must be empty")
    start_available = available(out)
    if start_available < START:
        raise RuntimeError(f"need {START} raw available bytes before starting, found {start_available}")
    executable = shutil.which(args.verilator)
    if executable is None:
        parser.error("cannot resolve Verilator")
    verilator = Path(executable).absolute()
    config, temp = out / "configured", out / "tmp"
    config.mkdir()
    temp.mkdir()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", LC_ALL="C", CCACHE_DISABLE="1",
               VM_PARALLEL_BUILDS="0", OBJCACHE="", TMPDIR=str(temp))
    for k in ("VERILATOR_BIN", "MAKEFLAGS", "MFLAGS"):
        env.pop(k, None)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    # Snapshot potential auto-resolved stock modules, then bind the exact
    # dependency subset from Verilator. Do not enumerate new HBM or DXA lanes.
    includes = [RTL, RTL / "mem", RTL / "libs"]
    possible = set(SOURCES)
    for directory in includes:
        possible.update(p for p in directory.iterdir() if p.is_file() and p.suffix in (".sv", ".vh"))
    initial = {p.resolve(): digest(p) for p in sorted(possible)}
    stock = {ROOT / path for path in STOCK_FILES}
    if any(initial.get(ROOT / path) != sha for path, sha in STOCK_FILES.items()):
        raise RuntimeError("stock bytes underlying the known diagnostic records changed")
    steps = {}
    peak = allocated(out)
    low = start_available

    def run(label, argv, cwd=out, timeout=180):
        nonlocal peak, low
        begin = available(out)
        if begin < ABORT or allocated(out) > LIMIT:
            raise RuntimeError(f"out-of-tree output budget not available before {label}")
        cmd = [str(x) for x in argv]
        log = out / f"{label}.log"
        began = time.monotonic()
        abort = None
        with log.open("wb") as output:
            ch = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT,
                                  start_new_session=True)
            try:
                while ch.poll() is None:
                    low = min(low, available(out))
                    peak = max(peak, allocated(out))
                    if low < ABORT or peak > LIMIT:
                        abort = "isolated storage envelope exceeded"
                        stop(ch)
                        break
                    if time.monotonic() - began > timeout:
                        abort = "time envelope exceeded"
                        stop(ch)
                        break
                    time.sleep(0.2)
            finally:
                if ch.poll() is None:
                    stop(ch)
        rc = ch.wait()
        low = min(low, available(out))
        peak = max(peak, allocated(out))
        if abort is None and (low < ABORT or peak > LIMIT):
            abort = "isolated storage envelope exceeded"
        info = {"argv": cmd, "cwd": str(cwd), "returncode": rc, "log_sha256": digest(log),
                "available_before_bytes": begin, "seconds": round(time.monotonic() - began, 3)}
        steps[label] = info
        if abort or rc:
            raise RuntimeError(f"{label} did not pass: {abort or rc}; see {log}")
        content = log.read_text(encoding="utf-8", errors="strict")
        if label in ("lint", "build"):
            # -Wno-fatal only transfers the fatal decision to the same exact
            # warning-record checker; both unfiltered logs are retained.
            info["stock_diagnostics"] = check_stock_diagnostics(content)
        return content

    version = run("version", [verilator, "--version"]).strip()
    if re.match(r"Verilator 5\.050(?:\s|$)", version) is None:
        raise RuntimeError("test requires pinned Verilator 5.050")
    run("configure", [ROOT / "configure", "--xlen=64", "--profile=aigpu-b2-tile",
                      "--osversion=ubuntu/focal"], config)
    headers = {n: digest(config / "hw" / n) for n in ("VX_config.vh", "VX_types.vh")}
    common = [verilator, "--language", "1800-2012", "-DSIMULATION", "-DNDEBUG", "-DASSERTIONS",
              "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64", "--assert", "-Wall", "-Wno-fatal",
              *(f"-I{p}" for p in [config / "hw", *includes]), "--top-module", TOP, *PARTS]
    run("lint", [*common, "--lint-only", "--Mdir", out / "lint"])
    binary = out / TOP
    run("build", [*common, "--cc", "--exe", "--build", "--output-split", "0", "-j", "1",
                  "-MAKEFLAGS", "VM_PARALLEL_BUILDS=0 OBJCACHE=", "--Mdir", out / "obj",
                  "-o", binary, "-CFLAGS", "-std=c++17", CPP])
    if any((out / "obj").rglob("*.gch")):
        raise RuntimeError("large precompiled headers forbidden in this focused run")
    manifest = out / "obj" / f"V{TOP}__verFiles.dat"
    opened = {Path(shlex.split(row)[-1]).resolve()
              for row in manifest.read_text().splitlines() if row.startswith("S ")}
    if not set(PARTS).issubset(opened):
        raise RuntimeError("manifest omitted an explicit instantiation source")
    file_pins = {str(p): digest(p) for p in sorted(opened)}
    bound = {p for p in opened if p.is_relative_to(ROOT)} | set(SOURCES) | stock
    if any(p not in initial or digest(p) != initial[p] for p in bound):
        raise RuntimeError("unbound or changed repository inputs were elaborated")
    test = run("test", [binary], timeout=60)
    counts = counters(test)
    if (any(digest(p) != initial[p] for p in bound)
            or headers != {n: digest(config / "hw" / n) for n in headers}
            or file_pins != {str(p): digest(p) for p in sorted(opened)}):
        raise RuntimeError("parsed inputs changed during verification")

    receipt = {
        "schema": 1,
        "scope": "modeled PHY to actual default guard/native controller and three real banked CTA LMEM endpoints",
        "verilator": version,
        "counts": counts,
        "steps": steps,
        "strict_stock_warning_baseline_sha256": STRICT_STOCK_LOG_SHA256,
        "limits": {"begin_available_bytes": start_available, "minimum_sampled_bytes": low,
                   "end_available_bytes": available(out), "peak_output_bytes": peak,
                   "hard_free_floor_bytes": FLOOR, "output_cap_bytes": LIMIT},
        "source_sha256": {str(p.relative_to(ROOT)): initial[p] for p in sorted(bound)},
        "configured_header_sha256": headers,
        "verilator_input_sha256": file_pins,
        "manifest_sha256": digest(manifest),
        "binary_sha256": digest(binary),
    }
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(test, end="")


if __name__ == "__main__":
    main()
