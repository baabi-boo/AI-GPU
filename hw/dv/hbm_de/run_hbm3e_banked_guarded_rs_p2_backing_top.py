#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify the optional packed P2 slice backing on four modeled RS1 lanes."""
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
HBM = Path("hw/rtl/hbm3e")
TARGET = "hbm3e_banked_guarded_rs_p2_backing"
TOP = "tb_" + TARGET + "_top"
SV_NAME = TOP + ".sv"
CPP_NAME = TOP + ".cpp"
CPP = DV / CPP_NAME
RUNNER = DV / ("run_" + TARGET + "_top.py")
SPAN_POLICY = DV / "run_hbm3e_banked_guarded_rs_span_service.py"
TOOL_POLICY = DV / "run_hbm3e_axi_banked_guarded_rs_span_u64_top.py"
ANCESTORS = {
    SPAN_POLICY.as_posix(): "7fba9731d3b351133c268258972c62a8f7ba99fe45d0121ce1370135a9bb3660",
    TOOL_POLICY.as_posix(): "65b8b8dd81bbf5841dfde33674fd1b5b1f241b1ee5e6b868c637233fdffc6a89",
}
PACKAGES = tuple(Path(name) for name in (
    "hw/rtl/noc/VX_noc_pkg.sv",
    "hw/rtl/coherence/VX_l2_moesi_pkg.sv",
    "hw/rtl/ucie/VX_ucie_pkg.sv",
    "hw/rtl/ucie/VX_p2_coh_bridge_pkg.sv",
))
PACKAGE_PINS = dict(zip((p.as_posix() for p in PACKAGES), (
    "cff63bc554d2a11e93242e5d069880909dc67b23d8aa827bfe74a07df4150085",
    "0f3b1e303e053d614233aa0e58970f72ab4bad884d9b6f30794f868b31c5eeae",
    "5c32dcf08ec081547bb45e7f9c5d483928650f6498dde9d9413b8d94885458e9",
    "b5a51615856191ef68f54ca70f7e44f1dd46f94378e639d6cf8c6c4851d607a8",
)))
ORIGINAL_ENDPOINT = HBM / "VX_hbm3e_rs_slice_backing_port.sv"
ORIGINAL_ENDPOINT_SHA256 = "d80d67a91c51ea6b37a0cabafac4c11206fd0069c60da753991ad530af3a99c8"
ANCESTOR_LEDGER_SHA256 = "a66913b077e0ae44686add47161e87066a35f71e8a8804c377647a680d30b691"
PRODUCT = HBM / ("VX_" + TARGET + "_top.sv")
ENDPOINT_GENERATOR = Path("hw/scripts/derive_hbm3e_rs_slice_backing_port_addr26.py")
SV_GENERATOR = DV / "derive_p97_banked_guarded_rs_p2_backing_sv.py"
NEW_PINS = {
    'hw/scripts/derive_hbm3e_rs_slice_backing_port_addr26.py': '90e8eb35a7aba4cdb6b3ca2fbed24e795d35eee3eb22169b5e2ac4419f5b1ad1',
    'hw/dv/hbm_de/derive_p97_banked_guarded_rs_p2_backing_sv.py': 'e625749d321105c0e040e84c42ee712f55bd33d45b4707b217effb797f2a0255',
    'hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_p2_backing_top.sv': '6357c7f088355d0bd16b815e16f34bf4bb87b40413e37b48dd6116364ea604e7',
    'hw/dv/hbm_de/tb_hbm3e_banked_guarded_rs_p2_backing_top.cpp': '9ef9c46ca613fbf56f43bad0ff1ac775065f91f8ac0f6d7b93b309ce8bf8be37',
}
ENDPOINT_NAME = "VX_hbm3e_rs_slice_backing_port_addr26.sv"
ENDPOINT_MANIFEST = "rs-slice-backing-addr26.json"
ENDPOINT_SHA256 = "ac8cfdb64d7b24b1e947be437ef3601fb4207e8079ecd50edcbc34b1198edeee"
ENDPOINT_INVERSE_SHA256 = "ccb5b892bb46b14c0e0faeea3a7f92c6fd9c26afba9955550a8260d1a3bc7d0b"
SV_SHA256 = 'ef80d5a0023ddee710e50f949ce08062f9d5b0dd59142105cad8180e56dc777e'
SV_STDOUT_SHA256 = 'bc378714385d592abb3eafd745def9741b531ec7678cc9bb61b427506d0430a8'
SOURCE_LEDGER_SHA256 = '48b71d4f2003bd9c452029cf567ebfbf0cefe8edeab9f1e7006e9d6d1b677f2a'
OPENED_LEDGER_SHA256 = '0452055ec50eeeddf849157f11c1a02516a5707e88d075fac1cf3eaf25115000'
ACTUAL_OPENED_COUNT = 22
NORMALIZED_CPP_DEPENDENCIES_SHA256 = {
    'driver': '824470bc169e907bf03238e7242f798f223b3874f2568e9a703dfb0d9c77a1c2',
    'unity': '21b1d55720c7300bbbec51745cad116a97932dd086d2376c66dd8451989ea00a',
}
CPP_DEPENDENCY_COUNTS = {
    'driver': 7,
    'unity': 24,
}
DIRECT_SOURCE = '10e44a2788b6994e2f29e212826298ec52f3f591'
DIRECT_TREE = '031af29759b3137193fc1bc8308c28d010282ba1'
DIRECT_BINARY_SHA256 = '3317b95cfb275e15c67045cc3432b08ea44b35e67cb2639c1c6428cb0c8d4a62'
DIRECT_VERFILES_SHA256 = '6802c7bcdb136d6c28555bed44d7fe819c4df942d25975d3510b5151c87b0542'
DIRECT_DEPENDENCIES_SHA256 = {
    'driver': '59ec859b4b8185a451e99e6c93be78bd8f6de929f77e6c96603f7141c7c5a871',
    'unity': '41fdc22938fdea73d229372d74e9194509391d6a5896fb853987088b1b129031',
}
DIRECT_ARCHIVE_SHA256 = 'fa508d5a413545915368b6db233f318d14949fa9ff4a96f6cc2cbfabfc6bf51e'
DIRECT_FRONTEND_SHA256 = {
    'lint': 'b8b96e3bc706692bd15aff39c41d1ae72cee1f51a588fba6daba8631c47fcb22',
    'translate': 'f30734ae1cd80d8eadc3d97a00a654027bc525245d4b5427d5e6609c7ae5c6ed',
}

