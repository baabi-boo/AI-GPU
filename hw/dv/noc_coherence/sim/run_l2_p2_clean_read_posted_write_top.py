#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify separate clean-read and posted-write owners on one modeled RS1 array."""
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
TARGET = "l2_p2_clean_read_posted_write"
TOP = "tb_" + TARGET + "_top"
SV_NAME = TOP + ".sv"
CPP_NAME = TOP + ".cpp"
CPP = DV / CPP_NAME
RUNNER = DV / ("run_" + TARGET + "_top.py")
BACKING_POLICY = HBM_DV / "run_hbm3e_banked_guarded_rs_p2_backing_top.py"
SPAN_POLICY = HBM_DV / "run_hbm3e_banked_guarded_rs_span_service.py"
TOOL_POLICY = HBM_DV / "run_hbm3e_axi_banked_guarded_rs_span_u64_top.py"
FILL_POLICY = DV / "run_l2_p2_guarded_clean_fill_top.py"
ANCESTORS = {
    "hw/dv/hbm_de/run_hbm3e_banked_guarded_rs_p2_backing_top.py": "dca5145e04b3da61da809a7914fa80d42a88915a8b16f455efdbbcfc5d3a2997",
    "hw/dv/hbm_de/run_hbm3e_banked_guarded_rs_span_service.py": "7fba9731d3b351133c268258972c62a8f7ba99fe45d0121ce1370135a9bb3660",
    "hw/dv/hbm_de/run_hbm3e_axi_banked_guarded_rs_span_u64_top.py": "65b8b8dd81bbf5841dfde33674fd1b5b1f241b1ee5e6b868c637233fdffc6a89",
    "hw/dv/noc_coherence/sim/run_l2_p2_guarded_clean_fill_top.py": "cce8d8f35e773b1e0b33cf92a66b0d91808843485eddfd695950449f4fb0f807"
}
INCLUDE = Path("hw/rtl")
WRITER = INCLUDE / "coherence/l2_slc/VX_l2_p2_guarded_posted_write_owner.sv"
WRITER_PIN = {
    "hw/rtl/coherence/l2_slc/VX_l2_p2_guarded_posted_write_owner.sv": "d6daea46fb4cade91499f74e473c0d88a370c9d61480757c717ca3c5485c8015"
}
ANCESTOR_LEDGER_SHA256 = "14472842f014d42d120851ff60206ee185a515435786f61e1b6993e35c3f93f6"
PRODUCT = INCLUDE / "hbm3e/VX_hbm3e_banked_guarded_rs_p2_clean_read_posted_write_top.sv"
SV_GENERATOR = DV / "derive_p100_clean_read_posted_write_sv.py"
NEW_PINS = {
    "hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_p2_clean_read_posted_write_top.sv": "2df604462edee239276fe91c9d1bed7c46f84bbc27cbdf73e669e173843ec68a",
    "hw/dv/noc_coherence/sim/derive_p100_clean_read_posted_write_sv.py": "785f2ee16862706fd4583eec97f64c644b87e26134735b0d829ae53ec35d34c8",
    "hw/dv/noc_coherence/sim/tb_l2_p2_clean_read_posted_write_top.cpp": "f70cfb4b353812d781e7b3bdff6e66d420a38cd970280b6f80141610411114d5"
}
SV_SHA256 = "f66e2de596250fe833ab42bf2248cf125a282b55b892dd070d2c57c7b3d12db3"
SV_STDOUT_SHA256 = "79ed9e5a8fde8b657d272669600a5b567e03ce54b982868d63889c95f33e79ee"
SOURCE_LEDGER_SHA256 = "4ca7b7e6d033711c6d204c27df548350f0299b141478789ce6d3150b070a93f8"
OPENED_LEDGER_SHA256 = "17b34bceda1f5c37868b1b6c7df95cf4e01e20cc409061cb7a36936f74a82d73"
ACTUAL_OPENED_COUNT = 56
NORMALIZED_CPP_DEPENDENCIES_SHA256 = {
    "driver": "b47756ef6ee6ec51d4e3e2dedfd9688b127745be888d71a82483d8e727d84516",
    "unity": "e11d633417cf22897e91f506c82d335a69391bafba3a18b6cd637302673f0efe"
}
CPP_DEPENDENCY_COUNTS = {
    "driver": 7,
    "unity": 20
}
DIRECT_SOURCE = "00327dd41033894382926e077cebd63729ba7615"
DIRECT_TREE = "91dc957b3d94b1a94eea0a6636d285db470d06b5"
DIRECT_BINARY_SHA256 = "4cca645d8defde4ade96f1d75e45625b3e823af74a336d05a1d709b74779b32e"
DIRECT_VERFILES_SHA256 = "68c034a5b9c8a6dc13ceb4159f4fad8dec2c753f4f2eb60ba4ffde88690fc617"
DIRECT_DEPENDENCIES_SHA256 = {
    "driver": "131b28dd43fdc0ac47ad83ec734e31e8f007ae6fe8189adce04973f91973570b",
    "unity": "d1635a98fcc438ac8234f3c600818713c12eb6b3a62ceaed13739fd9f8b1ccbf"
}
DIRECT_ARCHIVE_SHA256 = "3e1335c06b7b73382657d7ea00f9db21c491650bbe024b7d3bcb3df7867cf4c6"
DIRECT_FRONTEND_SHA256 = {
    "lint": "5a8ad778d88121c68e6b5fbff34c1205dd2726c76978582b8caf8d700aa57317",
    "translate": "ad84d87c045ba4939bbe41d8a17bd5b9490d0591c7ce839a4bcb2253b3fe4cb1"
}
DIRECT_BUILD_SHA256 = {
    "serial_compile": "f95a591a206bb32871dea96d48b193d0f7c534e9b71b5f7b85b95d9a7714c662",
    "classes": "67cf266befe3248d9e67c9fa52de08884465b1a475f4b76b7a552bbd3496ad5e"
}
WARNING_BLOCK_ORDER = (
    "0e9eca51452e1b6167bcb747cb272638ec957c89e761f35c1d3bb894cb9a4206",
    "ed4b335f20932120df1072d00f3c2c8da44bef95a0730a602a384e9122ff829f",
    "913fe3b3647c31e9b3d3c0f60f70bccc18d793c9c19b244196169b3ea69e9099",
)
MODE_ORDER = ("mounted", "writer_media_error", "wrong_first")
MODE_ARGS = {mode: () if mode == "mounted" else ("--" + mode.replace("_", "-"),) for mode in MODE_ORDER}
MODE_LOG = {mode: "simulate-" + mode.replace("_", "-") for mode in MODE_ORDER}
MODE_PREFIX = {mode: "PASS " + TARGET + "_" + mode for mode in MODE_ORDER}
RESULTS = {
    "mounted": {
        "checks": 5412,
        "cycles": 355,
        "posted_takes": 1,
        "write_p97_takes": 1,
        "write_p97_receipts": 1,
        "write_audits": 1,
        "cache_takes": 3,
        "cache_receipts": 3,
        "stock_takes": 3,
        "stock_receipts": 3,
        "read_p97_takes": 2,
        "read_p97_receipts": 2,
        "slc_fills": 2,
        "slc_write_acks": 2,
        "slc_read_acks": 1,
        "slc_hits": 1,
        "slc_misses": 2,
        "a_before_write": 1,
        "warm_before_write": 1,
        "peer_while_clean_audit": 1,
        "peer_while_failed_audit": 0,
        "peer_after_failed_audit": 0,
        "write_hold": 118,
        "audit_hold": 94,
        "first_data_hold": 9,
        "parked_write_hold": 0,
        "lane_admits": 3,
        "phy_reads": 2,
        "phy_writes": 1,
        "phy_errors": 0,
        "native_returns": 3,
    },
    "writer_media_error": {
        "checks": 5684,
        "cycles": 363,
        "posted_takes": 1,
        "write_p97_takes": 1,
        "write_p97_receipts": 1,
        "write_audits": 1,
        "cache_takes": 3,
        "cache_receipts": 3,
        "stock_takes": 3,
        "stock_receipts": 3,
        "read_p97_takes": 2,
        "read_p97_receipts": 2,
        "slc_fills": 2,
        "slc_write_acks": 2,
        "slc_read_acks": 1,
        "slc_hits": 1,
        "slc_misses": 2,
        "a_before_write": 0,
        "warm_before_write": 0,
        "peer_while_clean_audit": 0,
        "peer_while_failed_audit": 2,
        "peer_after_failed_audit": 1,
        "write_hold": 8,
        "audit_hold": 119,
        "first_data_hold": 9,
        "parked_write_hold": 220,
        "lane_admits": 3,
        "phy_reads": 2,
        "phy_writes": 1,
        "phy_errors": 1,
        "native_returns": 3,
    },
    "wrong_first": {
        "checks": 1129,
        "cycles": 64,
        "format_accepts": 1,
        "held_posted": 57,
        "held_get": 57,
        "posted_takes": 0,
        "cache_takes": 0,
        "write_audits": 0,
        "cache_receipts": 0,
        "phy_reads": 0,
        "phy_writes": 0,
        "ref0": 1,
        "ref1": 1,
        "ref2": 1,
        "ref3": 1,
    },
}
NATIVE_STDOUT_SHA256 = {
    "mounted": "6023f872b01fce5635ce8fe61d366372b42d284147d99f179d9074fa4baa6b0c",
    "writer_media_error": "66ffe0d941804a0bad23f2935cd99f9a821797e7b1298a37e713ac636141b4d4",
    "wrong_first": "d737646cb6d296bd456bd656f7c7f11729e6c4a3aeb53d65a389f3c99b45d13c"
}
STEP_PLAN = (
    "git-root-before", "git-head-before", "git-status-before", "verilator-version",
    "derive-p91-span", "derive-p58-addr26", "derive-p58-addr26-manifest",
    "derive-p91-board", "derive-p97-board", "derive-p98-board", "derive-p100-board",
    "lint", "translate", "compile", *(MODE_LOG[mode] for mode in MODE_ORDER),
    "git-root-after", "git-head-after", "git-status-after",
)
SHORT = 60
LINT_SECONDS, TRANSLATE_SECONDS, COMPILE_SECONDS, SIMULATE_SECONDS = 90, 100, 280, 75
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
    if mode == "wrong_first":
        require(r["format_accepts"] == 1 and 16 <= r["held_posted"] == r["held_get"] < r["cycles"]
                and r["posted_takes"] == r["cache_takes"] == r["write_audits"] == r["cache_receipts"] == 0
                and r["phy_reads"] == r["phy_writes"] == 0 and all(r[f"ref{i}"] == 1 for i in range(4)),
                "wrong_first_mounted_or_refresh_drift", mode)
        return
    require(r["posted_takes"] == r["write_p97_takes"] == r["write_p97_receipts"] == r["write_audits"] == 1
            and r["cache_takes"] == r["cache_receipts"] == r["stock_takes"] == r["stock_receipts"] == 3
            and r["read_p97_takes"] == r["read_p97_receipts"] == r["slc_fills"] == r["slc_write_acks"]
            == r["slc_misses"] == r["phy_reads"] == 2
            and r["slc_read_acks"] == r["slc_hits"] == r["phy_writes"] == 1
            and r["slc_fills"] + r["slc_hits"] == r["cache_receipts"]
            and r["lane_admits"] == r["phy_reads"] + r["phy_writes"] == r["native_returns"] == 3
            and all(8 <= r[x] < r["cycles"] for x in ("write_hold", "audit_hold", "first_data_hold")),
            "read_write_provenance_or_stock_drift", mode)
    if mode == "mounted":
        require(r["a_before_write"] == r["warm_before_write"] == r["peer_while_clean_audit"] == 1
                and r["peer_while_failed_audit"] == r["peer_after_failed_audit"] == r["parked_write_hold"]
                == r["phy_errors"] == 0, "mounted_causal_cut_drift", mode)
    else:
        require(r["a_before_write"] == r["warm_before_write"] == r["peer_while_clean_audit"] == 0
                and r["peer_while_failed_audit"] == 2
                and r["peer_after_failed_audit"] == r["phy_errors"] == 1
                and 8 <= r["parked_write_hold"] < r["cycles"], "writer_only_failure_cut_drift", mode)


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
        require(len(STEP_PLAN) == len(set(STEP_PLAN)) == 20, "ambiguous_step_plan", "expected unique step names")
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

    def step(self, name, argv, *, cwd=None, timeout=SHORT, exact_stdout=None, contextual_diagnostics=None):
        self.phase[0] = name
        require(self.call_index < len(STEP_PLAN) and STEP_PLAN[self.call_index] == name and name not in self.steps,
                "unplanned_step", name)
        self.call_index += 1
        require(contextual_diagnostics is None or name in ("lint", "translate"), "unbound_warning_context", name)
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
        elif contextual_diagnostics is not None:
            self.steps[name]["inherited_diagnostics"] = contextual_diagnostics(text)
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

