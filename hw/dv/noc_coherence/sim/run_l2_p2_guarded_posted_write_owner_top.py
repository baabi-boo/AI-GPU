#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify one optional posted write owner on the frozen WB and modeled RS1 path."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shlex
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[4]
DV = Path("hw/dv/noc_coherence/sim")
HBM_DV = Path("hw/dv/hbm_de")
TARGET = "l2_p2_guarded_posted_write_owner"
TOP = "tb_" + TARGET + "_top"
SV_NAME = TOP + ".sv"
CPP_NAME = TOP + ".cpp"
CPP = DV / CPP_NAME
RUNNER = DV / ("run_" + TARGET + "_top.py")
BACKING_POLICY = HBM_DV / "run_hbm3e_banked_guarded_rs_p2_backing_top.py"
SPAN_POLICY = HBM_DV / "run_hbm3e_banked_guarded_rs_span_service.py"
TOOL_POLICY = HBM_DV / "run_hbm3e_axi_banked_guarded_rs_span_u64_top.py"
ANCESTORS = {
    "hw/dv/hbm_de/run_hbm3e_banked_guarded_rs_p2_backing_top.py": "dca5145e04b3da61da809a7914fa80d42a88915a8b16f455efdbbcfc5d3a2997",
    "hw/dv/hbm_de/run_hbm3e_banked_guarded_rs_span_service.py": "7fba9731d3b351133c268258972c62a8f7ba99fe45d0121ce1370135a9bb3660",
    "hw/dv/hbm_de/run_hbm3e_axi_banked_guarded_rs_span_u64_top.py": "65b8b8dd81bbf5841dfde33674fd1b5b1f241b1ee5e6b868c637233fdffc6a89"
}
WB = Path("hw/rtl/coherence/l2_slc/VX_l2_wb_buffer.sv")
INCLUDE = Path("hw/rtl")
OLD_WB_PINS = {
    "hw/rtl/coherence/l2_slc/VX_l2_wb_buffer.sv": "fca675cfb08c5f89e2afc52f1d17015be1c9f1598239b01b2a3d413db985da31",
    "hw/rtl/VX_platform.vh": "0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e",
    "hw/rtl/VX_scope.vh": "14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008"
}
ANCESTOR_LEDGER_SHA256 = "c7f562b37b16630a80256733707281ea6e90ad2f741af34a24b04628d16a5da9"
OWNER = WB.with_name("VX_l2_p2_guarded_posted_write_owner.sv")
SV_GENERATOR = DV / "derive_p99_l2_p2_guarded_posted_write_sv.py"
NEW_PINS = {
    "hw/rtl/coherence/l2_slc/VX_l2_p2_guarded_posted_write_owner.sv": "d6daea46fb4cade91499f74e473c0d88a370c9d61480757c717ca3c5485c8015",
    "hw/dv/noc_coherence/sim/derive_p99_l2_p2_guarded_posted_write_sv.py": "da3648b48c62ec4615bd369cfbef9f541dbcf4fad8be1c7bb39875ce9800db9b",
    "hw/dv/noc_coherence/sim/tb_l2_p2_guarded_posted_write_owner_top.cpp": "4d9728e047e074bc01f598aefbca78c31d68fcf6401a0a1cfdc8367e1fb27437"
}
SV_SHA256 = "e13c1e53ae4081c04b05ee0cd8726d7c163062efedc8dc0f3f5270e648f3b935"
SV_STDOUT_SHA256 = "e30e8b5931928c1c34fbf1a710e3a2414b65b2b5bf3caf3e3e85766b04e6c2ec"
SOURCE_LEDGER_SHA256 = "15df2bd2b56e9d59d25fc2b2c3ec8add789011631a5297391dd55122e74c18bf"
OPENED_LEDGER_SHA256 = "410924a7b246d97a6261fb6c9580d00f6686e49c725ebfeb750d53e826caa388"
ACTUAL_OPENED_COUNT = 26
NORMALIZED_CPP_DEPENDENCIES_SHA256 = {
    "driver": "a57ebebe7cd463e0723daf865ad984d9b02d3d441976620cbcb02de73e5956ba",
    "unity": "dd87867416b2bff117f6f469a571b150516c68351ddbad0599a74f9a3809747d"
}
CPP_DEPENDENCY_COUNTS = {
    "driver": 7,
    "unity": 24
}
DIRECT_SOURCE = "abfc97c1c2a4bab6519885380b61d1db35de8d46"
DIRECT_TREE = "56fdbc8ecb3548f3cf4906238c1778b6733eb96f"
DIRECT_BINARY_SHA256 = "378181daea7ee8efb6f5ee22c3a0acbfdc502d1594568cb6b1baac3b61208a42"
DIRECT_VERFILES_SHA256 = "675e77e8683d1ce3af49587ccee297c5e03f03817e8d53a5a7933bb46178fccb"
DIRECT_DEPENDENCIES_SHA256 = {
    "driver": "0247c2fe55ce3d020813aa9f82d38495f9df474931150e250da5a8e8aba3b50e",
    "unity": "1230d66f106f8cb6471fcb5eae5e5410ff647272553f10bd6717576b9cf36663"
}
DIRECT_ARCHIVE_SHA256 = "00d7b7c46e51eb6b44b9e38ec1deff1fac6e858210dabf7db99438e0e831c712"
DIRECT_FRONTEND_SHA256 = {
    "lint": "2d8cfb35fd31def0889255caee761a698b5462577be754d616784dcf6b3e380b",
    "translate": "c93d0ca1eef4dd306b7f817f92336651044a104aaf91d0141edaf345ac3ff8de"
}
DIRECT_BUILD_SHA256 = {
    "serial_compile": "ae189648e479872cbb24b015454a96259255018ade1b316fea521cc88b0b4881",
    "classes": "94f0b8fb4de8c190cfc89b24a39c700f17e3ed6b84eab1a74b7f31ea97c58696"
}
MODE_ORDER = ("mounted", "typed_masks", "wrong_first")
MODE_ARGS = {mode: () if mode == "mounted" else ("--" + mode.replace("_", "-"),) for mode in MODE_ORDER}
MODE_LOG = {mode: "simulate-" + mode.replace("_", "-") for mode in MODE_ORDER}
MODE_PREFIX = {mode: "PASS " + TARGET + "_" + mode for mode in MODE_ORDER}
RESULTS = {
    "mounted": {
        "checks": 4823,
        "cycles": 332,
        "wb_enqueues": 4,
        "wb_dequeues": 3,
        "wb_retained": 1,
        "owner_takes": 3,
        "p97_takes": 3,
        "p97_receipts": 3,
        "audits": 3,
        "clean_acks": 2,
        "backing_errors": 1,
        "fifo_full_hold": 111,
        "full_turnovers": 1,
        "parked_d_hold": 10,
        "a_phy_hold": 97,
        "a_audit_hold": 9,
        "c_phy_hold": 8,
        "c_audit_hold": 9,
        "peer_takes": 1,
        "peer_results": 1,
        "peer_paid_old_owed": 1,
        "lane_admits": 4,
        "phy_reads": 1,
        "phy_writes": 3,
        "phy_errors": 1,
        "native_returns": 4,
        "modeled_positive_writes": 2,
    },
    "typed_masks": {
        "checks": 2392,
        "cycles": 166,
        "wb_enqueues": 0,
        "wb_dequeues": 0,
        "owner_takes": 3,
        "p97_takes": 2,
        "p97_receipts": 2,
        "audits": 3,
        "clean_acks": 1,
        "logical_noops": 1,
        "local_rejects": 1,
        "partial_phy_hold": 8,
        "parked_offer_hold": 17,
        "lane_admits": 2,
        "phy_reads": 1,
        "phy_writes": 1,
        "phy_errors": 0,
        "native_returns": 2,
    },
    "wrong_first": {
        "checks": 1252,
        "cycles": 64,
        "format_accepts": 1,
        "wb_enqueues": 2,
        "wb_dequeues": 0,
        "wb_retained": 2,
        "held_full": 55,
        "held_peer": 55,
        "owner_takes": 0,
        "p97_takes": 0,
        "audits": 0,
        "phy_reads": 0,
        "phy_writes": 0,
        "ref0": 1,
        "ref1": 1,
        "ref2": 1,
        "ref3": 1,
    },
}
NATIVE_STDOUT_SHA256 = {
    "mounted": "a0449e65a731d53f6501818ba04451bbb2ab9dc30220ebb65c39adcef2b1da5f",
    "typed_masks": "e068dec64a9890c4ba8dca9c87428a9398b474a06ce303bfd1d8dc07bdb85d5f",
    "wrong_first": "7bb33d233e0c94b013f22c01670467d6f79d8874b772ee1d1673acbdcd3f8337"
}
STEP_PLAN = (
    "git-root-before", "git-head-before", "git-status-before", "verilator-version",
    "derive-p91-span", "derive-p58-addr26", "derive-p58-addr26-manifest",
    "derive-p91-board", "derive-p97-board", "derive-p99-board", "lint", "translate", "compile",
    *(MODE_LOG[mode] for mode in MODE_ORDER), "git-root-after", "git-head-after", "git-status-after",
)
SHORT = 60
LINT_SECONDS, TRANSLATE_SECONDS, COMPILE_SECONDS, SIMULATE_SECONDS = 90, 100, 220, 75
SHA256_RE = re.compile(r"[0-9a-f]{64}")
GIT_RE = re.compile(r"[0-9a-f]{40}")
TOOL_PATH = re.compile(r"/[A-Za-z0-9_./-]+")
MODULE_UNIT = re.compile(r"V" + re.escape(TOP) + r"[A-Za-z0-9_]*\.(?:cpp|h)")