MODE_ORDER = ("mounted", "wrong_first")
MODE_ARGS = {mode: () if mode == "mounted" else ("--" + mode.replace("_", "-"),) for mode in MODE_ORDER}
MODE_LOG = {mode: "simulate-" + mode.replace("_", "-") for mode in MODE_ORDER}
MODE_PREFIX = {mode: "PASS " + TARGET + "_" + mode for mode in MODE_ORDER}
RESULTS = {
    'mounted': {
        'checks': 11426,
        'cycles': 701,
        'slice0_takes': 4,
        'slice1_takes': 8,
        'slice0_receipts': 4,
        'slice1_receipts': 8,
        'equal_id_takes': 1,
        'old_repair_block': 84,
        'younger_hold': 9,
        'queued_noop_block': 9,
        'peer_paid_old_owed': 1,
        'merged_write_hold': 9,
        'fg_guards': 7,
        'fg_returns': 7,
        'lane_admits': 8,
        'logical_noops': 1,
        'local_rejects': 5,
        'span_takes': 1,
        'child_launches': 1,
        'child_receipts': 1,
        'scrub_returns': 1,
        'span_receipts': 1,
        'span_hold': 446,
        'phy_reads': 7,
        'phy_writes': 2,
        'phy_acks': 9,
        'phy_errors': 1,
        'native_returns': 9,
        'native_errors': 2,
        'upper_readbacks': 1,
        'lower_readbacks': 1,
    },
    'wrong_first': {
        'checks': 1254,
        'cycles': 64,
        'format_takes': 1,
        'format_fault': 1,
        'held_records': 57,
        'held_bad_span': 57,
        'slice_takes': 0,
        'slice_receipts': 0,
        'span_takes': 0,
        'span_receipts': 0,
        'lane_admits': 0,
        'phy_reads': 0,
        'phy_writes': 0,
        'native_returns': 0,
        'ref0': 1,
        'ref1': 1,
        'ref2': 1,
        'ref3': 1,
    },
}
NATIVE_STDOUT_SHA256 = {
    'mounted': '257b3d26e916f90524a9e8445f2366fb7e0647c5343357dcbb8fb1eca41c9f06',
    'wrong_first': '7f507c3195bc0fa29847ba5ec94b880b208a53fc20b9748ad2d641734f0036a1',
}
STEP_PLAN = (
    "git-root-before", "git-head-before", "git-status-before", "verilator-version",
    "derive-p91-span", "derive-p58-addr26", "derive-p58-addr26-manifest",
    "derive-p91-board", "derive-p97-board", "lint", "translate", "compile",
    *(MODE_LOG[mode] for mode in MODE_ORDER), "git-root-after", "git-head-after", "git-status-after",
)
SHORT = 60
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
    if mode == "mounted":
        valid = (
            len(row) == 31 and row["slice0_takes"] == row["slice0_receipts"] == 4
            and row["slice1_takes"] == row["slice1_receipts"] == 8
            and row["slice0_takes"] + row["slice1_takes"] == row["fg_guards"] + row["local_rejects"] == 12
            and row["fg_guards"] == row["fg_returns"] == 7 and row["local_rejects"] == 5
            and row["lane_admits"] == row["fg_guards"] + row["scrub_returns"] == 8
            and all(row[x] == 1 for x in ("equal_id_takes", "peer_paid_old_owed", "logical_noops", "span_takes",
                                           "child_launches", "child_receipts", "scrub_returns", "span_receipts",
                                           "phy_errors", "upper_readbacks", "lower_readbacks"))
            and row["old_repair_block"] >= 8 and row["span_hold"] >= 20
            and min(row["younger_hold"], row["queued_noop_block"], row["merged_write_hold"]) >= 9
            and (row["phy_reads"], row["phy_writes"], row["native_errors"]) == (7, 2, 2)
            and row["phy_acks"] == row["native_returns"] == row["phy_reads"] + row["phy_writes"] == 9
        )
    else:
        valid = (
            len(row) == 18 and row["format_takes"] == row["format_fault"] == 1
            and row["held_records"] >= 8 and row["held_records"] == row["held_bad_span"]
            and not any(row[key] for key in ("slice_takes", "slice_receipts", "span_takes", "span_receipts",
                                             "lane_admits", "phy_reads", "phy_writes", "native_returns"))
            and all(row["ref" + str(lane)] == 1 for lane in range(4))
        )
    require(valid, "incomplete_native_evidence", f"{mode}: slice, native debt or span ledgers do not reconcile")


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
        cases["equal_id_window_independence_missing"] = text.replace(" equal_id_takes=1", " equal_id_takes=0", 1)
        cases["no_logical_guard_noop"] = text.replace(" logical_noops=1", " logical_noops=0", 1)
    else:
        cases["closed_false_span_receipt"] = text.replace(" span_receipts=0", " span_receipts=1", 1)
    return parse_controls(lambda row: counters(mode, row), cases)


