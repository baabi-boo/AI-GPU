#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the exact two-beat mounted host fill and original AXI B before lending."""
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
TARGET = "hbm3e_axi_banked_guarded_rs_span_u64_fill_burst_top"
TOP = "tb_" + TARGET
SV_NAME = TOP + ".sv"
CPP_NAME = TOP + ".cpp"
CPP = DV / CPP_NAME
RS_REF = DV / "p102_rs_codeword_ref.hpp"
RUNNER = DV / ("run_" + TARGET + ".py")
FILL_POLICY = DV / "run_hbm3e_axi_banked_guarded_rs_span_u64_fill_top.py"
POLICY_PIN = {
    "hw/dv/hbm_de/run_hbm3e_axi_banked_guarded_rs_span_u64_fill_top.py": "aeae7743bb4fbc26e6eaf8e4b3d5f9bb2ba9648e829f8aa660ba8b5531537840"
}
ANCESTOR_LEDGER_SHA256 = "75c1cbb9788815886371f60895e2d969202baa153bdf76633de881c707ad7ded"
OWNER = Path("hw/rtl/dxa/v2/VX_dxa_v2_guarded_host_fill_burst_owner.sv")
FILTER_GENERATOR = Path("hw/scripts/derive_hbm3e_guarded_exchange_burst_write_filter.py")
PRODUCT_GENERATOR = Path("hw/scripts/derive_hbm3e_axi_banked_guarded_rs_span_u64_fill_burst.py")
SV_GENERATOR = DV / "derive_p102_axi_banked_rs_fill_burst_board.py"
NEW_PINS = {
    "hw/dv/hbm_de/tb_hbm3e_axi_banked_guarded_rs_span_u64_fill_burst_top.cpp": "ddae68aa150548f9b50428ad69ee56c92a897cddc6fdd07be4b0455d29d64391",
    "hw/dv/hbm_de/p102_rs_codeword_ref.hpp": "f2bb9211af02e650515dfd3aba5ae386207161168029f253c98270d37e7fbe51",
    "hw/dv/hbm_de/derive_p102_axi_banked_rs_fill_burst_board.py": "59b4a9198a1a3597ab5e5528dfabe70dde806b47e0e2ba76de89f918e4f89d57",
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_host_fill_burst_owner.sv": "4113fc5f768ad6d6099945933ec62253bae115dcad1063214c1e63adeccfcda6",
    "hw/scripts/derive_hbm3e_guarded_exchange_burst_write_filter.py": "58d4c5a7bd17de849f198a57f642beb8408997cc12c0038a2a818a16d70535bb",
    "hw/scripts/derive_hbm3e_axi_banked_guarded_rs_span_u64_fill_burst.py": "bce8dcfffb9502a8e75df5d1efd3742e75978da227080e091fe96b7a480ede9e"
}
FILTER_NAME = "VX_hbm3e_guarded_exchange_burst_write_filter.sv"
FILTER_SHA256 = "c1e2282a37c82aac17e626a4139b63f0b74f918bea49ffa9279adec276d31432"
FILTER_MANIFEST = "burst-filter-manifest.json"
FILTER_MANIFEST_SHA256 = "fc1cb7303c99ba371175863aa88dc1508ce325b18e06f28c7af2735b57ff6f35"
PRODUCT_NAME = "VX_" + TARGET + ".sv"
PRODUCT_SHA256 = "f4b7291be214cb20f39907d1d0bbf8c50079ad35ac102d08c2fbad3404184454"
PRODUCT_MANIFEST = "burst-top-manifest.json"
PRODUCT_MANIFEST_SHA256 = "2997f9531d56103fc5b87a6ec01b01e66d6668b4f8ccbe74258acaef881c6a84"
SV_SHA256 = "c8c97f330073ecaddb8ea945f41af57733ed68e592b385f778c6a44aead83ee6"
SV_STDOUT_SHA256 = "dfb3a5c040939ec51a691cc39df1b62a30a4dea86d0f088cceff0f50419b6561"
SOURCE_LEDGER_SHA256 = "132b349d37676ebe2c64277bc5d5fd3bba330479f2cdf78acd33e37d1d6729b6"
OPENED_LEDGER_SHA256 = "ff64e4e2c275e3475e6d67fc9c208d52cf724b9dd8c52fe34e3d6216d70a6299"
ACTUAL_OPENED_COUNT = 25
NORMALIZED_CPP_DEPENDENCIES_SHA256 = {
    "driver": "8a796a4a7b6b9ae206aced78abcdf35b1d73da2a0dd0ae00e8d101c2680fabe5",
    "unity": "8f42e32a519e190cb3b638c9f48b664ff0dc15672b627b2a93a13b223eaefe26"
}
CPP_DEPENDENCY_COUNTS = {
    "driver": 8,
    "unity": 20
}
DIRECT_SOURCE = "73322171d6a8cd87d10c184949fcc2f14017c1b0"
DIRECT_TREE = "b190cf4364d7c978fae1f94efca9bbc84eb65323"
DIRECT_BINARY_SHA256 = "aedd7e507a799508170783c7a847572865c2c59becde2c91e4723dd3274d27c5"
DIRECT_VERFILES_SHA256 = "c5888e6867ba9402c6148555b72a968b2be87a71897c1d1d677ad3336bead7fd"
DIRECT_DEPENDENCIES_SHA256 = {
    "driver": "fe30c02c1426e34435aeb1f54908ff26e4c106b2291507a0acb7ae5c0389ec26",
    "unity": "a1f99fb677726f85cd144c22fa9de2696c7b0d00fd2ea0a8bf86b6da38abf294"
}
DIRECT_ARCHIVE_SHA256 = "77765d2d3136e2e0718465c9727b75b8b26beeb8eb5b3d93accdad6a73668478"
DIRECT_FRONTEND_SHA256 = {
    "lint": "40398b67811024698448760f805bbd92051f6085dffa3f92be75cecc2d784e09",
    "translate": "b393fd13554b7ca2d7dd7114bbd27a80a0f0dcb7b9ca656de996c6a34a549639"
}
DIRECT_BUILD_SHA256 = {
    "serial_compile": "0e6bf5997fcb18e39f2ff3b57ca3873007b9d1afa7dd44f989fa793ef6a90944",
    "classes": "7819430ad82fab6c6f8c9a2c06e056006e54d0d6af5e3af3270cb1bce15f5625"
}
MODE_ORDER = ("mounted", "upper_zero", "upper_media_error", "wrong_first")
MODE_ARGS = {mode: () if mode == "mounted" else ("--" + mode.replace("_", "-"),) for mode in MODE_ORDER}
MODE_LOG = {mode: "simulate-" + mode.replace("_", "-") for mode in MODE_ORDER}
MODE_PREFIX = {mode: "PASS " + TARGET.removesuffix("_top") + "_" + mode for mode in MODE_ORDER}
RESULTS = {
    "mounted": {
        "checks": 6254,
        "cycles": 429,
        "arms": 2,
        "captures": 2,
        "guard_returns": 2,
        "selected_b": 1,
        "old_b_hold": 9,
        "final_b_hold": 8,
        "lower_hold": 73,
        "upper_hold": 9,
        "loans": 1,
        "release_takes": 1,
        "release_checks": 1,
        "scalar_b": 1,
        "phy_reads": 3,
        "phy_writes": 3,
        "phy_errors": 0,
        "ref0": 0,
        "ref1": 0,
        "ref2": 0,
        "ref3": 0,
    },
    "upper_zero": {
        "checks": 2366,
        "cycles": 170,
        "arms": 1,
        "captures": 1,
        "guard_returns": 1,
        "selected_b": 1,
        "old_b_hold": 0,
        "final_b_hold": 8,
        "lower_hold": 7,
        "upper_hold": 0,
        "loans": 0,
        "release_takes": 0,
        "release_checks": 0,
        "scalar_b": 0,
        "phy_reads": 0,
        "phy_writes": 1,
        "phy_errors": 0,
        "ref0": 0,
        "ref1": 0,
        "ref2": 0,
        "ref3": 0,
    },
    "upper_media_error": {
        "checks": 3286,
        "cycles": 237,
        "arms": 1,
        "captures": 2,
        "guard_returns": 2,
        "selected_b": 1,
        "old_b_hold": 0,
        "final_b_hold": 8,
        "lower_hold": 7,
        "upper_hold": 9,
        "loans": 0,
        "release_takes": 0,
        "release_checks": 0,
        "scalar_b": 0,
        "phy_reads": 0,
        "phy_writes": 2,
        "phy_errors": 1,
        "ref0": 0,
        "ref1": 0,
        "ref2": 0,
        "ref3": 0,
    },
    "wrong_first": {
        "checks": 915,
        "cycles": 64,
        "arms": 0,
        "captures": 0,
        "guard_returns": 0,
        "selected_b": 0,
        "old_b_hold": 0,
        "final_b_hold": 0,
        "lower_hold": 0,
        "upper_hold": 0,
        "loans": 0,
        "release_takes": 0,
        "release_checks": 0,
        "scalar_b": 0,
        "phy_reads": 0,
        "phy_writes": 0,
        "phy_errors": 0,
        "ref0": 1,
        "ref1": 1,
        "ref2": 1,
        "ref3": 1,
    },
}
NATIVE_STDOUT_SHA256 = {
    "mounted": "8dc15a3bd8d0f8ce54ccd5153dbd50211e616026a731187ba67964692cdc4dc2",
    "upper_zero": "60ef0093d10911e0526cb8344c06d718ad94b2fc9504a7f398eb852cf4ba28d4",
    "upper_media_error": "e2fea14ee75da5b0bd4a5d572dfb09b9deeb67f94019e657bfe94ef45a6d4bc9",
    "wrong_first": "eadb80b462089a6ac90ddc411f992b5e35aa37f4d8651f82f4b60cc1d3b1a2c7"
}
STEP_PLAN = (
    "git-root-before", "git-head-before", "git-status-before", "verilator-version",
    "derive-p91-product", "derive-p92-product", "derive-p92-product-manifest",
    "derive-p93-product", "derive-p93-product-manifest",
    "derive-p94-product-top", "derive-p94-product-engine", "derive-p94-product-manifest",
    "derive-p95-product", "derive-p95-product-manifest",
    *(f"derive-p{phase}-sv" for phase in range(90, 96)),
    "derive-p102-filter", "derive-p102-filter-manifest", "derive-p102-product", "derive-p102-product-manifest",
    "derive-p102-board", "lint", "translate", "compile", *(MODE_LOG[mode] for mode in MODE_ORDER),
    "git-root-after", "git-head-after", "git-status-after",
)
SHORT = 60
LINT_SECONDS, TRANSLATE_SECONDS, COMPILE_SECONDS, SIMULATE_SECONDS = 60, 60, 240, 60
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
    refs = [r[f"ref{i}"] for i in range(4)]
    if mode == "wrong_first":
        require(refs == [1, 1, 1, 1] and all(value == 0 for key, value in r.items()
                if key not in ("checks", "cycles") and not key.startswith("ref")),
                "wrong_first_accepted_work_or_missing_lane_refresh", mode)
        return
    require(refs == [0, 0, 0, 0] and r["selected_b"] == 1
            and 8 <= r["final_b_hold"] < r["cycles"] and 7 <= r["lower_hold"] < r["cycles"],
            "independent_lower_or_original_b_hold_drift", mode)
    if mode == "mounted":
        require(r["arms"] == r["captures"] == r["guard_returns"] == 2
                and r["loans"] == r["release_takes"] == r["release_checks"] == r["scalar_b"] == 1
                and r["phy_reads"] == r["phy_writes"] == 3 and r["phy_errors"] == 0
                and all(8 <= r[k] < r["cycles"] for k in ("old_b_hold", "upper_hold")),
                "two_paid_beats_and_distinct_axi_b_loan_drift", mode)
    else:
        require(r["arms"] == 1 and r["loans"] == r["release_takes"] == r["release_checks"] == r["scalar_b"]
                == r["old_b_hold"] == r["phy_reads"] == 0,
                "failed_upper_gained_loan_or_release", mode)
        if mode == "upper_zero":
            require(r["captures"] == r["guard_returns"] == r["phy_writes"] == 1
                    and r["upper_hold"] == r["phy_errors"] == 0,
                    "logical_zero_promoted_to_physical_credit", mode)
        else:
            require(r["captures"] == r["guard_returns"] == r["phy_writes"] == 2
                    and r["phy_errors"] == 1 and 8 <= r["upper_hold"] < r["cycles"],
                    "matched_upper_media_error_or_prefix_drift", mode)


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
        require(len(STEP_PLAN) == len(set(STEP_PLAN)) == 35, "ambiguous_step_plan", "expected unique step names")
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

