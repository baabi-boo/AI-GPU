#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify the frozen clean L2 fill endpoint on the packed P2 guarded RS1 fabric."""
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
TARGET = "l2_p2_guarded_clean_fill"
TOP = "tb_" + TARGET + "_top"
SV_NAME = TOP + ".sv"
CPP_NAME = TOP + ".cpp"
CPP = DV / CPP_NAME
RUNNER = DV / ("run_" + TARGET + "_top.py")
BACKING_POLICY = HBM_DV / "run_hbm3e_banked_guarded_rs_p2_backing_top.py"
SPAN_POLICY = HBM_DV / "run_hbm3e_banked_guarded_rs_span_service.py"
TOOL_POLICY = HBM_DV / "run_hbm3e_axi_banked_guarded_rs_span_u64_top.py"
ANCESTORS = {
    BACKING_POLICY.as_posix(): "dca5145e04b3da61da809a7914fa80d42a88915a8b16f455efdbbcfc5d3a2997",
    SPAN_POLICY.as_posix(): "7fba9731d3b351133c268258972c62a8f7ba99fe45d0121ce1370135a9bb3660",
    TOOL_POLICY.as_posix(): "65b8b8dd81bbf5841dfde33674fd1b5b1f241b1ee5e6b868c637233fdffc6a89",
}
L2_ROLES = tuple(Path(name) for name in (
    'hw/rtl/noc/VX_noc_pkg.sv',
    'hw/rtl/coherence/VX_l2_moesi_pkg.sv',
    'hw/rtl/ucie/VX_ucie_pkg.sv',
    'hw/rtl/ucie/VX_p2_coh_bridge_pkg.sv',
    'hw/rtl/VX_platform.vh',
    'hw/rtl/VX_scope.vh',
    'ci/gen_config.py',
    'VX_config.toml',
    'VX_types.toml',
    'hw/rtl/coherence/dir/VX_l2_coh_slice_top.sv',
    'hw/rtl/coherence/dir/VX_l2_coh_order_q.sv',
    'hw/rtl/coherence/dir/VX_l2_snoop_filter.sv',
    'hw/rtl/coherence/dir/VX_l2_dir_sram.sv',
    'hw/rtl/coherence/dir/VX_l2_sharer_tracker.sv',
    'hw/rtl/coherence/dir/VX_l2_snp_gen.sv',
    'hw/rtl/coherence/dir/VX_l2_ack_collector.sv',
    'hw/rtl/coherence/dir/VX_l2_race_resolver.sv',
    'hw/rtl/coherence/dir/VX_l2_moesi_fsm.sv',
    'hw/rtl/coherence/dir/VX_l2_dir_perf_mon.sv',
    'hw/rtl/coherence/l2_slc/VX_l2_slc_datapath_top.sv',
    'hw/rtl/coherence/l2_slc/VX_l2_ecc_enc.sv',
    'hw/rtl/coherence/l2_slc/VX_l2_ecc_dec.sv',
    'hw/rtl/coherence/l2_slc/VX_l2_tag_array.sv',
    'hw/rtl/coherence/l2_slc/VX_l2_data_bank.sv',
    'hw/rtl/coherence/l2_slc/VX_l2_bank_arbiter.sv',
    'hw/rtl/coherence/l2_slc/VX_l2_repl_policy.sv',
    'hw/rtl/coherence/l2_slc/VX_l2_mshr_table.sv',
    'hw/rtl/coherence/l2_slc/VX_l2_wb_buffer.sv',
    'hw/rtl/coherence/l2_slc/VX_l2_ecc_scrubber.sv',
    'hw/rtl/coherence/l2_slc/VX_l2_atomic_fp_alu.sv',
    'hw/rtl/coherence/l2_slc/VX_l2_atomic_int_alu.sv',
    'hw/rtl/libs/VX_dp_ram.sv',
    'hw/rtl/libs/VX_sp_ram.sv',
    'hw/rtl/libs/VX_popcount.sv',
    'hw/rtl/libs/VX_priority_encoder.sv',
    'hw/rtl/libs/VX_lzc.sv',
    'hw/rtl/libs/VX_find_first.sv',
    'hw/rtl/libs/VX_scan.sv',
))
L2_REFERENCE_GIT_LEDGER_SHA256 = '3600bc0eada81d28dba4ee6af987f844770f0e2168e6d8f599fa379786dfc3d8'
L2_SOURCE_LEDGER_SHA256 = 'afea5b7d02a15f9a0f615d0a4c54736465d1fb908ae53fc8bd50df76f61a6312'
ANCESTOR_LEDGER_SHA256 = 'db51484212e3eb69418417f85c5310f9cf6236d86fa7bf3648ee24ee5a9679b8'
ENDPOINT = Path("hw/rtl/coherence/dir/VX_l2_p2_guarded_clean_fill_endpoint.sv")
SV_GENERATOR = DV / "derive_p98_l2_p2_guarded_clean_fill_sv.py"
NEW_PINS = {
    'hw/rtl/coherence/dir/VX_l2_p2_guarded_clean_fill_endpoint.sv': '27e543f2b037aa2811615625777f45832616d93737d2d884cbdb545cc9890945',
    'hw/dv/noc_coherence/sim/derive_p98_l2_p2_guarded_clean_fill_sv.py': 'ae58d3eb9154792541d723e1f08ff5821f22b417117e3363d3dc6dcfb553a4e2',
    'hw/dv/noc_coherence/sim/tb_l2_p2_guarded_clean_fill_top.cpp': '666e509ee85e79446a5caaa011cea8ebef66b0c7b2c13aa8fe7d6186a32a4d67',
}
SV_SHA256 = 'daed67ac17510427b288f71126b4de1adf592b3a8a742cfcaff6a0c690712c74'
SV_STDOUT_SHA256 = '0d225325f66cd36b79b54fa64af22636f6566b3ff9d3e2962be891aa0e805ccf'
WARNING_RECORDS = (
    {
        'code': 'REDEFMACRO',
        'path': 'hw/rtl/libs/VX_sp_ram.sv',
        'line': 47,
        'column': 28,
        'source_sha256': '2933fcb239d5379d20ab970f601497e27edc92dee375b822346a376d8fd411ad',
        'full_block_sha256': '0e9eca51452e1b6167bcb747cb272638ec957c89e761f35c1d3bb894cb9a4206',
        'related_sources': {'hw/rtl/libs/VX_dp_ram.sv': '2708a65f9788390a1d6d52f14f5c80e5c12e24d6c2da0d5024df810b136e7c31'},
    },
    {
        'code': 'REDEFMACRO',
        'path': 'hw/rtl/libs/VX_sp_ram.sv',
        'line': 68,
        'column': 32,
        'source_sha256': '2933fcb239d5379d20ab970f601497e27edc92dee375b822346a376d8fd411ad',
        'full_block_sha256': 'ed4b335f20932120df1072d00f3c2c8da44bef95a0730a602a384e9122ff829f',
        'related_sources': {'hw/rtl/libs/VX_dp_ram.sv': '2708a65f9788390a1d6d52f14f5c80e5c12e24d6c2da0d5024df810b136e7c31'},
    },
    {
        'code': 'DECLFILENAME',
        'path': 'hw/rtl/libs/VX_popcount.sv',
        'line': 17,
        'column': 8,
        'source_sha256': '4f9de6af2cfc56820889a5562a9060a5c9373c5b61eddcff375fdf392da8bc1c',
        'full_block_sha256': '913fe3b3647c31e9b3d3c0f60f70bccc18d793c9c19b244196169b3ea69e9099',
        'related_sources': {},
    },
)
SOURCE_LEDGER_SHA256 = 'd484b71a1f5634de1f0686c01fbee4fd77f6338a3c906eca07ab5eedb6a0f8ae'
OPENED_LEDGER_SHA256 = '31023b103b3c25af979eb80a4af413e6ee0fb8b48f3372c0edbe8386540e50cb'
ACTUAL_OPENED_COUNT = 54
NORMALIZED_CPP_DEPENDENCIES_SHA256 = {
    'driver': '6d0623b5008e8f26ef77aa5d153195a9201f3b82bab776159e872c47f17ab288',
    'unity': '1d2022fff47f9117547f18dfd771a471a10842390e57828f1e8f9fe364248abe',
}
CPP_DEPENDENCY_COUNTS = {
    'driver': 7,
    'unity': 20,
}
DIRECT_SOURCE = '94abc62c4fcd3fcad22741a096ce5630b4d4baec'
DIRECT_TREE = '9c9c2f01575819ac2fd9a9c9fa08f80c6e91d042'
DIRECT_BINARY_SHA256 = '70e8e848542f07e4938fe1fb96fce344013a10366129f0b27d7bdefc6e5a794d'
DIRECT_VERFILES_SHA256 = 'b86d1db6894779d2c2008723ccbc14dac3f4ee74eaf924d4b3cd3919e656d3ad'
DIRECT_DEPENDENCIES_SHA256 = {
    'driver': 'aaadfa4218f150b42f610c64b365569357fd859c5066beec7c07f8568d62049e',
    'unity': '39d5baef0e10a425c1830f321f449cb3754c79372e49a1206e3d178dce7543ab',
}
DIRECT_ARCHIVE_SHA256 = 'df1001f091f18262347a829e63e70d64e2c5b5066d0528eca0274c233753ee44'
DIRECT_FRONTEND_SHA256 = {
    'lint': 'caa02db4a8156dec3eb5ece134dea0c52bdd250f916f7168ff79c84f4fe7ad58',
    'translate': 'fba37f243580387902ffc514e5e8f600e39a00c92ef69d3c8d2ff7c8e6987812',
}

