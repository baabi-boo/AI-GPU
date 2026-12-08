#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify two resident protected sources using the actual mounted stock pair and separate selector leaf."""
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
TARGET = "dxa_v2_rv64_guarded_role_pair_rs_resident_snappy_tile"
TOP = "tb_" + TARGET + "_top"
CPP_NAME = "tb_" + TARGET + ".cpp"
SV_NAME = TOP + ".sv"
RUNNER = DV / ("run_" + TARGET + ".py")
P103_POLICY = DV / "run_dxa_v2_rv64_guarded_role_pair_rs_host_burst_snappy_tile.py"
P103_POLICY_SHA256 = "176625fad5b24bc8e4e620b10346e3b688be9450aab3d27f3ab64ec24898e75a"
PAIR_OWNER = Path("hw/rtl/dxa/v2/VX_dxa_v2_guarded_host_fill_pair.sv")
PAIR_GENERATOR = Path("hw/scripts/derive_hbm3e_axi_banked_guarded_rs_span_u64_fill_pair.py")
UNIT_TOP = "VX_dxa_v2_guarded_resident_source_select"
SELECTOR_RTL = Path("hw/rtl/dxa/v2") / (UNIT_TOP + ".sv")
UNIT_CPP = DV / "tb_dxa_v2_guarded_resident_source_select.cpp"
PRODUCT_GENERATOR = Path("hw/scripts") / ("derive_" + TARGET + ".py")
BOARD_GENERATOR = DV / "derive_p105_rs_resident_snappy_tile_sv.py"
CPP_GENERATOR = DV / "derive_p105_rs_resident_snappy_tile_cpp.py"
ANCESTOR_LEDGER_SHA256 = "1e9442ceb612c4a71c0baf1d505a8b3660aa74c0b80f699577cf490aa9138f8d"
SOURCE_LEDGER_SHA256 = "ad66118e239d7782c17420d73ce7f2768c027ca998111887c6ad3c2111e786a6"
NEW_PINS = {
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_host_fill_pair.sv": "14bf14d78e0644e331792cc665f5ad47a70ac7b4dc2c6b0dd5de8dc5375631b6",
    "hw/scripts/derive_hbm3e_axi_banked_guarded_rs_span_u64_fill_pair.py": "78ff6e08aef02ca87790def0bb80d966f846300982384eda9214c2075e48c87b",
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_resident_source_select.sv": "ca1c5ed4ce52b3118a899b9ceefb936343779b1297d2627c71d78ce28a8080ff",
    "hw/dv/hbm_de/tb_dxa_v2_guarded_resident_source_select.cpp": "1a07332f6cf7dd77ab51efca4caf7448604fc85559184834485d3a5c137fb2da",
    "hw/scripts/derive_dxa_v2_rv64_guarded_role_pair_rs_resident_snappy_tile.py": "5c7b67a01e4a819f249020b78c4695c1b2fdd2678596749d3c320fd078768863",
    "hw/dv/hbm_de/derive_p105_rs_resident_snappy_tile_sv.py": "a4bba3957c111b698bdda1917d7d6e6c96d352cbf4bf16e1b8a072274d8f0203",
    "hw/dv/hbm_de/derive_p105_rs_resident_snappy_tile_cpp.py": "4b8885bc62f37697c1488989f4b466de135c7c49cba16af96ca588d2ec8ec896"
}
PAIR_NAME = "VX_hbm3e_axi_banked_guarded_rs_span_u64_fill_pair_top.sv"
PAIR_SHA256 = "81944bdecaca2aeeaad3c461fa7acc82011a308795c13f6be6907e5f73b6c24d"
PAIR_MANIFEST = "p104-pair-projection.json"
PAIR_MANIFEST_SHA256 = "49b60421006e0905c88f947515947a0c77c39dde1e6f2bfdfe2c6c3304cc7570"
PRODUCT_NAME = "VX_" + TARGET + ".sv"
BINDER_NAME = "VX_dxa_v2_guarded_host_loan_pair_bind_resident128.sv"
PRODUCT_MANIFEST = "p105-product-manifest.json"
PRODUCT_SHA256 = "024a555c30d153de71839f8e584247f1d14bdc346906001c6a8833ed1644d094"
BINDER_SHA256 = "826d7521f3a399fdd6787fa850807f21b0dd8c9c5e047cbc00bdc6b98816da26"
PRODUCT_MANIFEST_SHA256 = "4d576178f0dbd66f9a995736b211af918b12dc8340b2fe8d7a93e5f947a16c51"
FIXTURE_PINS = {
    "sv": (SV_NAME, "faa65c2208f431c236c93de7b09b0b64212e2cbcd122def304d9709189e8b64b",
           "54c826906a6d8d22078d101366f127094b551a16252965881384868c89689cfb"),
    "cpp": (CPP_NAME, "f248fd9a967e80785a3a87d93966b5d477494df2a118328ab0ecb1a5f3aad398",
            "4fd52fd7bcbf8ddcb33dcf77634690ea000311e9adaa4fb9ff8bd3d768a973d0"),
}
DIRECT = {
    "source": "f97ef4773d9228058036103f6f707d01b2502ab4",
    "tree": "6710b6925da6d6297891d8c177bcd09cd13fe00b",
    "parent": "58ff20583ba73a8b2ad31095de0b8a46d8f555bc",
    "binary": "9f41970ab11583a1aa0f2e8eccb193546a958ef165e7bd491e40c1598a0970b8",
    "archive": "ade02fe8d63dcd3631a716336fc4f31774cf661638f4ed25d1f5781cae360e1b",
    "archive_files": 108,
    "verfiles": "842c3054bf49811b6bbb2215bb675d13cf14d1c0e9eefa59af2a6352ce9e36fc",
    "opened_count": 192,
    "opened_ledger": "f8978f3d8cf1bef7f3ebb34d49d7014e986d58c384733bd2846dd040b88911ff",
    "frontend": {
        "lint": "d50be4576fc8db483b0250e72bef7e03d26f1d1c22832275efb73c7655073c04",
        "translate": "a59828e2a2aab3bf98a5e4bc95ee09dad3ecd3581b459070cb4d420be16d3969"
    },
    "build": {
        "serial_compile": "f2ad4a3ff6d63d96e00c198a597b903f20c0a6cc44c0d9d16fa4e638c6031ad9",
        "classes": "6ed90a9ebb5b959be7cced2c86cbaec46022a953baf00678a845802f16f10e7e"
    },
    "direct_deps": {
        "driver": "f70f99e6d8c502132e6ea95583cda83fba8f46ce421983f49c9830b647df8d25",
        "unity": "db75fb04248c3114cf59df2bbbc9441b73bf300156d332dc7ffd8ffee6164d80"
    },
    "normalized_deps": {
        "driver": "c47e96f480d729d555e71fd14e13afbf6bf9415e3f9484285d99e36608d87aec",
        "unity": "600548dac3c0676d422f1ed6485254cdef1c02fb1f622bcdaf0531a7cea8e9b7"
    },
    "dep_count": {
        "driver": 7,
        "unity": 99
    }
}
UNIT_DIRECT = {
    "artifact_count": 25,
    "binary": "9bcb5a427496e23f7edfe3048ab6360ee03e42b2d3277871bb0e14a792326009",
    "verfiles": "db560b6e982cf8f13e1bac0612ebda57c5ab5fb00d9135cf2fd34bc669ed7286",
    "archive": "e6443a68bcdd5bd14cfc8bb636d275b652cb02ec54861a95cd2b6b854000a123",
    "build": {
        "serial_compile": "f3e2bec78958b30d4ecb3d988f3b08e997d273093a30b048820ff6b328962752",
        "classes": "c7de823919676e06ae124d06acd53f8b759a40beffc1a8177429092b79756670"
    },
    "frontend": {
        "lint": "166dea478f5726cf330cb90c211608ce33bbe781751ed14ac4aa0050521fd1d7",
        "translate": "77f5b8bb8da6558c72cc97c48a46e30ed7c3cb3a1b1bc520c605560bdf505335"
    },
    "opened_ledger": "deba898fa98e82b7ea9212b9c952c8626c58e7aa5d6800b2c19cabb63484112c",
    "opened_count": 4,
    "dep_count": {
        "driver": 7,
        "unity": 16
    },
    "direct_deps": {
        "driver": "ef0643adefeac554e825dc647f94f771f1108ac0db52c5d8cfe3fb87699ae73b",
        "unity": "2ef7699712c1af70abaf15834c05bdc0938b049f5528fc42d61b29dce842b77a"
    },
    "normalized_deps": {
        "driver": "06e12946c983575f448c0dcf866aa3096c4b4623eff85a1376828b46ddf79d75",
        "unity": "6f12952a7d604312db2553800dc75de87d149218ff8b21f02c5fb620496c44e2"
    },
    "raw": "df1e29ec2478825268d2633b1c3e33306e915246f32136902e94fb21b765e233"
}
UNIT_RESULT = {
    "checks": 232,
    "cycles": 105,
    "cases": 10
}
MODE_ORDER = ("mounted", "upper_b_read_media_error", "wrong_first")
MODE_ARGS = {m: () if m == "mounted" else ("--" + m.replace("_", "-"),) for m in MODE_ORDER}
MODE_LOG = {m: "simulate-" + m.replace("_", "-") for m in MODE_ORDER}
MODE_PREFIX = {m: "PASS " + TARGET + "_" + m for m in MODE_ORDER}
RESULTS = {
    "mounted": {
        "checks": 155641,
        "cycles": 3829,
        "mounts": 1,
        "aw_a": 1,
        "aw_b": 1,
        "actual_b_a": 1,
        "actual_b_b": 1,
        "same_id_aw_hold": 11,
        "c0_final_a": 2,
        "c0_final_b": 2,
        "loan_b": 1,
        "loan_a": 1,
        "reserve_b": 1,
        "reserve_a": 1,
        "clear_b": 1,
        "clear_a": 1,
        "bind_b": 1,
        "bind_a": 1,
        "prebind_hold": 11,
        "old_dcr": 1,
        "source_a_samples": 1707,
        "payload_b": 10,
        "payload_a": 10,
        "decoded_b": 72,
        "decoded_a": 72,
        "paid_b0": 72,
        "paid_b2": 72,
        "paid_a0": 72,
        "paid_a2": 72,
        "bank_commits": 36,
        "stock_waits": 4,
        "stock_txbar": 4,
        "stock_wakes": 4,
        "stock_loads": 4,
        "owner_drains": 4,
        "group_retires": 2,
        "release_b": 1,
        "release_a": 1,
        "phy_reads": 24,
        "phy_writes": 8,
        "phy_errors": 0,
        "native_returns": 32,
        "guard_admits": 32,
        "cold_early_w": 0,
        "ref0": 0,
        "ref1": 0,
        "ref2": 0,
        "ref3": 0
    },
    "upper_b_read_media_error": {
        "checks": 59729,
        "cycles": 1505,
        "mounts": 1,
        "aw_a": 1,
        "aw_b": 1,
        "actual_b_a": 1,
        "actual_b_b": 1,
        "same_id_aw_hold": 11,
        "c0_final_a": 2,
        "c0_final_b": 2,
        "loan_b": 1,
        "loan_a": 0,
        "reserve_b": 1,
        "reserve_a": 0,
        "clear_b": 0,
        "clear_a": 0,
        "bind_b": 1,
        "bind_a": 0,
        "prebind_hold": 0,
        "old_dcr": 0,
        "source_a_samples": 1158,
        "payload_b": 6,
        "payload_a": 0,
        "decoded_b": 37,
        "decoded_a": 0,
        "paid_b0": 32,
        "paid_b2": 32,
        "paid_a0": 0,
        "paid_a2": 0,
        "bank_commits": 8,
        "stock_waits": 0,
        "stock_txbar": 0,
        "stock_wakes": 0,
        "stock_loads": 0,
        "owner_drains": 2,
        "group_retires": 0,
        "release_b": 0,
        "release_a": 0,
        "phy_reads": 8,
        "phy_writes": 6,
        "phy_errors": 1,
        "native_returns": 14,
        "guard_admits": 14,
        "cold_early_w": 0,
        "ref0": 0,
        "ref1": 0,
        "ref2": 0,
        "ref3": 0
    },
    "wrong_first": {
        "checks": 2289,
        "cycles": 64,
        "mounts": 1,
        "aw_a": 0,
        "aw_b": 0,
        "actual_b_a": 0,
        "actual_b_b": 0,
        "same_id_aw_hold": 0,
        "c0_final_a": 0,
        "c0_final_b": 0,
        "loan_b": 0,
        "loan_a": 0,
        "reserve_b": 0,
        "reserve_a": 0,
        "clear_b": 0,
        "clear_a": 0,
        "bind_b": 0,
        "bind_a": 0,
        "prebind_hold": 0,
        "old_dcr": 0,
        "source_a_samples": 0,
        "payload_b": 0,
        "payload_a": 0,
        "decoded_b": 0,
        "decoded_a": 0,
        "paid_b0": 0,
        "paid_b2": 0,
        "paid_a0": 0,
        "paid_a2": 0,
        "bank_commits": 0,
        "stock_waits": 0,
        "stock_txbar": 0,
        "stock_wakes": 0,
        "stock_loads": 0,
        "owner_drains": 0,
        "group_retires": 0,
        "release_b": 0,
        "release_a": 0,
        "phy_reads": 0,
        "phy_writes": 0,
        "phy_errors": 0,
        "native_returns": 0,
        "guard_admits": 0,
        "cold_early_w": 57,
        "ref0": 1,
        "ref1": 1,
        "ref2": 1,
        "ref3": 1
    }
}
NATIVE_STDOUT_SHA256 = {
    "mounted": "5cf39fde0e04950472f8cddc21a1b3d1fc87cc4374dff25a74ca374213da862d",
    "upper_b_read_media_error": "a014a13b2a9cc7e9792728955fc58774a322dcf3c9728c462946c361f54aadf5",
    "wrong_first": "0b62a229bdd33394c35797c51e6d25a9e8287eddf8322a6d38e311ae51aa0787"
}
SELECTOR_CAP = 32 << 20
STOCK_TIMEOUT = (90, 100, 280, 75)
UNIT_TIMEOUT = (20, 30, 60, 30)
TOOL_PATH = re.compile(r"/[A-Za-z0-9_./-]+")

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


