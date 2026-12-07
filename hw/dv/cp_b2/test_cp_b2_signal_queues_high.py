#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind the unchanged CP transport fixture to three pairs of 8 KiB local QIDs."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RTL = ROOT / "hw/rtl"
BASE_RUNNER = HERE / "test_cp_b2_signal_queues.py"
BASE_CPP = HERE / "test_cp_b2_signal_queues.cpp"
BASE_SV = HERE / "tb_cp_b2_signal_queues.sv"
HELPER = HERE / "test_cp_b2_signal_queues_high.inl"
TOP = "tb_cp_b2_signal_queues"
FROZEN = {
    BASE_RUNNER: "512f72dbf7ffd17d46114d1e9d8d8561e9dfbbe5b54a41b9b15bc7cb140d5beb",
    BASE_CPP: "8f352fa7a2f13f1a47c9dabd352820353bf194053f01f15f7a1cf296e633a2a9",
    BASE_SV: "32cf3391df9a08ac484cfdd474576e5b803ab3311b2a1a2e6663505b6bb9ecc2",
}
PAIRS = ((59, 60), (61, 62), (0, 63))
FIELDS = ("qid0", "qid1", "checks", "control_writes", "ring_reads", "event_acks", "completion_acks",
          "event_b_holds", "completion_b_holds", "retired_q0", "retired_q1")
EXPECTED_METRICS = {
    "checks": 4907, "control_writes": 30, "ring_reads": 9, "event_acks": 9, "completion_acks": 18,
    "event_b_holds": 49, "completion_b_holds": 12, "retired_q0": 5, "retired_q1": 4,
}


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise RuntimeError(f"could not bind immutable fixture anchor {old!r}")
    return text.replace(old, new)


def make_views(case, a, b):
    sv = replace_once(BASE_SV.read_text(), "VX_cp_b2_signal_queues u_dut (",
                      f"VX_cp_b2_signal_queues #(.WIDE_BANK(1'b1), .QID_0({a}), .QID_1({b})) u_dut (")
    sv = replace_once(sv, "endmodule\n", f"""`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        ctl_awvalid |-> ctl_awaddr < 16'h2000 && ctl_awaddr[1:0] == 0);
    assert property (@(posedge clk) disable iff (reset)
        ctl_arvalid |-> ctl_araddr < 16'h2000 && ctl_araddr[1:0] == 0);
    assert property (@(posedge clk) disable iff (reset)
        u_dut.state[{a}].head == u_dut.head[0] && u_dut.state[{b}].head == u_dut.head[1]);
`endif
endmodule
""")
    cpp = BASE_CPP.read_text()
    binds = (
        ("constexpr unsigned q_base(unsigned q) { return 0x100 + 0x40 * q; }",
         f"constexpr unsigned q_base(unsigned q) {{ return 0x100 + 0x40 * (q == 0 ? {a} : {b}); }}"),
        ("int main(int argc, char** argv) {",
         f"#include {json.dumps(str(HELPER))}\n\nint main(int argc, char** argv) {{"),
        ('== 2, "expected two queue windows"', '== 64, "expected 64 configuration slots"'),
        ("        b.ticks(15);", "        check_high_setup(b);\n        b.ticks(15);"),
        ('        std::cout << "PASS cp_b2_signal_queues checks="',
         '        check_high_retirement_identity(b);\n        check_high_inactive(b);\n'
         f'        std::cout << "PASS cp_b2_signal_queues_high qid0={a} qid1={b} checks="'),
    )
    for old, new in binds:
        cpp = replace_once(cpp, old, new)
    sv_file, cpp_file = case / BASE_SV.name, case / BASE_CPP.name
    sv_file.write_text(sv, encoding="utf-8")
    cpp_file.write_text(cpp, encoding="utf-8")
    return sv_file, cpp_file


def make_run(env):
    def run(directory, label, argv):
        cmd = [str(x) for x in argv]
        log = directory / f"{label}.log"
        with log.open("wb") as f:
            result = subprocess.run(cmd, cwd=directory, env=env, stdout=f, stderr=subprocess.STDOUT,
                                    check=False, timeout=180)
        stdout = log.read_text(encoding="utf-8", errors="replace")
        if result.returncode or (label in ("lint", "build") and re.search(r"%(?:Warning|Error|Fatal)\b", stdout)):
            raise RuntimeError(f"{label} did not pass cleanly; see {log}")
        return stdout, {"argv": cmd, "returncode": result.returncode, "log_sha256": digest(log)}
    return run


