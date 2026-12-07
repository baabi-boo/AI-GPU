#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bounded P34/P35 scrub-patrol proof at the typed abstract guard seam.

Runs the independent harness on the exact foreground port and patrol, with
arbitrary modeled request/reply delay but no progress assumption. The base
BMC, individual SAT reachability witnesses and a private causal mutant are
separate artifacts. No controller, memory media, physical timing, default
integration or unbounded liveness is proved here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[3]
RUNNER = Path(__file__).resolve()
TOP = "formal_hbm3e_guarded_scrub_patrol"
PORT = "hw/rtl/hbm3e/VX_hbm3e_guarded_scrub_port.sv"
PATROL = "hw/rtl/hbm3e/VX_hbm3e_guarded_scrub_patrol.sv"
HARNESS = f"hw/dv/hbm_de/{TOP}.sv"
PORT_NAME, PATROL_NAME, HARNESS_NAME = (Path(item).name for item in (PORT, PATROL, HARNESS))
RTL_SHA256 = {
    PORT: "36efff2b0c2c269cb64b9b074b655c33764b80edfe365d08de353e1d7e2fbbd5",
    PATROL: "9a247656182afd5e1d15450271716f434cae44fa3272b519198c5ce75b0be71c",
    HARNESS: "49c0f1ec3aa14cb1aee90fbe35be6784ab28714cae351975598eb90dcff31bac",
}
# The actual constraint inventory of the sealed lowered baseline, not a line
# count. Never select out the assertions to make a positive proof pass.
ASSERT_COUNT = 23
ASSUME_COUNT = 2
DEPTH = 32
MAX_TIMEOUT = 210
COVERS = (
    "cover_unused_revoke",
    "cover_stop_drain",
    "cover_done_priority",
    "cover_media_priority",
    "cover_yield_and_pace",
    "cover_attempt_limit",
)
MUTANT_CHECK = "unused_grant_veto_is_revoke"
ARMED_ORIGINAL = "                    state_q <= (no_more_work || defer_next) ? REVOKE_OFFER : COMMAND_OFFER;\n"
ARMED_MUTANT = ("                    state_q <= (range_done || stop_after || attempt_limit || defer_next)\n"
                "                             ? REVOKE_OFFER : COMMAND_OFFER;\n")
TOOLS_SHA256 = {
    "bin/yosys": "7c3e3396b38c129dd7485be5a0a0f0da8e495a94c8fd486059e3bea043a588d6",
    "libexec/yosys": "f530db107f363749925193a5f3964edc4de3a257a3b2465ff533ca977ad01d85",
    "share/yosys/plugins/slang.so": "7a12fdbdd08e0f515e1271d515ab5d08244959d22a9045bc9c59584f76f91f3d",
    "bin/yosys-smtbmc": "1eaa8457ba53f48df9c7023f2eac3a40022ddb005401a6214f25b7be364b6b08",
    "libexec/yosys-smtbmc": "c6936cc0ffcfabc9eeef4a7158844e5908d72805f2d988fb5501898f55462692",
    "bin/bitwuzla": "c431fcbda03829b2e06955be1b52186de2fcbd40415e86abad4704fb994bf40a",
    "share/yosys/python3/smtio.py": "f8d67fd1626fbdf611aa4f34885206d0336aa7ef5193bc84d6926f0f515e0d88",
    "share/yosys/python3/ywio.py": "537d38a17af01d67c4ff4c5e6fb88f01b4dad7d0f9f6cb5cd13e2429036d5cfb",
    "bin/tabbypy3": "76e89d5ea37ccf68a852116ed48c364e28cc69e193b769faa431bec7f7883684",
    "libexec/python3.11": "851b1c9d27609b8ff34a9ca77d28d52a45be6fd1508dd8124ba5fdefde6b5dd9",
    "lib/libpython3.11.so.1.0": "1ef266e67e06b47f522e6c5fb47612f5cb9a73e9d647573d43c5d9f48970a9a2",
    "lib/ld-linux-x86-64.so.2": "c5e80a563850d6ab5c2f2482e4202d9c1b71fbf44854b8c399e63527202c64e1",
}
SAFE_TOKEN = re.compile(r"[A-Za-z0-9_./+\-]+")
DIAGNOSTIC = re.compile(r"(?im)(?<![\w\\])%?(?:warning|error|fatal)\s*:|^[ \t]*assertion failed\b")
YOSYS_VERSION = re.compile(r"Yosys 0\.71\+211 \(git sha1 bc7e35f27(?:,|\))")
BMC_PREFIX = re.compile(r"^##[ \t]+[0-9]+:[0-9]{2}:[0-9]{2}[ \t]+")
BMC_STEP = re.compile(r"Checking (assumptions|assertions) in step ([0-9]+)\.\.")
SAT_TERMINAL = re.compile(r"SAT (?:proof|solving) finished\b")
SAT_WITNESS_MARKER = "SAT proof finished - model found: FAIL!"
SMT_CHECKS = {
    "assert": re.compile(r"^; yosys-smt2-assert ([0-9]+)(?:[ \t]|$)", re.MULTILINE),
    "assume": re.compile(r"^; yosys-smt2-assume ([0-9]+)(?:[ \t]|$)", re.MULTILINE),
}


