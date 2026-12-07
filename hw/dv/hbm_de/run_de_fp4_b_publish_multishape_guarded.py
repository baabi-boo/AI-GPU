#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify one opt-in AF4S shape through the real native guard/controller.

The PHY endpoints are modeled and acknowledge only accepted commands. This
test does not qualify physical HBM, stock defaults, runtime use, or rollback.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys

sys.dont_write_bytecode = True
from run_w16_a import ROOT, VERILATOR_DIAGNOSTIC, executable, run, sha256

DE = Path("hw/rtl/de")
DXA = Path("hw/rtl/dxa/v2")
HBM = Path("hw/rtl/hbm3e")
DV = Path("hw/dv/hbm_de")
FP4 = Path("sw/libs/aigpu_quant/fp4_sparse")
TOP = "tb_de_fp4_b_publish_multishape_guarded_top"
BENCH = DV / "tb_de_fp4_b_publish_multishape_guarded.cpp"
RTL = (
    DXA / "VX_dxa_v2_de_feed.sv", DXA / "VX_dxa_v2_hbm_read.sv",
    *(DE / f"VX_de_fp4_{kind}.sv" for kind in ("sparse", "plane_store", "native_stage", "b_publish")),
    *(HBM / f"VX_hbm3e_{kind}.sv" for kind in ("scheduler", "secded", "controller", "beat_guard", "guarded_top")),
    DV / f"{TOP}.sv",
)
HOST = (FP4 / "af4s.cpp", FP4 / "tcu_layout/mxfp4_b_layout.cpp")
INPUTS = (*RTL, BENCH, *HOST, FP4 / "af4s.hpp", FP4 / "tcu_layout/mxfp4_b_layout.hpp",
          DV / "run_w16_a.py", Path(__file__).resolve().relative_to(ROOT))
REFERENCES = (DV / "tb_de_fp4_b_publish_multishape.cpp", DV / "tb_de_fp4_b_publish_guarded.cpp",
              DE / "FP4_B_PUBLISH_MULTISHAPE.md")
MIN_FREE, HEADROOM, MAX_ARTIFACTS = 10 << 30, 256 << 20, 128 << 20
MAX_STEP_SECONDS, MAX_SIM_SECONDS, MAX_CYCLES = 150, 60, 60000

CLIENT_COUNTS = (175, 120, 120, 18, 15)
FIELDS = (
    "checks", "jobs", "published", "frame_bytes", "exact_bytes", "published_bytes", "image_bytes",
    *(f"admit_{port}" for port in range(5)), *(f"retire_{port}" for port in range(5)),
    "rd_0", "rd_1", "wr_0", "wr_1", "returns_0", "returns_1",
    "pairs", "dual_hold", "single_hold", "meta_hold", "host_hold", "held_commands", "cycles",
)
EXPECTED = {
    "jobs": 1, "published": 1, "frame_bytes": 1387, "exact_bytes": 2520, "published_bytes": 2400,
    "image_bytes": 6144,
    **{f"admit_{port}": n for port, n in enumerate(CLIENT_COUNTS)},
    **{f"retire_{port}": n for port, n in enumerate(CLIENT_COUNTS)},
    "rd_0": 227, "rd_1": 221, "wr_0": 132, "wr_1": 123, "returns_0": 359, "returns_1": 344,
    "pairs": 7, "dual_hold": 8, "single_hold": 13, "meta_hold": 25, "host_hold": 10,
}
WITNESS = "PASS de_fp4_b_publish_multishape_guarded"
RESULT = re.compile(WITNESS + "".join(f" {field}=([1-9][0-9]*)" for field in FIELDS))
MARKERS = re.compile(r"\b(?:PASS|FAIL|CHECKS_(?:PASSED|FAILED)|SVA_FAILURES|assertion failed)\b|\b(?:"
                     + "|".join(FIELDS) + r")\s*=", re.IGNORECASE)
