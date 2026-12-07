#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build and verify the raw DE codec engine with independent native vectors."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
RTL = HERE.parents[1] / "rtl" / "de"
SOURCES = [RTL / f"VX_de_{name}.sv" for name in ("lz_parser", "deflate_parser", "top")]


def run(command, log, expected_message=None):
    # The CLI resolves VERILATOR_BIN before reaching here. Verilator's Perl
    # wrapper also reads that variable to select its compiled binary; passing
    # our wrapper path through to it can recursively launch itself.
    env = dict(os.environ)
    env.pop("VERILATOR_BIN", None)
    env.pop("MAKEFLAGS", None)
    # Keep failed assertions' logs out of the repository and bound tools
    # independently of the simulator's per-transaction watchdog.
    try:
        p = subprocess.run([str(x) for x in command], cwd=log.parent, env=env, text=True,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           check=False, timeout=180)
    except subprocess.TimeoutExpired as err:
        partial = (err.stdout or b"").decode("utf-8", errors="replace")
        log.write_text(partial, encoding="utf-8")
        raise RuntimeError(f"command timed out; see {log}") from err
    log.write_text(p.stdout, encoding="utf-8")
    if expected_message is not None:
        if p.returncode == 0 or expected_message not in p.stdout:
            raise RuntimeError(f"negative did not fail for {expected_message!r}; see {log}")
    elif p.returncode != 0:
        raise RuntimeError(f"command failed with status {p.returncode}; see {log}")
    return p.stdout


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()



def parse_check_record(stdout):
    marker = re.compile(r"CHECKS_(?:PASSED|FAILED)|SVA_FAILURES", re.IGNORECASE)
    rows = [line for line in stdout.splitlines() if marker.search(line)]
    if len(rows) != 1:
        raise RuntimeError("expected one and only one DE check-counter record")
    match = re.fullmatch(r"CHECKS_PASSED=([1-9][0-9]*) CHECKS_FAILED=0 SVA_FAILURES=0", rows[0])
    if match is None:
        raise RuntimeError("invalid or failed DE check-counter record")
    return int(match[1])


def check_rejection_controls(exe, out):
    canonical = "CHECKS_PASSED=7 CHECKS_FAILED=0 SVA_FAILURES=0"
    bad_records = {
        "missing": "DE outcome unavailable",
        "duplicate": canonical + "\n" + canonical,
        "contradictory": canonical + "\nCHECKS_PASSED=7 CHECKS_FAILED=2 SVA_FAILURES=0",
        "malformed_extra": canonical + "\nCHECKS_FAILED==broken",
        "partial": "CHECKS_PASSED=7 CHECKS_FAILED=0",
        "sva_failed": "CHECKS_PASSED=7 CHECKS_FAILED=0 SVA_FAILURES=1",
        "zero": "CHECKS_PASSED=0 CHECKS_FAILED=0 SVA_FAILURES=0",
    }
    if parse_check_record(canonical) != 7:
        raise RuntimeError("canonical record failed its positive control")
    for name, record in bad_records.items():
        try:
            parse_check_record(record)
        except RuntimeError:
            continue
        raise RuntimeError(f"counter parser accepted bad control {name}")

    # A complete zero-output LZ4 fixture followed by one malformed fixture.
    # The reader must reject the corpus before any DUT execution, even if
    # the incomplete record is at EOF and has no final newline.
    prefix = "good_empty 0 0 0 - 00\n"
    bad_fixtures = {
        "partial_final": "truncated 0 0",
        "invalid_codec": "badcodec 4 0 0 - 00",
        "invalid_status": "badstatus 0 8 0 - 00",
        "uint32_overflow": "overflow 0 0 4294967296 - 00",
        "negative_uint": "negative 0 0 -1 - 00",
        "numeric_suffix": "suffix 0 0 1x 00 1000",
        "bad_hex": "badhex 0 0 1 00 0z",
        "odd_hex": "oddhex 0 0 1 00 0",
        "trailing_field": "extra 0 0 0 - 00 extra",
        "wrong_expected_length": "length 0 0 1 - 00",
    }
    for name, row in bad_fixtures.items():
        path = out / f"invalid_{name}.txt"
        path.write_text(prefix + row, encoding="ascii")
        run([exe, path], out / f"invalid_{name}.log", expected_message="invalid fixture at line 2")
    return {"counter_record_rejections": sorted(bad_records),
            "fixture_record_rejections": sorted(bad_fixtures)}