class GateError(Exception):
    """Incomplete, out-of-scope or contradictory proof evidence."""


def need(value: bool, message: str) -> None:
    if not value:
        raise GateError(message)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def hashes(paths: dict[str, Path]) -> dict[str, str]:
    return {name: sha256(path) for name, path in paths.items()}


def read(path: Path) -> str:
    return path.read_bytes().decode("utf-8", errors="strict")


def output_directory(requested: Path) -> Path:
    need(not requested.is_symlink(), "output directory must not be a symlink")
    out = requested.resolve()
    need(not out.is_relative_to(ROOT), "output directory must be outside the checkout")
    need(bool(SAFE_TOKEN.fullmatch(str(out))), "output directory has an unsafe tool token")
    if out.exists():
        need(out.is_dir() and not any(out.iterdir()), "output directory is not fresh and empty")
    else:
        out.mkdir(parents=True, exist_ok=False)
    return out


def tool_bundle(args: argparse.Namespace) -> tuple[Path, dict[str, Path]]:
    yosys = args.yosys.resolve(strict=True)
    suite = yosys.parent.parent
    roles = {"bin/yosys": args.yosys, "share/yosys/plugins/slang.so": args.slang_plugin,
             "bin/yosys-smtbmc": args.smtbmc, "bin/bitwuzla": args.bitwuzla}
    need(bool(SAFE_TOKEN.fullmatch(str(suite))), "tool suite path has an unsafe token")
    need(all(asked.resolve(strict=True) == suite / path for path, asked in roles.items()),
         "select executables/plugin from the same pinned OSS CAD suite")
    files = {name: suite / name for name in TOOLS_SHA256}
    need(all(path.is_file() and path.resolve(strict=True) == path for path in files.values()),
         "a pinned suite input is not a direct file")
    need(all(os.access(files[key], os.X_OK) for key in (
        "bin/yosys", "libexec/yosys", "bin/yosys-smtbmc", "bin/bitwuzla",
        "bin/tabbypy3", "libexec/python3.11", "lib/ld-linux-x86-64.so.2"
    )), "a pinned suite caller or tool backend is not executable")
    need(hashes(files) == TOOLS_SHA256, "pinned suite bytes differ")
    return suite, files


def normalized_bmc(log: str) -> list[str]:
    return [BMC_PREFIX.sub("", line.strip()) for line in log.splitlines()]


def step_inventory(messages: list[str]) -> list[tuple[str, str]]:
    records = [BMC_STEP.fullmatch(line) for line in messages
               if ("Checking assumptions in step" in line or "Checking assertions in step" in line)]
    need(all(match is not None for match in records), "unrecognized BMC presat/check record")
    return [match.groups() for match in records if match]


