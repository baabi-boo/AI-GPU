#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify a host-filled RS1 source loan into the RV64 guarded stock pair."""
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
DXA = Path("hw/rtl/dxa/v2")
TARGET = "dxa_v2_rv64_guarded_role_pair_rs_host_tile"
TOP = "tb_" + TARGET + "_top"
SV_NAME = TOP + ".sv"
CPP_NAME = "tb_" + TARGET + ".cpp"
RUNNER = DV / ("run_" + TARGET + ".py")
STOCK_POLICY = DV / "run_dxa_v2_rv64_guarded_role_pair_tile.py"
RS_POLICY = DV / "run_hbm3e_axi_banked_guarded_rs_span_u64_fill_top.py"
ANCESTORS = {
    STOCK_POLICY.as_posix(): "12cf6ffd27c513e120dd0baa682b12dd44969035f31f77a4eae0f3f342050db3",
    RS_POLICY.as_posix(): "aeae7743bb4fbc26e6eaf8e4b3d5f9bb2ba9648e829f8aa660ba8b5531537840",
}
ADAPTER = DXA / "VX_dxa_v2_guarded_host_loan_pair_bind.sv"
PRODUCT_GENERATOR = Path("hw/scripts/derive_dxa_v2_rv64_guarded_role_pair_rs_host_tile.py")
SV_GENERATOR = DV / "derive_p96_rs_host_tile_sv.py"
CPP_GENERATOR = DV / "derive_p96_rv64_guarded_role_pair_rs_host_tile_cpp.py"
NEW_PINS = {
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_host_loan_pair_bind.sv': 'ebb6d9c749ee7dd2e8e3791af440c5a569f5db0b452c06f2a8e66ee0e00e35cc',
    'hw/scripts/derive_dxa_v2_rv64_guarded_role_pair_rs_host_tile.py': 'eb06b774c284060aa32d8976dd6cf0a37cf88f1a333a75cb769e3cbb3fe274c4',
    'hw/dv/hbm_de/derive_p96_rs_host_tile_sv.py': 'aaf4b08f2dad6d2745a649193fe0eeb2a870135f464ef11b14d29f7d72c46b3f',
    'hw/dv/hbm_de/derive_p96_rv64_guarded_role_pair_rs_host_tile_cpp.py': 'c4394a17d66ef13a5ad4cc85738b7850b2cd786734f1324645594c50f136cb7b',
}
PRODUCT_NAME = "VX_" + TARGET + ".sv"
PRODUCT_MANIFEST_NAME = "stock-pair-rs-host-loan.json"
PRODUCT_RECIPE = "stock-pair-rs-host-loan-v1"
PRODUCT_SHA256 = '714f63a2451e90f344f727e0eec833b37ee3a67b0d9c439b15950c6ed5792730'
PRODUCT_MANIFEST_SHA256 = '52b43b9d48cfb86dbc4a8f48d22481b35c0f29750f10be48ff78e5a58cc8ac01'
FIXTURE_PINS = {
    "sv": (SV_NAME, 'ced49a5968df02b0780567ec0d61fd12a752b20267d6632fb35b900b36421826', '18e65b56d3d08d3c81379534e63b1ecf36ff45550e4e0c02f78f5e69a56d47ca'),
    "cpp": (CPP_NAME, 'f8b9a8d9ea31e8802e34e63112eb7fcdeb5a1d5cd223513e11e6825e27339125', '854c25c38fb28be96ada45c0cba37ec5bab62819d69355cde2df219ab992eb95'),
}
SOURCE_LEDGER_SHA256 = '917901a1447cb3ccc84e268913e90206042c31f53309eb4c8f0dc1252060e053'
OPENED_LEDGER_SHA256 = '3baf2ad8ab8ad6e76de73c129956fcb2880fc7b7126e9228e7ca5a1c458cfc63'
ACTUAL_OPENED_COUNT = 190
NORMALIZED_CPP_DEPENDENCIES_SHA256 = {
    'driver': 'be9f2be73178ba9618136d64f5394a4f06d726697b2068b467fe63c7601a91d4',
    'unity': 'd0c12f6f4c05b2c44286db39b543dd14ed208666347cc4aefe86690dc4ab752b',
}
CPP_DEPENDENCY_COUNTS = {
    'driver': 7,
    'unity': 99,
}
DIRECT_SOURCE = 'ea416c643ae714eb0de0ed7904e6a7a9db00378f'
DIRECT_TREE = 'a0927d4320fbcd373e7c57798fbc449f2083fc45'
DIRECT_BINARY_SHA256 = 'cb49f53ccf1124dff6bc8435173683681c2d03298e2db5b012964e6397ee8d67'
DIRECT_VERFILES_SHA256 = 'b01b0c80c6cfda412cc0885e56d6c69ddfae6907e010660ce148abe2ff619fc5'
DIRECT_DEPENDENCIES_SHA256 = {
    'driver': 'a27884339e77c0825fbf3e610905bf0a8666b8712fb50dc25858251a38f3c9cc',
    'unity': 'ca9a4262465016f9bd3e6fdd933ebb779efb828174b9dae0c7dbe6fba43d3598',
}
DIRECT_ARCHIVE_SHA256 = '0fdd0a9e22a3e9d10f8d835481ffc612f539276c56ac350cb6a523e5c56c9b8a'
DIRECT_FRONTEND_SHA256 = {
    'lint': '6b0c2f0ac844e7e25bb0d76aa3890088955d7d4e3e6e22580fdbac02aa41fed5',
    'translate': '37e883a2b5f90dc70bd144e89371aa700926b48b8b0cad562bbcf41e259ab3d6',
}