OTHER_DIAGNOSTIC = re.compile(r"\b(?:warning|fatal error|error)\s*:", re.IGNORECASE)


def parse(transcript):
    records = [line for line in transcript.splitlines() if MARKERS.search(line)]
    match = RESULT.fullmatch(records[0]) if len(records) == 1 else None
    if match is None:
        raise RuntimeError("missing, malformed or contradictory guarded AF4S result")
    values = dict(zip(FIELDS, map(int, match.groups())))
    if any(values[field] != exact for field, exact in EXPECTED.items()):
        raise RuntimeError("guarded AF4S missed an exact data, completion or timing witness")
    if values["cycles"] > MAX_CYCLES or values["checks"] < 5000:
        raise RuntimeError("guarded AF4S missed its bounds")
    return values


def parser_controls():
    positive = WITNESS + "".join(f" {field}={EXPECTED.get(field, 9000)}" for field in FIELDS)
    parse(positive)
    bad = (
        "", positive + "\n" + positive, positive + "\nFAIL other",
        positive + "\nCHECKS_FAILED=1", positive + "\nSVA_FAILURES=1",
        positive + "\nAssertion failed", positive.replace("retire_4=15", "retire_4=14"),
        positive.replace("rd_0=227", "rd_0=226"), positive.replace("meta_hold=25", "meta_hold=24"),
        positive.replace("exact_bytes=2520", "exact_bytes=2400"), positive.replace("cycles=9000", "cycles=60001"),
    )
    for record in bad:
        try:
            parse(record)
        except RuntimeError:
            continue
        raise RuntimeError("guarded AF4S parser accepted a negative control")
    return len(bad)


def fingerprint(paths):
    return {str(path): sha256(path) for path in sorted(paths)}