class GateError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def require(condition, code, detail):
    if not condition:
        raise GateError(code, detail)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stable_paths(paths):
    return {label: digest(path) for label, path in paths.items()}


def ledger(pins):
    return sha("".join(f"{label}\t{stamp}\n" for label, stamp in sorted(pins.items())).encode("ascii"))


def canonical(path):
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical_file", str(path))
    return path


def pinned_policy(path, expected):
    # Execute the very bytes that were checked, not a second path read or an
    # import found in PYTHONPATH. Neither ancestor's CLI/verify() is invoked.
    raw = canonical(path).read_bytes()
    require(sha(raw) == expected, "ancestor_policy_drift", path.name)
    scope = {"__file__": str(path), "__name__": "_frozen_" + path.stem}
    exec(compile(raw, str(path), "exec", dont_inherit=True), scope)
    require(scope["ROOT"] == ROOT, "ancestor_checkout_drift", path.name)
    return scope


def fixed_output(directory, pins):
    require(directory.is_dir() and directory.resolve(strict=True) == directory,
            "noncanonical_artifact_dir", str(directory))
    require({path.name for path in directory.iterdir()} == set(pins),
            "unexpected_projected_role", directory.name)
    paths = {name: canonical(directory / name) for name in pins}
    require(stable_paths(paths) == pins, "projected_bytes_changed", directory.name)
    return paths