# These textual receipts are proof that the frozen stock generators ran;
# the generated files and exact warning-source bytes are checked separately.
STOCK_GENERATOR_CHECK_SHA256 = "940a7e9897aa1553c80979a6d60a0fb5160fbdef83178256eab58dc668147f0c"
STOCK_FIXTURE_STDOUT_SHA256 = "16a7881feb1c0e4dd3d25f470a0d21735582a48cddad7f843ad124f1be02a535"
STOCK_LEGACY_HBM = {"VX_hbm3e_guarded_top.sv", "VX_hbm3e_controller.sv"}
MODE_ORDER = ("mounted", "first_payload_media_error", "wrong_first")
MODE_ARGS = {mode: () if mode == "mounted" else ("--" + mode.replace("_", "-"),) for mode in MODE_ORDER}
MODE_LOG = {mode: "simulate-" + mode.replace("_", "-") for mode in MODE_ORDER}
MODE_PREFIX = {mode: "PASS " + TARGET + "_" + mode for mode in MODE_ORDER}
RESULTS = {
    'mounted': {
        'checks': 46875,
        'cycles': 1546,
        'fill_aw': 1,
        'fill_w': 1,
        'fill_b': 1,
        'fill_wr_hold': 9,
        'fill_b_hold': 8,
        'loans': 1,
        'loan_hold': 14,
        'pre_i_paid': 1,
        'pre_d_paid': 1,
        'pre_dcr_paid': 1,
        'prebind_hold': 10,
        'first_payload_hold': 75,
        'scalar_audit_r': 1,
        'peer_r': 1,
        'payload_reads': 5,
        'decoded_bytes': 48,
        'bank_commits': 12,
        'stock_waits': 2,
        'stock_txbar': 2,
        'stock_wakes': 2,
        'stock_loads': 2,
        'owner_drains': 2,
        'group_retires': 1,
        'release_takes': 1,
        'release_checks': 1,
        'phy_reads': 9,
        'phy_writes': 3,
        'phy_errors': 0,
        'native_returns': 12,
        'guard_admits': 12,
    },
    'first_payload_media_error': {
        'checks': 24602,
        'cycles': 826,
        'fill_aw': 1,
        'fill_w': 1,
        'fill_b': 1,
        'fill_wr_hold': 9,
        'fill_b_hold': 8,
        'loans': 1,
        'loan_hold': 0,
        'pre_i_paid': 0,
        'pre_d_paid': 0,
        'pre_dcr_paid': 0,
        'prebind_hold': 0,
        'first_payload_hold': 12,
        'scalar_audit_r': 0,
        'peer_r': 0,
        'payload_reads': 1,
        'decoded_bytes': 0,
        'bank_commits': 0,
        'stock_waits': 0,
        'stock_txbar': 0,
        'stock_wakes': 0,
        'stock_loads': 0,
        'owner_drains': 2,
        'group_retires': 0,
        'release_takes': 0,
        'release_checks': 0,
        'phy_reads': 3,
        'phy_writes': 3,
        'phy_errors': 1,
        'native_returns': 6,
        'guard_admits': 6,
    },
    'wrong_first': {
        'checks': 1530,
        'cycles': 64,
        'format_accepts': 1,
        'arms': 0,
        'loans': 0,
        'jobs': 0,
        'cold_early_w': 57,
        'phy_reads': 0,
        'phy_writes': 0,
        'ref0': 1,
        'ref1': 1,
        'ref2': 1,
        'ref3': 1,
    },
}
NATIVE_STDOUT_SHA256 = {
    'mounted': '01d3fbd58fb78e7e00d314838ac709db70864686aa5ffddb8fe7314cfe9e73b5',
    'first_payload_media_error': '2bc412f5add03160399afddecab9acbcd09f8830c4aeba77ad298d91bf36c672',
    'wrong_first': '1d0ea31a182bb12b9b33dc0f7041f225d83c76acffcf93dcd30c7b44d6134b26',
}
STEP_PLAN = (
    "git-root-before", "git-head-before", "git-status-before", "verilator-version",
    "configure-stock-config", "configure-stock-types", "check-stock-core-generator",
    "derive-stock-core", "derive-stock-fixture",
    "derive-p91-product", "derive-p92-product", "derive-p92-product-manifest",
    "derive-p93-product", "derive-p93-product-manifest",
    "derive-p94-product-top", "derive-p94-product-engine", "derive-p94-product-manifest",
    "derive-p95-product", "derive-p95-product-manifest",
    "derive-p96-product", "derive-p96-product-manifest",
    *(f"derive-p{phase}-{kind}" for phase in range(90, 97) for kind in ("sv", "cpp")),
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
    if mode == "wrong_first":
        valid = (
            len(row) == 13 and row["format_accepts"] == 1 and row["cold_early_w"] >= 4
            and not any(row[k] for k in ("arms", "loans", "jobs", "phy_reads", "phy_writes"))
            and all(row["ref" + str(lane)] == 1 for lane in range(4))
        )
    else:
        valid = (
            len(row) == 32 and row["fill_aw"] == row["fill_w"] == row["fill_b"] == row["loans"] == 1
            and row["fill_wr_hold"] >= 9 and row["fill_b_hold"] >= 8 and row["owner_drains"] == 2
            and row["native_returns"] == row["guard_admits"] == row["phy_reads"] + row["phy_writes"]
            and row["phy_writes"] == 3
        )
        if mode == "mounted":
            valid = (
                valid and row["loan_hold"] >= 10 and row["prebind_hold"] >= 10 and row["first_payload_hold"] >= 8
                and all(row[k] == 1 for k in ("pre_i_paid", "pre_d_paid", "pre_dcr_paid", "scalar_audit_r", "peer_r",
                                               "group_retires", "release_takes", "release_checks"))
                and (row["payload_reads"], row["decoded_bytes"], row["bank_commits"], row["phy_reads"]) == (5, 48, 12, 9)
                and all(row[k] == 2 for k in ("stock_waits", "stock_txbar", "stock_wakes", "stock_loads"))
                and row["phy_errors"] == 0
            )
        else:
            valid = (
                valid and row["first_payload_hold"] >= 12
                and (row["payload_reads"], row["phy_reads"], row["phy_errors"]) == (1, 3, 1)
                and not any(row[k] for k in ("decoded_bytes", "bank_commits", "stock_waits", "stock_txbar",
                                             "stock_wakes", "stock_loads", "group_retires", "release_takes",
                                             "release_checks", "scalar_audit_r", "peer_r", "prebind_hold"))
            )
    require(valid, "incomplete_native_evidence", f"{mode}: fill, physical, firmware or owner ledgers do not reconcile")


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
    if mode == "mounted":
        cases["missing_one_real_stock_wake"] = text.replace(" stock_wakes=2", " stock_wakes=1", 1)
        cases["missing_owned_loan_release"] = text.replace(" release_takes=1", " release_takes=0", 1)
    elif mode == "first_payload_media_error":
        cases["invented_failed_stock_wake"] = text.replace(" stock_wakes=0", " stock_wakes=1", 1)
        cases["invented_failed_loan_release"] = text.replace(" release_takes=0", " release_takes=1", 1)
    else:
        cases["closed_false_job"] = text.replace(" jobs=0", " jobs=1", 1)
    return parse_controls(lambda row: counters(mode, row), cases)


class Probe:
    """Record exclusive, ordered, unattended subprocess steps and sampled limits."""

    def __init__(self, out, rs, receipt, phase):
        self.out, self.rs, self.receipt, self.phase = out, rs, receipt, phase
        self.steps = receipt["steps"]
        require(len(STEP_PLAN) == len(set(STEP_PLAN)) == 44, "ambiguous_step_plan", "expected unique step names")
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

    def producer(self, label, generator, inputs, output_role, outputs, manifest_name, manifest_sha, recipe):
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
        expect = {"format_version": 1, "inverse_verified": True, "recipe": recipe,
                  "sources": {path.name: stamp for _, path, stamp in inputs}}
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



def source_inventory(stock, rs):
    stock_frozen, stock_added = stock["FROZEN_PINS"], stock["NEW_PINS"]
    rs_frozen, rs_added = rs["FROZEN_PINS"], rs["NEW_PINS"]
    stock_pins, rs_pins = stock_frozen | stock_added, rs_frozen | rs_added
    require(len(stock_frozen) == 173 and len(stock_added) == 2 and len(stock_pins) == 175
            and len(rs_frozen) == 38 and len(rs_added) == 5 and len(rs_pins) == 43,
            "ancestor_source_shape_drift", "unexpected stock or RS proof roles")
    require(ledger(stock_frozen) == stock["FROZEN_SHA256"] and ledger(rs_frozen) == rs["FROZEN_SHA256"]
            and ledger(rs_pins) == rs["SOURCE_LEDGER_SHA256"], "ancestor_seal_drift", "unexpected policy seal")
    overlap = stock_pins.keys() & rs_pins.keys()
    require({Path(role).name for role in overlap}
            == {"VX_hbm3e_beat_guard.sv", "VX_hbm3e_scheduler.sv", "VX_hbm3e_secded.sv"}
            and all(stock_pins[k] == rs_pins[k] for k in overlap),
            "conflicting_ancestor_sources", "overlapping P66 and P95 bytes must agree")
    excluded = {stock["CORE_SOURCE"].as_posix(), (DV / "tb_dxa_v2_rv64_guarded_role_pair_service_top.sv").as_posix()}
    stock_context = {key: stamp for key, stamp in stock_pins.items()
                     if Path(key).suffix in (".sv", ".vh") and key not in excluded}
    require(len(stock_context) == 166 and ledger(stock_context) == stock["RTL_SHA256"]
            and all(stock_frozen.get(row["path"]) == row["source_sha256"] for row in stock["STOCK_RECORDS"]),
            "stock_metadata_drift", "stock contextual HDL or warning-source pins changed")
    merged = stock_pins | rs_pins
    require(len(merged) == 215 and len(NEW_PINS) == 4
            and not (merged.keys() & ANCESTORS.keys() or merged.keys() & NEW_PINS.keys()
                     or ANCESTORS.keys() & NEW_PINS.keys()), "source_role_alias", "overlapping metadata roles")
    pins = merged | ANCESTORS | NEW_PINS
    require(len(pins) == 221 and ledger(pins) == SOURCE_LEDGER_SHA256 and RUNNER.as_posix() not in pins,
            "source_ledger_drift", "P96 exact tracked dependency ledger differs")
    bound_paths = {role: canonical(ROOT / role) for role in (*pins, RUNNER.as_posix())}
    observed = stable_paths(bound_paths)
    require(len(observed) == 222 and {role: observed[role] for role in pins} == pins,
            "source_bytes_changed", "at least one pinned checkout input changed")
    return pins, bound_paths, observed


def prepare_stock(project, stock):
    out, probe, python = project.out, project.probe, project.python
    config_scope = out / "configured"
    (config_scope / "hw").mkdir(parents=True)
    gen = ROOT / "ci/gen_config.py"
    common = ("--xlen", "64", "--format", "verilog")
    empty_sha = sha(b"")
    for role, old, patch in (
        ("config", "VX_config", ()), ("types", "VX_types", ("--resolved",)),
    ):
        probe.step("configure-stock-" + role,
                   (python, "-B", gen, "--config", ROOT / (old + ".toml"), *common,
                    *patch, "--output", config_scope / "hw" / (old + ".vh")),
                   cwd=config_scope, timeout=30, exact_stdout=empty_sha)
    headers = project.remember(config_scope / "hw", stock["CONFIGURED_HEADER_SHA256"])
    probe.step("check-stock-core-generator", (python, "-B", ROOT / stock["GENERATOR_TEST"],
               "--generator", ROOT / stock["DERIVER"], "--source", ROOT / stock["CORE_SOURCE"], "--scratch", out),
               timeout=30, exact_stdout=STOCK_GENERATOR_CHECK_SHA256)
    veneer, fixture = out / "production-veneer", out / "pair-tile-dv"
    manifest_name = "guarded-role-core.json"
    probe.step("derive-stock-core", (python, "-B", ROOT / stock["DERIVER"], "--source",
               ROOT / stock["CORE_SOURCE"], "--out-dir", veneer),
               timeout=30, exact_stdout=stock["DERIVED_MANIFEST_SHA"])
    core = project.remember(veneer, {stock["DERIVED_NAME"]: stock["DERIVED_SHA"],
                                    manifest_name: stock["DERIVED_MANIFEST_SHA"]})[stock["DERIVED_NAME"]]
    probe.step("derive-stock-fixture", (python, "-B", ROOT / stock["DV_GENERATOR"], ROOT, fixture),
               timeout=30, exact_stdout=STOCK_FIXTURE_STDOUT_SHA256)
    board = project.remember(fixture, stock["FIXTURE_SHA256"])
    return config_scope, headers, core, board


def prepare_products(project, pin, stock, rs, core):
    source = lambda flag, role: (flag, ROOT / role, pin[role.as_posix()])

    span_role = "p91-prod"
    span_dir = project.out / span_role
    span_name, span_sha = rs["P91_PRODUCT_NAME"], rs["P91_PRODUCT_SHA256"]
    span_manifest, span_manifest_sha = rs["P91_PRODUCT_MANIFEST"], rs["P91_PRODUCT_INVERSE_SHA256"]
    span_in = (source("--source", rs["P80_PRODUCT"]), source("--rs-patrol", rs["RS_PATROL"]),
               source("--rs-codeword", rs["RS_CODEWORD"]), source("--scrub-patrol", rs["SCRUB_PATROL"]))
    argv = (project.python, "-B", ROOT / rs["P91_PRODUCT_GENERATOR"], *(x for f,p,_ in span_in for x in (f,p)),
            "--out-dir", span_dir)
    text = project.probe.step("derive-p91-product", argv, exact_stdout=span_manifest_sha)
    out = project.remember(span_dir, {span_name: span_sha, span_manifest: span_manifest_sha})
    expected = {"artifact": {"filename": span_name, "sha256": span_sha}, "format_version": 1,
                "inverse_verified": True, "recipe": "banked-rs-span-v1",
                "sources": {path.name: stamp for _,path,stamp in span_in}}
    require(json.loads(text) == expected and out[span_manifest].read_bytes() == text.encode(),
            "span_product_inverse_drift", span_role)
    span = out[span_name]
    span_input = ("--rs-span", span, span_sha)

    p92_name, p92_sha = rs["P92_PRODUCT_NAME"], rs["P92_PRODUCT_SHA256"]
    p92 = project.producer(
        "derive-p92-product", rs["P92_PRODUCT_GENERATOR"],
        (source("--source", rs["P90_PRODUCT"]), span_input), "p92-prod", (("", p92_name, p92_sha),),
        rs["P92_PRODUCT_MANIFEST"], rs["P92_PRODUCT_INVERSE_SHA256"], "axi-banked-rs-span-v1",
    )[p92_name]
    p93_name, p93_sha = rs["P93_PRODUCT_NAME"], rs["P93_PRODUCT_SHA256"]
    p93 = project.producer(
        "derive-p93-product", rs["P93_PRODUCT_GENERATOR"],
        (("--source", p92, p92_sha), span_input, source("--read-pair", rs["READ_PAIR"])),
        "p93-prod", (("", p93_name, p93_sha),),
        rs["P93_PRODUCT_MANIFEST"], rs["P93_PRODUCT_INVERSE_SHA256"], "axi-banked-rs-span-read-pair-v1",
    )[p93_name]
    p94_name, p94_sha = rs["P94_PRODUCT_NAME"], rs["P94_PRODUCT_SHA256"]
    p94_artifacts = project.producer(
        "derive-p94-product", rs["P94_PRODUCT_GENERATOR"],
        (("--source", p93, p93_sha), span_input, source("--u64-source", rs["LEGACY_U64"]),
         source("--mounted-u64", rs["MOUNTED_U64"])),
        "p94-prod", (("top", p94_name, p94_sha), ("engine", rs["ENGINE_NAME"], rs["ENGINE_SHA256"])),
        rs["P94_PRODUCT_MANIFEST"], rs["P94_PRODUCT_INVERSE_SHA256"], "axi-banked-rs-span-bulk-and-u64-v1",
    )
    p95_name, p95_sha = rs["PRODUCT_NAME"], rs["PRODUCT_SHA256"]
    p95 = project.producer(
        "derive-p95-product", rs["PRODUCT_GENERATOR"],
        (("--source", p94_artifacts[p94_name], p94_sha), span_input,
         source("--fill-lease", rs["HOST_FILL_LEASE"]), source("--write-filter", rs["WRITE_FILTER"])),
        "p95-prod", (("", p95_name, p95_sha),),
        rs["PRODUCT_MANIFEST"], rs["PRODUCT_INVERSE_SHA256"], rs["PRODUCT_RECIPE"],
    )[p95_name]
    p96 = project.producer(
        "derive-p96-product", PRODUCT_GENERATOR,
        (("--source", p95, p95_sha), span_input, source("--tile", stock["SERVICE"]),
         ("--stock-core", core, stock["DERIVED_SHA"]), source("--loan-bind", ADAPTER)),
        "generated-prod", (("", PRODUCT_NAME, PRODUCT_SHA256),),
        PRODUCT_MANIFEST_NAME, PRODUCT_MANIFEST_SHA256, PRODUCT_RECIPE,
    )[PRODUCT_NAME]
    return span, p94_artifacts[rs["ENGINE_NAME"]], p96


def prepare_fixtures(project, rs, stock, stock_fixtures):
    def derive(n, kind, generator, inputs):
        label = f"derive-p{n}-{kind}"
        output_role = f"generated-{kind}" if n == 96 else f"p{n}-" + ("board" if kind == "sv" else "cpp")
        pins = FIXTURE_PINS[kind] if n == 96 else rs["FIXTURE_PROJECTIONS"][f"p{n}_{kind}"]
        return project.fixture(label, generator, inputs, output_role, pins)

    p90_sv = derive(90, "sv", rs["P90_SV_GENERATOR"], (ROOT / rs["P83_BOARD"],))
    p90_cpp = derive(90, "cpp", rs["P90_CPP_GENERATOR"], (ROOT / rs["P83_DRIVER"], ROOT / rs["P82_DRIVER"]))
    p91_sv = derive(91, "sv", rs["P91_SV_GENERATOR"], (ROOT / rs["P80_BOARD"],))
    p91_cpp = derive(91, "cpp", rs["P91_CPP_GENERATOR"], (ROOT / rs["P80_DRIVER"], ROOT / rs["P82_DRIVER"]))
    p92_sv = derive(92, "sv", rs["P92_SV_GENERATOR"], (p90_sv, p91_sv))
    p92_cpp = derive(92, "cpp", rs["P92_CPP_GENERATOR"], (p90_cpp, p91_cpp))
    p93_sv = derive(93, "sv", rs["P93_SV_GENERATOR"], (p92_sv,))
    p93_cpp = derive(93, "cpp", rs["P93_CPP_GENERATOR"], (p92_cpp,))
    p94_sv = derive(94, "sv", rs["P94_SV_GENERATOR"], (p93_sv,))
    p94_cpp = derive(94, "cpp", rs["P94_CPP_GENERATOR"], (p93_cpp,))
    p95_sv = derive(95, "sv", rs["SV_GENERATOR"], (p94_sv,))
    p95_cpp = derive(95, "cpp", rs["CPP_GENERATOR"], (p94_cpp,))
    return (derive(96, "sv", SV_GENERATOR, (p95_sv, stock_fixtures[stock["TOP_NAME"]])),
            derive(96, "cpp", CPP_GENERATOR, (stock_fixtures[stock["CPP_NAME"]], p95_cpp)))


def command_inputs(stock, rs, config, core, span, engine, product, board, cpp):
    bases = (role for role in stock["PARTS"] if role.name not in STOCK_LEGACY_HBM)
    # Two old private P66 controller modules belong to source provenance,
    # but this mounted domain uses the actual striped RS controller instead.
    memory = (*rs["RTL_PREFIX"], rs["MOUNTED_U64"], rs["WRITE_FILTER"], rs["HOST_FILL_LEASE"])
    repository = tuple(dict.fromkeys((*bases, *memory)))
    hdl = (*(ROOT / role for role in repository), core, span, engine, ROOT / ADAPTER, product, board)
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
            role = "generated-cpp/" + cpp.name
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
        require(rows == ["generated-cpp/" + cpp.name, "obj/V" + TOP + ".h", *rs["DRIVER_HEADERS"]],
                "wrong_fixture_compiler_inputs", key)
    require(len(rows) == CPP_DEPENDENCY_COUNTS[key]
            and sha("\n".join(rows).encode() + b"\n") == NORMALIZED_CPP_DEPENDENCIES_SHA256[key],
            "compiled_dependencies_drift", key)
    return rows



def frontend_controls(check, text):
    lines = text.splitlines(keepends=True)
    cmd = next(l for l in lines if l.startswith("C "))
    opened = next(l for l in lines if l.startswith("S "))
    row = shlex.split(opened)
    first, second = "VX_gpu_pkg.sv", "VX_dxa_pkg.sv"
    cases = {
        "wrong_top_module": cmd.replace(TOP, TOP + "_unbound", 1),
        "wrong_authorized_driver": cmd.replace(CPP_NAME, "other.cpp", 1),
        "wrong_generated_board": cmd.replace(SV_NAME, "other_board.sv", 1),
        "wrong_loan_adapter": cmd.replace(ADAPTER.name, "other_bind.sv", 1),
        "wrong_guarded_product": cmd.replace(PRODUCT_NAME, "other_product.sv", 1),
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
                     OPENED_LEDGER_SHA256, PRODUCT_SHA256, PRODUCT_MANIFEST_SHA256, *NEW_PINS.values(),
                     *(x for y in FIXTURE_PINS.values() for x in y[1:]), *DIRECT_DEPENDENCIES_SHA256.values(),
                     *NORMALIZED_CPP_DEPENDENCIES_SHA256.values(), *NATIVE_STDOUT_SHA256.values(),
                     *DIRECT_FRONTEND_SHA256.values())
    require(GIT_RE.fullmatch(DIRECT_SOURCE or "") and GIT_RE.fullmatch(DIRECT_TREE or "")
            and all(SHA256_RE.fullmatch(stamp or "") for stamp in direct_hashes)
            and tuple(RESULTS) == tuple(NATIVE_STDOUT_SHA256) == MODE_ORDER
            and set(CPP_DEPENDENCY_COUNTS) == set(DIRECT_DEPENDENCIES_SHA256) == set(NORMALIZED_CPP_DEPENDENCIES_SHA256)
            == {"driver", "unity"} and isinstance(ACTUAL_OPENED_COUNT, int),
            "unsealed_native_baseline", "expected exact measured source, model and independent mode evidence")
    stock = pinned_policy(ROOT / STOCK_POLICY, ANCESTORS[STOCK_POLICY.as_posix()])
    rs = pinned_policy(ROOT / RS_POLICY, ANCESTORS[RS_POLICY.as_posix()])
    pins, source_paths, sources = source_inventory(stock, rs)
    (verilator, make, cxx, git, python), tool_paths, tool_hashes = rs["configure_tools"](args)
    receipt.update(
        source_sha256=sources, source_ledger_sha256=SOURCE_LEDGER_SHA256, tool_sha256=tool_hashes,
        ancestor_policy_sha256=ANCESTORS,
        frozen_stock_dependency_sha256=stock["FROZEN_SHA256"], frozen_stock_candidate_hdl_sha256=stock["RTL_SHA256"],
        frozen_rs_dependency_sha256=rs["SOURCE_LEDGER_SHA256"],
        inherited_warning_baseline={"count": len(stock["STOCK_RECORDS"]), "records": stock["STOCK_RECORDS"],
                                    "steps": ["lint", "translate"]},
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
    project = Project(probe, python)
    configure, headers, core, fixture = prepare_stock(project, stock)
    span, engine, product = prepare_products(project, pins, stock, rs, core)
    board, cpp = prepare_fixtures(project, rs, stock, fixture)
    generated = project.generated_ledger()
    require(len(project.generated) == 23 and len(generated) == 33,
            "generated_role_drift", "unexpected production, fixture or stock configuration outputs")
    receipt["generated_source_sha256"] = generated
    receipt["generated_fixture_sha256"] = {role: generated[role] for role in
                                           ("generated-sv/" + SV_NAME, "generated-cpp/" + CPP_NAME)}
    receipt["configured_header_sha256"] = stock["CONFIGURED_HEADER_SHA256"]
    (lint, translate), hdl, includes = command_inputs(stock, rs, configure, core, span, engine, product, board, cpp)
    check_stock = stock["check_stock_diagnostics"]
    result_lint = probe.step("lint", (verilator, *lint), timeout=90, stock_policy=check_stock)
    result_translate = probe.step("translate", (verilator, *translate), timeout=100, stock_policy=check_stock)
    receipt["rejected_warning_controls"] = {
        role: stock["reject_stock_controls"](check_stock, text)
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
        rejected_manifest_controls=frontend_controls(bind, manifest_text),
        verilator_command_binding={"hdl_top": TOP, "cpp": roleof(cpp), "cpp_sha256": digest(cpp),
                                   "ordered_hdl": [roleof(path) for path in hdl],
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
        "scope": "Three resets of one opt-in guarded RS1 host-fill/RV64 pair composition. Mounted: a clean "
                 "physical source WRITE and its original B precede one retained loan. Existing owned stock "
                 "I/D/DCR work retires before stock admission. A real peer READ and scalar audit overlap the "
                 "held first payload READ, then 48 decoded bytes and 12 local bank commits feed two real "
                 "stock WAIT/TXBAR/wake/load paths. The original group result can hold ownership; only its "
                 "actual successful retire permits matching loan release. First-payload mode takes one real "
                 "physical READ media error; both actual firmware owners drain without WAIT, wake or local "
                 "load, and the stock group/source remain quarantined without release. Wrong first format "
                 "blocks host and stock offers, with all four REF lanes live. No physical HBM, global "
                 "coherence, default routing or reset recovery claim.",
        "mode_order": list(MODE_ORDER), "modes": {}, "steps": {},
        "bound_direct_source": DIRECT_SOURCE, "bound_direct_tree": DIRECT_TREE,
        "bound_direct_model_sha256": DIRECT_BINARY_SHA256, "bound_direct_verfiles_sha256": DIRECT_VERFILES_SHA256,
        "bound_direct_cpp_dependency_sha256": DIRECT_DEPENDENCIES_SHA256.get("driver"),
        "bound_direct_model_dependency_sha256": DIRECT_DEPENDENCIES_SHA256.get("unity"),
        "bound_direct_archive_sha256": DIRECT_ARCHIVE_SHA256,
        "bound_direct_frontend_sha256": DIRECT_FRONTEND_SHA256,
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
    print(f"Stock RV64 pair on host-filled guarded RS1 {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
