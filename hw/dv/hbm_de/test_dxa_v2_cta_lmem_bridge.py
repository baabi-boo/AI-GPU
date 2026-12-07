#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run the direct DXA v2 CTA adapter against stock banked LMEM readback."""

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
TOP = "tb_dxa_v2_cta_lmem_bridge"
DXA = RTL / "dxa/v2"
PARTS = [RTL / p for p in ("VX_gpu_pkg.sv", "mem/VX_mem_bus_if.sv", "mem/VX_lsu_mem_if.sv",
                          "mem/VX_lmem_engine.sv", "mem/VX_lmem_unit.sv")]
PARTS += [DXA / f"VX_dxa_v2_{n}.sv" for n in ("tensor_map", "de_feed", "engine", "lmem_store", "cta_lmem_bridge")]
PARTS += [HERE / f"{TOP}.sv"]
CPP = HERE / "test_dxa_v2_cta_lmem_bridge.cpp"
INPUTS = PARTS + [CPP, Path(__file__).resolve(), HERE / "DXA_V2_CTA_LMEM_BRIDGE.md"]
INPUTS += [ROOT / n for n in ("configure", "VERSION", "ci/gen_config.py", "VX_config.toml",
                             "VX_types.toml", "vortex_opae.toml", "profiles/aigpu-b2-tile.json")]
INPUTS += [RTL / n for n in ("VX_define.vh", "VX_platform.vh", "VX_scope.vh")]
FIELDS = ("checks", "cycles", "commands", "gmem_reads", "row_requests", "commits", "rejections",
          "dma_writes", "physical_bank_writes", "written_bytes", "cta0", "cta1", "cta2",
          "grant_hold", "commit_hold", "done_hold", "seed_stores", "readbacks", "lsu_read_hold")
EXPECTED = {
    "commands": 1, "gmem_reads": 5, "row_requests": 16, "commits": 16, "rejections": 4,
    "dma_writes": 12, "physical_bank_writes": 16, "written_bytes": 51, "cta0": 5, "cta1": 2, "cta2": 5,
    "seed_stores": 384, "readbacks": 1154, "lsu_read_hold": 3,
}
MIN_COVERAGE = {"grant_hold": 12, "commit_hold": 24, "done_hold": 4}
DIAGNOSTIC = re.compile(r"%[A-Za-z][A-Za-z0-9_-]*:|\b(?:fatal error|warning|error)\s*:", re.I)
VERILATOR_WARNING = re.compile(r"%Warning-([A-Z0-9_]+): ([^:\r\n]+):([0-9]+):([0-9]+): (.+)")
STOCK_CONTEXT = re.compile(r"^([ \t]+)([^:\r\n]+):[0-9]+:[0-9]+:")

# The initial strict lint rejected only these five legacy diagnostics.
# Both compile modes must still emit them; no warning class is suppressed.
STRICT_STOCK_LOG_SHA256 = "b359bba72ff210db53a2804381da32c770139a3c96a4b419c6c9328a7bb28fe9"
STOCK_FILES = {
    "hw/rtl/libs/VX_1rw1r_ram.sv": "304cae4d615e6c736cad6f55628271d2a9ab199493022b621d8e1951d4ad8165",
    "hw/rtl/libs/VX_sp_ram.sv": "2933fcb239d5379d20ab970f601497e27edc92dee375b822346a376d8fd411ad",
    "hw/rtl/libs/VX_dp_ram.sv": "2708a65f9788390a1d6d52f14f5c80e5c12e24d6c2da0d5024df810b136e7c31",
    "hw/rtl/libs/VX_popcount.sv": "4f9de6af2cfc56820889a5562a9060a5c9373c5b61eddcff375fdf392da8bc1c",
    "hw/rtl/mem/VX_lmem_unit.sv": "82dcc9004f3633502e376bd5878edaf3d8672a46eb9878f5426dfd15b99f08b8",
}
STOCK_WARNINGS = {
    ("REDEFMACRO", "hw/rtl/libs/VX_sp_ram.sv", 47, 28):
        "6ac17a77341794af72cc2da6a1b46b3865149763ff168814e266de7f7e33aa62",
    ("REDEFMACRO", "hw/rtl/libs/VX_sp_ram.sv", 68, 32):
        "1885c9d7316985f41a1e47ce8812bcbd1588b0901d53ed088e81105e2a17dbbf",
    ("REDEFMACRO", "hw/rtl/libs/VX_dp_ram.sv", 47, 28):
        "f5d19b4d14aa461b20539986036ca1fb71443fefa94a566214eb74b2ca88dab4",
    ("REDEFMACRO", "hw/rtl/libs/VX_dp_ram.sv", 68, 32):
        "4dbb7163635d7cd275cf85d092cafd68fb43cc5a9d77eede20cac151baf94a98",
    ("DECLFILENAME", "hw/rtl/libs/VX_popcount.sv", 17, 8):
        "3b493ef21c9ea09f8e883c452dd265e57cae2e207553f3f9796baef2c5decdce",
}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def is_diagnostic(line):
    return line.lstrip().startswith("%") or DIAGNOSTIC.search(line) is not None