def parse_controls(check, cases):
    for name, test in cases.items():
        try:
            check(test)
        except (RuntimeError, ValueError, OSError):
            continue
        raise GateError("parser_control_failed", f"accepted altered input {name}")
    return list(cases)

def validate_native_evidence(mode, row):
    r = row
    # These are independent edges observed by the test, not interchangeable
    # meanings of a posted write acknowledgement.
    if mode == "mounted":
        require(r["wb_enqueues"] == r["wb_dequeues"] + r["wb_retained"] == 4
                and r["wb_retained"] == r["full_turnovers"] == 1
                and r["wb_dequeues"] == r["owner_takes"] == r["p97_takes"] == r["p97_receipts"] == r["audits"] == 3
                and r["audits"] == r["clean_acks"] + r["backing_errors"]
                and r["clean_acks"] == r["modeled_positive_writes"] == 2
                and r["backing_errors"] == r["phy_errors"] == 1
                and r["peer_takes"] == r["peer_results"] == r["peer_paid_old_owed"] == r["phy_reads"] == 1
                and r["lane_admits"] == r["native_returns"] == r["phy_reads"] + r["phy_writes"] == 4
                and all(8 <= r[k] < r["cycles"] for k in ("fifo_full_hold", "parked_d_hold",
                        "a_phy_hold", "a_audit_hold", "c_phy_hold", "c_audit_hold")),
                "posted_wb_debt_or_modeled_media_drift", mode)
    elif mode == "typed_masks":
        require(r["wb_enqueues"] == r["wb_dequeues"] == r["phy_errors"] == 0
                and r["p97_takes"] == r["p97_receipts"] == r["lane_admits"] == 2
                and r["owner_takes"] == r["audits"] == r["p97_receipts"] + r["local_rejects"] == 3
                and r["clean_acks"] == r["logical_noops"] == r["local_rejects"] == 1
                and r["phy_reads"] == r["phy_writes"] == 1 and r["native_returns"] == 2
                and all(8 <= r[k] < r["cycles"] for k in ("partial_phy_hold", "parked_offer_hold")),
                "typed_local_noop_or_masked_media_drift", mode)
    else:
        require(r["format_accepts"] == 1 and r["wb_enqueues"] == r["wb_retained"] == 2
                and r["wb_dequeues"] == r["owner_takes"] == r["p97_takes"] == r["audits"] == 0
                and r["phy_reads"] == r["phy_writes"] == 0
                and 16 <= r["held_full"] == r["held_peer"] < r["cycles"]
                and all(r[f"ref{i}"] == 1 for i in range(4)),
                "wrong_mount_admission_or_refresh_drift", mode)


def expected_stdout(mode):
    return MODE_PREFIX[mode] + "".join(f" {key}={value}" for key, value in RESULTS[mode].items()) + "\n"


def counters(mode, text):
    expected = RESULTS[mode]
    pattern = re.escape(MODE_PREFIX[mode]) + "".join(f" {k}=(0|[1-9][0-9]*)" for k in expected) + r"\n"
    match = re.fullmatch(pattern, text)
    require(match is not None, "invalid_result_record", mode)
    row = dict(zip(expected, map(int, match.groups())))
    require(row == expected and sha(text.encode()) == NATIVE_STDOUT_SHA256[mode],
            "changed_trajectory", mode)
    require(row["checks"] > 0 and 0 < row["cycles"] < 30000, "result_budget", mode)
    validate_native_evidence(mode, row)
    return row

def result_controls(mode, text):
    pairs = [f"{key}={value}" for key, value in RESULTS[mode].items()]
    cases = {
        "missing_result": "", "duplicate_result": text + text, "extra_fatal": text + "Assertion failed\n",
        "wrong_final_lf": text.rstrip("\n"), "crlf": text.replace("\n", "\r\n"),
        "unknown_key": text.replace(" checks=", " other_checks=", 1),
        "repeated_key": text.replace(" checks=", " cycles=", 1),
        "noncanonical_number": text.replace(" checks=", " checks=0", 1),
        "signed_number": text.replace(" checks=", " checks=+", 1),
        "reordered_fields": MODE_PREFIX[mode] + " " + " ".join([pairs[1], pairs[0], *pairs[2:]]) + "\n",
        **{"wrong_mode_" + other: expected_stdout(other) for other in MODE_ORDER if other != mode},
        **{f"alter_{key}": text.replace(f" {key}={value}", f" {key}={value + 1}", 1)
           for key, value in RESULTS[mode].items()},
    }
    return parse_controls(lambda row: counters(mode, row), cases)