class Project:
    def __init__(self, probe, python):
        self.probe, self.python, self.out = probe, python, probe.out
        self.generated = {}

    def remember(self, directory, pins):
        require(directory not in self.generated, "duplicate_projection_role", directory.name)
        files = fixed_output(directory, pins)
        self.generated[directory] = pins
        return files

    def generated_ledger(self):
        return {str(directory.relative_to(self.out) / basename): stamp
                for directory, pins in self.generated.items() for basename, stamp in pins.items()}

    def postflight(self):
        for directory, pins in self.generated.items():
            fixed_output(directory, pins)

    def fixture(self, label, generator, inputs, output_role, entry):
        file_name, file_sha, log_sha = entry
        directory = self.out / output_role
        self.probe.step(label, (self.python, "-B", ROOT / generator, *inputs, directory), exact_stdout=log_sha)
        return self.remember(directory, {file_name: file_sha})[file_name]

    def producer(self, label, generator, inputs, output_role, outputs, manifest_name, manifest_sha, recipe, *, pair_manifest=False):
        """outputs: (emitter selector, exact basename, SHA), with one or two emitters."""
        directory = self.out / output_role
        argv = (self.python, "-B", ROOT / generator,
                *(x for flag, path, _ in inputs for x in (flag, path)))
        pins = {name: stamp for _, name, stamp in outputs}
        multi = len(outputs) != 1
        require(len(pins) == len(outputs) in (1, 2), "invalid_product_recipe", label)
        emitted = {}
        for role, name, stamp in outputs:
            emitted[name] = self.probe.step(label + ("-" + role if multi else ""),
                                            (*argv, "--emit", role) if multi else argv,
                                            exact_stdout=stamp)
        manifest_argv = (*argv, "--emit", "manifest") if multi else (*argv, "--manifest")
        inverse = self.probe.step(label + "-manifest", manifest_argv, exact_stdout=manifest_sha)
        expect = {"format_version": 1, "inverse_verified": True, "recipe": recipe}
        if pair_manifest:
            require(len(inputs) == len(outputs) == 1, "invalid_burst_inverse_roles", label)
            _, path, source_sha = inputs[0]
            name, stamp = next(iter(pins.items()))
            expect.update(source={"filename": path.name, "sha256": source_sha},
                          output={"filename": name, "sha256": stamp})
        else:
            expect["sources"] = {path.name: stamp for _, path, stamp in inputs}
            if multi:
                expect["artifacts"] = pins
            else:
                name, stamp = next(iter(pins.items()))
                expect["artifact"] = {"filename": name, "sha256": stamp}
        require(json.loads(inverse) == expect, "product_inverse_drift", label)
        directory.mkdir()
        emitted[manifest_name] = inverse
        for name, text in emitted.items():
            with (directory / name).open("xb") as out:
                out.write(text.encode("utf-8"))
        return self.remember(directory, {**pins, manifest_name: manifest_sha})

