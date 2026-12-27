# SPDX-License-Identifier: Apache-2.0
"""Verify the reduced Wave 16 AXI4 bridge and native controller composition."""

import argparse
import json
import os
from pathlib import Path
import re
import sys

from run_w16_a import ROOT, VERILATOR_DIAGNOSTIC, executable, run, select_slang, sha256

TOP = "VX_hbm3e_axi"
HBM = Path("hw/rtl/hbm3e")
DV = Path("hw/dv/hbm_de")
BRIDGE = HBM / f"{TOP}.sv"
PROTOCOL = DV / "tb_hbm3e_axi.cpp"
GEOMETRY = DV / "tb_hbm3e_axi_geometry.cpp"
COMPOSE = DV / "run_hbm_axi_controller.sh"
FILES = (
    BRIDGE, PROTOCOL, GEOMETRY, COMPOSE, DV / "run_w16_a.py", DV / "run_w16_axi.py",
    DV / "tb_hbm3e_axi_controller.cpp", DV / "tb_hbm3e_axi_controller_top.sv",
    *(HBM / f"VX_hbm3e_{name}.sv" for name in ("controller", "scheduler", "secded")),
)
EXPECTED = {
    "protocol": ("hbm3e_axi", {"checks": 6453, "r_beats": 348, "b_responses": 11,
                              "native_reads": 72, "native_writes": 6}),
    "geometry_default": ("hbm3e_axi_geometry", {"checks": 4703, "narrow": 0}),
    "geometry_narrow": ("hbm3e_axi_geometry", {"checks": 4703, "narrow": 1}),
    "native_composition": ("hbm3e_axi_controller", {"checks": 1841, "r_beats": 9,
                                        "b_responses": 4, "phy_returns_ch0": 10,
                                        "phy_returns_ch1": 9, "corrected": 1}),
}


def counters(target, stdout):
    prefix, expected = EXPECTED[target]
    rows = [line for line in stdout.splitlines() if re.match(r"\s*(?:PASS|FAIL)\b", line, re.I)]
    if rows != [f"PASS {prefix} " + " ".join(f"{key}={value}" for key, value in expected.items())]:
        raise RuntimeError(f"{target}: missing, malformed, duplicate or unexpected score record")
    return dict(expected)


def verify(output, args, env, receipt):
    def step(name, cmd, *, cwd=output, no_simulator_diagnostics=False):
        log = output / f"{name}.log"
        result = run(cmd, log, cwd=cwd, env=env, timeout=args.timeout)
        if no_simulator_diagnostics and VERILATOR_DIAGNOSTIC.search(result):
            raise RuntimeError(f"{log.name} has a simulator warning or failure")
        receipt["steps"][name] = {"argv": cmd, "log_sha256": sha256(log)}
        return result

    verilator, yosys = executable(args.verilator), executable(args.yosys)
    receipt["verilator"] = step("verilator_version", [verilator, "--version"]).strip()
    if not re.match(r"Verilator 5\.050\b", receipt["verilator"]):
        raise RuntimeError("Wave 16 AXI receipts require the project-pinned Verilator 5.050")
    receipt["yosys"] = step("yosys_version", [yosys, "-V"]).strip()
    slang_flags = select_slang(yosys, output, env, receipt, args.timeout)
    inputs = {str(p): sha256(ROOT / p) for p in FILES}
    receipt["source_sha256"] = inputs

    for target, bench, geometry, cflags in (
        ("protocol", PROTOCOL, [], []),
        ("geometry_default", GEOMETRY, [], ["-CFLAGS", "-DAXI_GEOMETRY_NARROW=0"]),
        ("geometry_narrow", GEOMETRY, ["-GAXI_ADDR_BITS=12", "-GNATIVE_ADDR_BITS=6"],
         ["-CFLAGS", "-DAXI_GEOMETRY_NARROW=1"]),
    ):
        obj = output / f"{target}.obj"
        binary = obj / f"V{TOP}"
        common = ["-Wall", "--assert", "--top-module", TOP, *geometry, str(ROOT / BRIDGE)]
        step(f"{target}.lint", [verilator, "--lint-only", *common], no_simulator_diagnostics=True)
        step(f"{target}.build", [verilator, "--cc", "--exe", "--build", "-j", "1",
             "-MAKEFLAGS", "OBJCACHE=", "--Mdir", str(obj), *cflags, *common, str(ROOT / bench)],
             no_simulator_diagnostics=True)
        stdout = step(f"{target}.simulate", [str(binary)], no_simulator_diagnostics=True)
        receipt["targets"][target] = {"checks": counters(target, stdout), "binary_sha256": sha256(binary)}

    synth = step("bridge.synthesize", [yosys, *slang_flags, "-p",
        f"read_slang -DSYNTHESIS --top {TOP} {BRIDGE}; synth -top {TOP}; check -assert; stat"], cwd=ROOT)
    if not all(item in synth for item in (
        "Executing SYNTH pass", "Found and reported 0 problems.", "End of script."
    )):
        raise RuntimeError("missing successful standalone AXI mapped synthesis and check receipt")

    step("native_composition", ["bash", str(ROOT / COMPOSE), verilator, str(output)])
    child_dirs = list(output.glob("axi-controller.*"))
    if len(child_dirs) != 1 or not child_dirs[0].is_dir():
        raise RuntimeError("missing unique native composition artifact directory")
    child = child_dirs[0]
    result = counters("native_composition", (child / "sim.log").read_text(encoding="utf-8"))
    if json.loads((child / "result.json").read_text(encoding="utf-8")) != result:
        raise RuntimeError("native composition logs and result disagree")
    for file in ("lint.log", "build.log", "sim.log"):
        if VERILATOR_DIAGNOSTIC.search((child / file).read_text(encoding="utf-8")):
            raise RuntimeError(f"native composition {file} has a simulator warning or failure")
    receipt["targets"]["native_composition"] = {
        "checks": result, "binary_sha256": sha256(child / "obj/Vtb_hbm3e_axi_controller_top"),
        "artifact_dir": child.name,
        "log_sha256": {name: sha256(child / name) for name in ("lint.log", "build.log", "sim.log", "result.json")},
    }
    if any(sha256(ROOT / path) != digest for path, digest in inputs.items()):
        raise RuntimeError("AXI source changed during verification")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-dir", type=Path, required=True, help="New/empty directory outside the checkout")
    p.add_argument("--verilator", default="verilator")
    p.add_argument("--yosys", default="yosys")
    p.add_argument("--timeout", default=240, type=int, help="Per-command bound in seconds")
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
    except (OSError, RuntimeError, ValueError) as error:
        receipt.update(outcome="fail", failure=str(error))
        print(error, file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    path = output / "summary.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"Wave 16 AXI bridge {receipt['outcome'].upper()}: {path}")
    return 0 if receipt["outcome"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