def executable(value):
    found = shutil.which(value)
    if not found:
        raise SystemExit(f"executable not found: {value}")
    return Path(found).absolute()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", type=Path, required=True, help="empty or new path outside the repo")
    ap.add_argument("--verilator", default=os.environ.get("VERILATOR_BIN", "verilator"))
    ap.add_argument("--yosys", help="optional frontend/inferred-memory synthesis smoke")
    ap.add_argument("--negative", action="store_true", help="prove an enabled production SVA detects mutation")
    args = ap.parse_args()

    out = args.out_dir.resolve()
    if out.is_relative_to(HERE.parents[2]):
        ap.error("--out-dir must be outside the source checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        ap.error("--out-dir must be empty to prevent reusing evidence or build outputs")

    verilator = executable(args.verilator)
    v_args = [verilator, "-Wall", "--assert", "-DASSERTIONS"]
    inputs = SOURCES + [HERE / x for x in
                       ("de_vectors.py", "tb_de_stream.cpp", "tb_de_assertion_smoke.sv", "run_de.py")]
    source_hashes = {path.name: digest(path) for path in inputs}
    corpus = out / "vectors.txt"
    run([sys.executable, HERE / "de_vectors.py", corpus], out / "vectors.log")
    run([*v_args, "--lint-only", "--top-module", "VX_de_top", *SOURCES], out / "lint.log")

    exe = out / "sim_de"
    run([*v_args, "--cc", "--exe", "--build", "--top-module", "VX_de_top",
         "--Mdir", out / "obj", "-j", "1", "-MAKEFLAGS", "OBJCACHE=", "-o", exe,
         *SOURCES, HERE / "tb_de_stream.cpp"], out / "build.log")
    sim = run([exe, corpus], out / "sim.log")
    checks_passed = parse_check_record(sim)

    summary = {
        "verilator": run([verilator, "--version"], out / "verilator-version.log").strip(),
        "sources_sha256": source_hashes,
        "corpus_sha256": digest(corpus),
        "verilator_source": "environment" if os.environ.get("VERILATOR_BIN") == args.verilator else "argument/path",
        "assertion_compile_option": "-DASSERTIONS",
        "assertion_runtime_option": "--assert",
        "checks_passed": checks_passed,
        "sim": sim.splitlines(),
    }
    if args.yosys:
        yosys = executable(args.yosys)
        yosys_script = "read_verilog -sv -DSYNTHESIS " + " ".join(f'"{source}"' for source in SOURCES)
        yosys_script += ("; hierarchy -check -top VX_de_top; proc; opt; "
                        "memory_dff; memory_collect; check -assert; stat")
        run([yosys, "-Q", "-T", "-p", yosys_script], out / "synth.log")
        summary["yosys"] = run([yosys, "-V"], out / "yosys-version.log").strip()
        summary["synthesis_frontend_smoke"] = "PASS"

    if args.negative:
        summary["rejection_controls"] = check_rejection_controls(exe, out)
        rtl = SOURCES[-1].read_text(encoding="utf-8")
        anchor = "        else if (good_literal)\n            out_data <= op_literal;"
        if rtl.count(anchor) != 1:
            raise RuntimeError("negative anchor missing or ambiguous")
        mut = out / "VX_de_top.sv"
        mut.write_text(rtl.replace(anchor, anchor + "\n        else if (out_valid && !out_ready)\n"
                                                  "            out_data <= out_data ^ 8'h01;"),
                       encoding="utf-8")
        de_assertion_smoke = HERE / "tb_de_assertion_smoke.sv"
        for name, sources in (("baseline", SOURCES), ("mutation", [*SOURCES[:-1], mut])):
            smoke = out / f"sim_{name}"
            run([*v_args, "--binary", "--timing", "--top-module", "tb_de_assertion_smoke",
                 "--Mdir", out / f"obj_{name}", "-j", "1", "-MAKEFLAGS", "OBJCACHE=", "-o", smoke,
                 *sources, de_assertion_smoke], out / f"build_{name}.log")
            log = run([smoke], out / f"sim_{name}.log",
                      expected_message="DE output changed while stalled" if name == "mutation" else None)
            if name == "baseline" and "reached held output for five clocks" not in log:
                raise RuntimeError("assertion smoke failed to reach stalled output")
        summary["sva_mutation"] = "EXPECTED_FAILURE"

    if source_hashes != {path.name: digest(path) for path in inputs}:
        raise RuntimeError("source inputs changed during verification; results are not attributable")
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(sim.rstrip())
    print(f"DE verification complete: {out / 'summary.json'}")


if __name__ == "__main__":
    main()