def ordered_steps(end: int) -> list[tuple[str, str]]:
    return [(kind, str(step)) for step in range(end + 1) for kind in ("assumptions", "assertions")]


def proof_verdict(log: str) -> None:
    messages = normalized_bmc(log)
    need([line for line in messages if "Solver:" in line] == ["Solver: bitwuzla"],
         "expected exactly one Bitwuzla solver record")
    need([line for line in messages if "Status:" in line] == ["Status: PASSED"],
         "BMC did not produce a unique PASSED result")
    need(step_inventory(messages) == ordered_steps(DEPTH), "BMC skipped or repeated a presat/assertion step")
    final_check = f"Checking assertions in step {DEPTH}.."
    need(messages.index(final_check) < messages.index("Status: PASSED"), "PASSED preceded the final check")


def cover_verdict(log: str, cover: str) -> None:
    rows = [line.strip() for line in log.splitlines()]
    markers = [line for line in rows if SAT_TERMINAL.search(line)]
    need(markers == [SAT_WITNESS_MARKER], f"{cover}: missing or contradictory SAT countermodel")
    # SAT checks the negation of the driven sticky goal; failure here means
    # existence of a witness. Require the actual queried bit at the last step.
    row_name = rf"{DEPTH}\s+\\{re.escape(cover)}"
    values = [line for line in rows[rows.index(SAT_WITNESS_MARKER) + 1:]
              if re.match(row_name + r"(?:\s|$)", line)]
    need(len(values) == 1 and bool(re.fullmatch(row_name + r"\s+1\s+1\s+1", values[0])),
         f"{cover}: did not report the driven step-{DEPTH} goal at one")


def mutant_anchor(harness_text: str) -> tuple[int, int]:
    matches = list(re.finditer(rf"\b{MUTANT_CHECK}\s*:\s*assert\b[^;]*;", harness_text))
    need(len(matches) == 1, "independent causal assertion label is missing or repeated")
    start, finish = matches[0].span()
    return (1 + harness_text.count("\n", 0, start), 1 + harness_text.count("\n", 0, finish))


def mutant_verdict(log: str, assertion_lines: tuple[int, int]) -> dict:
    messages = normalized_bmc(log)
    need([line for line in messages if "Solver:" in line] == ["Solver: bitwuzla"],
         "causal check was not a pinned Bitwuzla run")
    need([line for line in messages if "Status:" in line] == ["Status: FAILED"] and
         messages.count("BMC failed!") == 1, "causal mutant did not produce an assertion counterexample")
    checks = step_inventory(messages)
    need(bool(checks) and len(checks) % 2 == 0, "causal mutant has incomplete presat/check steps")
    reached = len(checks) // 2 - 1
    need(0 < reached <= DEPTH and checks == ordered_steps(reached),
         "causal mutant has a noncontiguous proof prefix")
    failures = [line for line in messages if "Assert failed in " in line]
    span = re.compile(rf"{re.escape(HARNESS_NAME)}:(\d+)(?:\.|\b)")
    target = []
    for line in failures:
        location = span.search(line)
        if re.search(rf"\b{MUTANT_CHECK}\b", line) or (
            location and assertion_lines[0] <= int(location.group(1)) <= assertion_lines[1]
        ):
            target.append(line)
    need(len(target) == 1 and messages.index(target[0]) < messages.index("Status: FAILED"),
         "counterexample missed the independent unused-grant revoke assertion")
    return {"first_failed_step": reached, "matching_assertion": target[0], "all_assert_failures": failures}


def no_unexpected_diagnostic(log: str) -> None:
    need(not DIAGNOSTIC.search(log), "unexpected tool warning, error or fatal diagnostic")


def output_manifest(path: Path) -> dict[str, str]:
    files = {}
    for name in ("logs", "baseline", "mutant"):
        for artifact in (path / name).rglob("*"):
            need(not artifact.is_symlink(), "evidence must not contain a symlink")
            if artifact.is_file():
                files[artifact.relative_to(path).as_posix()] = sha256(artifact)
    return files