def verify(args, out, env, receipt):
    verilator = Path(executable(args.verilator))
    make = Path(executable(args.make))
    sources = {(ROOT / path).resolve() for path in INPUTS}
    references = {(ROOT / path).resolve() for path in REFERENCES}
    tools = {verilator.resolve(), make.resolve()}
    seals = fingerprint(sources)
    reference_seals = fingerprint(references)
    tool_seals = fingerprint(tools)
    receipt.update(
        source_sha256={str(Path(path).relative_to(ROOT)): digest for path, digest in seals.items()},
        reference_sha256={str(Path(path).relative_to(ROOT)): digest for path, digest in reference_seals.items()},
        tool_sha256=tool_seals, rejected_parser_controls=parser_controls(),
    )

    def budget(phase, starting=False):
        free = shutil.disk_usage(out).free
        used = 0
        for path in out.rglob("*"):
            info = path.lstat()
            if stat.S_ISREG(info.st_mode):
                used += info.st_blocks * 512
        receipt["storage"][phase] = {"raw_available": free, "allocated_artifacts": used}
        if free < MIN_FREE + (HEADROOM if starting else 0) or used > MAX_ARTIFACTS:
            raise RuntimeError(f"{phase}: workspace floor or isolated artifact limit exceeded")

    def step(label, arguments, *, cwd=out, strict=False, timeout=None):
        argv = [str(item) for item in arguments]
        log = out / f"{label}.log"
        try:
            transcript = run(argv, log, cwd=cwd, env=env, timeout=timeout or args.timeout)
        finally:
            if log.is_file():
                receipt["steps"][label] = {"argv": argv, "cwd": str(cwd), "log_sha256": sha256(log)}
        if strict and (VERILATOR_DIAGNOSTIC.search(transcript) or OTHER_DIAGNOSTIC.search(transcript)):
            raise RuntimeError(f"{label}: unexpected tool diagnostic")
        return transcript

    budget("preflight", starting=True)
    version = step("verilator", [verilator, "--version"]).strip()
    receipt["verilator_version"] = version
    if not re.match(r"Verilator 5\.050\b", version):
        raise RuntimeError("requires project-pinned Verilator 5.050")
    common = [verilator, "--top-module", TOP, "-Wall", "--assert", "-DASSERTIONS"]
    rtl = [(ROOT / path).resolve() for path in RTL]
    step("lint", [*common, "--lint-only", "--Mdir", out / "lint.obj", *rtl], strict=True)
    budget("before_translate", starting=True)
    obj = out / "guarded_multishape.obj"
    step("translate", [*common, "--cc", "--exe", "--output-split", "0", "--Mdir", obj,
         "-CFLAGS", "-std=c++20 -I" + shlex.quote(str(ROOT / FP4)),
         *rtl, ROOT / BENCH, *(ROOT / path for path in HOST)], strict=True)
    classes = (obj / f"V{TOP}_classes.mk").read_text(encoding="utf-8")
    if not re.search(r"^VM_PARALLEL_BUILDS = 0$", classes, re.MULTILINE):
        raise RuntimeError("generated build did not disable split/PCH compilation")
    manifest = obj / f"V{TOP}__verFiles.dat"
    loaded = {(out / shlex.split(row)[-1]).resolve(strict=True)
              for row in manifest.read_text(encoding="utf-8").splitlines() if row.startswith("S ")}
    if not set(rtl).issubset(loaded) or any(p.is_relative_to(ROOT) and p not in sources | tools for p in loaded):
        raise RuntimeError("Verilator manifest omitted an explicit RTL input or used an unsealed repo input")
    manifest_sha = sha256(manifest)
    loaded_seals = fingerprint(loaded)
    receipt.update(verilator_manifest_sha256=manifest_sha, verilator_input_sha256=loaded_seals)

    budget("before_compile", starting=True)
    step("compile", [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE="], cwd=obj, strict=True)
    if any(obj.rglob("*.gch")):
        raise RuntimeError("unexpected compiled PCH")
    budget("after_compile")
    binary = obj / f"V{TOP}"
    counts = parse(step("simulate", [binary], strict=True, timeout=args.sim_timeout))
    budget("after_simulate")
    if (seals != fingerprint(sources) or reference_seals != fingerprint(references)
            or tool_seals != fingerprint(tools) or loaded_seals != fingerprint(loaded)
            or manifest_sha != sha256(manifest)):
        raise RuntimeError("source, reference or tool input changed during guarded AF4S proof")
    receipt.update(counts=counts, binary_sha256=sha256(binary))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True, help="Empty evidence directory outside the checkout")
    parser.add_argument("--verilator", required=True, help="Pinned Verilator 5.050 executable")
    parser.add_argument("--make", default="make")
    parser.add_argument("--timeout", default=MAX_STEP_SECONDS, type=int, help="Seconds per tool step (max 150)")
    parser.add_argument("--sim-timeout", default=MAX_SIM_SECONDS, type=int, help="Seconds for one model run (max 60)")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT) or not 0 < args.timeout <= MAX_STEP_SECONDS or not 0 < args.sim_timeout <= MAX_SIM_SECONDS:
        parser.error("requires bounded positive timeouts and an out-of-tree --out-dir")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    env = {k: v for k, v in os.environ.items() if k not in ("VERILATOR_BIN", "MAKEFLAGS", "MFLAGS", "OBJCACHE")}
    env.update(PYTHONDONTWRITEBYTECODE="1", OBJCACHE="")
    receipt = {
        "schema_version": 1, "scope": "N24/K160 opt-in AF4S through real shared native RTL and modeled dual PHY",
        "client_tag_bits": 7, "native_tag_bits": 8, "assertions_enabled": True,
        "steps": {}, "storage": {},
    }
    try:
        verify(args, out, env, receipt)
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure=str(error))
        print(error, file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    path = out / "summary.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"AF4S B multishape guarded model {receipt['outcome'].upper()}: {path}")
    return 0 if receipt["outcome"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