MODE_ORDER = ("mounted", "wrong_first")
MODE_ARGS = {mode: () if mode == "mounted" else ("--" + mode.replace("_", "-"),) for mode in MODE_ORDER}
MODE_LOG = {mode: "simulate-" + mode.replace("_", "-") for mode in MODE_ORDER}
MODE_PREFIX = {mode: "PASS " + TARGET + "_" + mode for mode in MODE_ORDER}
RESULTS = {
    'mounted': {
        'checks': 5123,
        'cycles': 351,
        'get_takes': 6,
        'get_receipts': 6,
        'stock_takes': 3,
        'stock_receipts': 3,
        'slot0_reads': 2,
        'slot0_receipts': 2,
        'peer_takes': 1,
        'peer_receipts': 1,
        'peer_paid_old_owed': 1,
        'old_phy_hold': 140,
        'peer_hold': 8,
        'data_e_hold': 9,
        'queued_repeat_hold': 9,
        'slc_fill_cmds': 1,
        'slc_bank_writes': 1,
        'slc_bank_write_acks': 1,
        'slc_hits': 1,
        'slc_misses': 2,
        'slc_bank_reads': 1,
        'slc_bank_read_acks': 1,
        'poisoned_dir_updates': 1,
        'local_rejects': 3,
        'lane_admits': 3,
        'phy_reads': 3,
        'phy_writes': 0,
        'phy_errors': 1,
        'native_returns': 3,
    },
    'wrong_first': {
        'checks': 1131,
        'cycles': 64,
        'format_accepts': 1,
        'held_get': 57,
        'held_peer': 57,
        'get_takes': 0,
        'get_receipts': 0,
        'slot0_reads': 0,
        'slot0_receipts': 0,
        'peer_takes': 0,
        'peer_receipts': 0,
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
    'mounted': '1550d8fb88f5aed0852b4b79e91c3db86ec3ec90de9e9a1841171236b4fdba3d',
    'wrong_first': '539b9f4ea3f26fe02a10b29909e46e5bf311f8cebab0e73ab49b51143ca34639',
}
STEP_PLAN = (
    "git-root-before", "git-head-before", "git-status-before", "verilator-version",
    "derive-p91-span", "derive-p58-addr26", "derive-p58-addr26-manifest",
    "derive-p91-board", "derive-p97-board", "derive-p98-board", "lint", "translate", "compile",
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
            len(row) == 29 and row["get_takes"] == row["get_receipts"] == 6
            and row["get_takes"] == row["stock_takes"] + row["local_rejects"]
            and row["stock_takes"] == row["stock_receipts"] == 3
            and row["slot0_reads"] == row["slot0_receipts"] == row["slc_misses"] == 2
            and row["stock_takes"] == row["slc_hits"] + row["slc_misses"]
            and all(row[k] == 1 for k in ("peer_takes", "peer_receipts", "peer_paid_old_owed",
                                           "slc_fill_cmds", "slc_bank_writes", "slc_bank_write_acks", "slc_hits",
                                           "slc_bank_reads", "slc_bank_read_acks", "poisoned_dir_updates", "phy_errors"))
            and row["old_phy_hold"] >= 8 and row["peer_hold"] >= 8
            and row["data_e_hold"] >= 9 and row["queued_repeat_hold"] >= 9
            and row["local_rejects"] == 3 and row["phy_writes"] == 0
            and row["lane_admits"] == row["slot0_reads"] + row["peer_takes"] == row["phy_reads"] == row["native_returns"] == 3
        )
    else:
        valid = (
            len(row) == 18 and row["format_accepts"] == 1 and row["held_get"] == row["held_peer"] >= 8
            and not any(row[key] for key in ("get_takes", "get_receipts", "slot0_reads", "slot0_receipts",
                                             "peer_takes", "peer_receipts", "phy_reads", "phy_writes", "native_returns"))
            and all(row["ref" + str(lane)] == 1 for lane in range(4))
        )
    require(valid, "incomplete_native_evidence", f"{mode}: stock fill, local retirement, peer or physical ledgers differ")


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
        cases["stock_hit_without_real_bank_read"] = text.replace(" slc_bank_reads=1", " slc_bank_reads=0", 1)
        cases["peer_read_not_paid_during_old_debt"] = text.replace(" peer_paid_old_owed=1", " peer_paid_old_owed=0", 1)
    else:
        cases["closed_false_get_receipt"] = text.replace(" get_receipts=0", " get_receipts=1", 1)
    return parse_controls(lambda row: counters(mode, row), cases)


class Probe:
    """Record exclusive, ordered, unattended subprocess steps and sampled limits."""

    def __init__(self, out, rs, receipt, phase):
        self.out, self.rs, self.receipt, self.phase = out, rs, receipt, phase
        self.steps = receipt["steps"]
        require(len(STEP_PLAN) == len(set(STEP_PLAN)) == 18, "ambiguous_step_plan", "expected unique step names")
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


def source_inventory(backing, span):
    p91 = span["FROZEN_PINS"] | span["NEW_PINS"]
    require(len(p91) == 18 and ledger(p91) == span["SOURCE_LEDGER_SHA256"], "span_policy_drift", "P91 source ledger")
    old_driver = {span[key].as_posix() for key in ("P80_DRIVER", "P82_DRIVER", "CPP_GENERATOR")}
    p97 = ({k: v for k, v in p91.items() if k not in old_driver} | backing["PACKAGE_PINS"] | backing["ANCESTORS"]
           | {backing["ORIGINAL_ENDPOINT"].as_posix(): backing["ORIGINAL_ENDPOINT_SHA256"]})
    require(ledger(p97) == backing["ANCESTOR_LEDGER_SHA256"], "backing_policy_drift", "P97 frozen prerequisites")
    p97 |= backing["NEW_PINS"]
    require(ledger(p97) == backing["SOURCE_LEDGER_SHA256"], "backing_policy_drift", "P97 sealed dependency ledger")
    # P97's tracked simulator is not an input to its passive board generator.
    del p97[backing["CPP"].as_posix()]
    l2 = {role.as_posix(): digest(canonical(ROOT / role)) for role in L2_ROLES}
    require(len(l2) == len(L2_ROLES) == 38 and ledger(l2) == L2_SOURCE_LEDGER_SHA256,
            "changed_l2_source", "original measured L2 dependency bytes differ")
    cross = l2.keys() & p97.keys()
    require(cross == backing["PACKAGE_PINS"].keys() and all(l2[k] == p97[k] for k in cross),
            "aliased_package_input", "P2 packages must share all exact bytes")
    known = l2 | p97 | ANCESTORS
    require(len(known) == 60 and ledger(known) == ANCESTOR_LEDGER_SHA256
            and known.keys().isdisjoint(NEW_PINS)
            and set(NEW_PINS) == {p.as_posix() for p in (ENDPOINT, SV_GENERATOR, CPP)},
            "source_scope_drift", "unexpected ancestry or new source roles")
    pins = known | NEW_PINS
    require(len(pins) == 63 and ledger(pins) == SOURCE_LEDGER_SHA256 and RUNNER.as_posix() not in pins,
            "source_ledger_drift", "P98 tracked dependencies differ")
    paths = {name: canonical(ROOT / name) for name in (*pins, RUNNER.as_posix())}
    seen = stable_paths(paths)
    require(len(seen) == 64 and {name: seen[name] for name in pins} == pins,
            "source_bytes_changed", "P98 tracked source closure")
    return pins, paths, seen


def native_cmd(span_policy, backing, span, cap, board, cpp):
    hdl = (*(ROOT / role for role in L2_ROLES if role.suffix == ".sv"),
           *(ROOT / role for role in span_policy["RTL"]), span, cap, ROOT / backing["PRODUCT"], ROOT / ENDPOINT, board)
    include = ROOT / "hw/rtl"
    require(len(hdl) == len(set(hdl)) == 49 and all(TOOL_PATH.fullmatch(str(p)) for p in (*hdl, cpp, include))
            and include.is_dir() and include.resolve(strict=True) == include,
            "invalid_explicit_hdl", "ordered L2/RS/P2 roles and the one RTL include root must be canonical")
    # Nonfatal transport surfaces complete original blocks to the exact matcher.
    common = (*span_policy["COMMON"], "-Wno-fatal", "--top-module", TOP, "-I" + str(include))
    return ((*common, "--lint-only", "--Mdir", "lint.obj", *hdl),
            ("--cc", "--exe", "--output-split", "0", *common, "--Mdir", "obj", "-CFLAGS", "-std=c++20", *hdl, cpp),
            hdl)


def normalize_frontend(text, source_for_path, pin, strict):
    header = re.compile(r"^%Warning-([A-Z0-9_]+): (.+?):([1-9][0-9]*):([1-9][0-9]*): (.*)$")
    secondary = re.compile(r"^\s*(/[^:]+):([1-9][0-9]*):([1-9][0-9]*): (.*)$")
    allowed_primary = {"hw/rtl/libs/VX_sp_ram.sv", "hw/rtl/libs/VX_popcount.sv"}
    allowed_secondary = {"hw/rtl/libs/VX_dp_ram.sv"}
    result = []
    block = []
    current = None

    def bound_path(value, allowed):
        label = source_for_path.get(value)
        require(label in allowed and digest(canonical(Path(value))) == pin[label],
                "unbound_warning_source", value)
        return label

    def close_block():
        if current is None:
            return
        normalized = "\n".join(block) + "\n"
        result.append({**current, "full_block_sha256": sha(normalized.encode()), "normalized_block": normalized})

    for line in text.splitlines():
        found = header.fullmatch(line)
        if found is not None:
            close_block()
            code, name, lineno, column, message = found.groups()
            label = bound_path(name, allowed_primary)
            block = [f"%Warning-{code}: {label}:{lineno}:{column}: {message}".strip()]
            current = {"code": code, "path": label, "line": int(lineno), "column": int(column),
                       "source_sha256": pin[label], "related_sources": {}}
        elif line.startswith("- V e r i l a t i o n"):
            close_block()
            current = None
            block = []
            strict(line)
        else:
            # Reject malformed warning headers and unrelated tool diagnostics
            # whether or not they are embedded in a measured block.
            strict(line)
            if current is None or not line.strip():
                continue
            related = secondary.fullmatch(line)
            if related is not None:
                path, rline, rcolumn, payload = related.groups()
                label = bound_path(path, allowed_secondary)
                current["related_sources"][label] = pin[label]
                block.append(f"{label}:{rline}:{rcolumn}: {payload}".strip())
            else:
                block.append(line.strip())
    close_block()
    order = lambda value: json.dumps(value, sort_keys=True, separators=(",", ":"))
    summaries = [{key: value for key, value in row.items() if key != "normalized_block"} for row in result]
    require(sorted(summaries, key=order) == sorted(WARNING_RECORDS, key=order),
            "inherited_diagnostic_drift", "only the complete three measured immutable L2 blocks are allowed")
    return result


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
    first, second = (p.name for p in L2_ROLES[:2])
    changed = {
        "wrong_top_module": cmd.replace(TOP, TOP + "_other", 1),
        "wrong_tracked_cpp": cmd.replace(CPP_NAME, "other.cpp", 1),
        "old_cpp_standard": cmd.replace("-std=c++20", "-std=c++17", 1),
        "wrong_generated_board": cmd.replace(SV_NAME, "other.sv", 1),
        "wrong_projected_endpoint": cmd.replace("VX_hbm3e_rs_slice_backing_port_addr26.sv",
                                                        "VX_hbm3e_rs_slice_backing_port.sv", 1),
        "wrong_tracked_product": cmd.replace(ENDPOINT.name, "other_endpoint.sv", 1),
        "changed_include_root": cmd.replace("-I" + str(ROOT / "hw/rtl"), "-I/other", 1),
        "disabled_assertions": cmd.replace(" --assert", "", 1),
        "wrong_p2_package_order": cmd.replace(first, "phase_first.sv").replace(second, first).replace("phase_first.sv", second),
    }
    return parse_controls(check, {
        **{key: text.replace(cmd, altered, 1) for key, altered in changed.items()},
        "extra_command": text + cmd, "duplicated_open": text + opened,
        "missing_source_open": text.replace(opened, "", 1),
        "changed_source_size": text.replace(opened, opened.replace(row[1], str(int(row[1]) + 1), 1), 1),
    })


def inherited_diagnostic_controls(check, text):
    first, last = text.index("%Warning-"), text.index("- V e r i l a t i o n")
    block = text[first:last]
    return parse_controls(check, {
        "additional_block": text[:last] + block + text[last:],
        "missing_first_record": text.replace("%Warning-REDEFMACRO", "%Error", 1),
        "changed_old_macro_body": text.replace("ram[waddr]", "ram[badaddr]", 1),
        "changed_old_related_location": text.replace("VX_dp_ram.sv:409:1", "VX_dp_ram.sv:409:2", 1),
        "unexpected_foreign_source": text.replace("VX_sp_ram.sv:47:28", "VX_unknown.sv:47:28", 1),
        "fatal_outside_block": text + "%Fatal: unlisted fatal\n",
        "compiler_warning_outside_block": text + "fixture.cpp:1:3: warning: unlisted diagnostic\n",
    })


def verify(args, out, receipt, phase):
    phase[0] = "pins"
    raw_pins = (DIRECT_BINARY_SHA256, DIRECT_VERFILES_SHA256, DIRECT_ARCHIVE_SHA256, SOURCE_LEDGER_SHA256,
                OPENED_LEDGER_SHA256, SV_SHA256, SV_STDOUT_SHA256,
                *NEW_PINS.values(), *DIRECT_DEPENDENCIES_SHA256.values(), *DIRECT_FRONTEND_SHA256.values(),
                *NORMALIZED_CPP_DEPENDENCIES_SHA256.values(), *NATIVE_STDOUT_SHA256.values())
    require(GIT_RE.fullmatch(DIRECT_SOURCE or "") and GIT_RE.fullmatch(DIRECT_TREE or "")
            and all(SHA256_RE.fullmatch(stamp or "") for stamp in raw_pins)
            and tuple(RESULTS) == tuple(NATIVE_STDOUT_SHA256) == MODE_ORDER
            and set(CPP_DEPENDENCY_COUNTS) == set(DIRECT_DEPENDENCIES_SHA256) == set(NORMALIZED_CPP_DEPENDENCIES_SHA256)
            == {"driver", "unity"} and isinstance(ACTUAL_OPENED_COUNT, int)
            and set(DIRECT_FRONTEND_SHA256) == {"lint", "translate"},
            "unsealed_native_baseline", "expected observed source, model and both individual process receipts")
    backing = pinned_policy(ROOT / BACKING_POLICY, ANCESTORS[BACKING_POLICY.as_posix()])
    span_policy = pinned_policy(ROOT / SPAN_POLICY, ANCESTORS[SPAN_POLICY.as_posix()])
    rs = pinned_policy(ROOT / TOOL_POLICY, ANCESTORS[TOOL_POLICY.as_posix()])
    require(span_policy["VERILATOR_TOOLS"] == rs["VERILATOR_TOOLS"]
            and span_policy["HOST_TOOLS"] == rs["HOST_TOOLS"], "ancestor_tool_mismatch", "P91/P94 tools")
    pins, source_paths, sources = source_inventory(backing, span_policy)
    (verilator, make, cxx, git, python), tool_paths, tool_hashes = rs["configure_tools"](args)
    receipt.update(
        source_sha256=sources, source_ledger_sha256=SOURCE_LEDGER_SHA256, tool_sha256=tool_hashes,
        ancestor_policy_sha256=ANCESTORS, frozen_dependency_sha256=ANCESTOR_LEDGER_SHA256,
        assertion_flags=["-DASSERTIONS", "--assert"], verilator_version=rs["VERILATOR_VERSION"],
        inherited_warning_baseline={"count": 3, "nonfatal_transport": True, "steps": ["lint", "translate"],
                                    "records": WARNING_RECORDS},
        frozen_l2_source_ledger_sha256=L2_SOURCE_LEDGER_SHA256,
        predecessor_l2_git_roles_sha256=L2_REFERENCE_GIT_LEDGER_SHA256,
        storage={"free_floor_bytes": rs["FLOOR"], "required_initial_free_bytes": rs["START"],
                 "sampled_abort_bytes": rs["ABORT"], "artifact_cap_bytes": rs["CAP"],
                 "sample_interval_seconds": rs["POLL_SECONDS"]},
    )
    probe = Probe(out, rs, receipt, phase)
    head = clean_head(probe, git, "before")
    receipt["checkout_head"] = head
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) == rs["VERILATOR_VERSION"] + "\n",
            "wrong_tool_version", "requires measured Verilator build")
    # Use the exact published P97 factory, not its build or simulator.
    project = backing["Project"](probe, python)
    span, cap, previous_board = backing["prepare"](project, span_policy, pins)
    board = project.fixture("derive-p98-board", SV_GENERATOR, (previous_board,), "p98-board",
                            (SV_NAME, SV_SHA256, SV_STDOUT_SHA256))
    cpp = source_paths[CPP.as_posix()]
    generated = project.generated_ledger()
    require(len(project.generated) == 5 and len(generated) == 7,
            "generated_role_drift", "expected four frozen projection groups and one new board")
    receipt["generated_source_sha256"] = generated
    lint, translate, hdl = native_cmd(span_policy, backing, span, cap, board, cpp)
    warn_paths = {str(ROOT / row["path"]): row["path"] for row in WARNING_RECORDS}
    for row in WARNING_RECORDS:
        warn_paths.update({str(ROOT / k): k for k in row["related_sources"]})
    check = lambda raw: normalize_frontend(raw, warn_paths, pins, rs["no_diagnostics"])
    reports = {kind: probe.step(kind, (verilator, *cmd), timeout=SHORT, contextual_diagnostics=check)
               for kind, cmd in (("lint", lint), ("translate", translate))}
    receipt["rejected_warning_controls"] = {kind: inherited_diagnostic_controls(check, report)
                                            for kind, report in reports.items()}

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
                                   "cpp_standard": "c++20", "ordered_include_dirs": ["hw/rtl"],
                                   "ordered_hdl": [roleof(path) for path in hdl]},
        verfiles_sha256=model_hashes["manifest"], class_manifest_sha256=model_hashes["classes"],
        model_makefile_sha256=model_hashes["makefile"],
    )

    phase[0] = "compile_preflight"
    probe.sample(reserve=True)
    cxx_arg = shlex.quote(str(cxx))
    probe.step("compile", (make, "-j1", "-f", prefix + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                           f"CXX={cxx_arg}", f"LINK={cxx_arg}"), cwd=obj, timeout=280)  # Frozen L2 unity build takes about 215 s here.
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
        "scope": "Two separate resets of an optional clean GETS endpoint on a frozen L2 slice and one "
                 "modeled guarded RS1 domain. Mounted: lower 64-byte sectors of separate 128-byte lines; "
                 "one clean miss writes the actual SLC bank and a warm GETS pays from an actual SLC hit "
                 "without backing demand. A real peer read pays with the older read owed; a distinct "
                 "matching PHY error poisons the second miss without a data-bank fill. Three invalid "
                 "requests reject locally. Wrong first format blocks held valid offers and performs no "
                 "backing data operations while all REF lanes live. No full two-sector fill, dirty "
                 "writeback, full coherent routing, default integration or physical device claim.",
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
    print(f"Clean L2 fill on guarded RS1 {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