def run_case(out, config, verilator, parts, run, pair, source_hashes):
    a, b = pair
    case = out / f"qid-{a}-{b}"
    case.mkdir()
    sv, cpp = make_views(case, a, b)
    base = [verilator, "--language", "1800-2012", "-DSIMULATION", "-DASSERTIONS",
            "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64", "--assert", "-Wall",
            f"-I{config / 'hw'}", f"-I{RTL}", f"-I{RTL / 'libs'}",
            "--top-module", TOP, *parts, sv]
    _, lint = run(case, "lint", [*base, "--lint-only", "--Mdir", case / "lint"])
    binary = case / "test_cp_b2_signal_queues_high"
    # Keep the three host builds small: Verilator's split object mode emits
    # two large PCH caches per case. This affects host C++ partitioning only.
    _, build = run(case, "build", [*base, "--cc", "--exe", "--build", "--output-split", "0",
                                   "--Mdir", case / "obj",
                                   "-j", "1", "-MAKEFLAGS", "OBJCACHE=", "-o", binary,
                                   "-CFLAGS", "-std=c++17", cpp])
    manifest = case / "obj" / f"V{TOP}__verFiles.dat"
    loaded = {Path(shlex.split(row)[-1]).resolve()
              for row in manifest.read_text().splitlines() if row.startswith("S ")}
    if not {sv, *parts}.issubset(loaded):
        raise RuntimeError("Verilator manifest omitted generated wrapper or an explicit stock input")
    if any(str(p.relative_to(ROOT)) not in source_hashes for p in loaded if p.is_relative_to(ROOT)):
        raise RuntimeError("untracked repository input in Verilator manifest")
    stdout, run_step = run(case, "test", [binary])
    row = re.fullmatch("PASS cp_b2_signal_queues_high" +
                       "".join(fr" {f}=(0|[1-9][0-9]*)" for f in FIELDS) + "\n", stdout)
    if row is None:
        raise RuntimeError(f"missing or contradictory CP counts; see {case / 'test.log'}")
    return {
        "counts": dict(zip(FIELDS, map(int, row.groups()))),
        "generated_view_sha256": {p.name: digest(p) for p in (sv, cpp)},
        "verilator_input_sha256": {str(p): digest(p) for p in sorted(loaded)},
        "verilator_manifest_sha256": digest(manifest),
        "binary_sha256": digest(binary),
        "steps": {"lint": lint, "build": build, "test": run_step},
    }


def frozen_inputs():
    for p, sha in FROZEN.items():
        if digest(p) != sha:
            raise RuntimeError(f"published default fixture changed: {p.relative_to(ROOT)}")
    prior = runpy.run_path(str(BASE_RUNNER))
    sources = prior["SOURCES"] + [Path(__file__).resolve(), HELPER, HERE / "SIGNAL_QUEUES_HIGH.md"]
    return prior["PARTS"], sources, {str(p.relative_to(ROOT)): digest(p) for p in sources}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path,
                        help="new or empty directory outside the source tree")
    parser.add_argument("--verilator", default="verilator", help="pinned Verilator 5.050 executable")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        parser.error("--out-dir must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    v = shutil.which(args.verilator)
    if v is None:
        parser.error(f"cannot resolve Verilator {args.verilator}")
    verilator = Path(v).absolute()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    for key in ("VERILATOR_BIN", "MAKEFLAGS"):
        env.pop(key, None)
    run = make_run(env)
    config = out / "configured"
    config.mkdir()
    parts, sources, hashes = frozen_inputs()
    vv, version_step = run(out, "verilator", [verilator, "--version"])
    version = vv.strip()
    if not re.match(r"Verilator 5\.050(?:\s|$)", version):
        raise RuntimeError("this receipt requires pinned Verilator 5.050")
    _, config_step = run(config, "configure", [ROOT / "configure", "--xlen=64", "--profile=aigpu-b2-tile",
                                               "--osversion=ubuntu/focal"])
    headers = {n: digest(config / "hw" / n) for n in ("VX_config.vh", "VX_types.vh")}
    cases = []
    for pair in PAIRS:
        entry = run_case(out, config, verilator, parts, run, pair, hashes)
        if entry["counts"] != {"qid0": pair[0], "qid1": pair[1], **EXPECTED_METRICS}:
            raise RuntimeError(f"unexpected high-QID fixture counters for {pair}: {entry['counts']}")
        cases.append(entry)
        print(f"PASS selected QIDs {pair[0]}/{pair[1]}: {entry['counts']['checks']} checks")
    if hashes != {str(p.relative_to(ROOT)): digest(p) for p in sources}:
        raise RuntimeError("source changed during high-QID verification")
    if headers != {n: digest(config / "hw" / n) for n in headers}:
        raise RuntimeError("configured headers changed during high-QID verification")
    receipt = {
        "schema": 1,
        "scope": "Opt-in 64-slot bank geometry with only two active legacy EVENT_SIGNAL paths in each model",
        "verilator": version,
        "source_sha256": hashes,
        "generated_header_sha256": headers,
        "steps": {"version": version_step, "configure": config_step},
        "cases": cases,
    }
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"Verified result: {out / 'summary.json'}")


if __name__ == "__main__":
    main()