def source_inventory(fill):
    frozen, added = fill["FROZEN_PINS"], fill["NEW_PINS"]
    old = frozen | added
    require(len(frozen) == 38 and len(added) == 5 and len(old) == 43
            and ledger(frozen) == fill["FROZEN_SHA256"] and ledger(old) == fill["SOURCE_LEDGER_SHA256"],
            "fill_policy_drift", "exact published P95 tracked metadata")
    prior_cpp_only = {fill[key].as_posix() for key in ("P80_DRIVER", "P82_DRIVER", "P83_DRIVER",
                       "P90_CPP_GENERATOR", "P91_CPP_GENERATOR", "P92_CPP_GENERATOR", "P93_CPP_GENERATOR",
                       "P94_CPP_GENERATOR", "CPP_GENERATOR")}
    require(prior_cpp_only <= old.keys() and len(prior_cpp_only) == 9, "changed_ancestor_driver_scope", TOP)
    predecessor = {role: stamp for role, stamp in old.items() if role not in prior_cpp_only} | POLICY_PIN
    require(len(predecessor) == 35 and ledger(predecessor) == ANCESTOR_LEDGER_SHA256
            and predecessor.keys().isdisjoint(NEW_PINS)
            and set(NEW_PINS) == {p.as_posix() for p in (OWNER, FILTER_GENERATOR, PRODUCT_GENERATOR,
                                                        SV_GENERATOR, CPP, RS_REF)},
            "changed_burst_source_scope", "exact sources, their derivations, tracked C++ and its RS reference")
    pins = predecessor | NEW_PINS
    require(len(pins) == 41 and ledger(pins) == SOURCE_LEDGER_SHA256 and RUNNER.as_posix() not in pins,
            "source_ledger_drift", "P102 measured source inventory changed")
    paths = {name: canonical(ROOT / name) for name in (*pins, RUNNER.as_posix())}
    seen = stable_paths(paths)
    require(len(seen) == 42 and {name: seen[name] for name in pins} == pins,
            "source_bytes_changed", "P102 source-bound tracked closure")
    return pins, paths, seen