class Probe:
    """Record exclusive, ordered, unattended subprocess steps and sampled limits."""

    def __init__(self, out, rs, receipt, phase):
        self.out, self.rs, self.receipt, self.phase = out, rs, receipt, phase
        self.steps = receipt["steps"]
        require(len(STEP_PLAN) == len(set(STEP_PLAN)) == 19, "ambiguous_step_plan", "expected unique step names")
        self.call_index = 0
        self.env = dict(os.environ, LC_ALL="C", PYTHONDONTWRITEBYTECODE="1",
                        CCACHE_DISABLE="1", TMPDIR=str(out / "tmp"))
        denied = {"MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES", "OBJCACHE", "CC", "CXX", "CFLAGS",
                  "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH",
                  "C_INCLUDE_PATH", "COMPILER_PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "LIBRARY_PATH",
                  "BASH_ENV", "ENV", "PYTHONPATH", "PYTHONHOME"}
        for key in tuple(self.env):
            if key in denied or key.startswith(("VERILATOR_", "BASH_FUNC_", "GIT_")):
                self.env.pop(key)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        self.sample(reserve=True)
        (out / "tmp").mkdir()

    def sample(self, reserve=False):
        free, size = self.rs["disk_sample"](self.out)
        result = self.receipt["storage"]
        result.setdefault("initial_available_bytes", free)
        result["minimum_sampled_available_bytes"] = min(result.get("minimum_sampled_available_bytes", free), free)
        result["maximum_sampled_artifact_bytes"] = max(result.get("maximum_sampled_artifact_bytes", size), size)
        result["last_sampled_available_bytes"] = free
        floor = self.rs["START"] if reserve else self.rs["ABORT"]
        require(free >= floor and size <= self.rs["CAP"], "storage_envelope",
                f"{free} available bytes, {size} allocated bytes")

    def step(self, name, argv, *, cwd=None, timeout=SHORT, exact_stdout=None):
        self.phase[0] = name
        require(self.call_index < len(STEP_PLAN) and STEP_PLAN[self.call_index] == name and name not in self.steps,
                "unplanned_step", name)
        self.call_index += 1
        self.sample()
        log = self.out / (name + ".log")
        start = time.monotonic()
        child = None
        try:
            with log.open("xb") as stream:
                child = subprocess.Popen(list(map(str, argv)), cwd=cwd or self.out, env=self.env,
                                         stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
                try:
                    while child.poll() is None:
                        self.sample()
                        remaining = timeout - (time.monotonic() - start)
                        require(remaining > 0, "step_timeout", name)
                        try:
                            child.wait(timeout=min(remaining, self.rs["POLL_SECONDS"]))
                        except subprocess.TimeoutExpired:
                            pass
                    require(not self.rs["group_exists"](child.pid), "unsettled_tool_group", name)
                finally:
                    if child.poll() is None or self.rs["group_exists"](child.pid):
                        self.rs["stop_group"](child)
            self.sample()
            require(time.monotonic() - start <= timeout, "step_timeout", name)
            require(child.returncode == 0, "unexpected_exit", f"{name} returned {child.returncode}; see {log.name}")
        finally:
            if log.is_file():
                self.steps[name] = {"exit_code": child.returncode if child else None, "log": log.name,
                                    "log_sha256": digest(log), "limit_seconds": timeout,
                                    "seconds": round(time.monotonic() - start, 3)}
        raw = log.read_bytes()
        text = raw.decode("utf-8", errors="strict")
        if exact_stdout is not None:
            require(sha(raw) == exact_stdout, "exact_stdout_drift", name)
        else:
            self.rs["no_diagnostics"](text)
        return text


def clean_head(probe, git, at):
    argv = (git, "--no-optional-locks", "-C", ROOT, "-c", "core.fsmonitor=false",
            "-c", "core.untrackedCache=false")
    top = probe.step("git-root-" + at, (*argv, "rev-parse", "--show-toplevel"), timeout=15)
    rev = probe.step("git-head-" + at, (*argv, "rev-parse", "--verify", "HEAD"), timeout=15)
    s = probe.step("git-status-" + at, (*argv, "status", "--porcelain=v1", "--untracked-files=all"), timeout=15)
    require(top == str(ROOT) + "\n" and re.fullmatch(r"[0-9a-f]{40}\n", rev) and not s,
            "dirty_or_unbound_checkout", at)
    return rev.strip()

def source_inventory(backing, span):
    p91 = span["FROZEN_PINS"] | span["NEW_PINS"]
    require(len(p91) == 18 and ledger(p91) == span["SOURCE_LEDGER_SHA256"], "span_policy_drift", "P91 source ledger")
    old_drivers = {span[key].as_posix() for key in ("P80_DRIVER", "P82_DRIVER", "CPP_GENERATOR")}
    p97 = ({key: value for key, value in p91.items() if key not in old_drivers} | backing["PACKAGE_PINS"]
           | backing["ANCESTORS"] | {backing["ORIGINAL_ENDPOINT"].as_posix(): backing["ORIGINAL_ENDPOINT_SHA256"]})
    require(len(p97) == 22 and ledger(p97) == backing["ANCESTOR_LEDGER_SHA256"],
            "backing_policy_drift", "P97 frozen prerequisites")
    p97 |= backing["NEW_PINS"]
    require(len(p97) == 26 and ledger(p97) == backing["SOURCE_LEDGER_SHA256"],
            "backing_policy_drift", "P97 sealed dependency ledger")
    # P97's tracked C++ fixture is not a passive board or product-projection input.
    del p97[backing["CPP"].as_posix()]
    require(ANCESTORS.keys() & p97.keys() == backing["ANCESTORS"].keys()
            and all(ANCESTORS[key] == p97[key] for key in backing["ANCESTORS"])
            and OLD_WB_PINS.keys().isdisjoint(p97.keys() | ANCESTORS.keys()),
            "aliased_predecessor_source", "exact WB/P97 roles")
    known = p97 | ANCESTORS | OLD_WB_PINS
    require(len(known) == 29 and ledger(known) == ANCESTOR_LEDGER_SHA256
            and known.keys().isdisjoint(NEW_PINS)
            and set(NEW_PINS) == {p.as_posix() for p in (OWNER, SV_GENERATOR, CPP)},
            "source_scope_drift", "unexpected ancestry or new source roles")
    pins = known | NEW_PINS
    require(len(pins) == 32 and ledger(pins) == SOURCE_LEDGER_SHA256 and RUNNER.as_posix() not in pins,
            "source_ledger_drift", "P99 tracked dependencies differ")
    paths = {name: canonical(ROOT / name) for name in (*pins, RUNNER.as_posix())}
    seen = stable_paths(paths)
    require(len(seen) == 33 and {name: seen[name] for name in pins} == pins,
            "source_bytes_changed", "P99 tracked source closure")
    return pins, paths, seen


def native_cmd(span_policy, backing, span, cap, board, cpp):
    hdl = (*(ROOT / role for role in (*backing["PACKAGES"], *span_policy["RTL"], WB)),
           span, cap, ROOT / backing["PRODUCT"], ROOT / OWNER, board)
    include = ROOT / INCLUDE
    require(len(hdl) == len(set(hdl)) == 21 and all(TOOL_PATH.fullmatch(str(p)) for p in (*hdl, cpp, include))
            and include.is_dir() and include.resolve(strict=True) == include,
            "invalid_explicit_hdl", "ordered WB/RS/P2 roles and the one RTL include root must be canonical")
    common = (*span_policy["COMMON"], "--top-module", TOP, "-I" + str(include))
    return ((*common, "--lint-only", "--Mdir", "lint.obj", *hdl),
            ("--cc", "--exe", "--output-split", "0", *common, "--Mdir", "obj", "-CFLAGS", "-std=c++20", *hdl, cpp),
            hdl)


def model_ledger(raw, cmd, pins, compiled_generated, generated, tool_paths, rs):
    lines = raw.splitlines()
    argv = " ".join(map(str, cmd))
    require([line for line in lines if re.match(r"^C\b", line)] == [f'C "{argv}"'],
            "unbound_translation", "Verilator top, flags, C++ or source order other than requested")
    tools = {tool_paths["verilator/" + role].resolve(strict=True): ("verilator/" + role, stamp)
             for role, stamp in rs["VERILATOR_OPENED"].items()}
    # Only the actual configured headers and compiled generated HDL are
    # eligible; inverse receipts and board ancestors are provenance only.
    generated_paths = {path: (label, generated[label]) for label, path in compiled_generated.items()}
    require(len(generated_paths) == len(compiled_generated) == 3 and not (generated_paths.keys() & tools.keys()),
            "generated_open_role_alias", "actual generated and tool inputs must be distinct")
    files = {}
    hashes = {}
    for line in lines:
        if not re.match(r"^S\b", line):
            continue
        row = shlex.split(line)
        require(len(row) == 9 and row[0] == "S" and all(word.isdecimal() for word in row[1:7]),
                "invalid_model_open_record", "malformed opened-source metadata")
        path = canonical(Path(row[-1]))
        require(path.stat().st_size == int(row[1]), "changed_model_open_size", path.name)
        if path.is_relative_to(ROOT):
            relative = path.relative_to(ROOT).as_posix()
            require(relative in pins and path.suffix in (".sv", ".vh"), "untracked_opened_hdl", relative)
            label, expected = "repository/" + relative, pins[relative]
        elif path in generated_paths:
            label, expected = generated_paths[path]
        else:
            require(path in tools, "unexpected_verilator_tool_open", path.name)
            label, expected = tools[path]
        require(label not in files and digest(path) == expected, "duplicate_or_changed_open", label)
        files[label] = path
        hashes[label] = expected
    require(len(files) == ACTUAL_OPENED_COUNT and ledger(hashes) == OPENED_LEDGER_SHA256,
            "opened_ledger_drift", "actual measured Verilator closure differs")
    return files, hashes


def dependency_roles(text, key, cpp, obj, tool_paths, rs):
    words = shlex.split(text.replace("\\\n", " "))
    expected_target = (cpp.stem if key == "driver" else "V" + TOP + "__ALL") + ".o:"
    require(words[:1] == [expected_target], "wrong_native_dependency_target", key)
    names = {}
    # Compiler dependency paths are compared to the selected real install,
    # while the normalized order is reproducible across pinned tool locations.
    runtime = {str(tool_paths[label]): label for label in rs["DRIVER_HEADERS"]}
    for word in words[1:]:
        if key == "driver" and word == str(cpp):
            role = "repository/" + cpp.relative_to(ROOT).as_posix()
            path = canonical(cpp)
        elif word in runtime:
            role, path = runtime[word], canonical(tool_paths[runtime[word]])
        else:
            require(MODULE_UNIT.fullmatch(word), "unbound_compiler_input", word)
            role, path = "obj/" + word, canonical(obj / word)
        require(role not in names, "duplicate_compiler_input", role)
        names[role] = path
    rows = list(names)
    if key == "driver":
        require(rows == ["repository/" + cpp.relative_to(ROOT).as_posix(), "obj/V" + TOP + ".h", *rs["DRIVER_HEADERS"]],
                "wrong_fixture_compiler_inputs", key)
    require(len(rows) == CPP_DEPENDENCY_COUNTS[key]
            and sha("\n".join(rows).encode() + b"\n") == NORMALIZED_CPP_DEPENDENCIES_SHA256[key],
            "compiled_dependencies_drift", key)
    return rows

def frontend_controls(check, text, backing):
    cmd = next(line for line in text.splitlines(keepends=True) if line.startswith("C "))
    opened = next(line for line in text.splitlines(keepends=True) if line.startswith("S "))
    row = shlex.split(opened)
    first, second = (p.name for p in backing["PACKAGES"][:2])
    changed = {
        "wrong_top_module": cmd.replace(TOP, TOP + "_other", 1),
        "wrong_tracked_cpp": cmd.replace(CPP_NAME, "other.cpp", 1),
        "old_cpp_standard": cmd.replace("-std=c++20", "-std=c++17", 1),
        "wrong_generated_board": cmd.replace(SV_NAME, "other.sv", 1),
        "wrong_projected_endpoint": cmd.replace(backing["ENDPOINT_NAME"], backing["ORIGINAL_ENDPOINT"].name, 1),
        "wrong_tracked_product": cmd.replace(OWNER.name, "other_owner.sv", 1),
        "wrong_frozen_wb": cmd.replace(WB.name, "other_wb.sv", 1),
        "wrong_include_root": cmd.replace("-I" + str(ROOT / INCLUDE), "-I/other", 1),
        "nonfatal_warnings": cmd.replace(" -Wall ", " -Wall -Wno-fatal ", 1),
        "disabled_assertions": cmd.replace(" --assert", "", 1),
        "wrong_p2_package_order": cmd.replace(first, "phase_first.sv").replace(second, first).replace("phase_first.sv", second),
    }
    return parse_controls(check, {
        **{key: text.replace(cmd, altered, 1) for key, altered in changed.items()},
        "extra_command": text + cmd, "duplicated_open": text + opened,
        "missing_source_open": text.replace(opened, "", 1),
        "changed_source_size": text.replace(opened, opened.replace(row[1], str(int(row[1]) + 1), 1), 1),
    })


def strict_diagnostic_controls(check, backing):
    return parse_controls(check, {
        "verilator_warning": "%Warning-WIDTH: unlisted source diagnostic\n",
        "verilator_fatal": "%Fatal: unlisted fatal\n",
        "verilator_error": "%Error: unlisted error\n",
        "old_package_warning": f"%Warning-UNUSEDPARAM: {ROOT / backing['PACKAGES'][0]}:8:1: changed payload\n",
        "host_warning": "fixture.cpp:1:3: warning: unlisted host diagnostic\n",
    })

def verify(args, out, receipt, phase):
    phase[0] = "pins"
    raw_pins = (DIRECT_BINARY_SHA256, DIRECT_VERFILES_SHA256, DIRECT_ARCHIVE_SHA256, SOURCE_LEDGER_SHA256,
                OPENED_LEDGER_SHA256, ANCESTOR_LEDGER_SHA256, SV_SHA256, SV_STDOUT_SHA256,
                *NEW_PINS.values(), *ANCESTORS.values(), *OLD_WB_PINS.values(), *DIRECT_BUILD_SHA256.values(),
                *DIRECT_DEPENDENCIES_SHA256.values(), *DIRECT_FRONTEND_SHA256.values(),
                *NORMALIZED_CPP_DEPENDENCIES_SHA256.values(), *NATIVE_STDOUT_SHA256.values())
    require(GIT_RE.fullmatch(DIRECT_SOURCE or "") and GIT_RE.fullmatch(DIRECT_TREE or "")
            and all(SHA256_RE.fullmatch(stamp or "") for stamp in raw_pins)
            and tuple(RESULTS) == tuple(NATIVE_STDOUT_SHA256) == MODE_ORDER
            and set(CPP_DEPENDENCY_COUNTS) == set(DIRECT_DEPENDENCIES_SHA256) == set(NORMALIZED_CPP_DEPENDENCIES_SHA256)
            == {"driver", "unity"} and isinstance(ACTUAL_OPENED_COUNT, int)
            and set(DIRECT_FRONTEND_SHA256) == {"lint", "translate"}
            and set(DIRECT_BUILD_SHA256) == {"serial_compile", "classes"},
            "unsealed_native_baseline", "expected observed source, model and all three individual process receipts")
    backing = pinned_policy(ROOT / BACKING_POLICY, ANCESTORS[BACKING_POLICY.as_posix()])
    span_policy = pinned_policy(ROOT / SPAN_POLICY, ANCESTORS[SPAN_POLICY.as_posix()])
    rs = pinned_policy(ROOT / TOOL_POLICY, ANCESTORS[TOOL_POLICY.as_posix()])
    require(span_policy["VERILATOR_TOOLS"] == rs["VERILATOR_TOOLS"]
            and span_policy["HOST_TOOLS"] == rs["HOST_TOOLS"], "ancestor_tool_mismatch", "P91/P94 tools")
    pins, source_paths, sources = source_inventory(backing, span_policy)
    (verilator, make, cxx, git, python), tool_paths, tool_hashes = rs["configure_tools"](args)
    require(len(tool_hashes) == 17 and tool_hashes.keys() == tool_paths.keys(), "tool_scope_drift", TOP)
    receipt.update(
        source_sha256=sources, source_ledger_sha256=SOURCE_LEDGER_SHA256, tool_sha256=tool_hashes,
        ancestor_policy_sha256=ANCESTORS, frozen_dependency_sha256=ANCESTOR_LEDGER_SHA256,
        original_write_buffer_sha256=OLD_WB_PINS,
        assertion_flags=["-DASSERTIONS", "--assert"], verilator_version=rs["VERILATOR_VERSION"],
        inherited_warning_baseline={"count": 0, "nonfatal_transport": False, "steps": ["lint", "translate"]},
        storage={"free_floor_bytes": rs["FLOOR"], "required_initial_free_bytes": rs["START"],
                 "sampled_abort_bytes": rs["ABORT"], "artifact_cap_bytes": rs["CAP"],
                 "sample_interval_seconds": rs["POLL_SECONDS"]},
    )
    probe = Probe(out, rs, receipt, phase)
    head = clean_head(probe, git, "before")
    receipt["checkout_head"] = head
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) == rs["VERILATOR_VERSION"] + "\n",
            "wrong_tool_version", "requires measured Verilator build")
    # Reuse only the checked P97 projection API, not its prior build or simulator.
    project = backing["Project"](probe, python)
    span, cap, prior_board = backing["prepare"](project, span_policy, pins)
    board = project.fixture("derive-p99-board", SV_GENERATOR, (prior_board,), "p99-board",
                            (SV_NAME, SV_SHA256, SV_STDOUT_SHA256))
    cpp = source_paths[CPP.as_posix()]
    generated = project.generated_ledger()
    require(len(project.generated) == 5 and len(generated) == 7,
            "generated_role_drift", "expected both ordered ancestor pairs and the P99 passive board")
    receipt["generated_source_sha256"] = generated
    lint, translate, hdl = native_cmd(span_policy, backing, span, cap, board, cpp)
    probe.step("lint", (verilator, *lint), timeout=LINT_SECONDS)
    probe.step("translate", (verilator, *translate), timeout=TRANSLATE_SECONDS)
    receipt["rejected_warning_controls"] = strict_diagnostic_controls(rs["no_diagnostics"], backing)

    phase[0] = "actual_frontend_inputs"
    obj = out / "obj"
    prefix = "V" + TOP
    model_paths = {role: canonical(obj / name) for role, name in (
        ("classes", prefix + "_classes.mk"), ("makefile", prefix + ".mk"), ("manifest", prefix + "__verFiles.dat"),
    )}
    require(re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", model_paths["classes"].read_bytes()) == [b"0"],
            "parallel_or_pch_build", "expected serial translation")
    model_hashes = stable_paths(model_paths)
    compiled_generated = {p.relative_to(out).as_posix(): p for p in (span, cap, board)}
    bind = lambda text: model_ledger(text, translate, pins, compiled_generated, generated, tool_paths, rs)
    manifest_text = model_paths["manifest"].read_bytes().decode("utf-8", errors="strict")
    loaded, loaded_hashes = bind(manifest_text)
    roleof = lambda path: path.relative_to(ROOT if path.is_relative_to(ROOT) else out).as_posix()
    receipt.update(
        verilator_input_sha256=loaded_hashes, opened_input_ledger_sha256=OPENED_LEDGER_SHA256,
        rejected_manifest_controls=frontend_controls(bind, manifest_text, backing),
        verilator_command_binding={"hdl_top": TOP, "cpp": roleof(cpp), "cpp_sha256": digest(cpp),
                                   "cpp_standard": "c++20", "ordered_include_dirs": [INCLUDE.as_posix()],
                                   "ordered_hdl": [roleof(path) for path in hdl]},
        verfiles_sha256=model_hashes["manifest"], class_manifest_sha256=model_hashes["classes"],
        model_makefile_sha256=model_hashes["makefile"],
    )

    phase[0] = "compile_preflight"
    probe.sample(reserve=True)
    cxx_arg = shlex.quote(str(cxx))
    probe.step("compile", (make, "-j1", "-f", prefix + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                           f"CXX={cxx_arg}", f"LINK={cxx_arg}"), cwd=obj, timeout=COMPILE_SECONDS)
    require(not any(path.suffix in (".gch", ".pch") for path in out.rglob("*"))
            and stable_paths(model_paths) == model_hashes, "changed_translation_or_pch", TOP)
    phase[0] = "actual_compiler_dependencies"
    deps = {role: canonical(obj / name) for role, name in (
        ("driver", cpp.stem + ".d"), ("unity", prefix + "__ALL.d"),
    )}
    dep_controls, dep_roles = {}, {}
    for role, p in deps.items():
        text = p.read_bytes().decode("utf-8", "strict")
        ref = prefix + (".h" if role == "driver" else "__Syms.h")
        check = lambda raw: dependency_roles(raw, role, cpp, obj, tool_paths, rs)
        dep_roles[role] = check(text)
        dep_controls[role] = parse_controls(check, {
            "unexpected_generated_header": text.replace(ref, "foreign_generated.h", 1),
            "extra_native_dependency": text + "foreign_dependency.h\n",
            "unbound_runtime_header": text.replace("verilated.h", "foreign_runtime.h", 1),
        })
    dep_hashes = stable_paths(deps)
    binary = canonical(obj / prefix)
    binary_sha = digest(binary)
    receipt.update(cpp_dependency_roles=dep_roles, cpp_dependency_manifest_sha256=dep_hashes["driver"],
                   model_dependency_manifest_sha256=dep_hashes["unity"],
                   rejected_cpp_dependency_controls=dep_controls["driver"],
                   rejected_model_dependency_controls=dep_controls["unity"])

    for mode in MODE_ORDER:
        label, argv = MODE_LOG[mode], MODE_ARGS[mode]
        require(digest(binary) == binary_sha, "changed_shared_binary", mode)
        raw = probe.step(label, (binary, *argv), timeout=SIMULATE_SECONDS)
        row = counters(mode, raw)
        rejected = result_controls(mode, raw)
        require(digest(binary) == binary_sha, "changed_shared_binary", mode)
        log = probe.steps[label]
        receipt["modes"][mode] = {"argv": list(argv), "counts": row, "stdout_sha256": log["log_sha256"],
                                 "binary_sha256": binary_sha, "steps": {"simulate": log},
                                 "rejected_result_controls": rejected}
    require(tuple(receipt["modes"]) == MODE_ORDER and clean_head(probe, git, "after") == head,
            "changed_checkout_or_modes", "same committed input and ordered simulator modes required")
    phase[0] = "postflight"
    probe.sample()
    project.postflight()
    require(tuple(probe.steps) == STEP_PLAN and probe.call_index == len(STEP_PLAN),
            "incomplete_step_plan", "all subprocess roles must run exactly once")
    require(stable_paths(source_paths) == sources and stable_paths(tool_paths) == tool_hashes
            and stable_paths(loaded) == loaded_hashes and stable_paths(model_paths) == model_hashes
            and stable_paths(deps) == dep_hashes and digest(binary) == binary_sha
            and all(digest(out / entry["log"]) == entry["log_sha256"] for entry in probe.steps.values()),
            "changed_bound_artifact", "source, tool, generated input, log or model changed during execution")
    receipt.update(assertions_enabled=True, binary_sha256=binary_sha,
                   counts={mode: receipt["modes"][mode]["counts"] for mode in MODE_ORDER},
                   rejected_result_controls={mode: receipt["modes"][mode]["rejected_result_controls"] for mode in MODE_ORDER})

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        parser.error("--out-dir must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    receipt = {
        "schema_version": 1,
        "scope": "Three separate simulator resets for the opt-in posted owner joined to a frozen "
                 "depth-two writeback FIFO and an existing modeled P2/RS1 backing domain. Mounted: "
                 "three original FIFO removals and three separately accepted audits, not three media "
                 "commits. Two actual modeled WRITE payments are clean; a matching third WRITE error "
                 "leaves the next old queued record retained. A disjoint peer READ retires while the "
                 "older WRITE is still owed, and full FIFO turnover is observed. Typed masks: an "
                 "independent typed input performs a real partial RMW, a genuine guard logical zero-mask "
                 "no-op, and a local high-address reject. Wrong first format permits two old FIFO "
                 "enqueues only, with no posted ownership or data traffic and all four REF paths alive. "
                 "No existing L2 integration, full coherence/P2 routing, persistence or physical HBM claim.",
        "mode_order": list(MODE_ORDER), "modes": {}, "steps": {},
        "bound_direct_source": DIRECT_SOURCE, "bound_direct_tree": DIRECT_TREE,
        "bound_direct_model_sha256": DIRECT_BINARY_SHA256, "bound_direct_verfiles_sha256": DIRECT_VERFILES_SHA256,
        "bound_direct_cpp_dependency_sha256": DIRECT_DEPENDENCIES_SHA256.get("driver"),
        "bound_direct_model_dependency_sha256": DIRECT_DEPENDENCIES_SHA256.get("unity"),
        "bound_direct_archive_sha256": DIRECT_ARCHIVE_SHA256,
        "bound_direct_frontend_sha256": DIRECT_FRONTEND_SHA256,
        "bound_direct_build_sha256": DIRECT_BUILD_SHA256,
        "bound_direct_stdout_sha256": NATIVE_STDOUT_SHA256,
    }
    phase = ["preflight"]
    try:
        verify(args, out, receipt, phase)
    except (GateError, RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure={"phase": phase[0], "code": getattr(error, "code", "tool_or_io_error")})
        print(f"{phase[0]}: {error}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    with (out / "summary.json").open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(receipt, indent=2) + "\n")
    print(f"Posted WB owner on modeled RS1 {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