class Probe:
    """Record exclusive, ordered, unattended subprocess steps and sampled limits."""

    def __init__(self, out, rs, receipt, phase):
        self.out, self.rs, self.receipt, self.phase = out, rs, receipt, phase
        self.steps = receipt["steps"]
        require(len(STEP_PLAN) == len(set(STEP_PLAN)) == 17, "ambiguous_step_plan", "expected unique step names")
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

    def manifest_pair(self, label, generator, source, output_role, basename, output_sha, manifest_name, manifest_sha):
        directory = self.out / output_role
        argv = (self.python, "-B", ROOT / generator, "--source", ROOT / source)
        result = self.probe.step(label, argv, exact_stdout=output_sha)
        inverse = self.probe.step(label + "-manifest", (*argv, "--manifest"), exact_stdout=manifest_sha)
        expect = {"format_version": 1, "inverse_verified": True, "recipe": "rs-slice-backing-addr26-v1",
                  "sources": {source.name: ORIGINAL_ENDPOINT_SHA256},
                  "artifact": {"filename": basename, "sha256": output_sha}}
        require(json.loads(inverse) == expect, "endpoint_inverse_drift", label)
        directory.mkdir()
        for name, text in ((basename, result), (manifest_name, inverse)):
            with (directory / name).open("xb") as out:
                out.write(text.encode("utf-8"))
        return self.remember(directory, {basename: output_sha, manifest_name: manifest_sha})[basename]