def prepare(project, fill, pin):
    """Rematerialize only prior boards (not prior drivers) and necessary product ancestors."""
    source = lambda flag, path: (flag, ROOT / path, pin[path.as_posix()])
    span_role = "p91-prod"
    span_dir = project.out / span_role
    span_name, span_sha = fill["P91_PRODUCT_NAME"], fill["P91_PRODUCT_SHA256"]
    span_man, span_man_sha = fill["P91_PRODUCT_MANIFEST"], fill["P91_PRODUCT_INVERSE_SHA256"]
    span_inputs = tuple(source(flag, fill[key]) for flag, key in (
        ("--source", "P80_PRODUCT"), ("--rs-patrol", "RS_PATROL"),
        ("--rs-codeword", "RS_CODEWORD"), ("--scrub-patrol", "SCRUB_PATROL")))
    argv = (project.python, "-B", ROOT / fill["P91_PRODUCT_GENERATOR"],
            *(x for f,p,_ in span_inputs for x in (f,p)), "--out-dir", span_dir)
    report = project.probe.step("derive-p91-product", argv, exact_stdout=span_man_sha)
    files = project.remember(span_dir, {span_name: span_sha, span_man: span_man_sha})
    expected = {"format_version": 1, "inverse_verified": True, "recipe": "banked-rs-span-v1",
                "artifact": {"filename": span_name, "sha256": span_sha},
                "sources": {path.name: stamp for _,path,stamp in span_inputs}}
    require(json.loads(report) == expected and files[span_man].read_bytes() == report.encode(),
            "span_inverse_drift", TOP)
    span = files[span_name]
    rs_input = ("--rs-span", span, span_sha)

    def old_product(n, inputs, recipe, *, engine=False):
        prefix = "P" + str(n) + "_" if n != 95 else ""
        name, stamp = fill[prefix + "PRODUCT_NAME"], fill[prefix + "PRODUCT_SHA256"]
        manifest = fill[prefix + "PRODUCT_MANIFEST"]
        manifest_sha = fill[prefix + "PRODUCT_INVERSE_SHA256"]
        outputs = (("top" if engine else "", name, stamp),)
        if engine:
            outputs += (("engine", fill["ENGINE_NAME"], fill["ENGINE_SHA256"]),)
        registered = project.producer(f"derive-p{n}-product", fill[prefix + "PRODUCT_GENERATOR"], inputs,
                                      f"p{n}-prod", outputs, manifest, manifest_sha, recipe)
        return registered[name], stamp, registered

    p92, p92_sha, _ = old_product(92, (source("--source", fill["P90_PRODUCT"]), rs_input),
                                  "axi-banked-rs-span-v1")
    p93, p93_sha, _ = old_product(93, (("--source", p92, p92_sha), rs_input,
                                           source("--read-pair", fill["READ_PAIR"])),
                                  "axi-banked-rs-span-read-pair-v1")
    p94, p94_sha, p94_files = old_product(94, (("--source", p93, p93_sha), rs_input,
                                            source("--u64-source", fill["LEGACY_U64"]),
                                            source("--mounted-u64", fill["MOUNTED_U64"])),
                                         "axi-banked-rs-span-bulk-and-u64-v1", engine=True)
    p95, p95_sha, _ = old_product(95, (("--source", p94, p94_sha), rs_input,
                                      source("--fill-lease", fill["HOST_FILL_LEASE"]),
                                      source("--write-filter", fill["WRITE_FILTER"])),
                                  fill["PRODUCT_RECIPE"])

    def old_board(n, generator, inputs):
        return project.fixture(f"derive-p{n}-sv", generator, inputs, f"p{n}-board",
                               fill["FIXTURE_PROJECTIONS"][f"p{n}_sv"])

    sv90 = old_board(90, fill["P90_SV_GENERATOR"], (ROOT / fill["P83_BOARD"],))
    sv91 = old_board(91, fill["P91_SV_GENERATOR"], (ROOT / fill["P80_BOARD"],))
    sv92 = old_board(92, fill["P92_SV_GENERATOR"], (sv90, sv91))
    sv93 = old_board(93, fill["P93_SV_GENERATOR"], (sv92,))
    sv94 = old_board(94, fill["P94_SV_GENERATOR"], (sv93,))
    sv95 = old_board(95, fill["SV_GENERATOR"], (sv94,))
    filtered = project.producer(
        "derive-p102-filter", FILTER_GENERATOR, (source("--source", fill["WRITE_FILTER"]),),
        "p102-filter", (("", FILTER_NAME, FILTER_SHA256),), FILTER_MANIFEST, FILTER_MANIFEST_SHA256,
        "guarded-exchange-burst-write-filter-v1", pair_manifest=True,
    )[FILTER_NAME]
    product = project.producer(
        "derive-p102-product", PRODUCT_GENERATOR, (("--source", p95, p95_sha),),
        "p102-prod", (("", PRODUCT_NAME, PRODUCT_SHA256),), PRODUCT_MANIFEST, PRODUCT_MANIFEST_SHA256,
        "guarded-axi-rs-span-u64-host-burst-v1", pair_manifest=True,
    )[PRODUCT_NAME]
    board = project.fixture("derive-p102-board", SV_GENERATOR, (sv95,), "p102-board",
                            (SV_NAME, SV_SHA256, SV_STDOUT_SHA256))
    return span, p94_files[fill["ENGINE_NAME"]], filtered, product, board