def source_inventory(fill, backing, span):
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
    del p97[backing["CPP"].as_posix()]
    l2 = {p.as_posix(): digest(canonical(ROOT / p)) for p in fill["L2_ROLES"]}
    require(len(l2) == len(fill["L2_ROLES"]) == 38 and ledger(l2) == fill["L2_SOURCE_LEDGER_SHA256"],
            "changed_l2_source", "exact old L2 sources")
    cross = l2.keys() & p97.keys()
    require(cross == backing["PACKAGE_PINS"].keys() and all(l2[key] == p97[key] for key in cross),
            "aliased_package_input", "only the four exact common P2 packages")
    old_policies = {key: value for key, value in ANCESTORS.items() if key != FILL_POLICY.as_posix()}
    require(old_policies == fill["ANCESTORS"], "fill_policy_drift", "checked P98 ancestor policy inventory")
    p98 = l2 | p97 | old_policies
    require(len(p98) == 60 and ledger(p98) == fill["ANCESTOR_LEDGER_SHA256"]
            and p98.keys().isdisjoint(fill["NEW_PINS"])
            and len(p98 | fill["NEW_PINS"]) == 63
            and ledger(p98 | fill["NEW_PINS"]) == fill["SOURCE_LEDGER_SHA256"],
            "fill_policy_drift", "P98 measured tracked ancestor ledger")
    # Require only the real ancestor endpoint and passive board deriver,
    # not the old separately compiled P98/P99 C++ drivers or P99 board.
    fill_inputs = {p.as_posix(): fill["NEW_PINS"][p.as_posix()] for p in (fill["ENDPOINT"], fill["SV_GENERATOR"])}
    known = p98 | fill_inputs | ANCESTORS | WRITER_PIN
    require(set(WRITER_PIN) == {WRITER.as_posix()} and len(known) == 64 and ledger(known) == ANCESTOR_LEDGER_SHA256
            and known.keys().isdisjoint(NEW_PINS)
            and set(NEW_PINS) == {p.as_posix() for p in (PRODUCT, SV_GENERATOR, CPP)},
            "source_scope_drift", "unexpected ancestry or new source roles")
    pins = known | NEW_PINS
    require(len(pins) == 67 and ledger(pins) == SOURCE_LEDGER_SHA256 and RUNNER.as_posix() not in pins,
            "source_ledger_drift", "P100 exact tracked dependency bytes")
    paths = {name: canonical(ROOT / name) for name in (*pins, RUNNER.as_posix())}
    seen = stable_paths(paths)
    require(len(seen) == 68 and {name: seen[name] for name in pins} == pins,
            "source_bytes_changed", "P100 source closure")
    return pins, paths, seen