def source_inventory(span):
    ancestors = span["FROZEN_PINS"] | span["NEW_PINS"]
    require(len(ancestors) == 18 and ledger(ancestors) == span["SOURCE_LEDGER_SHA256"],
            "source_policy_drift", "unexpected P91 metadata inventory")
    # The original P91 SV board is a real projector input; the new driver is
    # tracked C++, so none of P91's derived-driver ancestry is needed here.
    obsolete_drivers = {span[key].as_posix() for key in ("P80_DRIVER", "P82_DRIVER", "CPP_GENERATOR")}
    pins = ({key: value for key, value in ancestors.items() if key not in obsolete_drivers}
            | PACKAGE_PINS | ANCESTORS | {ORIGINAL_ENDPOINT.as_posix(): ORIGINAL_ENDPOINT_SHA256})
    require(len(pins) == 22 and ledger(pins) == ANCESTOR_LEDGER_SHA256, "source_scope_drift", "P97 ancestor closure")
    require(not (pins.keys() & NEW_PINS.keys()) and set(NEW_PINS) ==
            {p.as_posix() for p in (ENDPOINT_GENERATOR, SV_GENERATOR, PRODUCT, CPP)}, "new_scope_drift", "P97 tracked roles")
    pins |= NEW_PINS
    require(len(pins) == 26 and ledger(pins) == SOURCE_LEDGER_SHA256 and RUNNER.as_posix() not in pins,
            "source_ledger_drift", "P97 exact tracked dependency ledger differs")
    bound = {name: canonical(ROOT / name) for name in (*pins, RUNNER.as_posix())}
    seen = stable_paths(bound)
    require(len(seen) == 27 and {name: seen[name] for name in pins} == pins, "source_bytes_changed", "P97 closure")
    return pins, bound, seen


def prepare(project, span, source_pins):
    directory = project.out / "p91-prod"
    name, stamp = span["PRODUCT_NAME"], span["PRODUCT_SHA256"]
    manifest_name, manifest_sha = span["PRODUCT_MANIFEST"], span["PRODUCT_INVERSE_SHA256"]
    source_roles = (("--source", span["P80_PRODUCT"]), ("--rs-patrol", span["RS_PATROL"]),
                    ("--rs-codeword", span["RS_CODEWORD"]), ("--scrub-patrol", span["SCRUB_PATROL"]))
    argv = (project.python, "-B", ROOT / span["PRODUCT_GENERATOR"],
            *(word for flag, path in source_roles for word in (flag, ROOT / path)), "--out-dir", directory)
    manifest = project.probe.step("derive-p91-span", argv, exact_stdout=manifest_sha)
    files = project.remember(directory, {name: stamp, manifest_name: manifest_sha})
    expect = {"artifact": {"filename": name, "sha256": stamp}, "format_version": 1, "inverse_verified": True,
              "recipe": "banked-rs-span-v1", "sources": {p.name: source_pins[p.as_posix()] for _,p in source_roles}}
    require(json.loads(manifest) == expect and manifest.encode() == files[manifest_name].read_bytes(),
            "span_inverse_drift", "p91-prod")
    cap = project.manifest_pair("derive-p58-addr26", ENDPOINT_GENERATOR, ORIGINAL_ENDPOINT, "addr26-prod",
                                ENDPOINT_NAME, ENDPOINT_SHA256, ENDPOINT_MANIFEST, ENDPOINT_INVERSE_SHA256)
    prior_board = project.fixture("derive-p91-board", span["SV_GENERATOR"], (ROOT / span["P80_BOARD"],), "p91-board",
                                  (span["SV_NAME"], span["SV_SHA256"], span["SV_PROJECTION_STDOUT_SHA256"]))
    board = project.fixture("derive-p97-board", SV_GENERATOR, (prior_board,), "generated-sv",
                            (SV_NAME, SV_SHA256, SV_STDOUT_SHA256))
    return files[name], cap, board