def stock_context(line):
    site = STOCK_CONTEXT.match(line)
    if site is not None:
        raw = Path(site[2])
        if raw.is_absolute() and raw.is_relative_to(ROOT) and str(raw.relative_to(ROOT)) in STOCK_FILES:
            return line[:site.start(2)] + str(raw.relative_to(ROOT)) + line[site.end(2):]
    return line


def check_stock_diagnostics(text):
    lines = text.splitlines()
    seen = {}
    for i, line in enumerate(lines):
        if not is_diagnostic(line):
            continue
        row = VERILATOR_WARNING.fullmatch(line)
        if row is None:
            raise RuntimeError(f"unlisted tool diagnostic: {line.strip()}")
        rule, filename, line_no, column, _ = row.groups()
        source = (ROOT / filename).resolve()
        if not source.is_relative_to(ROOT):
            raise RuntimeError(f"diagnostic outside pinned stock sources: {line.strip()}")
        key = (rule, str(source.relative_to(ROOT)), int(line_no), int(column))
        if key not in STOCK_WARNINGS or key in seen:
            raise RuntimeError(f"unlisted or repeated stock diagnostic: {line.strip()}")
        j = i + 1
        while j < len(lines) and lines[j] and lines[j][0].isspace() and not is_diagnostic(lines[j]):
            j += 1
        # Ignore only Verilator's optional first-use suggestions and checkout
        # prefix at actual locations, never a substring in the message.
        optional = {
            f"... For warning description see https://verilator.org/warn/{rule}?v=5.050",
            f'... Use "/* verilator lint_off {rule} */" and lint_on around source to disable this message.',
        }
        record = [line[:row.start(2)] + key[1] + line[row.end(2):]]
        for context in lines[i+1:j]:
            note = context.strip()
            if note in optional:
                optional.remove(note)
            else:
                record.append(stock_context(context))
        fingerprint = hashlib.sha256("\n".join(record).encode("utf-8")).hexdigest()
        if fingerprint != STOCK_WARNINGS[key]:
            raise RuntimeError(f"stock diagnostic text changed at {key[1]}:{key[2]}:{key[3]}")
        seen[key] = fingerprint
    if seen.keys() != STOCK_WARNINGS.keys():
        raise RuntimeError(f"missing pinned stock diagnostics: {sorted(STOCK_WARNINGS.keys() - seen.keys())}")
    return [{"rule": rule, "path": name, "line": ln, "column": col, "record_sha256": fingerprint}
            for (rule, name, ln, col), fingerprint in sorted(seen.items())]