def parse_controls(check, cases):
    for name, test in cases.items():
        try:
            check(test)
        except (RuntimeError, ValueError, OSError):
            continue
        raise GateError("parser_control_failed", f"accepted altered input {name}")
    return list(cases)

class Probe:
    """Record exclusive, ordered, unattended subprocess steps and sampled limits."""

    def __init__(self, out, rs, receipt, phase, plan):
        self.out, self.rs, self.receipt, self.phase, self.plan = out, rs, receipt, phase, plan
        self.steps = receipt["steps"]
        require(len(plan) == len(set(plan)) == 69, "ambiguous_step_plan", TOP)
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
        selector = self.out / "selector"
        if selector.exists():
            _, unit_size = self.rs["disk_sample"](selector)
            report = self.receipt["selector"]
            report["maximum_sampled_artifact_bytes"] = max(report.get("maximum_sampled_artifact_bytes", 0), unit_size)
            require(unit_size <= SELECTOR_CAP, "selector_storage_envelope", f"{unit_size} allocated bytes")

    def step(self, name, argv, *, cwd=None, timeout=60, exact_stdout=None, stock_policy=None):
        self.phase[0] = name
        require(self.call_index < len(self.plan) and self.plan[self.call_index] == name and name not in self.steps,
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



def lineage_and_sources():
    p103 = pinned_policy(ROOT / P103_POLICY, P103_POLICY_SHA256)
    sp = p103["SNAPPY_POLICY"]
    snappy = pinned_policy(ROOT / sp, p103["POLICY_PIN"][sp.as_posix()])
    hp = snappy["HOST_POLICY"]
    host = pinned_policy(ROOT / hp, snappy["HOST_POLICY_PIN"][hp.as_posix()])
    a = host["ANCESTORS"]
    stock, rs = (pinned_policy(ROOT / host[k], a[host[k].as_posix()]) for k in ("STOCK_POLICY", "RS_POLICY"))
    old, old_paths, prior = p103["source_inventory"](snappy, host, stock, rs)
    require(len(old) == 232 and len(old_paths) == len(prior) == 233
            and ledger(old) == p103["SOURCE_LEDGER_SHA256"]
            and set(prior) - set(old) == {P103_POLICY.as_posix()}
            and prior[P103_POLICY.as_posix()] == P103_POLICY_SHA256
            and ledger(prior) == ANCESTOR_LEDGER_SHA256,
            "p103_source_scope_drift", TOP)
    require(prior.keys().isdisjoint(NEW_PINS)
            and set(NEW_PINS) == {p.as_posix() for p in (PAIR_OWNER, PAIR_GENERATOR, SELECTOR_RTL,
                                                       UNIT_CPP, PRODUCT_GENERATOR, BOARD_GENERATOR, CPP_GENERATOR)},
            "wrong_resident_dependency_scope", TOP)
    pins = prior | NEW_PINS
    require(len(pins) == 240 and ledger(pins) == SOURCE_LEDGER_SHA256
            and RUNNER.as_posix() not in pins, "source_ledger_drift", TOP)
    paths = {key: canonical(ROOT / key) for key in (*pins, RUNNER.as_posix())}
    measured = stable_paths(paths)
    require(len(measured) == 241 and {k: measured[k] for k in pins} == pins, "source_bytes_changed", TOP)
    return (p103, snappy, host, stock, rs), pins, paths, measured


def step_plan(p103):
    old = p103["STEP_PLAN"]
    require(len(old) == 57 and old[:4] == ("git-root-before", "git-head-before", "git-status-before", "verilator-version")
            and old[-10] == "derive-p103-cpp" and old[-9:-6] == ("lint", "translate", "compile")
            and old[-3:] == ("git-root-after", "git-head-after", "git-status-after"),
            "ancestor_command_order_drift", TOP)
    return (*old[:3], "git-tracked", old[3],
            "selector-lint", "selector-translate", "selector-compile", "selector-simulate",
            *old[4:-9], "derive-p104-product", "derive-p104-product-manifest",
            "derive-p105-product-top", "derive-p105-product-loan-bind", "derive-p105-product-manifest",
            "derive-p105-sv", "derive-p105-cpp",
            *old[-9:-6], *(MODE_LOG[m] for m in MODE_ORDER), *old[-3:])


def write_product(project, role, emissions):
    directory = project.out / role
    directory.mkdir()
    for name, (raw, _) in emissions.items():
        with (directory / name).open("xb") as stream:
            stream.write(raw.encode("utf-8"))
    return project.remember(directory, {n: stamp for n, (_, stamp) in emissions.items()})


def prepare(project, pins, policies):
    p103, snappy, host, stock, rs = policies
    conf, headers, core, span, engine, filter_, earlier_binder, earlier_top, earlier_sv, earlier_cpp = p103["prepare"](
        project, pins, snappy, host, stock, rs,
    )
    burst_top = project.out / "p102-prod" / p103["BURST_TOP_NAME"]
    pair_owner = ROOT / PAIR_OWNER
    args = (project.python, "-B", ROOT / PAIR_GENERATOR, "--source", burst_top,
            "--pair-owner", pair_owner, "--burst-filter", filter_)
    pair = project.probe.step("derive-p104-product", args, exact_stdout=PAIR_SHA256)
    inverse = project.probe.step("derive-p104-product-manifest", (*args, "--manifest"),
                                 exact_stdout=PAIR_MANIFEST_SHA256)
    require(json.loads(inverse) == {
        "artifact": {"filename": PAIR_NAME, "sha256": PAIR_SHA256}, "format_version": 1, "inverse_verified": True,
        "recipe": "mounted-axi-rs-span-host-fill-pair-v1",
        "source_sha256": {burst_top.name: p103["BURST_TOP_SHA256"], pair_owner.name: pins[PAIR_OWNER.as_posix()],
                          filter_.name: p103["FILTER_SHA256"]},
    }, "pair_ancestor_inverse_drift", TOP)
    old_pair = write_product(project, "p104-prod", {
        PAIR_NAME: (pair, PAIR_SHA256), PAIR_MANIFEST: (inverse, PAIR_MANIFEST_SHA256),
    })[PAIR_NAME]
    args = (project.python, "-B", ROOT / PRODUCT_GENERATOR, "--stock", earlier_top,
            "--pair", old_pair, "--binder", earlier_binder, "--emit")
    top = project.probe.step("derive-p105-product-top", (*args, "top"), exact_stdout=PRODUCT_SHA256)
    binder = project.probe.step("derive-p105-product-loan-bind", (*args, "loan-bind"), exact_stdout=BINDER_SHA256)
    manifest = project.probe.step("derive-p105-product-manifest", (*args, "manifest"),
                                  exact_stdout=PRODUCT_MANIFEST_SHA256)
    require(json.loads(manifest) == {
        "binder_edit_count": 17, "top_edit_count": 15, "inverse_verified": True,
        "input_sha256": {"p103_stock": p103["PRODUCT_SHA256"], "p103_binder": p103["BINDER_SHA256"],
                         "p104_pair": PAIR_SHA256},
        "output_sha256": {BINDER_NAME: BINDER_SHA256, PRODUCT_NAME: PRODUCT_SHA256},
    }, "resident_stock_inverse_drift", TOP)
    emitted = write_product(project, "p105-prod", {
        PRODUCT_NAME: (top, PRODUCT_SHA256), BINDER_NAME: (binder, BINDER_SHA256),
        PRODUCT_MANIFEST: (manifest, PRODUCT_MANIFEST_SHA256),
    })
    board = project.fixture("derive-p105-sv", BOARD_GENERATOR, (earlier_sv,), "p105-board", FIXTURE_PINS["sv"])
    cpp = project.fixture("derive-p105-cpp", CPP_GENERATOR, (earlier_cpp,), "p105-cpp", FIXTURE_PINS["cpp"])
    (_, _), old_hdl, includes = p103["command_inputs"](
        host, stock, rs, conf, core, span, engine, filter_, earlier_binder, earlier_top, earlier_sv, earlier_cpp,
    )
    require(old_hdl[-3:] == (earlier_binder, earlier_top, earlier_sv), "ancestor_hardware_tail_drift", TOP)
    native = (*old_hdl[:-3], pair_owner, ROOT / SELECTOR_RTL, emitted[BINDER_NAME], emitted[PRODUCT_NAME], board)
    require(len(native) == len(set(native)) == 52 and all(TOOL_PATH.fullmatch(str(p)) for p in (*native, cpp)),
            "explicit_stock_hardware_scope_drift", TOP)
    generated_open = (*headers.values(), core, span, engine, filter_, emitted[BINDER_NAME], emitted[PRODUCT_NAME], board)
    return native, includes, cpp, core, generated_open


def stock_frontend(p103, stock, core):
    old = p103["stock_diagnostics"](stock, core, stock["DERIVED_SHA"])
    old_prefix, prefix = f"In instance '{p103['TOP']}.", f"In instance '{TOP}."
    def normalize(raw):
        return raw.replace(prefix, old_prefix)
    def check(raw):
        require(old_prefix not in raw and prefix in raw, "wrong_diagnostic_hierarchy", TOP)
        return old(normalize(raw))
    def negative(raw):
        return [*p103["inherited_diagnostic_controls"](stock, old, normalize(raw)),
                *parse_controls(check, {"historical_board_instance": normalize(raw)})]
    return check, negative


def native_commands(rs, stock, hdl, includes, cpp, top, unit):
    if unit:
        require(len(hdl) == 1 and hdl[0] == ROOT / SELECTOR_RTL and not includes and cpp == ROOT / UNIT_CPP,
                "unit_hardware_scope", top)
        common = ("--language", "1800-2012", "-DASSERTIONS", "--assert", "-Wall", "--top-module", top)
        return (("--lint-only", *common, "--Mdir", "lint.obj", *hdl),
                ("--cc", "--exe", "--output-split", "0", *common, "--Mdir", "obj",
                 "-CFLAGS", "-std=c++17 -O0 -g0", *hdl, cpp))
    require(len(includes) == 11 and len(stock["CONFIG_FLAGS"]) == 5, "wrong_stock_config", top)
    common = ("--language", "1800-2012", "-DSIMULATION", "-DNDEBUG", "-DASSERTIONS",
              *stock["CONFIG_FLAGS"], "--assert", "-Wall", "--top-module", top,
              *("-I" + str(p) for p in includes), "-Wno-fatal")
    return ((*common, "--lint-only", "--Mdir", "lint.obj", *hdl),
            (*common, "--cc", "--exe", "--output-split", "0", "--Mdir", "obj", "-CFLAGS", "-std=c++17", *hdl, cpp))


def model_opens(text, command, pins, generated, tool_paths, rs, proof, unit):
    c = " ".join(map(str, command))
    lines = text.splitlines()
    require([line for line in lines if re.match(r"^C\b", line)] == [f'C "{c}"'],
            "unbound_translation", "actual frontend top, flags, C++ or ordered source roles differ")
    tools = {tool_paths["verilator/" + name].resolve(strict=True): ("verilator/" + name, stamp)
             for name, stamp in rs["VERILATOR_OPENED"].items()}
    require(len(generated) == (0 if unit else 9) and not set(generated) & set(tools),
            "generated_source_role_alias", "exact fresh HDL or header roles must remain distinct")
    opened, stamps = {}, {}
    for line in lines:
        if not re.match(r"^S\b", line):
            continue
        fields = shlex.split(line)
        require(len(fields) == 9 and fields[0] == "S" and all(re.fullmatch("[0-9]+", x) for x in fields[1:7]),
                "invalid_model_source_record", "malformed actual Verilator source metadata")
        path = Path(fields[-1])
        require(str(path) == fields[-1], "noncanonical_model_path", path.name)
        if path.is_relative_to(ROOT):
            rel = path.relative_to(ROOT).as_posix()
            require(rel in pins and path.suffix in (".sv", ".vh")
                    and (not unit or rel == SELECTOR_RTL.as_posix()),
                    "unexpected_repository_open", path.name)
            role, expected = "repository/" + rel, pins[rel]
        elif path in generated:
            role, expected = generated[path]
        else:
            require(path in tools, "unexpected_tool_open", path.name)
            role, expected = tools[path]
        require(role not in opened and canonical(path).stat().st_size == int(fields[1]) and digest(path) == expected,
                "duplicate_or_changed_open", role)
        opened[role] = path
        stamps[role] = expected
    require(len(opened) == proof["opened_count"] and ledger(stamps) == proof["opened_ledger"],
            "opened_ledger_drift", "actual measured Verilator closure differs")
    return opened, stamps


def format_controls(check, text, top, cpp, unit):
    cmd = next(line for line in text.splitlines(keepends=True) if line.startswith("C "))
    row = next(line for line in text.splitlines(keepends=True) if line.startswith("S "))
    size = shlex.split(row)[1]
    cases = {
        "wrong_top_module": cmd.replace("--top-module " + top, "--top-module foreign_top", 1),
        "wrong_driver": cmd.replace(cpp.name, "foreign.cpp", 1),
        "different_cpp_standard": cmd.replace("-std=c++17", "-std=c++20", 1),
        "disabled_assertions": cmd.replace(" --assert", "", 1),
        "unbound_include": cmd.replace(" -Wall ", " -Wall -I/foreign ", 1),
    }
    if unit:
        cases.update(warn_waiver=cmd.replace(" -Wall ", " -Wall -Wno-fatal ", 1),
                     different_leaf=cmd.replace(SELECTOR_RTL.name, "foreign_selector.sv", 1))
    else:
        cases.update(warn_mode=cmd.replace(" -Wno-fatal", " -Wno-WIDTH", 1),
                     wrong_board=cmd.replace(SV_NAME, "foreign_board.sv", 1),
                     stale_binder=cmd.replace(BINDER_NAME, "foreign_binder.sv", 1),
                     stale_product=cmd.replace(PRODUCT_NAME, "foreign_product.sv", 1),
                     wrong_pair_owner=cmd.replace(PAIR_OWNER.name, "foreign_pair.sv", 1),
                     wrong_selector=cmd.replace(SELECTOR_RTL.name, "foreign_selector.sv", 1),
                     wrong_order=cmd.replace(PAIR_OWNER.name, "swap.sv").replace(
                         SELECTOR_RTL.name, PAIR_OWNER.name).replace("swap.sv", SELECTOR_RTL.name))
    return parse_controls(check, {
        **{k: text.replace(cmd, v, 1) for k, v in cases.items()},
        "extra_c_record": text + cmd, "extra_s_record": text + row, "missing_open": text.replace(row, "", 1),
        "different_input_size": text.replace(row, row.replace(size, str(int(size) + 1), 1), 1),
        "foreign_open": text.replace(row, row[:row.rindex(' "') + 2] + "/foreign.sv\"\n", 1),
    })


def compiler_roles(text, key, cpp, cpp_role, top, obj, tool_paths, rs, proof):
    tokens = shlex.split(text.replace("\\\n", " "))
    prefix = "V" + top
    target = cpp.stem if key == "driver" else prefix + "__ALL"
    require(tokens[:1] == [target + ".o:"], "wrong_compiler_target", key)
    runtime = {str(tool_paths[k]): k for k in rs["DRIVER_HEADERS"]}
    model_file = re.compile(re.escape(prefix) + r"[A-Za-z0-9_]*\.(?:cpp|h)")
    paths = {}
    for item in tokens[1:]:
        if key == "driver" and item == str(cpp):
            name, path = cpp_role, canonical(cpp)
        elif item in runtime:
            name, path = runtime[item], canonical(tool_paths[runtime[item]])
        else:
            require(model_file.fullmatch(item), "unbound_compiler_dependency", item)
            name, path = "obj/" + item, canonical(obj / item)
        require(name not in paths, "duplicate_compiler_dependency", name)
        paths[name] = path
    roles = list(paths)
    if key == "driver":
        require(roles == [cpp_role, "obj/" + prefix + ".h", *rs["DRIVER_HEADERS"]],
                "wrong_fixture_compiler_inputs", key)
    require(len(roles) == proof["dep_count"][key]
            and sha(("\n".join(roles) + "\n").encode("ascii")) == proof["normalized_deps"][key],
            "compiled_dependencies_drift", key)
    return roles, paths


def compile_model(probe, build_dir, top, cpp, cpp_role, report, labels, timeout, compiler, rs, tool_paths,
                  translate, pins, generated, proof, unit):
    probe.phase[0] = ("selector" if unit else "stock") + "-frontend-inputs"
    obj, prefix = build_dir / "obj", "V" + top
    model = {k: canonical(obj / value) for k, value in (
        ("classes", prefix + "_classes.mk"), ("makefile", prefix + ".mk"), ("manifest", prefix + "__verFiles.dat"),
    )}
    require(re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", model["classes"].read_bytes()) == [b"0"],
            "parallel_or_pch_build", top)
    model_sha = stable_paths(model)
    manifested = model["manifest"].read_bytes().decode("utf-8", "strict")
    bind = lambda raw: model_opens(raw, translate, pins, generated, tool_paths, rs, proof, unit)
    opened, opened_sha = bind(manifested)
    report.update(verilator_input_sha256=opened_sha, opened_input_ledger_sha256=proof["opened_ledger"],
                  verfiles_sha256=model_sha["manifest"], class_manifest_sha256=model_sha["classes"],
                  model_makefile_sha256=model_sha["makefile"],
                  rejected_manifest_controls=format_controls(bind, manifested, top, cpp, unit))
    probe.sample(reserve=True)
    make, cxx = compiler
    cxxarg = shlex.quote(str(cxx))
    probe.step(labels, (make, "-j1", "-f", prefix + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                        "CXX=" + cxxarg, "LINK=" + cxxarg), cwd=obj, timeout=timeout)
    require(not any(p.suffix in (".pch", ".gch") for p in build_dir.rglob("*"))
            and stable_paths(model) == model_sha, "changed_translation_or_pch", top)
    probe.phase[0] = ("selector" if unit else "stock") + "-compiler-dependencies"
    dep = {role: canonical(obj / name) for role, name in (
        ("driver", cpp.stem + ".d"), ("unity", prefix + "__ALL.d"),
    )}
    dep_sha, roles, rejected, compiled_inputs = stable_paths(dep), {}, {}, {}
    for key, path in dep.items():
        raw = path.read_bytes().decode("utf-8", "strict")
        parse = lambda text: compiler_roles(text, key, cpp, cpp_role, top, obj, tool_paths, rs, proof)
        roles[key], paths = parse(raw)
        compiled_inputs.update({key + "/" + name: p for name, p in paths.items()})
        ref = prefix + (".h" if key == "driver" else "__Syms.h")
        rejected[key] = parse_controls(parse, {
            "unexpected_generated_header": raw.replace(ref, "foreign_generated.h", 1),
            "extra_native_dependency": raw + "foreign_dependency.h\n",
            "unbound_runtime_header": raw.replace("verilated.h", "foreign_runtime.h", 1),
        })
    binary = canonical(obj / prefix)
    with binary.open("rb") as native:
        require(native.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "non_native_executable", top)
    report.update(cpp_dependency_roles=roles, cpp_dependency_manifest_sha256=dep_sha["driver"],
                  model_dependency_manifest_sha256=dep_sha["unity"], rejected_cpp_dependency_controls=rejected["driver"],
                  rejected_model_dependency_controls=rejected["unity"])
    watched = {**model, **dep, **opened, **compiled_inputs, "binary": binary}
    return binary, stable_paths(watched), watched


def selector_result(text):
    match = re.fullmatch(r"P105_SELECTOR_UNIT PASS checks=([1-9][0-9]*) cycles=([1-9][0-9]*) cases=([1-9][0-9]*)\n", text)
    require(match is not None, "invalid_selector_result", UNIT_TOP)
    result = dict(zip(("checks", "cycles", "cases"), map(int, match.groups())))
    require(result == UNIT_RESULT and sha(text.encode("ascii")) == UNIT_DIRECT["raw"],
            "changed_selector_trajectory", UNIT_TOP)
    return result


def selector(probe, receipt, pins, tools, tool_paths, stock, rs):
    directory = probe.out / "selector"
    directory.mkdir()
    verilator, make, cxx, _, _ = tools
    cpp = canonical(ROOT / UNIT_CPP)
    hdl = (canonical(ROOT / SELECTOR_RTL),)
    lint, translate = native_commands(rs, stock, hdl, (), cpp, UNIT_TOP, True)
    report = receipt["selector"]
    report.update(scope="Independent selector leaf on modeled ready/valid inputs only; no mounted stock, AXI, RS, or PHY execution credit.",
                  assertions_enabled=True, warning_count=0, artifact_cap_bytes=SELECTOR_CAP,
                  top=UNIT_TOP, cpp_role="repository/" + UNIT_CPP.as_posix(),
                  hdl_roles=[SELECTOR_RTL.as_posix()], bound_direct=UNIT_DIRECT)
    steps = ("selector-lint", "selector-translate", "selector-compile", "selector-simulate")
    for label, argv, seconds in zip(steps, (lint, translate), UNIT_TIMEOUT):
        probe.step(label, (verilator, *argv), cwd=directory, timeout=seconds)
    report["rejected_warning_controls"] = parse_controls(rs["no_diagnostics"], {
        "unit_verilator_warning": "%Warning-WIDTH: unexpected\n",
        "unit_verilator_error": "%Error: unexpected\n",
        "unit_host_warning": "fixture.cpp:1:3: warning: unexpected\n",
    })
    binary, watched, paths = compile_model(
        probe, directory, UNIT_TOP, cpp, report["cpp_role"], report, steps[2], UNIT_TIMEOUT[2], (make, cxx),
        rs, tool_paths, translate, pins, {}, UNIT_DIRECT, True,
    )
    result = probe.step(steps[3], (binary,), cwd=directory, timeout=UNIT_TIMEOUT[3])
    report["counts"] = selector_result(result)
    report["rejected_result_controls"] = parse_controls(selector_result, {
        "missing": "", "duplicate": result + result, "extra": result + "failure\n",
        "noncanonical_count": result.replace("checks=", "checks=0", 1),
        "altered_count": result.replace("cases=10", "cases=11", 1),
        "different_prefix": result.replace("P105_SELECTOR_UNIT", "P105_STOCK", 1),
    })
    report.update(binary_sha256=watched["binary"],
                  stdout_sha256=probe.steps[steps[3]]["log_sha256"],
                  steps={label.removeprefix("selector-"): probe.steps[label] for label in steps})
    require(stable_paths(paths) == watched, "changed_selector_artifact", UNIT_TOP)
    return paths, watched


def expected_stdout(mode):
    return MODE_PREFIX[mode] + "".join(f" {key}={value}" for key, value in RESULTS[mode].items()) + "\n"


def native_results(mode, text):
    expected = RESULTS[mode]
    pattern = re.escape(MODE_PREFIX[mode]) + "".join(f" {key}=(0|[1-9][0-9]*)" for key in expected) + r"\n"
    match = re.fullmatch(pattern, text)
    require(match is not None, "invalid_native_result_record", mode)
    row = dict(zip(expected, map(int, match.groups())))
    require(row == expected and sha(text.encode("ascii")) == NATIVE_STDOUT_SHA256[mode],
            "changed_exact_native_trajectory", mode)
    require(row["mounts"] == 1 and row["checks"] > 0 and 0 < row["cycles"] < 18000,
            "bounded_result_witness", mode)
    refs = [row[f"ref{i}"] for i in range(4)]
    if mode == "wrong_first":
        allow = {"checks", "cycles", "mounts", "cold_early_w", *(f"ref{i}" for i in range(4))}
        require(refs == [1, 1, 1, 1] and row["cold_early_w"] > 0 and all(v == 0 for k, v in row.items() if k not in allow),
                "closed_rs_mode_admitted_work", mode)
        return row
    require(row["aw_a"] == row["aw_b"] == row["actual_b_a"] == row["actual_b_b"] == 1
            and row["c0_final_a"] == row["c0_final_b"] == 2 and row["same_id_aw_hold"] >= 11
            and row["reserve_b"] == row["bind_b"] == row["loan_b"] == 1
            and row["source_a_samples"] >= 8 and row["cold_early_w"] == 0,
            "unproven_prior_original_acceptance_or_residency", mode)
    if mode == "mounted":
        require(row["reserve_a"] == row["bind_a"] == row["loan_a"] == row["clear_a"] == row["clear_b"]
                == row["release_a"] == row["release_b"] == row["old_dcr"] == 1 and row["prebind_hold"] >= 11
                and row["paid_a0"] == row["paid_a2"] == row["paid_b0"] == row["paid_b2"]
                == row["decoded_a"] == row["decoded_b"] == 72
                and row["payload_a"] == row["payload_b"] == 10
                and row["stock_waits"] == row["stock_txbar"] == row["stock_wakes"] == row["stock_loads"]
                == row["owner_drains"] == 4 and row["group_retires"] == 2
                and row["bank_commits"] == 36 and row["phy_reads"] == 24 and row["phy_writes"] == 8
                and row["native_returns"] == row["guard_admits"] == 32 and row["phy_errors"] == 0,
                "serial_selected_stock_retire_or_reuse_drift", mode)
    else:
        require(row["payload_b"] == 6 and row["decoded_b"] == 37 and row["paid_b0"] == row["paid_b2"] == 32
                and row["bank_commits"] == 8 and row["owner_drains"] == 2
                and row["native_returns"] == row["guard_admits"] == 14 and row["phy_errors"] == 1
                and row["phy_reads"] == 8 and row["phy_writes"] == 6
                and row["reserve_a"] == row["bind_a"] == row["loan_a"] == row["payload_a"] == row["decoded_a"]
                == row["paid_a0"] == row["paid_a2"] == row["clear_a"] == row["clear_b"]
                == row["stock_waits"] == row["stock_txbar"] == row["stock_wakes"] == row["stock_loads"]
                == row["release_a"] == row["release_b"] == row["group_retires"] == 0,
                "failed_selected_media_promoted_peer_or_unpaid_prefix", mode)
    return row


def result_controls(mode, text):
    portions = [f"{k}={v}" for k, v in RESULTS[mode].items()]
    return parse_controls(lambda raw: native_results(mode, raw), {
        "missing": "", "duplicate": text + text, "extraneous_output": text + "failure\n",
        "missing_lf": text.rstrip("\n"), "crlf": text.replace("\n", "\r\n"),
        "wrong_key": text.replace(" checks=", " other_checks=", 1),
        "duplicate_key": text.replace(" checks=", " cycles=", 1),
        "leading_zero": text.replace(" checks=", " checks=0", 1),
        "signed_decimal": text.replace(" checks=", " checks=+", 1),
        "reordered": MODE_PREFIX[mode] + " " + " ".join([portions[1], portions[0], *portions[2:]]) + "\n",
        **{"other_mode_" + other: expected_stdout(other) for other in MODE_ORDER if other != mode},
        **{f"changed_{k}": text.replace(f" {k}={v}", f" {k}={v+1}", 1) for k, v in RESULTS[mode].items()},
    })


def verify(args, out, receipt, phase):
    phase[0] = "pins"
    sha_pins = (P103_POLICY_SHA256, ANCESTOR_LEDGER_SHA256, SOURCE_LEDGER_SHA256, PAIR_SHA256,
                PAIR_MANIFEST_SHA256, PRODUCT_SHA256, BINDER_SHA256, PRODUCT_MANIFEST_SHA256,
                *(v for row in FIXTURE_PINS.values() for v in row[1:]), *NEW_PINS.values(), *NATIVE_STDOUT_SHA256.values())
    sha_pins += tuple(v for proof in (DIRECT, UNIT_DIRECT)
                      for v in (proof["binary"], proof["archive"], proof["verfiles"], proof["opened_ledger"],
                                *proof["frontend"].values(), *proof["build"].values(), *proof["direct_deps"].values(),
                                *proof["normalized_deps"].values()))
    require(all(re.fullmatch("[0-9a-f]{64}", v) for v in (*sha_pins, UNIT_DIRECT["raw"]))
            and all(re.fullmatch("[0-9a-f]{40}", DIRECT[k]) for k in ("source", "tree", "parent"))
            and tuple(RESULTS) == tuple(NATIVE_STDOUT_SHA256) == MODE_ORDER
            and all(len(r) == 48 and tuple(r) == tuple(RESULTS["mounted"]) for r in RESULTS.values())
            and all(set(proof["dep_count"]) == set(proof["direct_deps"]) == set(proof["normalized_deps"]) == {"driver", "unity"}
                    for proof in (DIRECT, UNIT_DIRECT)),
            "unsealed_native_baseline", TOP)
    policies, pins, tracked_paths, sources = lineage_and_sources()
    p103, snappy, host, stock, rs = policies
    tools, tool_paths, tool_sha = rs["configure_tools"](args)
    verilator, make, cxx, git, python = tools
    require(len(tool_sha) == 17 and tool_sha.keys() == tool_paths.keys(), "wrong_pinned_tool_inventory", TOP)
    receipt.update(
        tool_sha256=tool_sha, source_sha256=sources, source_ledger_sha256=SOURCE_LEDGER_SHA256,
        ancestor_policy_sha256=({P103_POLICY.as_posix(): P103_POLICY_SHA256}
                                | p103["POLICY_PIN"] | snappy["HOST_POLICY_PIN"] | host["ANCESTORS"]),
        ancestor_ledger_sha256=ANCESTOR_LEDGER_SHA256,
        frozen_stock_dependency_sha256=stock["FROZEN_SHA256"],
        frozen_stock_candidate_hdl_sha256=stock["RTL_SHA256"],
        frozen_rs_dependency_sha256=rs["SOURCE_LEDGER_SHA256"],
        inherited_warning_baseline={
            "count": len(stock["STOCK_RECORDS"]), "records": stock["STOCK_RECORDS"], "steps": ["lint", "translate"],
            "nonfatal_transport": True, "full_normalized_block_sha256": p103["WARNING_BLOCK_ORDER"],
        },
        assertion_flags=["-DASSERTIONS", "--assert"], stock_config_flags=list(stock["CONFIG_FLAGS"]),
        verilator_version=rs["VERILATOR_VERSION"],
        storage={"free_floor_bytes": rs["FLOOR"], "required_initial_free_bytes": rs["START"],
                 "sampled_abort_bytes": rs["ABORT"], "artifact_cap_bytes": rs["CAP"],
                 "sample_interval_seconds": rs["POLL_SECONDS"]},
    )
    plan = step_plan(p103)
    probe = Probe(out, rs, receipt, phase, plan)
    head = p103["clean_head"](probe, git, "before")
    receipt["checkout_head"] = head
    files = probe.step("git-tracked", (git, "--no-optional-locks", "-C", ROOT, "ls-files", "--error-unmatch",
                                       "--", *sorted(tracked_paths)), timeout=15).splitlines()
    require(len(files) == len(set(files)) == len(tracked_paths) and set(files) == set(tracked_paths),
            "untracked_bound_source", TOP)
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) == rs["VERILATOR_VERSION"] + "\n",
            "wrong_tool_version", TOP)
    selector_paths, selector_hashes = selector(probe, receipt, pins, tools, tool_paths, stock, rs)

    project = host["Project"](probe, python)
    hdl, includes, cpp, core, generated_open = prepare(project, pins, policies)
    generated = project.generated_ledger()
    require(len(project.generated) == 35 and len(generated) == 53, "generated_role_count", TOP)
    receipt["generated_source_sha256"] = generated
    receipt["generated_fixture_sha256"] = {name: generated[name] for name in
                                           ("p105-board/" + SV_NAME, "p105-cpp/" + CPP_NAME)}
    receipt["configured_header_sha256"] = stock["CONFIGURED_HEADER_SHA256"]
    lint, translate = native_commands(rs, stock, hdl, includes, cpp, TOP, False)
    check_stock, stock_rejections = stock_frontend(p103, stock, core)
    warning_logs = {
        label: probe.step(label, (verilator, *argv), timeout=timeout, stock_policy=check_stock)
        for label, argv, timeout in zip(("lint", "translate"), (lint, translate), STOCK_TIMEOUT[:2])
    }
    receipt["rejected_warning_controls"] = {label: stock_rejections(log) for label, log in warning_logs.items()}
    compiled = {p: (p.relative_to(out).as_posix(), generated[p.relative_to(out).as_posix()]) for p in generated_open}
    def roleof(path):
        return path.relative_to(ROOT if path.is_relative_to(ROOT) else out).as_posix()
    receipt["verilator_command_binding"] = {
        "hdl_top": TOP, "ordered_hdl": [roleof(p) for p in hdl], "ordered_includes": [roleof(p) for p in includes],
        "cpp": roleof(cpp), "cpp_sha256": digest(cpp), "cpp_standard": "c++17",
    }
    binary, mounted_hashes, mounted_paths = compile_model(
        probe, out, TOP, cpp, roleof(cpp), receipt, "compile", STOCK_TIMEOUT[2], (make, cxx),
        rs, tool_paths, translate, pins, compiled, DIRECT, False,
    )
    require(mounted_hashes["binary"] != selector_hashes["binary"], "aliased_stock_and_selector_executable", TOP)
    for mode in MODE_ORDER:
        label, argv = MODE_LOG[mode], MODE_ARGS[mode]
        require(digest(binary) == mounted_hashes["binary"], "changed_shared_native_model", mode)
        raw = probe.step(label, (binary, *argv), timeout=STOCK_TIMEOUT[3])
        counts = native_results(mode, raw)
        rejected = result_controls(mode, raw)
        require(digest(binary) == mounted_hashes["binary"], "changed_shared_native_model", mode)
        info = probe.steps[label]
        receipt["modes"][mode] = {"argv": list(argv), "counts": counts, "steps": {"simulate": info},
                                 "stdout_sha256": info["log_sha256"], "binary_sha256": mounted_hashes["binary"],
                                 "rejected_result_controls": rejected}
    require(tuple(receipt["modes"]) == MODE_ORDER and p103["clean_head"](probe, git, "after") == head,
            "changed_checkout_or_modes", TOP)
    phase[0] = "postflight"
    project.postflight()
    probe.sample()
    require(tuple(probe.steps) == plan and probe.call_index == len(plan) and stable_paths(tracked_paths) == sources
            and stable_paths(tool_paths) == tool_sha and stable_paths(mounted_paths) == mounted_hashes
            and stable_paths(selector_paths) == selector_hashes
            and all(digest(out / record["log"]) == record["log_sha256"] for record in probe.steps.values()),
            "changed_bound_artifact", "checked source, generated proof, log, or executable changed")
    receipt.update(assertions_enabled=True, binary_sha256=mounted_hashes["binary"],
                   counts={m: receipt["modes"][m]["counts"] for m in MODE_ORDER},
                   rejected_result_controls={m: receipt["modes"][m]["rejected_result_controls"] for m in MODE_ORDER})


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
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
        "scope": "Three processes use one stock-model executable; the separate selector unit uses its own model. "
                 "Real serial original AW/W/W/B fills two independent sources in one guarded four-lane RS1 domain. "
                 "The single actual stock pair takes B before A despite descending source epochs; new stock-group "
                 "epochs, role sequences and old barrier phases are independent. Both successful groups retain "
                 "their actual matching board/firmware, descriptor, Snappy, stock WAIT/TXBAR/wake, distinct "
                 "LMEM loads, owner drains, native group retire and checked selected release. A real first upper B "
                 "READ error instead reports actual 32/0/32 committed bytes, parks selected B and leaves A resident "
                 "with no A read or release. Cold mode accepts one wrong-format declaration, blocks tested demand, "
                 "and emits modeled REF on all four lanes. "
                 "Selector-only checks do not count as stock execution. No simultaneous stock groups, defaults, "
                 "coherence, reset recovery, or physical HBM claim.",
        "mode_order": list(MODE_ORDER), "modes": {}, "steps": {}, "selector": {},
        "bound_direct_source": DIRECT["source"], "bound_direct_tree": DIRECT["tree"], "bound_direct_parent": DIRECT["parent"],
        "bound_direct_model_sha256": DIRECT["binary"], "bound_direct_verfiles_sha256": DIRECT["verfiles"],
        "bound_direct_cpp_dependency_sha256": DIRECT["direct_deps"]["driver"],
        "bound_direct_model_dependency_sha256": DIRECT["direct_deps"]["unity"],
        "bound_direct_archive_sha256": DIRECT["archive"], "bound_direct_frontend_sha256": DIRECT["frontend"],
        "bound_direct_build_sha256": DIRECT["build"], "bound_direct_stdout_sha256": NATIVE_STDOUT_SHA256,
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
    print(f"Selected modeled stock Snappy sources {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