def native_cmd(span_policy, span, cap, board, cpp):
    hdl = (*(ROOT / role for role in (*PACKAGES, *span_policy["RTL"])), span, cap, ROOT / PRODUCT, board)
    require(len(hdl) == len(set(hdl)) == 19 and all(TOOL_PATH.fullmatch(str(p)) for p in (*hdl, cpp)),
            "invalid_explicit_hdl", "no aliases or ambiguous tool paths")
    common = (*span_policy["COMMON"], "--top-module", TOP)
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



def frontend_controls(check, text):
    cmd = next(line for line in text.splitlines(keepends=True) if line.startswith("C "))
    opened = next(line for line in text.splitlines(keepends=True) if line.startswith("S "))
    row = shlex.split(opened)
    first, second = (p.name for p in PACKAGES[:2])
    changed = {
        "wrong_top_module": cmd.replace(TOP, TOP + "_other", 1),
        "wrong_tracked_cpp": cmd.replace(CPP_NAME, "other.cpp", 1),
        "old_cpp_standard": cmd.replace("-std=c++20", "-std=c++17", 1),
        "wrong_generated_board": cmd.replace(SV_NAME, "other.sv", 1),
        "wrong_projected_endpoint": cmd.replace(ENDPOINT_NAME, ORIGINAL_ENDPOINT.name, 1),
        "wrong_tracked_product": cmd.replace(PRODUCT.name, "other_product.sv", 1),
        "disabled_assertions": cmd.replace(" --assert", "", 1),
        "wrong_p2_package_order": cmd.replace(first, "phase_first.sv").replace(second, first).replace("phase_first.sv", second),
    }
    return parse_controls(check, {
        **{key: text.replace(cmd, altered, 1) for key, altered in changed.items()},
        "extra_command": text + cmd, "duplicated_open": text + opened,
        "missing_source_open": text.replace(opened, "", 1),
        "changed_source_size": text.replace(opened, opened.replace(row[1], str(int(row[1]) + 1), 1), 1),
    })


def strict_diagnostic_controls(check):
    return parse_controls(check, {
        "verilator_warning": "%Warning-WIDTH: unlisted source diagnostic\n",
        "verilator_fatal": "%Fatal: unlisted fatal\n",
        "verilator_error": "%Error: unlisted error\n",
        "old_package_warning": f"%Warning-UNUSEDPARAM: {ROOT / PACKAGES[0]}:8:1: changed payload\n",
        "host_warning": "fixture.cpp:1:3: warning: unlisted host diagnostic\n",
    })