def counters(text):
    result = re.fullmatch("PASS dxa_v2_cta_lmem_bridge" +
                          "".join(fr" {field}=(0|[1-9][0-9]*)" for field in FIELDS) + "\n", text)
    if result is None:
        raise RuntimeError("expected exactly one complete passing bridge result")
    current = dict(zip(FIELDS, map(int, result.groups())))
    if any(current[k] != n for k, n in EXPECTED.items()):
        raise RuntimeError("CTA bridge run did not match the independent workload")
    if any(not n <= current[k] <= current["cycles"] for k, n in MIN_COVERAGE.items()):
        raise RuntimeError("missing real grant/commit/done backpressure witness")
    if not (current["seed_stores"] + current["readbacks"] <= current["cycles"] <= 50000 and
            current["readbacks"] * 33 <= current["checks"] <= current["cycles"] * 48):
        raise RuntimeError("inconsistent LSU and cycle accounting")
    return current


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="empty directory outside the checkout")
    parser.add_argument("--verilator", default="verilator", help="pinned Verilator 5.050 executable")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        parser.error("--out-dir must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    executable = shutil.which(args.verilator)
    if executable is None:
        parser.error("cannot resolve Verilator")
    verilator = Path(executable).absolute()
    config = out / "configured"
    config.mkdir()
    tmp = out / "tmp"
    tmp.mkdir()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", CCACHE_DISABLE="1", LC_ALL="C", TMPDIR=str(tmp))
    for key in ("VERILATOR_BIN", "MAKEFLAGS", "MFLAGS"):
        env.pop(key, None)

    # The stock library loader selects transitive modules. Pin their possible
    # inputs before compilation, then retain the exact set parsed by Verilator.
    includes = [RTL, RTL / "mem", RTL / "libs"]
    candidates = set(INPUTS)
    for directory in includes:
        candidates.update(p for p in directory.iterdir() if p.is_file() and p.suffix in (".sv", ".vh"))
    initial = {p.resolve(): digest(p) for p in candidates}
    stock = {ROOT / name for name in STOCK_FILES}
    if any(initial.get(ROOT / name) != value for name, value in STOCK_FILES.items()):
        raise RuntimeError("stock source for a pinned diagnostic changed; review the strict diagnostics anew")
    steps = {}

    def run(label, argv, cwd=out):
        fs = os.statvfs(out)
        available = fs.f_bavail * fs.f_frsize
        if available < 10 * 2**30 + 128 * 2**20:
            raise RuntimeError(f"insufficient storage headroom before {label}: {available} bytes")
        command = [str(arg) for arg in argv]
        log = out / f"{label}.log"
        with log.open("wb") as handle:
            result = subprocess.run(command, cwd=cwd, env=env, stdout=handle,
                                    stderr=subprocess.STDOUT, timeout=180, check=False)
        text = log.read_text(encoding="utf-8", errors="replace")
        steps[label] = {"argv": command, "cwd": str(cwd), "returncode": result.returncode,
                        "log_sha256": digest(log), "available_before_bytes": available}
        if result.returncode:
            raise RuntimeError(f"{label} did not pass cleanly; see {log}")
        if label in ("lint", "build"):
            try:
                steps[label]["stock_diagnostics"] = check_stock_diagnostics(text)
            except RuntimeError as failure:
                raise RuntimeError(f"{label}: {failure}; see {log}") from failure
        return text

    version = run("version", [verilator, "--version"]).strip()
    if not re.match(r"Verilator 5\.050(?:\s|$)", version):
        raise RuntimeError("test requires pinned Verilator 5.050")
    run("configure", [ROOT / "configure", "--xlen=64", "--profile=aigpu-b2-tile",
                      "--osversion=ubuntu/focal"], config)
    configured_headers = {n: digest(config / "hw" / n) for n in ("VX_config.vh", "VX_types.vh")}
    flags = [verilator, "--language", "1800-2012", "-DSIMULATION", "-DNDEBUG", "-DASSERTIONS",
             "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64", "--assert", "-Wall", "-Wno-fatal",
             *(f"-I{p}" for p in [config / "hw", *includes]), "--top-module", TOP, *PARTS]
    binary = out / "test_dxa_v2_cta_lmem_bridge"
    run("lint", [*flags, "--lint-only", "--Mdir", out / "lint"])
    run("build", [*flags, "--cc", "--exe", "--build", "--output-split", "0", "--Mdir", out / "obj",
                  "-j", "1", "-MAKEFLAGS", "OBJCACHE=", "-o", binary, "-CFLAGS", "-std=c++17", CPP])
    if any((out / "obj").glob("*.gch")):
        raise RuntimeError("focused compile unexpectedly produced PCH files")
    manifest = out / "obj" / f"V{TOP}__verFiles.dat"
    sources = {Path(shlex.split(row)[-1]).resolve()
               for row in manifest.read_text().splitlines() if row.startswith("S ")}
    if not set(PARTS).issubset(sources):
        raise RuntimeError("Verilator manifest omitted an explicit stock, adapter or harness input")
    parsed = {str(p): digest(p) for p in sorted(sources)}
    compiled = {p for p in sources if p.is_relative_to(ROOT)}
    bound = compiled | set(INPUTS) | stock
    if any(p not in initial or digest(p) != initial[p] for p in bound):
        raise RuntimeError("found a changed or unpinned repository input in the elaborated model")
    counts = counters(run("test", [binary]))
    if any(digest(p) != initial[p] for p in bound) or {str(p): digest(p) for p in sorted(sources)} != parsed:
        raise RuntimeError("input changed during modeled CTA run")
    if configured_headers != {n: digest(config / "hw" / n) for n in configured_headers}:
        raise RuntimeError("configured headers changed during modeled CTA run")

    receipt = {
        "schema": 1, "scope": "normal DXA element path to three separate stock banked LMEM endpoints",
        "verilator": version, "counts": counts, "steps": steps,
        "strict_stock_warning_baseline_sha256": STRICT_STOCK_LOG_SHA256,
        "diagnostic_policy": "All warnings emitted; only the exact pinned stock records accepted in lint/build.",
        "source_sha256": {str(p.relative_to(ROOT)): initial[p] for p in sorted(bound)},
        "generated_header_sha256": configured_headers, "verilator_input_sha256": parsed,
        "binary_sha256": digest(binary), "verilator_manifest_sha256": digest(manifest),
    }
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print((out / "test.log").read_text(), end="")


if __name__ == "__main__":
    main()
