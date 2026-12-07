#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check all CP local byte addresses and the unchanged stock register map."""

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
GEOMETRY = RTL / "cp_b2/VX_cp_b2_queue_aperture.sv"
TOP = "tb_cp_b2_queue_aperture"
BENCH = HERE / f"{TOP}.sv"
CPP = HERE / "test_cp_b2_queue_aperture.cpp"
LEGACY_REFERENCE = "5ef8fb8954a13473b75cb1f2f2471de1291d6415"
LEGACY_SHA256 = {
    "hw/rtl/cp/VX_cp_axil_regfile.sv": "329692f1057b9e62e3f714290a79e012cf0c00e0bc006e1ea6979d854667e8c3",
    "hw/rtl/cp/VX_cp_axil_s_if.sv": "54a57d2203801818c3d5651457c40bb939944a8922d32ac652d6203c8ea5fc3d",
    "hw/rtl/cp/VX_cp_pkg.sv": "21d5be8df5ec62034bce5eaf6975a43aa2c85cbc5f4676fba36cfae8075274b0",
    "hw/rtl/afu/common/VX_afu_axil_demux.sv": "514476d064c65e4c5283c31f05d279f59179cff339ce7dac7e548b1cc5a42e57",
    "hw/rtl/afu/common/VX_afu_wrap.sv": "310869020d10bbceae796b556f82b9741982ed6001907a5a55e01e10d8d93915",
}
STOCK = [RTL / p for p in ("cp/VX_cp_pkg.sv", "cp/VX_cp_axil_s_if.sv", "cp/VX_cp_axil_regfile.sv")]
SOURCES = [GEOMETRY, BENCH, CPP, Path(__file__).resolve(), HERE / "QUEUE_APERTURE.md"]
SOURCES += [ROOT / p for p in LEGACY_SHA256]
SOURCES += [ROOT / p for p in ("configure", "VERSION", "ci/gen_config.py", "VX_config.toml",
                               "VX_types.toml", "vortex_opae.toml", "profiles/aigpu-b2-tile.json")]
SOURCES += [RTL / p for p in ("VX_define.vh", "VX_platform.vh", "VX_scope.vh")]
COUNTS = {
    "checks": 284826, "addresses": 65536, "in_aperture": 8192, "outside": 57344, "unaligned": 49152,
    "global_hits": 16, "queue_hits": 1024, "extension_hits": 64, "stock_reads": 4096,
    "stock_hits": 976, "stock_qid_reads": 60, "stock_dcr_reads": 60,
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def resolve_tool(name):
    found = shutil.which(name)
    if found is None:
        raise RuntimeError(f"cannot resolve {name!r}")
    return Path(found).absolute()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", required=True, type=Path,
                    help="new or empty directory outside the source tree")
    ap.add_argument("--verilator", default="verilator", help="pinned Verilator 5.050 executable")
    ap.add_argument("--yosys", default="yosys", help="Yosys for combinational decoder synthesis")
    args = ap.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        ap.error("--out-dir must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        ap.error("--out-dir must be empty")
    verilator, yosys = resolve_tool(args.verilator), resolve_tool(args.yosys)
    config = out / "configured"
    config.mkdir()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    for key in ("VERILATOR_BIN", "MAKEFLAGS"):
        env.pop(key, None)
    hashes = {str(p.relative_to(ROOT)): digest(p) for p in SOURCES}
    if any(hashes[path] != sha for path, sha in LEGACY_SHA256.items()):
        raise RuntimeError("legacy input differs from the pinned published source bytes")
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

    ver = run("verilator", [verilator, "--version"]).strip()
    if not re.match(r"Verilator 5\.050(?:\s|$)", ver):
        raise RuntimeError("this receipt requires pinned Verilator 5.050")
    yver = run("yosys", [yosys, "-V"]).strip()
    run("configure", [ROOT / "configure", "--xlen=64", "--profile=aigpu-b2-tile",
                      "--osversion=ubuntu/focal"], cwd=config)
    headers = {n: digest(config / "hw" / n) for n in ("VX_config.vh", "VX_types.vh")}
    base = [verilator, "--language", "1800-2012", "-DSIMULATION", "-DASSERTIONS",
            "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64", "--assert", "-Wall",
            f"-I{config / 'hw'}", f"-I{RTL}", "--top-module", TOP, *STOCK, GEOMETRY, BENCH]
    binary = out / "test_cp_b2_queue_aperture"
    run("lint", [*base, "--lint-only", "--Mdir", out / "lint"])
    run("build", [*base, "--cc", "--exe", "--build", "--Mdir", out / "obj", "-j", "1",
                  "-MAKEFLAGS", "OBJCACHE=", "-o", binary, "-CFLAGS", "-std=c++17", CPP])
    manifest = out / "obj" / f"V{TOP}__verFiles.dat"
    loaded = {Path(shlex.split(row)[-1]).resolve()
              for row in manifest.read_text().splitlines() if row.startswith("S ")}
    if not {BENCH, GEOMETRY, *STOCK}.issubset(loaded):
        raise RuntimeError("Verilator manifest omitted a stock or aperture test input")
    if any(str(p.relative_to(ROOT)) not in hashes for p in loaded if p.is_relative_to(ROOT)):
        raise RuntimeError("untracked repository RTL input in Verilator manifest")
    loaded_hashes = {str(p): digest(p) for p in sorted(loaded)}
    expected = "PASS cp_b2_queue_aperture" + "".join(f" {k}={v}" for k, v in COUNTS.items())
    if run("test", [binary]).splitlines() != [expected]:
        raise RuntimeError(f"unexpected decoder comparison result; see {out / 'test.log'}")

    top = GEOMETRY.stem
    synth = run("synthesis", [yosys, "-Q", "-T", "-p",
                f'read_verilog -sv "{GEOMETRY}"; synth -top {top}; check -assert; stat'])
    if "Found and reported 0 problems." not in synth:
        raise RuntimeError("missing structural synthesis check")
    if hashes != {str(p.relative_to(ROOT)): digest(p) for p in SOURCES}:
        raise RuntimeError("source changed during aperture verification")
    if headers != {n: digest(config / "hw" / n) for n in headers}:
        raise RuntimeError("generated headers changed during aperture verification")
    receipt = {
        "schema": 1,
        "scope": "Combinational local address geometry only; no active 64-queue or transport implementation",
        "verilator": ver,
        "yosys": yver,
        "generic_decoder_synthesis": "PASS",
        "legacy_reference": LEGACY_REFERENCE,
        "legacy_unchanged_sha256": LEGACY_SHA256,
        "source_sha256": hashes,
        "generated_header_sha256": headers,
        "verilator_input_sha256": loaded_hashes,
        "verilator_manifest_sha256": digest(manifest),
        "binary_sha256": digest(binary),
        "counts": COUNTS,
        "steps": steps,
    }
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(expected)
    print(f"Verified result: {out / 'summary.json'}")


if __name__ == "__main__":
    main()