def native_cmd(fill, span, engine, filtered, product, board, cpp, ref):
    hdl = (*(ROOT / role for role in fill["RTL_PREFIX"]), span, engine, ROOT / fill["MOUNTED_U64"],
           filtered, ROOT / OWNER, product, board)
    require(len(hdl) == len(set(hdl)) == 22 and all(TOOL_PATH.fullmatch(str(p)) for p in (*hdl, cpp, ref))
            and cpp.name == CPP_NAME and ref.name == RS_REF.name and ref.parent == cpp.parent,
            "invalid_explicit_hdl_or_driver", "measured HDL order or local driver include role")
    # Preserve the actual frontend order, including the HDL before --Mdir.
    shaped = (*fill["COMMON"], "--top-module", TOP, *hdl)
    lint = (*shaped, "--lint-only", "--Mdir", "lint.obj")
    translate = ("--cc", "--exe", "--output-split", "0", *shaped, "--Mdir", "obj", "-CFLAGS", "-std=c++17", cpp)
    return lint, translate, hdl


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
    require(len(generated_paths) == len(compiled_generated) == 5 and not (generated_paths.keys() & tools.keys()),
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


def dependency_roles(text, key, cpp, ref, obj, tool_paths, rs):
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
        elif key == "driver" and word == str(ref):
            role, path = "repository/" + ref.relative_to(ROOT).as_posix(), canonical(ref)
        elif word in runtime:
            role, path = runtime[word], canonical(tool_paths[runtime[word]])
        else:
            require(MODULE_UNIT.fullmatch(word), "unbound_compiler_input", word)
            role, path = "obj/" + word, canonical(obj / word)
        require(role not in names, "duplicate_compiler_input", role)
        names[role] = path
    rows = list(names)
    if key == "driver":
        require(rows == ["repository/" + cpp.relative_to(ROOT).as_posix(), "obj/V" + TOP + ".h",
                         *rs["DRIVER_HEADERS"], "repository/" + ref.relative_to(ROOT).as_posix()],
                "wrong_fixture_compiler_inputs", key)
    require(len(rows) == CPP_DEPENDENCY_COUNTS[key]
            and sha("\n".join(rows).encode() + b"\n") == NORMALIZED_CPP_DEPENDENCIES_SHA256[key],
            "compiled_dependencies_drift", key)
    return rows

def frontend_controls(check, text, fill):
    cmd = next(line for line in text.splitlines(keepends=True) if line.startswith("C "))
    opened = next(line for line in text.splitlines(keepends=True) if line.startswith("S "))
    row = shlex.split(opened)
    first, second = (p.name for p in fill["RTL_PREFIX"][:2])
    changed = {
        "wrong_top_module": cmd.replace(TOP, TOP + "_other", 1),
        "wrong_tracked_cpp": cmd.replace(CPP_NAME, "other.cpp", 1),
        "wrong_cpp_standard": cmd.replace("-std=c++17", "-std=c++20", 1),
        "wrong_generated_board": cmd.replace(SV_NAME, "other.sv", 1),
        "wrong_projected_scalar": cmd.replace(fill["ENGINE_NAME"], fill["LEGACY_U64"].name, 1),
        "wrong_filter": cmd.replace(FILTER_NAME, fill["WRITE_FILTER"].name, 1),
        "wrong_product": cmd.replace(PRODUCT_NAME, "other_product.sv", 1),
        "wrong_tracked_owner": cmd.replace(OWNER.name, fill["HOST_FILL_LEASE"].name, 1),
        "unexpected_include_root": cmd.replace(" -Wall ", " -Wall -I/other ", 1),
        "nonfatal_warnings": cmd.replace(" -Wall ", " -Wall -Wno-fatal ", 1),
        "disabled_assertions": cmd.replace(" --assert", "", 1),
        "wrong_immutable_rtl_order": cmd.replace(first, "phase_first.sv").replace(second, first).replace("phase_first.sv", second),
    }
    return parse_controls(check, {
        **{key: text.replace(cmd, altered, 1) for key, altered in changed.items()},
        "extra_command": text + cmd, "duplicated_open": text + opened,
        "missing_source_open": text.replace(opened, "", 1),
        "changed_source_size": text.replace(opened, opened.replace(row[1], str(int(row[1]) + 1), 1), 1),
    })


def strict_diagnostic_controls(check, fill):
    return parse_controls(check, {
        "verilator_warning": "%Warning-WIDTH: unlisted source diagnostic\n",
        "verilator_fatal": "%Fatal: unlisted fatal\n",
        "verilator_error": "%Error: unlisted error\n",
        "old_package_warning": f"%Warning-UNUSEDPARAM: {ROOT / fill['RTL_PREFIX'][0]}:8:1: changed payload\n",
        "host_warning": "fixture.cpp:1:3: warning: unlisted host diagnostic\n",
    })

def verify(args, out, receipt, phase):
    phase[0] = "pins"
    raw_pins = (DIRECT_BINARY_SHA256, DIRECT_VERFILES_SHA256, DIRECT_ARCHIVE_SHA256, SOURCE_LEDGER_SHA256,
                OPENED_LEDGER_SHA256, ANCESTOR_LEDGER_SHA256, SV_SHA256, SV_STDOUT_SHA256,
                FILTER_SHA256, FILTER_MANIFEST_SHA256, PRODUCT_SHA256, PRODUCT_MANIFEST_SHA256,
                *NEW_PINS.values(), *POLICY_PIN.values(), *DIRECT_BUILD_SHA256.values(),
                *DIRECT_DEPENDENCIES_SHA256.values(), *DIRECT_FRONTEND_SHA256.values(),
                *NORMALIZED_CPP_DEPENDENCIES_SHA256.values(), *NATIVE_STDOUT_SHA256.values())
    require(GIT_RE.fullmatch(DIRECT_SOURCE or "") and GIT_RE.fullmatch(DIRECT_TREE or "")
            and all(SHA256_RE.fullmatch(stamp or "") for stamp in raw_pins)
            and tuple(RESULTS) == tuple(NATIVE_STDOUT_SHA256) == MODE_ORDER
            and set(CPP_DEPENDENCY_COUNTS) == set(DIRECT_DEPENDENCIES_SHA256) == set(NORMALIZED_CPP_DEPENDENCIES_SHA256)
            == {"driver", "unity"} and isinstance(ACTUAL_OPENED_COUNT, int)
            and set(DIRECT_FRONTEND_SHA256) == {"lint", "translate"}
            and set(DIRECT_BUILD_SHA256) == {"serial_compile", "classes"},
            "unsealed_native_baseline", "expected observed source, model and all four individual process receipts")
    fill = pinned_policy(ROOT / FILL_POLICY, POLICY_PIN[FILL_POLICY.as_posix()])
    pins, source_paths, sources = source_inventory(fill)
    (verilator, make, cxx, git, python), tool_paths, tool_hashes = fill["configure_tools"](args)
    require(len(tool_hashes) == 17 and tool_hashes.keys() == tool_paths.keys(), "tool_scope_drift", TOP)
    receipt.update(
        source_sha256=sources, source_ledger_sha256=SOURCE_LEDGER_SHA256, tool_sha256=tool_hashes,
        ancestor_policy_sha256=POLICY_PIN, frozen_dependency_sha256=ANCESTOR_LEDGER_SHA256,
        rs_reference_input_sha256=NEW_PINS[RS_REF.as_posix()],
        assertion_flags=["-DASSERTIONS", "--assert"], verilator_version=fill["VERILATOR_VERSION"],
        inherited_warning_baseline={"count": 0, "nonfatal_transport": False, "steps": ["lint", "translate"]},
        storage={"free_floor_bytes": fill["FLOOR"], "required_initial_free_bytes": fill["START"],
                 "sampled_abort_bytes": fill["ABORT"], "artifact_cap_bytes": fill["CAP"],
                 "sample_interval_seconds": fill["POLL_SECONDS"]},
    )
    probe = Probe(out, fill, receipt, phase)
    head = clean_head(probe, git, "before")
    receipt["checkout_head"] = head
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) == fill["VERILATOR_VERSION"] + "\n",
            "wrong_tool_version", "requires measured Verilator build")
    project = Project(probe, python)
    span, engine, filtered, product, board = prepare(project, fill, pins)
    cpp, ref = (source_paths[key.as_posix()] for key in (CPP, RS_REF))
    generated = project.generated_ledger()
    require(len(project.generated) == 14 and len(generated) == 22,
            "generated_role_drift", "exact old production and SV-only history plus three burst projections")
    receipt["generated_source_sha256"] = generated
    lint, translate, hdl = native_cmd(fill, span, engine, filtered, product, board, cpp, ref)
    probe.step("lint", (verilator, *lint), timeout=LINT_SECONDS)
    probe.step("translate", (verilator, *translate), timeout=TRANSLATE_SECONDS)
    receipt["rejected_warning_controls"] = strict_diagnostic_controls(fill["no_diagnostics"], fill)

    phase[0] = "actual_frontend_inputs"
    obj = out / "obj"
    prefix = "V" + TOP
    model_paths = {role: canonical(obj / name) for role, name in (
        ("classes", prefix + "_classes.mk"), ("makefile", prefix + ".mk"), ("manifest", prefix + "__verFiles.dat"),
    )}
    require(re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", model_paths["classes"].read_bytes()) == [b"0"],
            "parallel_or_pch_build", "expected serial translation")
    model_hashes = stable_paths(model_paths)
    compiled_generated = {p.relative_to(out).as_posix(): p for p in (span, engine, filtered, product, board)}
    bind = lambda text: model_ledger(text, translate, pins, compiled_generated, generated, tool_paths, fill)
    manifest_text = model_paths["manifest"].read_bytes().decode("utf-8", errors="strict")
    loaded, loaded_hashes = bind(manifest_text)
    roleof = lambda path: path.relative_to(ROOT if path.is_relative_to(ROOT) else out).as_posix()
    receipt.update(
        verilator_input_sha256=loaded_hashes, opened_input_ledger_sha256=OPENED_LEDGER_SHA256,
        rejected_manifest_controls=frontend_controls(bind, manifest_text, fill),
        verilator_command_binding={"hdl_top": TOP, "cpp": roleof(cpp), "cpp_sha256": digest(cpp),
                                   "cpp_standard": "c++17", "cpp_local_include": roleof(ref),
                                   "cpp_local_include_sha256": digest(ref), "ordered_include_dirs": [],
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
        header = prefix + (".h" if role == "driver" else "__Syms.h")
        check = lambda raw: dependency_roles(raw, role, cpp, ref, obj, tool_paths, fill)
        dep_roles[role] = check(text)
        dep_controls[role] = parse_controls(check, {
            "unexpected_generated_header": text.replace(header, "foreign_generated.h", 1),
            "extra_native_dependency": text + "foreign_dependency.h\n",
            "unbound_runtime_header": text.replace("verilated.h", "foreign_runtime.h", 1),
            **({"unbound_rs_reference": text.replace(RS_REF.name, "foreign_rs_reference.hpp", 1)}
               if role == "driver" else {}),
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
        "scope": "Four separate modeled runs of the optional two-beat mounted AXI host fill "
                 "and protected loan on the same RS1 array. Success requires both distinct actual "
                 "physical WRITE credits and the separate original successful AXI B, then accepts "
                 "the held loan and checks exact release. A held older same-ID B does not pay this "
                 "owner. A real peer read and lower/upper readback use the same modeled backing. "
                 "Upper zero strobe keeps the actual local successful B but buys no WRITE credit; "
                 "an actual matched upper media error instead returns the original failed B. Both "
                 "keep only the paid lower prefix and never lend it. Wrong first format holds "
                 "the offered demand unaccepted while all four lane REF paths advance. No stock "
                 "tensor task, general burst length, coherent memory, rollback or physical HBM claim.",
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
    print(f"Mounted two-beat AXI fill on modeled RS1 {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