def verify(args, out, receipt, phase):
    phase[0] = "pins"
    raw_pins = (DIRECT_BINARY_SHA256, DIRECT_VERFILES_SHA256, DIRECT_ARCHIVE_SHA256, SOURCE_LEDGER_SHA256,
                OPENED_LEDGER_SHA256, ENDPOINT_SHA256, ENDPOINT_INVERSE_SHA256, SV_SHA256, SV_STDOUT_SHA256,
                *NEW_PINS.values(), *DIRECT_DEPENDENCIES_SHA256.values(), *DIRECT_FRONTEND_SHA256.values(),
                *NORMALIZED_CPP_DEPENDENCIES_SHA256.values(), *NATIVE_STDOUT_SHA256.values())
    require(GIT_RE.fullmatch(DIRECT_SOURCE or "") and GIT_RE.fullmatch(DIRECT_TREE or "")
            and all(SHA256_RE.fullmatch(stamp or "") for stamp in raw_pins)
            and tuple(RESULTS) == tuple(NATIVE_STDOUT_SHA256) == MODE_ORDER
            and set(CPP_DEPENDENCY_COUNTS) == set(DIRECT_DEPENDENCIES_SHA256) == set(NORMALIZED_CPP_DEPENDENCIES_SHA256)
            == {"driver", "unity"} and isinstance(ACTUAL_OPENED_COUNT, int)
            and set(DIRECT_FRONTEND_SHA256) == {"lint", "translate"},
            "unsealed_native_baseline", "expected observed source, model and both individual process receipts")
    span_policy = pinned_policy(ROOT / SPAN_POLICY, ANCESTORS[SPAN_POLICY.as_posix()])
    rs = pinned_policy(ROOT / TOOL_POLICY, ANCESTORS[TOOL_POLICY.as_posix()])
    require(span_policy["VERILATOR_TOOLS"] == rs["VERILATOR_TOOLS"]
            and span_policy["HOST_TOOLS"] == rs["HOST_TOOLS"], "ancestor_tool_mismatch", "P91/P94 tools")
    pins, source_paths, sources = source_inventory(span_policy)
    (verilator, make, cxx, git, python), tool_paths, tool_hashes = rs["configure_tools"](args)
    receipt.update(
        source_sha256=sources, source_ledger_sha256=SOURCE_LEDGER_SHA256, tool_sha256=tool_hashes,
        ancestor_policy_sha256=ANCESTORS, frozen_dependency_sha256=ANCESTOR_LEDGER_SHA256,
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
    project = Project(probe, python)
    span, cap, board = prepare(project, span_policy, pins)
    cpp = source_paths[CPP.as_posix()]
    generated = project.generated_ledger()
    require(len(project.generated) == 4 and len(generated) == 6,
            "generated_role_drift", "expected original span/board and projected endpoint/board roles")
    receipt["generated_source_sha256"] = generated
    lint, translate, hdl = native_cmd(span_policy, span, cap, board, cpp)
    probe.step("lint", (verilator, *lint), timeout=SHORT)
    probe.step("translate", (verilator, *translate), timeout=SHORT)
    receipt["rejected_warning_controls"] = strict_diagnostic_controls(rs["no_diagnostics"])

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
        rejected_manifest_controls=frontend_controls(bind, manifest_text),
        verilator_command_binding={"hdl_top": TOP, "cpp": roleof(cpp), "cpp_sha256": digest(cpp),
                                   "cpp_standard": "c++20",
                                   "ordered_hdl": [roleof(path) for path in hdl]},
        verfiles_sha256=model_hashes["manifest"], class_manifest_sha256=model_hashes["classes"],
        model_makefile_sha256=model_hashes["makefile"],
    )

    phase[0] = "compile_preflight"
    probe.sample(reserve=True)
    cxx_arg = shlex.quote(str(cxx))
    probe.step("compile", (make, "-j1", "-f", prefix + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                           f"CXX={cxx_arg}", f"LINK={cxx_arg}"), cwd=obj, timeout=rs["COMPILE_SECONDS"])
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
        raw = probe.step(label, (binary, *argv), timeout=SHORT)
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
        "scope": "Two separately reset modes for two opt-in packed P2 backing endpoints on four modeled "
                 "guarded RS1 lanes. Mounted: a real repair of the last physical beat precedes a queued "
                 "masked RMW, while a same-ID request on the other port independently retires. A real logical "
                 "zero-mask operation has no physical data traffic, five invalid records reject locally, and "
                 "a modeled uncorrectable READ and a distinct matched PHY error both preserve typed identity. "
                 "Both authorized windows have fresh exact readbacks with the actual span result held. "
                 "Wrong first format permanently blocks the held typed records and span, with all four "
                 "lane REF paths alive. No existing coherent P2 routing, default integration, global "
                 "ordering, reset recovery or physical HBM claim.",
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
    print(f"Packed P2 slice backing on guarded RS1 {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
