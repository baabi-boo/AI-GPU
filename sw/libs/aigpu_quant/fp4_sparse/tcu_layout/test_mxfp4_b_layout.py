#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build the MXFP4 B layout test against the stock configured host packer."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
STOCK = ROOT / "tests/regression/sgemm_tcu_wg_mx"
EXPECTED_COUNTS = {
    "stock_cases": 646,
    "stock_words": 364928,
    "literal_bytes": 128,
    "weight_nibbles": 1024,
    "rejected_inputs": 11,
}
SOURCES = [
    HERE / name for name in ("README.md", "mxfp4_b_layout.cpp", "mxfp4_b_layout.hpp",
                             "test_mxfp4_b_layout.cpp", "test_mxfp4_b_layout.py")
] + [
    HERE.parent / name for name in ("af4s.cpp", "af4s.hpp")
] + [
    STOCK / name for name in ("main.cpp", "common.h", "kernel.cpp")
] + [
    ROOT / name for name in (
        "configure", "VERSION", "VX_config.toml", "VX_types.toml", "vortex_opae.toml",
        "ci/gen_config.py", "profiles/aigpu-b2-tile.json",
        "sw/common/tensor_cfg.h", "sw/common/util.h", "sw/common/bitmanip.h", "sw/common/rvfloats.h",
        "sw/runtime/include/tensor_mx.h", "sw/runtime/include/vortex.h", "sw/runtime/include/vortex2.h",
    )
]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path,
                        help="new or empty build/receipt directory outside the checkout")
    parser.add_argument("--cxx", default=os.environ.get("CXX", "c++"), help="host C++ compiler executable")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        parser.error("--out-dir must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")

    cxx = shutil.which(args.cxx)
    if cxx is None:
        parser.error(f"cannot resolve compiler {args.cxx}")
    cxx = Path(cxx).absolute()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    for setting in ("CPATH", "CPLUS_INCLUDE_PATH", "C_INCLUDE_PATH", "MAKEFLAGS"):
        env.pop(setting, None)
    config = out / "configured"
    config.mkdir()
    binary = out / "test_mxfp4_b_layout"
    steps = {}
    source_hashes = {str(path.relative_to(ROOT)): digest(path) for path in SOURCES}

    def run(label, argv, cwd=out):
        log = out / f"{label}.log"
        command = [str(arg) for arg in argv]
        with log.open("wb") as handle:
            done = subprocess.run(command, cwd=cwd, env=env, stdout=handle,
                                  stderr=subprocess.STDOUT, timeout=120, check=False)
        if done.returncode:
            raise RuntimeError(f"{label} exited with {done.returncode}; see {log}")
        steps[label] = {"argv": command, "returncode": done.returncode, "log_sha256": digest(log)}
        return log.read_text(encoding="utf-8")

    compiler = run("compiler", [cxx, "--version"]).splitlines()[0]
    run("configure", [ROOT / "configure", "--xlen=64", "--profile=aigpu-b2-tile",
                      "--osversion=ubuntu/focal"], cwd=config)
    config_header = config / "sw/VX_config.h"
    headers = {name: digest(config / "sw" / name) for name in ("VX_config.h", "VX_types.h")}
    run("build", [
        cxx, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror", "-pedantic",
        "-ffunction-sections", "-fdata-sections", "-DITYPE=mxfp4", "-DOTYPE=fp32",
        "-include", config_header, "-I", config / "sw", "-I", ROOT / "sw/common",
        "-I", ROOT / "sw/runtime/include", HERE / "test_mxfp4_b_layout.cpp",
        HERE / "mxfp4_b_layout.cpp", HERE.parent / "af4s.cpp",
        "-Wl,--gc-sections", "-o", binary,
    ])
    result = run("test", [binary])
    expected = "PASS mxfp4_b_layout" + "".join(f" {key}={n}" for key, n in EXPECTED_COUNTS.items())
    if result.splitlines() != [expected]:
        raise RuntimeError(f"unexpected result record; see {out / 'test.log'}")
    if source_hashes != {str(path.relative_to(ROOT)): digest(path) for path in SOURCES}:
        raise RuntimeError("source changed during layout verification")
    if headers != {name: digest(config / "sw" / name) for name in headers}:
        raise RuntimeError("configured headers changed during layout verification")
    receipt = {
        "schema": 1,
        "scope": "CPU-only B metadata layout; no TCU, kernel, DMA or hardware run",
        "profile": "aigpu-b2-tile",
        "input_type": "mxfp4",
        "output_type": "fp32",
        "literal_fixture": {
            "M": 16, "N": 16, "K_logical": 64, "K_storage_bytes": 32,
            "B_weight_bytes": 512, "B_scale_bytes": 32, "B_metadata_bytes": 128,
        },
        "compiler": compiler,
        "source_sha256": source_hashes,
        "generated_header_sha256": headers,
        "test_binary_sha256": digest(binary),
        "counts": EXPECTED_COUNTS,
        "steps": steps,
    }
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(expected)
    print(f"Verified result: {out / 'summary.json'}")


if __name__ == "__main__":
    main()
