#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bounded formal gate for the published opt-in DXA CTA read gate.

Verify the actual read-gate RTL and stock LSU interface in small symbolic
geometries with independent immediate checks. This does not prove liveness,
full-width equivalence, a default barrier, or physical/device behavior.
"""
import argparse
import hashlib
import shutil
import signal
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[3]
DV = Path("hw/dv/hbm_de")
PACKAGE = Path("hw/rtl/VX_gpu_pkg.sv")
LSU_IF = Path("hw/rtl/mem/VX_lsu_mem_if.sv")
LEAF = Path("hw/rtl/dxa/v2/VX_dxa_v2_cta_lmem_read_gate.sv")
TOP = "formal_dxa_v2_cta_lmem_read_gate"
HARNESS = DV / (TOP + ".sv")
RUNNER = DV / "run_dxa_v2_cta_lmem_read_gate_formal.py"
HEADERS = tuple(Path("hw/rtl") / name for name in ("VX_define.vh", "VX_platform.vh", "VX_scope.vh"))
FROZEN_SHA256 = "853eaa9cb36e6d842c98518606c3ff81893221449c73c9c3bcfbe187b196ab26"
FROZEN = {
    "VERSION": "018ec3baa6903a49e5fee8cd88e3a235e50f36e6b40a54c0540e1f4339c675fe",
    "VX_config.toml": "a1c49de52a0373b5f74706528d46bea1181c54f7769dd03994e033c7ddd710bf",
    "VX_types.toml": "f8eb0b3343f66ebe0a3c9030c8c9150c13638e7c23744b00b2fcf8ce005d5f23",
    "ci/gen_config.py": "b710a1b80c89d327adf079e61aec9f5d4f950d89342b633b6b00871e50abe165",
    "configure": "645cdad95c31a959a36c795c37b2b7e4c0202f19c53093aa9067cda3ef23a0be",
    "hw/rtl/VX_define.vh": "15b07896d0efee1253a969efa4444cd9d2159b107cc4149258ce37a08c39e0bd",
    "hw/rtl/VX_gpu_pkg.sv": "b6e26da12236279ca4c3a3b158df149045ad3b4cb93ea5facb21f1a4e019d202",
    "hw/rtl/VX_platform.vh": "0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e",
    "hw/rtl/VX_scope.vh": "14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008",
    "hw/rtl/dxa/v2/VX_dxa_v2_cta_lmem_read_gate.sv": "aea195934e06f95f422ba2f1837f5ff599e680c627bb7dc276b3de2a39afd11c",
    "hw/rtl/mem/VX_lsu_mem_if.sv": "01eaa6e81585645921ba88317e905abe3a79bd2b8028ef577fecfe8f66c5b8c8",
    "profiles/aigpu-b2-tile.json": "26cd420d56486808e8a62685e7533387103275beda82ba5b30296ac58c45d270",
    "vortex_opae.toml": "4940aa87da6b9636e684462aba1d3393d405fe0b4ac02d1d5797d13ff544cd42",
}
CONFIGURED_HEADER_SHA256 = {
    "VX_config.vh": "d9a123de82f2fce0a7f5df526be6498c899e379cc0e63613c1534711e5566508",
    "VX_types.vh": "1896f4b7c3872b40bd0f953e0f200ffa143da631f49150399ca098cc7f5cb120",
}
SUITE_SHA256 = {
    "bitwuzla_solver": "c431fcbda03829b2e06955be1b52186de2fcbd40415e86abad4704fb994bf40a",
    "slang_plugin": "7a12fdbdd08e0f515e1271d515ab5d08244959d22a9045bc9c59584f76f91f3d",
    "smtbmc_backend": "c6936cc0ffcfabc9eeef4a7158844e5908d72805f2d988fb5501898f55462692",
    "smtbmc_launcher": "1eaa8457ba53f48df9c7023f2eac3a40022ddb005401a6214f25b7be364b6b08",
    "smtbmc_smtio": "f8d67fd1626fbdf611aa4f34885206d0336aa7ef5193bc84d6926f0f515e0d88",
    "smtbmc_ywio": "537d38a17af01d67c4ff4c5e6fb88f01b4dad7d0f9f6cb5cd13e2429036d5cfb",
    "yosys_backend": "f530db107f363749925193a5f3964edc4de3a257a3b2465ff533ca977ad01d85",
    "yosys_launcher": "7c3e3396b38c129dd7485be5a0a0f0da8e495a94c8fd486059e3bea043a588d6",
}
# Exact positive and independent covers measured on f8930034ca3431a06aa26e4cf3703219f33eb7f0.
HARNESS_SHA256 = "69a1210c4febee7815867c53983fefdcdb5f4c118ccc0014c9759734d2c7bdc5"
BASE_ASSERTIONS = 106
BASE_ASSUMPTIONS = 10
COVER_METHOD = "negated_final"
FLOOR = 10 << 30
START = FLOOR + (256 << 20)
ABORT = FLOOR + (128 << 20)
CAP = 128 << 20
POLL_SECONDS = 0.2
DEPTH = 32
MAX_SECONDS, ELAB_SECONDS, COVER_SECONDS, VERSION_SECONDS = 210, 60, 60, 10
COVERS = (
    "cover_sparse_reverse",
    "cover_foreign_request",
    "cover_held_data_release",
    "cover_preflight_cancel_reuse",
    "cover_full_count_failure",
    "cover_malformed_echo_debt",
    "cover_out_of_bounds",
    "cover_quarantine",
    "cover_single_cta",
)
PROVED = "SAT proof finished - no model found: SUCCESS!"
DISPROVED = "SAT proof finished - model found: FAIL!"
SOLVER_RESULT = re.compile(r"SAT (?:proof|solving) finished\b")
DIAGNOSTIC = re.compile(r"(?<![\w\\])%?(?:warning|error|fatal)\s*:|^[ \t]*assertion failed\b",
                        re.IGNORECASE | re.MULTILINE)
ASSERT_CELL = re.compile(r"^  cell \$assert ", re.MULTILINE)
ASSUME_CELL = re.compile(r"^  cell \$assume ", re.MULTILINE)
SMT2_ASSUMPTION = re.compile(r"^; yosys-smt2-assume ([0-9]+)(?:[ \t]|$)", re.MULTILINE)
SMT2_ASSERTION = re.compile(r"^; yosys-smt2-assert ([0-9]+)(?:[ \t]|$)", re.MULTILINE)
SMTBMC_PREFIX = re.compile(r"^##[ \t]+[0-9]+:[0-9]{2}:[0-9]{2}[ \t]+")
SMTBMC_STEP = re.compile(r"Checking (assumptions|assertions) in step ([0-9]+)\.\.")
VERSION = re.compile(r"^Yosys ([0-9]+(?:\.[0-9]+)+(?:\+[0-9]+)?)(?: \(git sha1 ([0-9a-f]{7,40})\b)?")


class GateError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def verdict(transcript, status, *, marker=None, cover=None):
    if status != 0 or DIAGNOSTIC.search(transcript):
        raise GateError("unexpected_tool_diagnostic", "tool failed or reported an unlisted diagnostic")
    lines = [line.strip() for line in transcript.splitlines()]
    records = [line for line in lines if SOLVER_RESULT.match(line)]
    if records != ([marker] if marker else []):
        raise GateError("unexpected_solver_record", "missing or contradictory SAT terminal record")
    if cover:
        witness = re.compile(rf"{DEPTH}\s+\\{re.escape(cover)}\s+1\s+1\s+1")
        # The response must be a real countermodel row after the solver
        # terminal and show the driven goal at the exact bounded step.
        rows = [line for line in lines[lines.index(marker) + 1:]
                if re.match(rf"{DEPTH}\s+\\{re.escape(cover)}(?:\s|$)", line)]
        if len(rows) != 1 or not witness.fullmatch(rows[0]):
            raise GateError("missing_cover_witness", "no concrete step-32 sticky goal at decimal/hex/binary one")


def smtbmc_verdict(transcript):
    messages = [SMTBMC_PREFIX.sub("", line.strip()) for line in transcript.splitlines()]
    solvers = [line for line in messages if "Solver:" in line]
    statuses = [line for line in messages if "Status:" in line]
    steps = [SMTBMC_STEP.fullmatch(line) for line in messages
             if "Checking assumptions in step" in line or "Checking assertions in step" in line]
    if solvers != ["Solver: bitwuzla"] or statuses != ["Status: PASSED"]:
        raise GateError("invalid_smtbmc_status", "expected one Bitwuzla solver record and one PASSED result")
    expected = [(kind, str(step)) for step in range(DEPTH + 1) for kind in ("assumptions", "assertions")]
    if any(match is None for match in steps) or [match.groups() for match in steps] != expected:
        raise GateError("incomplete_bmc_steps", "presat and assertion checks must cover each ordered step from 0 to 32")
    if messages.index("Status: PASSED") < max(i for i, line in enumerate(messages) if SMTBMC_STEP.fullmatch(line)):
        raise GateError("early_smtbmc_status", "PASSED did not follow the last assertion check")


def parser_controls():
    name = COVERS[0]
    row = f"    {DEPTH} \\{name} 1 1 1\n"
    trace = DISPROVED + "\n" + row
    verdict(trace, 0, marker=DISPROVED, cover=name)
    cases = (
        ("", 0), (PROVED + "\n" + row, 0), (trace + PROVED + "\n", 0),
        (DISPROVED + "\n", 0), (row + DISPROVED + "\n", 0),
        (trace.replace(f"    {DEPTH}", f"    {DEPTH - 1}"), 0),
        (trace.replace("1 1 1", "1 1 0"), 0), (trace.replace("1 1 1", "x x x"), 0),
        (trace + row, 0), (trace.replace(name, COVERS[1]), 0),
        (trace + "Warning: unexpected\n", 0), (trace, 1),
    )
    for transcript, status in cases:
        try:
            verdict(transcript, status, marker=DISPROVED, cover=name)
        except GateError:
            continue
        raise GateError("parser_control_failed", "cover parser accepted a negative control")
    prefix = "##   0:00:00  "
    bmc_steps = [f"Checking {kind} in step {step}.." for step in range(DEPTH + 1)
                 for kind in ("assumptions", "assertions")]
    positive = "".join(prefix + line + "\n" for line in ("Solver: bitwuzla", *bmc_steps, "Status: PASSED"))
    smtbmc_verdict(positive)
    bad_bmc = (
        positive.replace("Solver: bitwuzla", "Solver: z3"),
        positive.replace("Status: PASSED", "Status: UNKNOWN"),
        positive + prefix + "Status: FAILED\n",
        positive.replace(prefix + "Checking assertions in step 32..\n", ""),
        positive.replace(prefix + "Checking assumptions in step 17..\n", ""),
        positive.replace("Checking assertions in step 32..", "Checking assertions in step 31.."),
        prefix + "Status: PASSED\n" + positive.replace(prefix + "Status: PASSED\n", ""),
    )
    for transcript in bad_bmc:
        try:
            smtbmc_verdict(transcript)
        except GateError:
            continue
        raise GateError("parser_control_failed", "incremental proof parser accepted a negative control")
    return len(cases) + len(bad_bmc)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def executable(name):
    tool = shutil.which(name)
    if not tool:
        raise GateError("tool_missing", f"cannot resolve {name}")
    return Path(tool).absolute()


def group_signal(pid, sig=0):
    try:
        os.killpg(pid, sig)
        return True
    except ProcessLookupError:
        return False


def stop_group(process):
    if group_signal(process.pid, signal.SIGTERM):
        until = time.monotonic() + 1
        while time.monotonic() < until:
            process.poll()
            if not group_signal(process.pid):
                break
            time.sleep(0.02)
        else:
            group_signal(process.pid, signal.SIGKILL)
    process.wait(timeout=2)


def disk_sample(path):
    fs = os.statvfs(path)
    size = 0
    for child in path.rglob("*"):
        try:
            size += child.lstat().st_blocks * 512
        except FileNotFoundError:
            pass  # A tool can discard one of its own transient files.
    return fs.f_bavail * fs.f_frsize, size




def canonical(values):
    return hashlib.sha256("".join(f"{k}\t{v}\n" for k, v in sorted(values.items())).encode("ascii")).hexdigest()


def snapshot(path_map):
    """Hash using explicit logical names, never host tool/checkout paths."""
    return {label: digest(path) for label, path in path_map.items()}


class Gate:
    def __init__(self, args, out, receipt):
        self.args, self.out, self.receipt = args, out, receipt
        self.phase = "preflight"
        self.env = None

    def sample(self, required=ABORT):
        free, used = disk_sample(self.out)
        row = self.receipt["storage"]
        if self.phase == "preflight":
            row["initial_available_bytes"] = free
        row["minimum_sampled_available_bytes"] = min(row.get("minimum_sampled_available_bytes", free), free)
        row["peak_sampled_artifact_bytes"] = max(row.get("peak_sampled_artifact_bytes", used), used)
        row["last_sampled_available_bytes"] = free
        if free < required or used > CAP:
            raise GateError("storage_envelope_exceeded", f"{free} bytes available, {used} bytes allocated")

    def invoke(self, label, argv, cwd, *, limit=MAX_SECONDS, **check):
        self.phase = label
        self.sample()
        deadline = min(self.args.timeout, limit)
        log = self.out / f"{label}.log"
        began = time.monotonic()
        child = None
        try:
            with log.open("wb") as stream:
                child = subprocess.Popen([str(arg) for arg in argv], cwd=cwd, env=self.env, stdout=stream,
                                         stderr=subprocess.STDOUT, start_new_session=True)
                try:
                    while child.poll() is None:
                        self.sample()
                        remaining = deadline - (time.monotonic() - began)
                        if remaining <= 0:
                            raise GateError("tool_timeout", f"exceeded the {deadline}s tool deadline")
                        try:
                            child.wait(timeout=min(remaining, POLL_SECONDS))
                        except subprocess.TimeoutExpired:
                            pass
                    if group_signal(child.pid, 0):
                        raise GateError("live_process_group", "tool children outlived their leader")
                finally:
                    if child.poll() is None or group_signal(child.pid, 0):
                        stop_group(child)
            self.sample()
            if time.monotonic() - began > deadline:
                raise GateError("tool_timeout", f"exceeded the {deadline}s tool deadline")
        finally:
            if log.is_file():
                self.receipt["steps"][label] = {
                    "exit_code": child.returncode if child is not None else None,
                    "log_sha256": digest(log),
                    "seconds": round(time.monotonic() - began, 3), "limit_seconds": deadline,
                }
        transcript = log.read_bytes().decode("utf-8", errors="strict")
        verdict(transcript, child.returncode, marker=check.pop("marker", None), **check)
        return transcript

    def y(self, label, script, cwd, *, slang=False, **check):
        plugin = ["-m", self.plugin] if slang else []
        return self.invoke(label, [self.yosys, "-Q", "-T", *plugin, "-p", script], cwd, **check)

    def elaborate(self, label, path, *, assertions, assumptions):
        self.y(f"{label}.elaborate",
               f"read_slang -D SYNTHESIS -D VX_CFG_XLEN=64 -D VX_CFG_XLEN_64 -I include/generated -I include --top {TOP} "
               f"{PACKAGE.name} {LSU_IF.name} {LEAF.name} {HARNESS.name}; prep -top {TOP}; "
               "flatten; memory_map; async2sync; chformal -lower; "
               "select -assert-any t:$assert; select -assert-any t:$assume; opt_clean; "
               f"select -assert-count {assertions} t:$assert; select -assert-count {assumptions} t:$assume; "
               "check -assert; write_rtlil design.il", path, slang=True, limit=ELAB_SECONDS)
        netlist = path / "design.il"
        body = netlist.read_text(encoding="utf-8", errors="strict")
        if len(ASSERT_CELL.findall(body)) != assertions or len(ASSUME_CELL.findall(body)) != assumptions:
            raise GateError("wrong_postopt_checks", "lowered independent assertion/assumption set drifted")
        return netlist

    @staticmethod
    def suite_tool(suite, requested, filename, label, tools):
        launcher = executable(requested)
        standard_path = suite / "bin" / filename
        canonical = standard_path.resolve(strict=True)
        if launcher.resolve(strict=True) != canonical or not canonical.is_relative_to(suite):
            raise GateError("unpinned_tool_bundle", f"{label} must be selected from the same OSS CAD suite")
        if filename == "bitwuzla":
            with standard_path.open("rb") as handle:
                if handle.read(4) != b"\x7fELF":
                    raise GateError("unpinned_solver", "Bitwuzla must be the suite's native ELF solver")
            tools["bitwuzla_solver"] = standard_path
        else:
            backend = suite / "libexec" / filename
            if not backend.resolve(strict=True).is_relative_to(suite):
                raise GateError("unpinned_tool_bundle", "SMTBMC backend must belong to the same suite")
            tools[f"{label}_launcher"] = standard_path
            tools[f"{label}_backend"] = backend
        return standard_path

    def verify(self):
        self.sample(START)
        temp = self.out / "tmp"
        temp.mkdir()
        self.env = dict(os.environ, LC_ALL="C", TMPDIR=str(temp), PYTHONDONTWRITEBYTECODE="1")
        for key in ("YOSYS_DATDIR", "YOSYS_PLUGIN_DIR", "LD_PRELOAD", "PYTHONPATH", "PYTHONHOME"):
            self.env.pop(key, None)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        self.phase = "inputs"
        self.yosys = executable(self.args.yosys).resolve(strict=True)
        self.plugin = self.args.slang_plugin.resolve(strict=True)
        suite = self.yosys.parent.parent
        expected_plugin = (suite / "share/yosys/plugins/slang.so").resolve(strict=True)
        backend = (suite / "libexec/yosys").resolve(strict=True)
        if self.plugin != expected_plugin or self.yosys == backend:
            raise GateError("unpinned_tool_bundle", "use launcher, backend and slang from the same pinned OSS CAD suite")
        tool_paths = {"yosys_launcher": self.yosys, "yosys_backend": backend, "slang_plugin": self.plugin}
        self.smtbmc = self.suite_tool(suite, self.args.smtbmc, "yosys-smtbmc", "smtbmc", tool_paths)
        self.suite_tool(suite, self.args.bitwuzla, "bitwuzla", "bitwuzla", tool_paths)
        self.env["PATH"] = os.pathsep.join((str(suite / "bin"), os.defpath, self.env.get("PATH", "")))
        for name in ("smtio", "ywio"):
            helper = suite / "share/yosys/python3" / f"{name}.py"
            if not helper.resolve(strict=True).is_relative_to(suite):
                raise GateError("unpinned_tool_bundle", "SMTBMC Python helper must belong to the same suite")
            tool_paths[f"smtbmc_{name}"] = helper
        tools = snapshot(tool_paths)
        if tools != SUITE_SHA256:
            raise GateError("suite_digest_mismatch", "actual pinned tool suite bytes differ")
        if len(COVERS) != 9 or len(set(COVERS)) != 9 or COVER_METHOD != "negated_final":
            raise GateError("invalid_cover_scope", "the nine measured independent goals do not match")
        expected = FROZEN | {HARNESS.as_posix(): HARNESS_SHA256}
        if len(FROZEN) != 13 or canonical(FROZEN) != FROZEN_SHA256:
            raise GateError("invalid_frozen_scope", "not the selected thirteen published configured inputs")
        source_paths = {name: ROOT / name for name in (*expected, RUNNER.as_posix())}
        if any(path.resolve(strict=True) != path for path in source_paths.values()):
            raise GateError("unsealed_source_path", "verification inputs must be direct checkout paths")
        sources = snapshot(source_paths)
        if len(sources) != 15 or any(sources[k] != v for k, v in expected.items()):
            raise GateError("source_drift", "a published configuration, RTL or exact formal harness changed")
        self.receipt.update(source_sha256=sources, tool_sha256=tools, rejected_parser_controls=parser_controls(),
                            frozen_dependency_sha256=FROZEN_SHA256)
        version = self.invoke("yosys.version", [self.yosys, "-V"], self.out, limit=VERSION_SECONDS)
        match = VERSION.match(version)
        if match is None or match.groups() != ("0.71+211", "bc7e35f27"):
            raise GateError("unrecognized_tool_version", "not the pinned Yosys 0.71+211 backend")
        # Never publish the raw version string or local tool paths.
        self.receipt["yosys"] = {"version": match[1], "git_revision": match[2]}

        configured = self.out / "configured"
        configured.mkdir()
        self.invoke("configure", [ROOT / "configure", "--xlen=64", "--profile=aigpu-b2-tile",
                                  "--osversion=ubuntu/focal"], configured, limit=ELAB_SECONDS)
        generated_paths = {name: configured / "hw" / name for name in CONFIGURED_HEADER_SHA256}
        if any(path.resolve(strict=True) != path for path in generated_paths.values()) \
                or snapshot(generated_paths) != CONFIGURED_HEADER_SHA256:
            raise GateError("configured_header_drift", "generated B2 XLEN64 headers are not byte-identical")
        self.receipt["configured_header_sha256"] = CONFIGURED_HEADER_SHA256

        # Stage sealed inputs and generated configuration at simple relative
        # paths. No source file or shared checkout is modified.
        self.phase = "snapshots"
        case = self.out / "baseline"
        (case / "include/generated").mkdir(parents=True)
        baseline_paths = {}
        for stock_path in (PACKAGE, LSU_IF, LEAF, HARNESS, *HEADERS):
            label = stock_path.as_posix()
            target = (case / "include" if stock_path in HEADERS else case) / stock_path.name
            target.write_bytes((ROOT / stock_path).read_bytes())
            baseline_paths[label] = target
        baseline_pins = {label: sources[label] for label in baseline_paths}
        for header_name, generated in generated_paths.items():
            target = case / "include/generated" / header_name
            target.write_bytes(generated.read_bytes())
            baseline_paths["generated/" + header_name] = target
            baseline_pins["generated/" + header_name] = CONFIGURED_HEADER_SHA256[header_name]
        if snapshot(baseline_paths) != baseline_pins:
            raise GateError("snapshot_mismatch", "a configured formal input differs from the sealed source")

        n, p = BASE_ASSERTIONS, BASE_ASSUMPTIONS
        netlist = self.elaborate("baseline", case, assertions=n, assumptions=p)
        netlist_seal = digest(netlist)

        def read_design(n, p):
            return f"read_rtlil design.il; select -assert-count {n} t:$assert; select -assert-count {p} t:$assume; "

        self.y("baseline.smt2", read_design(n, p) + f"hierarchy -check -top {TOP}; "
               f"select -assert-count {n} t:$assert; select -assert-count {p} t:$assume; "
               "write_smt2 -wires design.smt2", case)
        smt2 = case / "design.smt2"
        export_text = smt2.read_text(encoding="utf-8", errors="strict")
        for marker, expected_count in ((SMT2_ASSERTION, n), (SMT2_ASSUMPTION, p)):
            ids = marker.findall(export_text)
            if len(ids) != expected_count or len(set(ids)) != expected_count:
                raise GateError("wrong_smt2_checks", "SMT2 export did not carry exactly the lowered constraint set")
        smt2_seal = digest(smt2)
        bmc = self.invoke("baseline.bmc",
                          [self.smtbmc, "-s", "bitwuzla", "--presat", "--noprogress", "-m", TOP, "-t", DEPTH + 1, smt2.name], case)
        smtbmc_verdict(bmc)
        self.receipt["proof"] = {
            "engine": "yosys-smtbmc", "solver": "bitwuzla", "presat": True,
            "assertion_cells": n, "assumption_cells": p, "smt2_assertions": n, "smt2_assumptions": p,
            "checked_step_range": [0, DEPTH], "checked_step_count": DEPTH + 1,
            "rtlil_sha256": netlist_seal, "smt2_sha256": smt2_seal,
        }
        covers = self.receipt["covers"]
        for goal in COVERS:
            # Disprove absence of the driven sticky witness at the final
            # bounded step; there is no assumption driving the goal high.
            query = f"hierarchy -top {TOP}; select {TOP}; sat -seq {DEPTH} -set-assumes " \
                    f"-prove-skip {DEPTH - 1} -prove {goal} 0 -show {goal}"
            self.y(goal, read_design(n, p) + query, case, marker=DISPROVED, cover=goal, limit=COVER_SECONDS)
            covers[goal] = {"method": COVER_METHOD, "step": DEPTH, "observed_bit": 1}
        if digest(netlist) != netlist_seal:
            raise GateError("changed_rtlil", "baseline netlist changed between proof and covers")

        self.phase = "postflight"
        self.sample()
        if (snapshot(source_paths) != sources or snapshot(tool_paths) != tools
                or snapshot(baseline_paths) != baseline_pins or snapshot(generated_paths) != CONFIGURED_HEADER_SHA256
                or digest(netlist) != netlist_seal or digest(smt2) != smt2_seal):
            raise GateError("changed_sealed_inputs", "source, tool or baseline artifact changed during the gate")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="New or empty evidence directory outside the checkout")
    parser.add_argument("--yosys", required=True, help="Pinned OSS CAD suite bin/yosys launcher")
    parser.add_argument("--slang-plugin", required=True, type=Path, help="Slang plugin in that same suite")
    parser.add_argument("--smtbmc", required=True, help="Same-suite bin/yosys-smtbmc launcher")
    parser.add_argument("--bitwuzla", required=True, help="Same-suite bin/bitwuzla solver")
    parser.add_argument("--timeout", type=int, default=MAX_SECONDS, help=f"Seconds per Yosys process (max {MAX_SECONDS})")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT) or not 0 < args.timeout <= MAX_SECONDS:
        parser.error("requires an out-of-tree --out-dir and a bounded positive --timeout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    receipt = {
        "schema_version": 1,
        "scope": "bounded actual opt-in CTA-local read gate on the real LSU interface type; "
                 "symbolic protocol, not a stock bank, host, default barrier or device path",
        "geometry": {"cta_counts": [1, 3], "job_tag_bits": 2, "lsu_tag_bits": 8,
                     "lmem_address_bits": 6, "count_bits": 7, "endpoint_rows": 2},
        "depth": DEPTH,
        "basis": "independent immediate assertions, incremental safety steps 0–32 and nine separate "
                 "SAT countermodels to final-step goal absence; no liveness or full-width equivalence",
        "steps": {}, "covers": {},
        "coverage_notes": {
            "cover_sparse_reverse": "a CTA2 word retires while CTA0 waits for its own receipt; then CTA0 retires, reusing the LSU token across distinct ports",
            "cover_foreign_request": "wrong job tag receives a local rejection, then the same selected port legally reads on the live lease",
            "cover_held_data_release": "nonzero real response holds across multiple samples; consume it before accepted matching release",
            "cover_preflight_cancel_reuse": "accepted no-arm preflight cancels a waiting read, then genuine new same-tag job reads; not stale replay protection",
            "cover_full_count_failure": "typed transfer failure with full reported counts and DE status5/codec2 cancels the read without stock access",
            "cover_malformed_echo_debt": "while a read is owed, both wrong-mask and wrong-tag echoes drain; afterward trusted exact echo settles zero data and protocol status",
            "cover_out_of_bounds": "valid lease base48/quota16 plus offset32 gives widened absolute80 and is refused",
            "cover_quarantine": "inconsistent accepted owned aggregate yields local protocol result and keeps the gate closed when a new launch is offered",
            "cover_single_cta": "separate one CTA instance retires nonzero data from last real word and releases",
        },
        "storage": {
            "free_floor_bytes": FLOOR, "required_initial_free_bytes": START, "sampled_abort_bytes": ABORT,
            "artifact_cap_bytes": CAP, "sample_interval_seconds": POLL_SECONDS,
        },
        "tool_timeout_seconds": args.timeout,
    }
    gate = Gate(args, out, receipt)
    try:
        gate.verify()
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure={
            "phase": gate.phase, "code": error.code if isinstance(error, GateError) else "io_or_tool_setup_failure",
        })
        print(f"{gate.phase}: {error}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"DXA CTA LMEM read-gate bounded formal {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
