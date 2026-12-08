#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the opt-in mounted raw Snappy host-loan route into real stock RV64 roles."""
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


ROOT = Path(__file__).resolve().parents[3]
DV = Path("hw/dv/hbm_de")
TARGET = "dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile"
TOP = "tb_" + TARGET + "_top"
SV_NAME = TOP + ".sv"
CPP_NAME = "tb_" + TARGET + ".cpp"
RUNNER = DV / ("run_" + TARGET + ".py")
HOST_POLICY = DV / "run_dxa_v2_rv64_guarded_role_pair_rs_host_tile.py"
HOST_POLICY_PIN = {
    "hw/dv/hbm_de/run_dxa_v2_rv64_guarded_role_pair_rs_host_tile.py": "9ab14ee91937338d371918c5d793cf8feae8d680288302d93dd41e0cd1cea0fc"
}
ANCESTOR_LEDGER_SHA256 = "96e65522dc4c7e75029b4e03bcfea2ee730d8000c2325a033a6b17101fb41750"
PRODUCT_GENERATOR = Path("hw/scripts/derive_dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile.py")
SV_GENERATOR = DV / "derive_p101_rs_host_snappy_tile_sv.py"
CPP_GENERATOR = DV / "derive_p101_rs_host_snappy_tile_cpp.py"
NEW_PINS = {
    "hw/scripts/derive_dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile.py": "a01b83974b4587928e555eb138f525cfa40ce100ad1b1b1fb41c7560abc448c3",
    "hw/dv/hbm_de/derive_p101_rs_host_snappy_tile_sv.py": "7428fd95a4753464361b41e48ebb76ae3e739231c75dba44062061ebd2adf864",
    "hw/dv/hbm_de/derive_p101_rs_host_snappy_tile_cpp.py": "410f5ca14be5e90dbf67eadf8fb0c10257eb534916f65fb55be73278b6c4cb49"
}
PRODUCT_NAME = "VX_" + TARGET + ".sv"
PRODUCT_MANIFEST_NAME = "snappy-projection.json"
PRODUCT_RECIPE = "stock-pair-rs-host-snappy-v1"
PRODUCT_SHA256 = "bde375d3993d9a851798d7896fb4f31706de4fcf3f0c954882cc0aa7ea5c5aec"
PRODUCT_MANIFEST_SHA256 = "95f004bf41e5048da344df23fc0ef4860a51e308337eea1dacd1b6201a85e606"
FIXTURE_PINS = {
    "sv": (SV_NAME, "d01ddd8dd224c01d27183b2f13db88d9bd1b1ec64080a3df860a236a068f2c97", "f99b7369c681e1ff4006a8a564bd4c30425e65a818759273f7bb243cfda2936c"),
    "cpp": (CPP_NAME, "fc38c2100ad298a810df53db755c1c07666abb6200a223aa89bac70645fae07e", "3bba853afcf6150bb19fd3abd19f689370e8b776ab8952394e15bea98c9f8d80"),
}
SOURCE_LEDGER_SHA256 = "ef48cb33b4b03afdbb24d761efef9e09352f77db32252ccd470ef835cec8f772"
OPENED_LEDGER_SHA256 = "3e3dace2d3ff747d13ff896ce62bac027a4b6ad0dcace3fe6441ae4b1ca58ffa"
ACTUAL_OPENED_COUNT = 190
NORMALIZED_CPP_DEPENDENCIES_SHA256 = {
    "driver": "3013a50de8563ea7170f55189a070bcb31f6fe4ee1b7f7056760dbf327e53ac5",
    "unity": "5c71b6ebcf444ebee60f327954aa73dc5c5aaea4a436dd9a74f3cdfea7dc2e75"
}
CPP_DEPENDENCY_COUNTS = {
    "driver": 7,
    "unity": 99
}
DIRECT_SOURCE = "1d2f7980ff8649cc77b5a73b13ef7a93e62ea30e"
DIRECT_TREE = "8a053d3144110e877552727590902741969f6212"
DIRECT_BINARY_SHA256 = "ef3176fac30f7b14949255a6f57be38cc3627aef6c801a812fa58af321eb86e2"
DIRECT_VERFILES_SHA256 = "5ed399ef62a72d6bbdc1eb70f3cfd050b8c2cc61d80d65350b5c905d11644e97"
DIRECT_DEPENDENCIES_SHA256 = {
    "driver": "b0d9eac0f3d8ea266aa15e1acfd3852072c706950423704415885aed927a96ae",
    "unity": "e791814543c77fc562376338642afdd8443fb348dfd0fd045fb8ceb6e2e23166"
}
DIRECT_ARCHIVE_SHA256 = "3897875522bc1ef48d39491c4e42476284914f7e6a8b8135fcd729aabb1c3bc1"
DIRECT_FRONTEND_SHA256 = {
    "lint": "33e6db88bb0847369b923b4f923d15b565eba3a5d94b159ea9967a40a793d8de",
    "translate": "f8c0b19be3f80d1a95f96564c60297b8a3257bd2a42bc64e72d7687056ad8f00"
}
DIRECT_BUILD_SHA256 = {
    "serial_compile": "fcea9850ba77b484092cadd27e221ef91c62b803e81c2f10e737b12d83d0eb4a",
    "classes": "c8f85c067245a75f987a90c793d6a3824f49dcf4adf0c9d1d82bc9b1fd263566"
}
WARNING_BLOCK_ORDER = (
    "b043b7677a058fa214f07eb7c289ba1e78f837f355922e794c07107817bd1ae0",
    "be9b2c7e440d932172c9ca90fee0f14ee32fe350971a1916582edac13565f711",
    "bb85c660c7f1afc9447384bae6aa1b9773c22c4931a862b1def15f0973c4df26",
    "c9a71c918ec7b35429a9a3bb9ea2c869654f51c41cfbc06d9a9968c3236bcaac",
    "a52a5cfdd871b3d4eab3c6d5ce11c720e5a346af47d16325fa79a9f98dc00b8a",
    "27122034483f40313adea7f65bc2c163e947c2c4158161de84e843b2dcb1eeec",
    "84b226565280fc73d2ecce0a74a0a5bca766dbd7c667f64cef0c5b0210fb7eb7",
    "445f86ef7cfa7a3be6b52a61ae94ac9923074ab50e6ee2c598121c7482a109f1",
    "1ad1391b23053ef60f7abbfd982631f93ac6498a50956a7009ff5d4959173cf1",
    "fd6335192458099429d371a159e92d2fe22c88e1b7fb65c341f5622022e1bd26",
    "f85cba37ad674a1c709330587bd950544aed782233677fe0ed1e2c04bf79ba73",
)
MODE_ORDER = ("mounted", "malformed_snappy", "wrong_first")
MODE_ARGS = {mode: () if mode == "mounted" else ("--" + mode.replace("_", "-"),) for mode in MODE_ORDER}
MODE_LOG = {mode: "simulate-" + mode.replace("_", "-") for mode in MODE_ORDER}
MODE_PREFIX = {mode: "PASS " + TARGET + "_" + mode for mode in MODE_ORDER}
RESULTS = {
    "mounted": {
        "checks": 49379,
        "cycles": 1581,
        "fill_aw": 1,
        "fill_w": 1,
        "fill_b": 1,
        "fill_wr_hold": 9,
        "fill_b_hold": 8,
        "loans": 1,
        "loan_hold": 14,
        "pre_i_paid": 1,
        "pre_d_paid": 1,
        "pre_dcr_paid": 1,
        "prebind_hold": 10,
        "first_payload_hold": 75,
        "bad_tail_hold": 0,
        "scalar_audit_r": 1,
        "peer_r": 1,
        "payload_reads": 5,
        "codec_input": 30,
        "codec_status": 0,
        "decoded_bytes": 48,
        "bank_commits": 12,
        "stock_waits": 2,
        "stock_txbar": 2,
        "stock_wakes": 2,
        "stock_loads": 2,
        "owner_drains": 2,
        "group_retires": 1,
        "release_takes": 1,
        "release_checks": 1,
        "phy_reads": 9,
        "phy_writes": 3,
        "phy_errors": 0,
        "native_returns": 12,
        "guard_admits": 12,
    },
    "malformed_snappy": {
        "checks": 34431,
        "cycles": 1106,
        "fill_aw": 1,
        "fill_w": 1,
        "fill_b": 1,
        "fill_wr_hold": 9,
        "fill_b_hold": 8,
        "loans": 1,
        "loan_hold": 0,
        "pre_i_paid": 0,
        "pre_d_paid": 0,
        "pre_dcr_paid": 0,
        "prebind_hold": 0,
        "first_payload_hold": 4,
        "bad_tail_hold": 8,
        "scalar_audit_r": 0,
        "peer_r": 0,
        "payload_reads": 5,
        "codec_input": 30,
        "codec_status": 3,
        "decoded_bytes": 0,
        "bank_commits": 0,
        "stock_waits": 0,
        "stock_txbar": 0,
        "stock_wakes": 0,
        "stock_loads": 0,
        "owner_drains": 2,
        "group_retires": 0,
        "release_takes": 0,
        "release_checks": 0,
        "phy_reads": 7,
        "phy_writes": 3,
        "phy_errors": 0,
        "native_returns": 10,
        "guard_admits": 10,
    },
    "wrong_first": {
        "checks": 1530,
        "cycles": 64,
        "format_accepts": 1,
        "arms": 0,
        "loans": 0,
        "jobs": 0,
        "cold_early_w": 57,
        "phy_reads": 0,
        "phy_writes": 0,
        "ref0": 1,
        "ref1": 1,
        "ref2": 1,
        "ref3": 1,
    },
}
NATIVE_STDOUT_SHA256 = {
    "mounted": "f87a84076dc174bccc0abaa2c3583d5d5cfd2be911049006bc8180625b9d81ce",
    "malformed_snappy": "26d63aa292c97e5bd6a9384bb252345d9ff6d9b3e6a3bab7933fc4e5cd493884",
    "wrong_first": "dafa409221baa75fbd8efd134a2073b4f100520a3c86dea2a7631701c67bc303"
}
STEP_PLAN = (
    "git-root-before", "git-head-before", "git-status-before", "verilator-version",
    "configure-stock-config", "configure-stock-types", "check-stock-core-generator",
    "derive-stock-core", "derive-stock-fixture",
    "derive-p91-product", "derive-p92-product", "derive-p92-product-manifest",
    "derive-p93-product", "derive-p93-product-manifest",
    "derive-p94-product-top", "derive-p94-product-engine", "derive-p94-product-manifest",
    "derive-p95-product", "derive-p95-product-manifest", "derive-p96-product", "derive-p96-product-manifest",
    *(f"derive-p{phase}-{kind}" for phase in range(90, 97) for kind in ("sv", "cpp")),
    "derive-p101-product", "derive-p101-product-manifest", "derive-p101-sv", "derive-p101-cpp",
    "lint", "translate", "compile", *(MODE_LOG[mode] for mode in MODE_ORDER),
    "git-root-after", "git-head-after", "git-status-after",
)
SHORT = 60
COMPILE_LIMIT = 280
SIMULATE_LIMIT = 75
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
        require(r["format_accepts"] == 1 and 16 <= r["cold_early_w"] < r["cycles"]
                and r["arms"] == r["loans"] == r["jobs"] == r["phy_reads"] == r["phy_writes"] == 0
                and all(r[f"ref{i}"] == 1 for i in range(4)),
                "wrong_first_mount_or_refresh_drift", mode)
        return
    require(r["fill_aw"] == r["fill_w"] == r["fill_b"] == r["loans"] == 1
            and r["owner_drains"] == 2 and r["payload_reads"] == 5 and r["codec_input"] == 30
            and r["phy_errors"] == 0 and r["phy_writes"] == 3
            and r["native_returns"] == r["guard_admits"] == r["phy_reads"] + r["phy_writes"]
            and all(8 <= r[k] < r["cycles"] for k in ("fill_wr_hold", "fill_b_hold")),
            "clean_transport_or_stock_loan_drift", mode)
    if mode == "mounted":
        require(r["codec_status"] == 0 and r["decoded_bytes"] == 48 and r["bank_commits"] == 12
                and r["stock_waits"] == r["stock_txbar"] == r["stock_wakes"] == r["stock_loads"] == 2
                and r["group_retires"] == r["release_takes"] == r["release_checks"] == 1
                and r["pre_i_paid"] == r["pre_d_paid"] == r["pre_dcr_paid"] == r["scalar_audit_r"] == r["peer_r"] == 1
                and r["phy_reads"] == 9 and r["bad_tail_hold"] == 0
                and all(8 <= r[k] < r["cycles"] for k in ("loan_hold", "prebind_hold", "first_payload_hold")),
                "successful_stock_snappy_path_drift", mode)
    else:
        require(r["codec_status"] == 3 and r["phy_reads"] == 7 and 8 <= r["bad_tail_hold"] < r["cycles"]
                and r["first_payload_hold"] > 0
                and all(r[k] == 0 for k in ("decoded_bytes", "bank_commits", "stock_waits", "stock_txbar",
                                          "stock_wakes", "stock_loads", "group_retires", "release_takes",
                                          "release_checks", "scalar_audit_r", "peer_r", "loan_hold",
                                          "pre_i_paid", "pre_d_paid", "pre_dcr_paid", "prebind_hold")),
                "malformed_on_clean_media_or_release_drift", mode)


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
        require(len(STEP_PLAN) == len(set(STEP_PLAN)) == 48, "ambiguous_step_plan", "expected unique step names")
        self.call_index = 0
        self.env = dict(os.environ, LC_ALL="C", XLEN="64", PYTHONDONTWRITEBYTECODE="1",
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

    def step(self, name, argv, *, cwd=None, timeout=SHORT, exact_stdout=None, stock_policy=None):
        self.phase[0] = name
        require(self.call_index < len(STEP_PLAN) and STEP_PLAN[self.call_index] == name and name not in self.steps,
                "unplanned_step", name)
        self.call_index += 1
        require(stock_policy is None or name in ("lint", "translate"), "unexpected_diagnostic_mode", name)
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
        elif stock_policy is not None:
            records = stock_policy(text)
            require(len(records) == 11, "stock_warning_count", name)
            self.steps[name]["stock_diagnostics"] = records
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

def source_inventory(host, stock, rs):
    old, provenance_paths, predecessor = host["source_inventory"](stock, rs)
    require(len(old) == 221 and len(predecessor) == len(provenance_paths) == 222
            and ledger(old) == host["SOURCE_LEDGER_SHA256"]
            and set(predecessor) - set(old) == {HOST_POLICY.as_posix()}
            and predecessor[HOST_POLICY.as_posix()] == HOST_POLICY_PIN[HOST_POLICY.as_posix()]
            and ledger(predecessor) == ANCESTOR_LEDGER_SHA256,
            "p96_source_scope_drift", "exact prior stock/RS host-loan generator and proof")
    require(predecessor.keys().isdisjoint(NEW_PINS)
            and set(NEW_PINS) == {p.as_posix() for p in (PRODUCT_GENERATOR, SV_GENERATOR, CPP_GENERATOR)},
            "new_source_scope_drift", "exact Snappy production and verification projectors only")
    pins = predecessor | NEW_PINS
    require(len(pins) == 225 and ledger(pins) == SOURCE_LEDGER_SHA256 and RUNNER.as_posix() not in pins,
            "source_ledger_drift", "P101 exact tracked dependency bytes")
    paths = {role: canonical(ROOT / role) for role in (*pins, RUNNER.as_posix())}
    observed = stable_paths(paths)
    require(len(observed) == 226 and {role: observed[role] for role in pins} == pins,
            "source_bytes_changed", "P101 source closure")
    return pins, paths, observed


def prepare(project, pins, host, stock, rs):
    config, headers, core, stock_fixtures = host["prepare_stock"](project, stock)
    span, engine, p96_product = host["prepare_products"](project, pins, stock, rs, core)
    p96_board, p96_cpp = host["prepare_fixtures"](project, rs, stock, stock_fixtures)
    product = project.producer(
        "derive-p101-product", PRODUCT_GENERATOR, (("--source", p96_product, host["PRODUCT_SHA256"]),),
        "p101-prod", (("", PRODUCT_NAME, PRODUCT_SHA256),),
        PRODUCT_MANIFEST_NAME, PRODUCT_MANIFEST_SHA256, PRODUCT_RECIPE,
    )[PRODUCT_NAME]
    board = project.fixture("derive-p101-sv", SV_GENERATOR, (p96_board,), "p101-board", FIXTURE_PINS["sv"])
    cpp = project.fixture("derive-p101-cpp", CPP_GENERATOR, (p96_cpp,), "p101-cpp", FIXTURE_PINS["cpp"])
    return config, headers, core, span, engine, product, board, cpp


def stock_diagnostics(stock, core, expected_core_sha256):
    # The retained P66 warning policy checks each source byte fingerprint
    # and exact warning header. Only normalize placement-dependent details
    # in the additional full-block measurement.
    core_path = str(canonical(core))
    require(digest(core) == expected_core_sha256, "unexpected_warning_veneer", core.name)

    def normalize(raw):
        records = stock["check_stock_diagnostics"](raw)
        prefix, separator, _ = raw.partition("- V e r i l a t i o n")
        require(bool(separator), "missing_frontend_footer", TOP)
        prefix = prefix.replace(str(ROOT) + "/", "repository/").replace(core_path, "generated-veneer/" + core.name)
        prefix = prefix.replace(f"In instance '{TOP}.", "In instance 'root-board.")
        blocks = re.split(r"(?m)(?=^%Warning-)", prefix)
        normalized = tuple(
            sha(("\n".join(line.strip() for line in block.strip().splitlines()) + "\n").encode())
            for block in blocks if block.strip()
        )
        require(len(records) == 11 and normalized == WARNING_BLOCK_ORDER,
                "changed_full_stock_diagnostic", "only the 11 measured stock blocks are allowed")
        return records

    return normalize


def inherited_diagnostic_controls(stock, check, text):
    frozen = stock["reject_stock_controls"](check, text)
    full = parse_controls(check, {
        "changed_continuation_source": text.replace(
            "In file included from 'VX_backend_slice.sv'", "In file included from 'foreign_slice.sv'", 1),
        "changed_stock_instance": text.replace(f"In instance '{TOP}.u_dut", f"In instance '{TOP}.other", 1),
        "changed_macro_body": text.replace("ram[waddr]", "ram[otheraddr]", 1),
    })
    return [*frozen, *full]


def command_inputs(host, stock, rs, config, core, span, engine, product, board, cpp):
    bases = (role for role in stock["PARTS"] if role.name not in host['STOCK_LEGACY_HBM'])
    # Two old private P66 controller modules belong to source provenance,
    # but this mounted domain uses the actual striped RS controller instead.
    memory = (*rs["RTL_PREFIX"], rs["MOUNTED_U64"], rs["WRITE_FILTER"], rs["HOST_FILL_LEASE"])
    repository = tuple(dict.fromkeys((*bases, *memory)))
    hdl = (*(ROOT / role for role in repository), core, span, engine, ROOT / host["ADAPTER"], product, board)
    includes = (config / "hw", *(ROOT / role for role in stock["INCLUDES"]))
    defines = stock["CONFIG_FLAGS"]
    require(len(hdl) == len(set(hdl)) == 50 and len(includes) == 11 and len(defines) == 5
            and all(p.is_dir() and p.resolve(strict=True) == p for p in includes)
            and all(TOOL_PATH.fullmatch(str(p)) for p in (*hdl, cpp, *includes)),
            "changed_explicit_command_inputs", "the pinned direct ordered HDL/top/include pattern differs")
    base = ("--language", "1800-2012", "-DSIMULATION", "-DNDEBUG", "-DASSERTIONS", *defines, "--assert", "-Wall",
            "--top-module", TOP, *("-I" + str(p) for p in includes), "-Wno-fatal")
    lint = (*base, "--lint-only", "--Mdir", "lint.obj", *hdl)
    translate = (*base, "--cc", "--exe", "--output-split", "0", "--Mdir", "obj", "-CFLAGS", "-std=c++17", *hdl, cpp)
    return (lint, translate), hdl, includes

def model_ledger(raw, cmd, pins, compiled_generated, generated, tool_paths, rs):
    lines = raw.splitlines()
    argv = " ".join(map(str, cmd))
    require([line for line in lines if re.match(r"^C\b", line)] == [f'C "{argv}"'],
            "unbound_translation", "Verilator actual top, macros, includes, C++ or source order other than requested")
    tools = {tool_paths["verilator/" + role].resolve(strict=True): ("verilator/" + role, stamp)
             for role, stamp in rs["VERILATOR_OPENED"].items()}
    # Only the actual configured headers and compiled generated HDL are
    # eligible; inverse receipts and board ancestors are provenance only.
    generated_paths = {path: (label, generated[label]) for label, path in compiled_generated.items()}
    require(len(generated_paths) == len(compiled_generated) == 7 and not (generated_paths.keys() & tools.keys()),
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
            require(relative in pins, "untracked_opened_hdl", relative)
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
            role = "p101-cpp/" + cpp.name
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
        require(rows == ["p101-cpp/" + cpp.name, "obj/V" + TOP + ".h", *rs["DRIVER_HEADERS"]],
                "wrong_fixture_compiler_inputs", key)
    require(len(rows) == CPP_DEPENDENCY_COUNTS[key]
            and sha("\n".join(rows).encode() + b"\n") == NORMALIZED_CPP_DEPENDENCIES_SHA256[key],
            "compiled_dependencies_drift", key)
    return rows

def frontend_controls(check, text, host):
    lines = text.splitlines(keepends=True)
    cmd = next(l for l in lines if l.startswith("C "))
    opened = next(l for l in lines if l.startswith("S "))
    row = shlex.split(opened)
    first, second = "VX_gpu_pkg.sv", "VX_dxa_pkg.sv"
    cases = {
        "wrong_top_module": cmd.replace(TOP, TOP + "_unbound", 1),
        "wrong_authorized_driver": cmd.replace(CPP_NAME, "other.cpp", 1),
        "wrong_generated_board": cmd.replace(SV_NAME, "other_board.sv", 1),
        "wrong_loan_adapter": cmd.replace(host["ADAPTER"].name, "other_bind.sv", 1),
        "wrong_guarded_product": cmd.replace(PRODUCT_NAME, "other_product.sv", 1),
        "old_cpp_standard": cmd.replace("-std=c++17", "-std=c++20", 1),
        "suppressed_old_warnings": cmd.replace(" -Wall ", " -Wall -Wno-UNUSEDPARAM ", 1),
        "disabled_assertions": cmd.replace(" --assert", "", 1),
        "changed_config": cmd.replace("-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN=32", 1),
        "changed_include_role": cmd.replace("/configured/hw", "/other-config/hw", 1),
        "reordered_production": cmd.replace(first, "XXXpkg.sv").replace(second, first).replace("XXXpkg.sv", second),
    }
    return parse_controls(check, {
        **{key: text.replace(cmd, altered, 1) for key, altered in cases.items()},
        "extra_command": text + cmd, "duplicated_open": text + opened,
        "missing_source_open": text.replace(opened, "", 1),
        "changed_source_size": text.replace(opened, opened.replace(row[1], str(int(row[1]) + 1), 1), 1),
    })

def verify(args, out, receipt, phase):
    phase[0] = "pins"
    direct_hashes = (DIRECT_BINARY_SHA256, DIRECT_VERFILES_SHA256, DIRECT_ARCHIVE_SHA256, SOURCE_LEDGER_SHA256,
                     OPENED_LEDGER_SHA256, ANCESTOR_LEDGER_SHA256, PRODUCT_SHA256, PRODUCT_MANIFEST_SHA256,
                     *HOST_POLICY_PIN.values(), *NEW_PINS.values(), *WARNING_BLOCK_ORDER, *DIRECT_BUILD_SHA256.values(),
                     *(x for y in FIXTURE_PINS.values() for x in y[1:]), *DIRECT_DEPENDENCIES_SHA256.values(),
                     *NORMALIZED_CPP_DEPENDENCIES_SHA256.values(), *NATIVE_STDOUT_SHA256.values(),
                     *DIRECT_FRONTEND_SHA256.values())
    require(GIT_RE.fullmatch(DIRECT_SOURCE or "") and GIT_RE.fullmatch(DIRECT_TREE or "")
            and all(SHA256_RE.fullmatch(stamp or "") for stamp in direct_hashes)
            and tuple(RESULTS) == tuple(NATIVE_STDOUT_SHA256) == MODE_ORDER
            and set(CPP_DEPENDENCY_COUNTS) == set(DIRECT_DEPENDENCIES_SHA256) == set(NORMALIZED_CPP_DEPENDENCIES_SHA256)
            == {"driver", "unity"} and isinstance(ACTUAL_OPENED_COUNT, int)
            and set(DIRECT_FRONTEND_SHA256) == {"lint", "translate"}
            and set(DIRECT_BUILD_SHA256) == {"serial_compile", "classes"},
            "unsealed_native_baseline", "expected exact measured source, model and independent mode evidence")
    host = pinned_policy(ROOT / HOST_POLICY, HOST_POLICY_PIN[HOST_POLICY.as_posix()])
    lineage = host["ANCESTORS"]
    stock_policy, rs_policy = host["STOCK_POLICY"], host["RS_POLICY"]
    stock = pinned_policy(ROOT / stock_policy, lineage[stock_policy.as_posix()])
    rs = pinned_policy(ROOT / rs_policy, lineage[rs_policy.as_posix()])
    pins, source_paths, sources = source_inventory(host, stock, rs)
    (verilator, make, cxx, git, python), tool_paths, tool_hashes = rs["configure_tools"](args)
    require(len(tool_hashes) == 17 and tool_paths.keys() == tool_hashes.keys(), "tool_scope_drift", TOP)
    receipt.update(
        source_sha256=sources, source_ledger_sha256=SOURCE_LEDGER_SHA256, tool_sha256=tool_hashes,
        ancestor_policy_sha256=lineage | HOST_POLICY_PIN, ancestor_ledger_sha256=ANCESTOR_LEDGER_SHA256,
        frozen_stock_dependency_sha256=stock["FROZEN_SHA256"], frozen_stock_candidate_hdl_sha256=stock["RTL_SHA256"],
        frozen_rs_dependency_sha256=rs["SOURCE_LEDGER_SHA256"],
        inherited_warning_baseline={"count": len(stock["STOCK_RECORDS"]), "records": stock["STOCK_RECORDS"],
                                    "steps": ["lint", "translate"], "nonfatal_transport": True,
                                    "full_normalized_block_sha256": WARNING_BLOCK_ORDER},
        assertion_flags=["-DASSERTIONS", "--assert"],
        stock_config_flags=list(stock["CONFIG_FLAGS"]),
        verilator_version=rs["VERILATOR_VERSION"],
        storage={"free_floor_bytes": rs["FLOOR"], "required_initial_free_bytes": rs["START"],
                 "sampled_abort_bytes": rs["ABORT"], "artifact_cap_bytes": rs["CAP"],
                 "sample_interval_seconds": rs["POLL_SECONDS"]},
    )
    probe = Probe(out, rs, receipt, phase)
    head = clean_head(probe, git, "before")
    receipt["checkout_head"] = head
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) == rs["VERILATOR_VERSION"] + "\n",
            "wrong_tool_version", "requires the measured Verilator build")
    project = host["Project"](probe, python)
    configure, headers, core, span, engine, product, board, cpp = prepare(project, pins, host, stock, rs)
    generated = project.generated_ledger()
    require(len(project.generated) == 26 and len(generated) == 37,
            "generated_role_drift", "unexpected production, fixture or stock configuration outputs")
    receipt["generated_source_sha256"] = generated
    receipt["generated_fixture_sha256"] = {role: generated[role] for role in
                                           ("p101-board/" + SV_NAME, "p101-cpp/" + CPP_NAME)}
    receipt["configured_header_sha256"] = stock["CONFIGURED_HEADER_SHA256"]
    (lint, translate), hdl, includes = command_inputs(host, stock, rs, configure, core, span, engine, product, board, cpp)
    check_stock = stock_diagnostics(stock, core, stock["DERIVED_SHA"])
    result_lint = probe.step("lint", (verilator, *lint), timeout=90, stock_policy=check_stock)
    result_translate = probe.step("translate", (verilator, *translate), timeout=100, stock_policy=check_stock)
    receipt["rejected_warning_controls"] = {
        role: inherited_diagnostic_controls(stock, check_stock, text)
        for role, text in (("lint", result_lint), ("translate", result_translate))
    }

    phase[0] = "actual_frontend_inputs"
    obj = out / "obj"
    prefix = "V" + TOP
    model_paths = {role: canonical(obj / name) for role, name in (
        ("classes", prefix + "_classes.mk"), ("makefile", prefix + ".mk"), ("manifest", prefix + "__verFiles.dat"),
    )}
    require(re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", model_paths["classes"].read_bytes()) == [b"0"],
            "parallel_or_pch_build", "expected serial translation output")
    model_hashes = stable_paths(model_paths)
    compiled_generated = {p.relative_to(out).as_posix(): p for p in (*headers.values(), core, span, engine, product, board)}
    bind = lambda text: model_ledger(text, translate, pins, compiled_generated, generated, tool_paths, rs)
    manifest_text = model_paths["manifest"].read_bytes().decode("utf-8", errors="strict")
    loaded, loaded_hashes = bind(manifest_text)
    roleof = lambda path: path.relative_to(ROOT if path.is_relative_to(ROOT) else out).as_posix()
    receipt.update(
        verilator_input_sha256=loaded_hashes, opened_input_ledger_sha256=OPENED_LEDGER_SHA256,
        rejected_manifest_controls=frontend_controls(bind, manifest_text, host),
        verilator_command_binding={"hdl_top": TOP, "cpp": roleof(cpp), "cpp_sha256": digest(cpp),
                                   "cpp_standard": "c++17", "ordered_hdl": [roleof(path) for path in hdl],
                                   "ordered_includes": [roleof(path) for path in includes]},
        verfiles_sha256=model_hashes["manifest"], class_manifest_sha256=model_hashes["classes"],
        model_makefile_sha256=model_hashes["makefile"],
    )

    phase[0] = "compile_preflight"
    probe.sample(reserve=True)
    driver_arg = shlex.quote(str(cxx))
    probe.step("compile", (make, "-j1", "-f", prefix + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                           "CXX=" + driver_arg, "LINK=" + driver_arg), cwd=obj, timeout=COMPILE_LIMIT)
    require(not any(path.suffix in (".gch", ".pch") for path in out.rglob("*"))
            and stable_paths(model_paths) == model_hashes, "changed_translation_or_pch", TOP)
    phase[0] = "actual_compiler_dependencies"
    deps = {role: canonical(obj / name) for role, name in (
        ("driver", cpp.stem + ".d"), ("unity", prefix + "__ALL.d"),
    )}
    dep_controls, dep_roles = {}, {}
    for role, path in deps.items():
        text = path.read_bytes().decode("utf-8", "strict")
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
    receipt["cpp_dependency_roles"] = dep_roles
    receipt["cpp_dependency_manifest_sha256"] = dep_hashes["driver"]
    receipt["model_dependency_manifest_sha256"] = dep_hashes["unity"]
    receipt["rejected_cpp_dependency_controls"] = dep_controls["driver"]
    receipt["rejected_model_dependency_controls"] = dep_controls["unity"]

    for mode in MODE_ORDER:
        label, argv = MODE_LOG[mode], MODE_ARGS[mode]
        require(digest(binary) == binary_sha, "changed_shared_binary", mode)
        text = probe.step(label, (binary, *argv), timeout=SIMULATE_LIMIT)
        row = counters(mode, text)
        rejected = result_controls(mode, text)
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
            "incomplete_step_plan", "all deterministic subprocess roles must run exactly once")
    require(stable_paths(source_paths) == sources and stable_paths(tool_paths) == tool_hashes
            and stable_paths(loaded) == loaded_hashes and stable_paths(model_paths) == model_hashes
            and stable_paths(deps) == dep_hashes and digest(binary) == binary_sha
            and all(digest(out / record["log"]) == record["log_sha256"] for record in probe.steps.values()),
            "changed_bound_artifact", "a bound source, tool, header, log or model changed during execution")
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
        "scope": "Three independently reset runs of the optional raw Snappy-only guarded RS1 "
                 "host-loan path into two real private stock RV64 roles. Mounted: a real paid "
                 "modeled host fill supplies a 30-byte raw Snappy stream. Hardware decodes 48 "
                 "bytes with 12 real local bank commits. Both stock roles execute WAIT/TXBAR "
                 "wakes and loads, both drain, and the matched group retires and releases. "
                 "Malformed: zero-distance copy in a clean modeled-media stream reports a decoder "
                 "failure; two stock owners drain, but there is no bank write, wait, wake, local "
                 "load, successful group retirement or release. Wrong first format advances actual "
                 "REF on all four lanes with no host arm, loan, stock job or backing data traffic. "
                 "No default change, compressed ISA, general codec, global coherence or physical HBM claim.",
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
    print(f"Mounted guarded RS1 Snappy host tile {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
