# SPDX-License-Identifier: Apache-2.0
"""Source-bound DXA v2, native HBM/LMEM integration, and assertion checks."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import signal
import subprocess
import sys

from run_w16_a import select_slang


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DEFAULT_LEGACY_BASE = "f6665aa09ee85f4e31a434849461cedc3ca4fdcd"
LEGACY_PATHS = (
    "hw/rtl/dxa", ":(exclude)hw/rtl/dxa/v2", "hw/rtl/VX_cluster.sv",
    "hw/rtl/VX_socket.sv", "hw/rtl/VX_define.vh", "hw/rtl/VX_gpu_pkg.sv", "hw/rtl/VX_trace_pkg.sv",
    "hw/rtl/core/VX_core.sv", "hw/rtl/core/VX_decode.sv", "hw/rtl/core/VX_sfu_unit.sv",
    "hw/rtl/core/VX_sfu_block.sv", "hw/rtl/core/VX_sfu_shared.sv", "hw/rtl/mem/VX_lmem_unit.sv",
    "hw/unittest/dxa_core", "sim/simx/dxa", "sw/kernel/include/vx_dxa.h",
    "sw/kernel/include/vx_barrier.h", "sw/kernel/include/vx_intrinsics.h",
    "sw/runtime/include/dxa.h", "sw/common/dxa_meta.h",
    "VX_config.toml", "VX_types.toml",
)
DXA = Path("hw/rtl/dxa/v2")
DE = Path("hw/rtl/de")
HBM = Path("hw/rtl/hbm3e")
DV = Path("hw/dv/hbm_de")
DMA_RTL = [DXA / f"VX_dxa_v2_{name}.sv" for name in ("tensor_map", "de_feed", "engine")]
DE_RTL = [DE / f"VX_de_{name}.sv" for name in ("lz_parser", "deflate_parser", "top")]
BASE_RTL = DMA_RTL + [DXA / "VX_dxa_v2_top.sv"] + DE_RTL
HBM_READ = DXA / "VX_dxa_v2_hbm_read.sv"
INTEGRATED_RTL = BASE_RTL + [
    HBM_READ, DXA / "VX_dxa_v2_lmem_store.sv", DXA / "VX_dxa_v2_hbm.sv",
    *(HBM / f"VX_hbm3e_{name}.sv" for name in ("scheduler", "secded", "controller")),
    DV / "tb_dxa_v2_hbm_top.sv",
]
SMOKE = DV / "tb_dxa_v2_assertion_smoke.sv"
DUT_PARAMS = (
    "-GADDR_WIDTH=32", "-GLMEM_ADDR_WIDTH=12", "-GDIM_WIDTH=16", "-GNUM_CTA=5",
    "-GTAG_WIDTH=8", "-GDE_HISTORY_BYTES=512",
)
COUNTERS = re.compile(r"CHECKS_PASSED=([1-9][0-9]*) CHECKS_FAILED=0 SVA_FAILURES=0 CASES=([1-9][0-9]*)")
EXPECTED = {
    "dxa": {"checks": 21568, "cases": 98},
    "native_hbm": {"checks": 105809, "cases": 11},
}
DIAGNOSTIC = re.compile(
    r"%(?:Warning|Error|Fatal)\b|^\s*(?:Warning|Error|Fatal):|\b(?:warning|fatal error):",
    re.IGNORECASE | re.MULTILINE,
)
ASSERT_FAILURE = "DXA HBM response changed under backpressure"
SMOKE_PASS = "PASS dxa_v2_held_hbm_response cycles=6"


def sha256(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def tool(value):
    found = shutil.which(value)
    if found is None:
        raise RuntimeError(f"tool not found or not executable: {value}")
    return str(Path(found).absolute())


def git(*args):
    result = subprocess.run(
        ["git", "--no-pager", *args], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, check=False, timeout=15,
    )
    if result.returncode != 0:
        raise RuntimeError(f"legacy ABI query failed: {result.stdout.strip()}")
    return result.stdout


def verify_legacy(base):
    if not re.fullmatch(r"[0-9a-f]{40}", base):
        raise RuntimeError("legacy baseline must be a full commit hash")
    resolved = git("rev-parse", "--verify", f"{base}^{{commit}}").strip()
    if resolved != base:
        raise RuntimeError("legacy baseline did not resolve to the requested commit")
    changed = git("diff", "--no-ext-diff", "--name-only", base, "--", *LEGACY_PATHS)
    added = git("ls-files", "-o", "--exclude-standard", "--", *LEGACY_PATHS)
    if changed or added:
        raise RuntimeError("unreviewed changes in the protected legacy DXA surface: "
                           + ", ".join(dict.fromkeys((changed + added).splitlines())))
    names = git("ls-tree", "-r", "--name-only", base, "--", *[p for p in LEGACY_PATHS if not p.startswith(":")])
    files = [name for name in names.splitlines() if not name.startswith(f"{DXA}/")]
    for required in ("hw/rtl/dxa/VX_dxa_core.sv", "hw/rtl/VX_socket.sv",
                     "sw/kernel/include/vx_dxa.h", "sw/runtime/include/dxa.h"):
        if required not in files:
            raise RuntimeError(f"legacy baseline lacks {required}")
    return {"base": base, "sha256": {name: sha256(ROOT / name) for name in files}}


def run(argv, log, steps, env, timeout, *, cwd=ROOT, expected_assertion=None):
    argv = [str(value) for value in argv]
    with log.open("w", encoding="utf-8") as handle:
        try:
            process = subprocess.run(
                argv, cwd=cwd, env=env, stdout=handle, stderr=subprocess.STDOUT,
                check=False, timeout=timeout,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(f"{log.name} timed out") from error
    output = log.read_text(encoding="utf-8", errors="replace")
    steps[log.name] = {"argv": argv, "returncode": process.returncode, "sha256": sha256(log)}
    if expected_assertion:
        # Verilator 5.050 may exit(1) after $stop or abort, depending on its runtime.
        if process.returncode not in (1, -signal.SIGABRT, 128 + signal.SIGABRT):
            raise RuntimeError(f"{log.name} did not stop at an assertion")
        fatal = re.compile(r"%Fatal: .*Assertion failed .*: " + re.escape(expected_assertion) + r"$", re.M)
        if len(fatal.findall(output)) != 1 or output.count(expected_assertion) != 1 or SMOKE_PASS in output:
            raise RuntimeError(f"{log.name} failed for the wrong reason")
    elif process.returncode != 0 or DIAGNOSTIC.search(output):
        raise RuntimeError(f"{log.name} reported an error/warning or failed")
    return output


def counters(name, output):
    lines = output.splitlines()
    summaries = [line for line in lines if any(k in line for k in ("CHECKS_", "SVA_FAILURES", "CASES="))]
    if len(summaries) != 1 or (match := COUNTERS.fullmatch(summaries[0])) is None:
        raise RuntimeError(f"{name}: expected one complete passing summary")
    actual = {"checks": int(match[1]), "cases": int(match[2])}
    if actual != EXPECTED[name]:
        raise RuntimeError(f"{name}: unexpected case/check count: {actual}, expected {EXPECTED[name]}")
    return actual


def vedir(args, out, name, top, sources, cpp, steps, env, params=()):
    plain = ["-Wall", "--top-module", top, *params]
    common = [*plain, "--assert", "-DASSERTIONS"]
    run([args.verilator, "--lint-only", *plain, *sources],
        out / f"{name}.plain_lint.log", steps, env, args.timeout)
    run([args.verilator, "--lint-only", *common, *sources],
        out / f"{name}.lint.log", steps, env, args.timeout)
    obj = out / f"{name}.obj"
    binary = out / f"sim_{name}"
    run([
        args.verilator, "--cc", "--exe", "--build", "-j", "1", "-MAKEFLAGS", "OBJCACHE=",
        "-CFLAGS", "-std=c++20 -Wall -Wextra -Werror", *common, "--Mdir", obj, "-o", binary,
        *sources, ROOT / cpp,
    ], out / f"{name}.build.log", steps, env, args.timeout)
    output = run([binary], out / f"{name}.sim.log", steps, env, args.timeout, cwd=out)
    return {"outcome": "pass", **counters(name, output), "assertions_enabled": True,
            "binary_sha256": sha256(binary)}


def check_synth(args, out, name, top, sources, *, full, steps, env):
    # Preserve the codec SRAM in the integrated structural run. The standalone
    # engine maps to generic gates; no placement/library/timing claim is made.
    script = f"read_slang -DSYNTHESIS --top {top} " + " ".join(map(str, sources))
    script += f"; hierarchy -check -top {top}; "
    script += f"synth -noabc -top {top}; " if full else "proc; opt; memory_dff; memory_collect; "
    script += "check -assert; stat"
    log = run([args.yosys, "-Q", *args.slang_flags, "-p", script], out / f"{name}.synth.log",
              steps, env, args.timeout)
    if "Found and reported 0 problems." not in log or "End of script." not in log:
        raise RuntimeError(f"{name}: missing synth/check receipt")
    return {"outcome": "pass", "scope": "generic_gate_mapping" if full else "structural_memory_retained"}


def assertions(args, out, steps, env):
    original = (ROOT / HBM_READ).read_text(encoding="utf-8")
    old = "                RETIRE: begin\n                    if (dxa_rsp_ready) begin"
    new = ("                RETIRE: begin\n                    if (!dxa_rsp_ready) begin\n"
           "                        payload_r <= payload_r ^ 64'h01;\n"
           "                    end else begin")
    if original.count(old) != 1:
        raise RuntimeError("expected one HBM response-hold mutation anchor")
    mutated = out / "VX_dxa_v2_hbm_read.sv"
    mutated.write_text(original.replace(old, new), encoding="utf-8")
    record = {}
    for name, rtl, fail in (("original", HBM_READ, None), ("payload_flip", mutated, ASSERT_FAILURE)):
        top = "tb_dxa_v2_assertion_smoke"
        binary = out / f"assert_{name}"
        run([
            args.verilator, "--binary", "--timing", "--assert", "-DASSERTIONS", "-Wall",
            "--top-module", top, "-j", "1", "-MAKEFLAGS", "OBJCACHE=", "--Mdir",
            out / f"assert_{name}.obj", "-o", binary, rtl, SMOKE,
        ], out / f"assert_{name}.build.log", steps, env, args.timeout)
        result = run([binary], out / f"assert_{name}.sim.log", steps, env, args.timeout, cwd=out,
                     expected_assertion=fail)
        if not fail and result.splitlines().count(SMOKE_PASS) != 1:
            raise RuntimeError("unmodified HBM bridge did not hold and retire a six-cycle stalled response")
        record[name] = {"outcome": "expected_assertion_failure" if fail else "pass",
                        "binary_sha256": sha256(binary), "rtl_sha256": sha256(ROOT / rtl)}
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="Empty or new evidence directory outside the repo")
    parser.add_argument("--verilator", default="verilator", help="Pinned Verilator 5.050")
    parser.add_argument("--yosys", default="yosys", help="Slang-enabled Yosys")
    parser.add_argument("--legacy-base", default=DEFAULT_LEGACY_BASE, help="Reviewed legacy ABI source baseline")
    parser.add_argument("--timeout", default=240, type=int, help="Per-command timeout in seconds")
    args = parser.parse_args()

    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT) or args.timeout < 1:
        parser.error("requires an out-of-tree --out-dir and positive --timeout")
    out.mkdir(exist_ok=True, parents=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty; previous evidence cannot be overwritten")

    env = dict(os.environ)
    for name in ("MAKEFLAGS", "VERILATOR_BIN", "OBJCACHE"):
        env.pop(name, None)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    receipt = {"schema_version": 1, "steps": {}, "targets": {}, "wave_complete": False,
               "scope": "Standalone DXA v2 and native HBM/controller/CTA write datapath with modeled PHY/CTA endpoints"}
    steps = receipt["steps"]
    dxa_cpp, hbm_cpp = DV / "tb_dxa_v2.cpp", DV / "tb_dxa_v2_hbm.cpp"
    inputs = sorted(set(INTEGRATED_RTL + [DXA / "README.md", dxa_cpp, hbm_cpp, SMOKE,
                                         DV / "run_dxa_v2.py", DV / "run_w16_a.py"]))
    try:
        receipt["legacy_abi"] = legacy = verify_legacy(args.legacy_base)
        receipt["source_sha256"] = source_hashes = {str(path): sha256(ROOT / path) for path in inputs}
        args.verilator, args.yosys = tool(args.verilator), tool(args.yosys)
        receipt["verilator_version"] = run([args.verilator, "--version"], out / "verilator.version", steps,
                                           env, 15).strip()
        if not re.search(r"\bVerilator 5\.050\b", receipt["verilator_version"]):
            raise RuntimeError("DXA evidence requires the project-pinned Verilator 5.050")
        receipt["yosys_version"] = run([args.yosys, "-V"], out / "yosys.version", steps, env, 15).strip()
        args.slang_flags = select_slang(args.yosys, out, env, receipt, args.timeout)
        receipt["targets"]["dxa"] = vedir(args, out, "dxa", "VX_dxa_v2_top", BASE_RTL, dxa_cpp, steps,
                                           env, params=DUT_PARAMS)
        receipt["targets"]["native_hbm"] = vedir(
            args, out, "native_hbm", "tb_dxa_v2_hbm_top", INTEGRATED_RTL, hbm_cpp, steps, env,
        )
        receipt["targets"]["engine_synthesis"] = check_synth(
            args, out, "engine", "VX_dxa_v2_engine", DMA_RTL, full=True, steps=steps, env=env,
        )
        receipt["targets"]["native_hbm_synthesis"] = check_synth(
            args, out, "native_hbm", "tb_dxa_v2_hbm_top", INTEGRATED_RTL, full=False, steps=steps, env=env,
        )
        receipt["assertion_hold"] = assertions(args, out, steps, env)
        if source_hashes != {str(path): sha256(ROOT / path) for path in inputs}:
            raise RuntimeError("DXA test inputs changed during verification")
        if legacy != verify_legacy(args.legacy_base):
            raise RuntimeError("legacy DXA inputs changed during verification")
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        receipt["outcome"] = "fail"
        receipt["failure"] = str(error)
        print(error, file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"DXA v2 {receipt['outcome'].upper()}: {out / 'summary.json'}")
    return 0 if receipt["outcome"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