def native_cmd(fill, span_policy, backing, span, cap, board, cpp):
    hdl = (*(ROOT / role for role in fill["L2_ROLES"] if role.suffix == ".sv"),
           *(ROOT / role for role in span_policy["RTL"]), span, cap, ROOT / backing["PRODUCT"],
           ROOT / fill["ENDPOINT"], ROOT / WRITER, ROOT / PRODUCT, board)
    include = ROOT / INCLUDE
    require(len(hdl) == len(set(hdl)) == 51 and all(TOOL_PATH.fullmatch(str(p)) for p in (*hdl, cpp, include))
            and include.is_dir() and include.resolve(strict=True) == include,
            "invalid_explicit_hdl", "measured frozen L2/RS/P2 and joint endpoint source order")
    # Surface only the complete inherited diagnostics; the matcher below
    # fails on any added/suppressed/changed record rather than waiving it.
    common = (*span_policy["COMMON"], "-Wno-fatal", "--top-module", TOP, "-I" + str(include))
    return ((*common, "--lint-only", "--Mdir", "lint.obj", *hdl),
            ("--cc", "--exe", "--output-split", "0", *common, "--Mdir", "obj", "-CFLAGS", "-std=c++20", *hdl, cpp),
            hdl)


def contextual_check(fill, pins, strict):
    rows = fill["WARNING_RECORDS"]
    names = {row["path"] for row in rows} | {name for row in rows for name in row["related_sources"]}
    paths = {str(ROOT / name): name for name in names}
    require(len(rows) == 3 and tuple(row["full_block_sha256"] for row in rows) == WARNING_BLOCK_ORDER,
            "warning_policy_drift", "only the observed original P98 blocks")

    def check(raw):
        records = fill["normalize_frontend"](raw, paths, pins, strict)
        require(tuple(row["full_block_sha256"] for row in records) == WARNING_BLOCK_ORDER,
                "changed_immutable_warning_order", TOP)
        return records

    return check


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