class Run:
    def __init__(self, args: argparse.Namespace, out: Path, receipt: dict):
        self.args, self.out, self.receipt = args, out, receipt
        self.suite, self.tools = tool_bundle(args)
        self.env = {
            "PATH": str(self.suite / "bin") + os.pathsep + os.defpath,
            "LC_ALL": "C", "LANG": "C", "HOME": str(out / "home"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        Path(self.env["HOME"]).mkdir()
        self.logs = out / "logs"
        self.logs.mkdir()

    def invoke(self, label: str, argv: list[str], cwd: Path, expected_rc: int = 0) -> str:
        self.receipt["phase"] = label
        log_path = self.logs / f"{label}.log"
        tmp = self.out / "tmp" / label
        tmp.mkdir(parents=True)
        env = self.env | {"TMPDIR": str(tmp)}
        start = time.monotonic()
        result = None
        try:
            with log_path.open("xb") as log:
                with subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                      stdout=log, stderr=subprocess.STDOUT, start_new_session=True) as proc:
                    try:
                        result = proc.wait(timeout=self.args.timeout)
                    except subprocess.TimeoutExpired as exc:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        result = proc.wait()
                        raise GateError(f"{label}: reached the {self.args.timeout}s tool timeout") from exc
        finally:
            if log_path.is_file():
                self.receipt["steps"][label] = {
                    "argv": argv, "exit_code": result, "log_sha256": sha256(log_path),
                    "elapsed_seconds": round(time.monotonic() - start, 3),
                }
        need(result == expected_rc, f"{label}: expected exit {expected_rc}, got {result}")
        log_text = read(log_path)
        no_unexpected_diagnostic(log_text)
        return log_text

    def yosys(self, label: str, commands: str, case: Path, *, slang: bool = False) -> str:
        script = case / f"{label}.ys"
        script.write_bytes((commands + "\n").encode("ascii"))
        started_sha = sha256(script)
        argv = [str(self.tools["bin/yosys"]), "-Q", "-T"]
        if slang:
            argv += ["-m", str(self.tools["share/yosys/plugins/slang.so"])]
        argv += ["-s", script.name]
        log = self.invoke(label, argv, case)
        need(sha256(script) == started_sha, f"{label}: flow script changed during execution")
        return log


    def elaborate(self, case: Path, label: str) -> tuple[Path, Path]:
        # read_slang digests exactly the three staged sources. The production
        # simulation ASSERTIONS macro is not set in this independent harness.
        self.yosys(
            f"{label}-elab",
            f"read_slang -D SYNTHESIS --top {TOP} {PORT_NAME} {PATROL_NAME} {HARNESS_NAME}\n"
            f"prep -top {TOP}\n"
            "flatten\nmemory_map\nasync2sync\nchformal -lower\nopt_clean\n"
            f"select -assert-count {ASSERT_COUNT} t:$assert\n"
            f"select -assert-count {ASSUME_COUNT} t:$assume\n"
            "check -assert\nwrite_rtlil lowered.il\nwrite_json lowered.json",
            case, slang=True,
        )
        lowered = case / "lowered.il"
        rtlil = read(lowered)
        for name, count in (("assert", ASSERT_COUNT), ("assume", ASSUME_COUNT)):
            inventory = re.findall(rf"(?m)^  cell \${name} (.+)$", rtlil)
            need(len(inventory) == count and len(set(inventory)) == count,
                 f"{label}: unexpected lowered {name} inventory")
        modules = json.loads(read(case / "lowered.json"))["modules"]
        need(set(modules) == {TOP}, f"{label}: elaborated proof top is absent or not a closed model")
        ports = modules[TOP]["ports"]
        actual_covers = {name for name in ports if name.startswith("cover_")}
        need(actual_covers == set(COVERS), f"{label}: observable cover set changed")
        for name in COVERS:
            spec = ports[name]
            need(spec["direction"] == "output" and len(spec["bits"]) == 1 and
                 type(spec["bits"][0]) is int, f"{label}: cover {name} is not a driven symbolic output")
        export = case / "design.smt2"
        self.yosys(f"{label}-smt2", bound_rtlil() + "write_smt2 -wires design.smt2", case)
        text = read(export)
        for name, count in (("assert", ASSERT_COUNT), ("assume", ASSUME_COUNT)):
            ids = SMT_CHECKS[name].findall(text)
            need(len(ids) == count and len(set(ids)) == count,
                 f"{label}: SMT2 property export lost or repeated {name} checks")
        return lowered, export

    def bmc(self, case: Path, label: str, *, expected_rc: int = 0) -> str:
        return self.invoke(
            label, [str(self.tools["bin/yosys-smtbmc"]), "-s", "bitwuzla", "--presat",
                    "--noprogress", "-m", TOP, "-t", str(DEPTH + 1), "design.smt2"], case, expected_rc
        )


def bound_rtlil() -> str:
    return (f"read_rtlil lowered.il\nhierarchy -check -top {TOP}\n"
            f"select -assert-count {ASSERT_COUNT} t:$assert\n"
            f"select -assert-count {ASSUME_COUNT} t:$assume\n")


def stage(sources: dict[str, Path], case: Path) -> dict[str, Path]:
    case.mkdir()
    result = {}
    for name, source in sources.items():
        target = case / source.name
        target.write_bytes(source.read_bytes())
        result[name] = target
    need(hashes(result) == RTL_SHA256, "staged source differs from exact release and harness")
    return result


def verify(args: argparse.Namespace, out: Path, receipt: dict) -> None:
    sources = {name: ROOT / name for name in RTL_SHA256}
    need(all(path.is_file() and path.resolve(strict=True) == path for path in sources.values()),
         "exact RTL/harness files must be direct checkout assets")
    need(hashes(sources) == RTL_SHA256, "actual production RTL or harness hash differs")
    need(ASSERT_COUNT > 0 and ASSUME_COUNT > 0 and len(COVERS) == len(set(COVERS)) == 6,
         "empty or contradictory property/cover inventory")
    runner_hash = sha256(RUNNER)
    receipt.update(source_sha256=RTL_SHA256, runner_sha256=runner_hash, tool_sha256=TOOLS_SHA256)
    run = Run(args, out, receipt)
    version = run.invoke("yosys-version", [str(run.tools["bin/yosys"]), "-V"], out)
    need(len(version.splitlines()) == 1 and bool(YOSYS_VERSION.search(version)),
         "Yosys version disagrees with the pinned formal suite")
    receipt["yosys_version"] = version.strip()

    baseline = out / "baseline"
    baseline_sources = stage(sources, baseline)
    lowered, smt2 = run.elaborate(baseline, "baseline")
    stable_baseline = {path.name: sha256(path) for path in (lowered, smt2)}
    proof_verdict(run.bmc(baseline, "baseline-bmc"))
    receipt["baseline"] = {
        "solver": "bitwuzla", "presat": True, "checked_step_range": [0, DEPTH],
        "lowered_assertions": ASSERT_COUNT, "lowered_assumptions": ASSUME_COUNT,
        "exported_assertions": ASSERT_COUNT, "exported_assumptions": ASSUME_COUNT,
        "netlists_sha256": stable_baseline,
    }
    cover_meaning = {
        "cover_unused_revoke": "installed permit revoked on time veto before any command",
        "cover_stop_drain": "STOP drains true admitted work rather than time or count expiry",
        "cover_done_priority": "successful last beat wins a simultaneous stop/time/cap race",
        "cover_media_priority": "real matching media failure wins and retains the failed cursor",
        "cover_yield_and_pace": "separate gap and foreground deferrals precede a second grant",
        "cover_attempt_limit": "successful first beat exhausts attempt cap, not the whole range",
    }
    for goal in COVERS:
        # Prove only goal==0 at the final step, rather than assuming DUT
        # assertions. No assumption is added to make this goal reachable.
        query = (bound_rtlil() + f"select {TOP}\n"
                 f"sat -seq {DEPTH} -set-assumes -prove-skip {DEPTH - 1} -prove {goal} 0 -show {goal}")
        cover_verdict(run.yosys(goal, query, baseline), goal)
        receipt["covers"][goal] = {"step": DEPTH, "observed_bit": 1, "mode": "negated_final",
                                    "meaning": cover_meaning[goal]}

    # Only an out-of-tree copy of the patrol is mutated. The same exact
    # independent harness and P34 child must detect the omitted deadline veto.
    bad_case = out / "mutant"
    mutant_sources = stage(sources, bad_case)
    original = read(mutant_sources[PATROL])
    need(original.count(ARMED_ORIGINAL) == 1, "unambiguous ARMED deadline mutation anchor missing")
    mutant_sources[PATROL].write_bytes(original.replace(ARMED_ORIGINAL, ARMED_MUTANT).encode("utf-8"))
    mutant_pins = hashes(mutant_sources)
    need(mutant_pins[PATROL] != RTL_SHA256[PATROL] and
         all(mutant_pins[name] == RTL_SHA256[name] for name in (PORT, HARNESS)),
         "out-of-tree causal control changed an unintended input")
    mutant_il, mutant_smt = run.elaborate(bad_case, "mutant")
    stable_mutant = {path.name: sha256(path) for path in (mutant_il, mutant_smt)}
    bad_bmc = run.bmc(bad_case, "mutant-bmc", expected_rc=1)
    contradiction = mutant_verdict(bad_bmc, mutant_anchor(read(mutant_sources[HARNESS])))
    receipt["mutant"] = {
        "changed_source": PATROL, "mutation": "remove elapsed deadline veto from ARMED only",
        "source_sha256": mutant_pins, "netlists_sha256": stable_mutant,
        **contradiction,
    }

    receipt["phase"] = "postflight"
    need(tuple(receipt["covers"]) == COVERS, "a separate cover witness was skipped")
    need(hashes(sources) == RTL_SHA256 and hashes(baseline_sources) == RTL_SHA256 and
         hashes(mutant_sources) == mutant_pins and hashes(run.tools) == TOOLS_SHA256 and
         sha256(RUNNER) == runner_hash and
         {path.name: sha256(path) for path in (lowered, smt2)} == stable_baseline and
         {path.name: sha256(path) for path in (mutant_il, mutant_smt)} == stable_mutant,
         "a bound tool, design input or proof netlist changed during execution")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yosys", required=True, type=Path)
    parser.add_argument("--slang-plugin", required=True, type=Path)
    parser.add_argument("--smtbmc", required=True, type=Path)
    parser.add_argument("--bitwuzla", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path, help="fresh directory outside the checkout")
    parser.add_argument("--timeout", type=int, default=120, help=f"seconds per process, maximum {MAX_TIMEOUT}")
    args = parser.parse_args()
    if not 1 <= args.timeout <= MAX_TIMEOUT:
        parser.error(f"--timeout must be between 1 and {MAX_TIMEOUT} seconds")
    try:
        out = output_directory(args.out_dir)
    except (GateError, OSError) as exc:
        print(f"guarded scrub patrol formal: {exc}", file=sys.stderr)
        return 1
    receipt = {
        "schema_version": 1, "scope": "actual P35 and P34 at the typed abstract guard boundary",
        "outcome": "fail", "phase": "preflight", "depth": DEPTH, "steps": {}, "covers": {},
    }
    try:
        verify(args, out, receipt)
        receipt["evidence_sha256"] = output_manifest(out)
    except (GateError, OSError, ValueError, KeyError, TypeError) as exc:
        receipt["error"] = str(exc)
        print(f"guarded scrub patrol formal: {exc}", file=sys.stderr)
    else:
        receipt.update(phase="complete", outcome="pass")
    try:
        (out / "summary.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n",
                                          encoding="utf-8")
    except OSError as exc:
        print(f"guarded scrub patrol formal: cannot write receipt: {exc}", file=sys.stderr)
        return 1
    if receipt["outcome"] == "pass":
        print("guarded scrub patrol bounded formal PASS: steps 0..32, six witnesses, one causal control")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