def frontend_controls(check, text, fill, backing):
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
        "wrong_tracked_product": cmd.replace(PRODUCT.name, "other_joint_product.sv", 1),
        "wrong_frozen_reader": cmd.replace(fill["ENDPOINT"].name, "other_reader.sv", 1),
        "wrong_frozen_writer": cmd.replace(WRITER.name, "other_writer.sv", 1),
        "wrong_include_root": cmd.replace("-I" + str(ROOT / INCLUDE), "-I/other", 1),
        "suppressed_old_warning": cmd.replace(" -Wall ", " -Wall -Wno-DECLFILENAME ", 1),
        "disabled_assertions": cmd.replace(" --assert", "", 1),
        "wrong_p2_package_order": cmd.replace(first, "phase_first.sv").replace(second, first).replace("phase_first.sv", second),
    }
    return parse_controls(check, {
        **{key: text.replace(cmd, altered, 1) for key, altered in changed.items()},
        "extra_command": text + cmd, "duplicated_open": text + opened,
        "missing_source_open": text.replace(opened, "", 1),
        "changed_source_size": text.replace(opened, opened.replace(row[1], str(int(row[1]) + 1), 1), 1),
    })

def verify(args, out, receipt, phase):
    phase[0] = "pins"
    raw_pins = (DIRECT_BINARY_SHA256, DIRECT_VERFILES_SHA256, DIRECT_ARCHIVE_SHA256, SOURCE_LEDGER_SHA256,
                OPENED_LEDGER_SHA256, ANCESTOR_LEDGER_SHA256, SV_SHA256, SV_STDOUT_SHA256,
                *NEW_PINS.values(), *ANCESTORS.values(), *WRITER_PIN.values(), *DIRECT_BUILD_SHA256.values(),
                *WARNING_BLOCK_ORDER,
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
    fill = pinned_policy(ROOT / FILL_POLICY, ANCESTORS[FILL_POLICY.as_posix()])
    backing = pinned_policy(ROOT / BACKING_POLICY, ANCESTORS[BACKING_POLICY.as_posix()])
    span_policy = pinned_policy(ROOT / SPAN_POLICY, ANCESTORS[SPAN_POLICY.as_posix()])
    rs = pinned_policy(ROOT / TOOL_POLICY, ANCESTORS[TOOL_POLICY.as_posix()])
    require(span_policy["VERILATOR_TOOLS"] == rs["VERILATOR_TOOLS"]
            and span_policy["HOST_TOOLS"] == rs["HOST_TOOLS"], "ancestor_tool_mismatch", "P91/P94 tools")
    pins, source_paths, sources = source_inventory(fill, backing, span_policy)
    (verilator, make, cxx, git, python), tool_paths, tool_hashes = rs["configure_tools"](args)
    require(len(tool_hashes) == 17 and tool_hashes.keys() == tool_paths.keys(), "tool_scope_drift", TOP)
    receipt.update(
        source_sha256=sources, source_ledger_sha256=SOURCE_LEDGER_SHA256, tool_sha256=tool_hashes,
        ancestor_policy_sha256=ANCESTORS, frozen_dependency_sha256=ANCESTOR_LEDGER_SHA256,
        frozen_l2_source_ledger_sha256=fill["L2_SOURCE_LEDGER_SHA256"],
        predecessor_l2_git_roles_sha256=fill["L2_REFERENCE_GIT_LEDGER_SHA256"],
        original_posted_writer_sha256=WRITER_PIN,
        assertion_flags=["-DASSERTIONS", "--assert"], verilator_version=rs["VERILATOR_VERSION"],
        inherited_warning_baseline={"count": 3, "nonfatal_transport": True, "steps": ["lint", "translate"],
                                    "records": fill["WARNING_RECORDS"]},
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
    span, cap, baseline_board = backing["prepare"](project, span_policy, pins)
    prior_board = project.fixture(
        "derive-p98-board", fill["SV_GENERATOR"], (baseline_board,), "p98-board",
        (fill["SV_NAME"], fill["SV_SHA256"], fill["SV_STDOUT_SHA256"]),
    )
    board = project.fixture("derive-p100-board", SV_GENERATOR, (prior_board,), "p100-board",
                            (SV_NAME, SV_SHA256, SV_STDOUT_SHA256))
    cpp = source_paths[CPP.as_posix()]
    generated = project.generated_ledger()
    require(len(project.generated) == 6 and len(generated) == 8,
            "generated_role_drift", "expected two inverse-bound RTL projections and four exact passive boards")
    receipt["generated_source_sha256"] = generated
    lint, translate, hdl = native_cmd(fill, span_policy, backing, span, cap, board, cpp)
    check_frontend = contextual_check(fill, pins, rs["no_diagnostics"])
    reports = {name: probe.step(name, (verilator, *argv), timeout=limit, contextual_diagnostics=check_frontend)
               for name, argv, limit in (("lint", lint, LINT_SECONDS), ("translate", translate, TRANSLATE_SECONDS))}
    receipt["rejected_warning_controls"] = {
        name: fill["inherited_diagnostic_controls"](check_frontend, report) for name, report in reports.items()
    }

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
        rejected_manifest_controls=frontend_controls(bind, manifest_text, fill, backing),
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
        "scope": "Three separate simulator resets for one optional clean stock-cache endpoint "
                 "and one independent posted writer on disjoint immutable windows of the same modeled "
                 "P2/RS1 domain. Mounted: a same-ID cold clean fill and warm SLC read pay with the "
                 "older actual WRITE owed, and another cold clean fill pays during the held clean "
                 "write audit. Writer media error: a matching real modeled WRITE error leaves the "
                 "writer parked; a cold clean fill and warm SLC hit pay while its exact failed audit "
                 "is held, and another clean fill pays after it transfers. Each mounted mode checks "
                 "two actual 64-byte lower-sector fills of distinct 128-byte lines and one actual warm "
                 "hit without backing demand. Wrong first format holds both unaccepted offers, all "
                 "four REF paths advance, and no backing data requests issue. No coherent copies "
                 "between partitions, dirty writeback, global ordering, default route or physical HBM claim.",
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
    print(f"Independent clean reads and posted writes on modeled RS1 {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
