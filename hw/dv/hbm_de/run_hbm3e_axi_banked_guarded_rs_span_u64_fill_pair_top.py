#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rebuild the modeled serial AXI upload with two independently resident RS source loans."""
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
TARGET = "hbm3e_axi_banked_guarded_rs_span_u64_fill_pair_top"
TOP = "tb_" + TARGET
SV_NAME = TOP + ".sv"
CPP = DV / (TOP + ".cpp")
RS_REF = DV / "p102_rs_codeword_ref.hpp"
RUNNER = DV / ("run_" + TARGET + ".py")
FILL_POLICY = DV / "run_hbm3e_axi_banked_guarded_rs_span_u64_fill_top.py"
BURST_POLICY = DV / "run_hbm3e_axi_banked_guarded_rs_span_u64_fill_burst_top.py"
PAIR_OWNER = Path("hw/rtl/dxa/v2/VX_dxa_v2_guarded_host_fill_pair.sv")
PRODUCT_GENERATOR = Path("hw/scripts/derive_hbm3e_axi_banked_guarded_rs_span_u64_fill_pair.py")
BOARD_GENERATOR = DV / "derive_p104_axi_banked_rs_fill_pair_board.py"
POLICY_PINS = {
    FILL_POLICY.as_posix(): "aeae7743bb4fbc26e6eaf8e4b3d5f9bb2ba9648e829f8aa660ba8b5531537840",
    BURST_POLICY.as_posix(): "06ba2cd8b206cff4972f7acb61f750ff3cda34fda26a5374008736c0989e1676",
}
NEW_PINS = {
    "hw/dv/hbm_de/tb_hbm3e_axi_banked_guarded_rs_span_u64_fill_pair_top.cpp": "25bcb452cdf49707367031d34d906eed78b677f2a31d8e4c088c29e639ead231",
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_host_fill_pair.sv": "14bf14d78e0644e331792cc665f5ad47a70ac7b4dc2c6b0dd5de8dc5375631b6",
    "hw/scripts/derive_hbm3e_axi_banked_guarded_rs_span_u64_fill_pair.py": "78ff6e08aef02ca87790def0bb80d966f846300982384eda9214c2075e48c87b",
    "hw/dv/hbm_de/derive_p104_axi_banked_rs_fill_pair_board.py": "8afc76c6da1cc0a6917504156eeb006220fd49e7d4ec45132f07cc6a6b6d64e1"
}
ANCESTOR_LEDGER_SHA256 = "140b3fd1d293a972c40d908fc52046ec1e978dfce04e1c1a5c32ff37b175802e"
SOURCE_LEDGER_SHA256 = "6cc256c096003ded092adcbb1d0ca0b52f2e40a85b280c2f4776f4b50d7fa516"
OPENED_LEDGER_SHA256 = "711ae8c6da8920536e4358fa1a40127d0563311927a5f7612325470c027585fc"
OPENED_COUNT = 26
PRODUCT_NAME = "VX_" + TARGET + ".sv"
PRODUCT_SHA256 = "81944bdecaca2aeeaad3c461fa7acc82011a308795c13f6be6907e5f73b6c24d"
PRODUCT_MANIFEST = "p104-pair-projection.json"
PRODUCT_MANIFEST_SHA256 = "49b60421006e0905c88f947515947a0c77c39dde1e6f2bfdfe2c6c3304cc7570"
SV_SHA256 = "b30bc4b41616b0f471ceaeeab190045b4efe3de22a451a4d2cd90532638268ea"
SV_STDOUT_SHA256 = "f944b61d8c3878dad1d5050ff1fd92d003dada45a6e3d027923e9da2912a4be5"
CPP_DEP_COUNTS = {
    "driver": 8,
    "unity": 20
}
NORMALIZED_DEP_SHA256 = {
    "driver": "223628e6e0fe27cdf85a0f45e188caefde0014020fe3b6e88569fcb692405de3",
    "unity": "edc95e76cb256e5dd90d8929a9f7157ef335bcbcfbc6dfdda2334f5a56410cd5"
}
DIRECT_SOURCE = "425abdc477dd6ba69717bd011655efc554d3a2aa"
DIRECT_TREE = "01a1b070e7eab8e13c8ae45200d55866e2cd6e3d"
DIRECT_PARENT = "99255d1c4bbbdb04343d920fe193a942a9c7337b"
DIRECT_BINARY_SHA256 = "57c6fd1f8dad8f670b3e7b1ab8c397dd7dd9e99968b48c3f1f18e42da848bbbc"
DIRECT_VERFILES_SHA256 = "722525a988b6bde0a6d2bf0bf7b7dd041c6ed3ea886e04f382ec156f225fa862"
DIRECT_ARCHIVE_SHA256 = "100b93933833d46c685e7200aee2982aad21f9083412f42c77cca5ec0374861f"
DIRECT_DEP_SHA256 = {
    "driver": "a9b4ec651ac7ac8fe66b6e5b27dd387bd4da9e32edc4d0492106e872e880178b",
    "unity": "3605765207cac404cabc29e1e92db986594dc01c0082fa8ba002c85520e44f25"
}
DIRECT_FRONTEND_SHA256 = {
    "lint": "6f9f229df75dd60eb7b75f4a6eb5854c021cfc01b11df002364fc749e196918b",
    "translate": "e8d61f2e0b19d13cb4f614a47d388b2c15305ce3e331d0755320a99b538a0c25"
}
DIRECT_BUILD_SHA256 = {
    "serial_compile": "c9962bed4adc183a13044a3a666979c2fa55c0c8e51dbac3b03e868c7e21e977",
    "classes": "9935104383e8f74b75ff9b2265aa6075f1dbd977262b2be80ce35ed2419ddbaf"
}
MODE_ORDER = ("mounted", "upper_b_media_error", "wrong_first")
MODE_ARGS = {mode: () if mode == "mounted" else ("--" + mode.replace("_", "-"),) for mode in MODE_ORDER}
MODE_LOG = {mode: "simulate-" + mode.replace("_", "-") for mode in MODE_ORDER}
MODE_PREFIX = {mode: "PASS " + TARGET.removesuffix("_top") + "_" + mode for mode in MODE_ORDER}
NATIVE_STDOUT_SHA256 = {
    "mounted": "efc219a20a06d325a81ce1e3e7ad65eb47edc66eac5a1e513ab9375324338164",
    "upper_b_media_error": "711de17bdbf81b155bf9e03e9337c06997af7379590e89dbe9dbdf5be773308e",
    "wrong_first": "7123860b4433973a536b38a5186a09f10cd8c60f2ce428c0f11714469d89ae21"
}
RESULTS = {
    "mounted": {
        "checks": 16285,
        "cycles": 557,
        "mounts": 1,
        "simultaneous_arm": 1,
        "arm_a": 2,
        "arm_b": 1,
        "aw_a": 1,
        "aw_b": 1,
        "same_id_aw_hold": 11,
        "w_a": 2,
        "w_b": 2,
        "b_a": 1,
        "b_b": 1,
        "b_hold_a": 11,
        "b_hold_b": 182,
        "capture_a": 2,
        "capture_b": 2,
        "c0_req_a": 2,
        "c0_req_b": 2,
        "c0_rsp_a": 2,
        "c0_rsp_b": 2,
        "clean_a": 2,
        "clean_b": 2,
        "phy_hold_a0": 7,
        "phy_hold_a1": 9,
        "phy_hold_b0": 37,
        "phy_hold_b1": 9,
        "loan_a": 1,
        "loan_b": 1,
        "loan_hold_a": 71,
        "loan_hold_b": 9,
        "a_offer_during_b_lower": 15,
        "b_loan_with_a": 1,
        "release_take_a": 1,
        "release_take_b": 1,
        "release_a": 1,
        "release_b": 1,
        "release_b_with_a": 1,
        "release_a_with_b_parked": 0,
        "parked_hold": 0,
        "b_mask": 0,
        "b_prefix": 0,
        "scalar_b_a": 1,
        "scalar_b_b": 1,
        "span_denials": 296,
        "read_while_b_held": 4,
        "phy_reads": 4,
        "phy_writes": 4,
        "phy_write_paid": 4,
        "phy_errors": 0,
        "ref0": 11,
        "ref1": 11,
        "ref2": 11,
        "ref3": 11
    },
    "upper_b_media_error": {
        "checks": 14172,
        "cycles": 487,
        "mounts": 1,
        "simultaneous_arm": 1,
        "arm_a": 1,
        "arm_b": 1,
        "aw_a": 1,
        "aw_b": 1,
        "same_id_aw_hold": 11,
        "w_a": 2,
        "w_b": 2,
        "b_a": 1,
        "b_b": 1,
        "b_hold_a": 11,
        "b_hold_b": 127,
        "capture_a": 2,
        "capture_b": 2,
        "c0_req_a": 2,
        "c0_req_b": 2,
        "c0_rsp_a": 2,
        "c0_rsp_b": 2,
        "clean_a": 2,
        "clean_b": 1,
        "phy_hold_a0": 7,
        "phy_hold_a1": 9,
        "phy_hold_b0": 16,
        "phy_hold_b1": 9,
        "loan_a": 1,
        "loan_b": 0,
        "loan_hold_a": 71,
        "loan_hold_b": 0,
        "a_offer_during_b_lower": 15,
        "b_loan_with_a": 0,
        "release_take_a": 1,
        "release_take_b": 0,
        "release_a": 1,
        "release_b": 0,
        "release_b_with_a": 0,
        "release_a_with_b_parked": 1,
        "parked_hold": 22,
        "b_mask": 1,
        "b_prefix": 64,
        "scalar_b_a": 0,
        "scalar_b_b": 0,
        "span_denials": 226,
        "read_while_b_held": 4,
        "phy_reads": 4,
        "phy_writes": 4,
        "phy_write_paid": 3,
        "phy_errors": 1,
        "ref0": 10,
        "ref1": 10,
        "ref2": 10,
        "ref3": 10
    },
    "wrong_first": {
        "checks": 1823,
        "cycles": 64,
        "mounts": 1,
        "simultaneous_arm": 0,
        "arm_a": 0,
        "arm_b": 0,
        "aw_a": 0,
        "aw_b": 0,
        "same_id_aw_hold": 0,
        "w_a": 0,
        "w_b": 0,
        "b_a": 0,
        "b_b": 0,
        "b_hold_a": 0,
        "b_hold_b": 0,
        "capture_a": 0,
        "capture_b": 0,
        "c0_req_a": 0,
        "c0_req_b": 0,
        "c0_rsp_a": 0,
        "c0_rsp_b": 0,
        "clean_a": 0,
        "clean_b": 0,
        "phy_hold_a0": 0,
        "phy_hold_a1": 0,
        "phy_hold_b0": 0,
        "phy_hold_b1": 0,
        "loan_a": 0,
        "loan_b": 0,
        "loan_hold_a": 0,
        "loan_hold_b": 0,
        "a_offer_during_b_lower": 0,
        "b_loan_with_a": 0,
        "release_take_a": 0,
        "release_take_b": 0,
        "release_a": 0,
        "release_b": 0,
        "release_b_with_a": 0,
        "release_a_with_b_parked": 0,
        "parked_hold": 0,
        "b_mask": 0,
        "b_prefix": 0,
        "scalar_b_a": 0,
        "scalar_b_b": 0,
        "span_denials": 0,
        "read_while_b_held": 0,
        "phy_reads": 0,
        "phy_writes": 0,
        "phy_write_paid": 0,
        "phy_errors": 0,
        "ref0": 1,
        "ref1": 1,
        "ref2": 1,
        "ref3": 1
    }
}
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


def canonical(path):
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical_file", str(path))
    return path


def fingerprints(paths):
    return {name: digest(canonical(path)) for name, path in paths.items()}


def ledger(pins):
    return sha("".join(f"{role}\t{stamp}\n" for role, stamp in sorted(pins.items())).encode("ascii"))


def pinned_policy(path):
    # Trust only exact checked-in bytes, never a module found through PYTHONPATH.
    raw = canonical(ROOT / path).read_bytes()
    require(sha(raw) == POLICY_PINS[path.as_posix()], "ancestor_policy_drift", path.name)
    module = {"__file__": str(ROOT / path), "__name__": "_p104_frozen_" + path.stem}
    exec(compile(raw, str(ROOT / path), "exec", dont_inherit=True), module)
    require(module["ROOT"] == ROOT, "ancestor_checkout_drift", path.name)
    return module


def source_inventory(fill, burst):
    # P102's source proof is reproduced without needing its old standalone C++.
    former = fill["FROZEN_PINS"] | fill["NEW_PINS"]
    require(len(former) == 43 and ledger(former) == fill["SOURCE_LEDGER_SHA256"]
            and ledger(fill["FROZEN_PINS"]) == fill["FROZEN_SHA256"]
            and burst["POLICY_PIN"] == {FILL_POLICY.as_posix(): POLICY_PINS[FILL_POLICY.as_posix()]},
            "fill_policy_drift", TOP)
    earlier_cpp = {fill[key].as_posix() for key in ("P80_DRIVER", "P82_DRIVER", "P83_DRIVER",
                  "P90_CPP_GENERATOR", "P91_CPP_GENERATOR", "P92_CPP_GENERATOR", "P93_CPP_GENERATOR",
                  "P94_CPP_GENERATOR", "CPP_GENERATOR")}
    require(len(earlier_cpp) == 9 and earlier_cpp <= former.keys(), "ancestor_fixture_drift", TOP)
    p102_ancestors = {role: stamp for role, stamp in former.items() if role not in earlier_cpp}
    p102_ancestors |= burst["POLICY_PIN"]
    p102 = p102_ancestors | burst["NEW_PINS"]
    require(len(p102_ancestors) == 35 and ledger(p102_ancestors) == burst["ANCESTOR_LEDGER_SHA256"]
            and p102_ancestors.keys().isdisjoint(burst["NEW_PINS"])
            and len(p102) == 41 and ledger(p102) == burst["SOURCE_LEDGER_SHA256"]
            and burst["CPP"].as_posix() in p102 and burst["RS_REF"] == RS_REF,
            "burst_recipe_drift", TOP)
    predecessors = {role: stamp for role, stamp in p102.items() if role != burst["CPP"].as_posix()}
    predecessors[BURST_POLICY.as_posix()] = POLICY_PINS[BURST_POLICY.as_posix()]
    require(len(predecessors) == 41 and ledger(predecessors) == ANCESTOR_LEDGER_SHA256
            and predecessors.keys().isdisjoint(NEW_PINS)
            and set(NEW_PINS) == {p.as_posix() for p in (PAIR_OWNER, PRODUCT_GENERATOR, BOARD_GENERATOR, CPP)},
            "pair_source_roles_drift", TOP)
    pins = predecessors | NEW_PINS
    require(len(pins) == 45 and ledger(pins) == SOURCE_LEDGER_SHA256
            and RUNNER.as_posix() not in pins, "unsealed_source_inventory", TOP)
    paths = {role: ROOT / role for role in (*pins, RUNNER.as_posix())}
    observed = fingerprints(paths)
    require({role: observed[role] for role in pins} == pins and len(observed) == 46,
            "source_bytes_changed", TOP)
    return pins, paths, observed


def step_plan(burst):
    base = burst["STEP_PLAN"]
    lo, hi = base.index("derive-p91-product"), base.index("derive-p102-board") + 1
    require(len(base) == 35 and hi - lo == 21 and base[:lo] == (
            "git-root-before", "git-head-before", "git-status-before", "verilator-version"),
            "ancestor_step_order_drift", TOP)
    plan = (*base[:3], "git-tracked", base[3], *base[lo:hi], "derive-p104-product",
            "derive-p104-product-manifest", "derive-p104-board", "lint", "translate", "compile",
            *(MODE_LOG[mode] for mode in MODE_ORDER), *base[-3:])
    require(len(plan) == len(set(plan)) == 38, "ambiguous_step_plan", TOP)
    return plan


class Probe:
    """Bounded, serial, source-bound subprocess execution with single-use logs."""

    def __init__(self, out, fill, receipt, phase, plan):
        self.out, self.fill, self.receipt, self.phase, self.plan = out, fill, receipt, phase, plan
        self.steps, self.call_index = receipt["steps"], 0
        self.env = dict(os.environ, LC_ALL="C", PYTHONDONTWRITEBYTECODE="1",
                        CCACHE_DISABLE="1", TMPDIR=str(out / "tmp"))
        denied = {
            "MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES", "OBJCACHE", "CC", "CXX", "CFLAGS",
            "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH", "C_INCLUDE_PATH",
            "COMPILER_PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "LIBRARY_PATH", "BASH_ENV", "ENV",
            "PYTHONPATH", "PYTHONHOME",
        }
        for key in tuple(self.env):
            if key in denied or key.startswith(("VERILATOR_", "BASH_FUNC_", "GIT_")):
                self.env.pop(key)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        self.sample(reserve=True)
        (out / "tmp").mkdir()

    def sample(self, reserve=False):
        free, size = self.fill["disk_sample"](self.out)
        state = self.receipt["storage"]
        state.setdefault("initial_available_bytes", free)
        state["minimum_sampled_available_bytes"] = min(state.get("minimum_sampled_available_bytes", free), free)
        state["maximum_sampled_artifact_bytes"] = max(state.get("maximum_sampled_artifact_bytes", size), size)
        state["last_sampled_available_bytes"] = free
        floor = self.fill["START"] if reserve else self.fill["ABORT"]
        require(free >= floor and size <= self.fill["CAP"], "storage_envelope",
                f"{free} available bytes, {size} allocated bytes")

    def step(self, name, argv, *, cwd=None, timeout=60, exact_stdout=None):
        self.phase[0] = name
        require(self.call_index < len(self.plan) and self.plan[self.call_index] == name and name not in self.steps,
                "unplanned_step", name)
        self.call_index += 1
        self.sample()
        log, start, child = self.out / (name + ".log"), time.monotonic(), None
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
                            child.wait(timeout=min(remaining, self.fill["POLL_SECONDS"]))
                        except subprocess.TimeoutExpired:
                            pass
                    require(not self.fill["group_exists"](child.pid), "unsettled_tool_group", name)
                finally:
                    if child.poll() is None or self.fill["group_exists"](child.pid):
                        self.fill["stop_group"](child)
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
        if exact_stdout is None:
            self.fill["no_diagnostics"](text)
        else:
            require(sha(raw) == exact_stdout, "exact_projection_stdout_drift", name)
        return text


def prepare(project, fill, burst, pins):
    span, engine, filtered, earlier_top, earlier_board = burst["prepare"](project, fill, pins)
    pair = ROOT / PAIR_OWNER
    sources = ((earlier_top, burst["PRODUCT_SHA256"]), (pair, pins[PAIR_OWNER.as_posix()]),
               (filtered, burst["FILTER_SHA256"]))
    argv = (project.python, "-B", ROOT / PRODUCT_GENERATOR, "--source", earlier_top,
            "--pair-owner", pair, "--burst-filter", filtered)
    rendered = project.probe.step("derive-p104-product", argv, exact_stdout=PRODUCT_SHA256)
    report = project.probe.step("derive-p104-product-manifest", (*argv, "--manifest"),
                                exact_stdout=PRODUCT_MANIFEST_SHA256)
    require(json.loads(report) == {
        "format_version": 1, "inverse_verified": True, "recipe": "mounted-axi-rs-span-host-fill-pair-v1",
        "source_sha256": {path.name: stamp for path, stamp in sources},
        "artifact": {"filename": PRODUCT_NAME, "sha256": PRODUCT_SHA256},
    }, "pair_projection_manifest_drift", TOP)
    directory = project.out / "p104-prod"
    directory.mkdir()
    for name, payload in ((PRODUCT_NAME, rendered), (PRODUCT_MANIFEST, report)):
        with (directory / name).open("xb") as stream:
            stream.write(payload.encode("utf-8"))
    product = project.remember(directory, {
        PRODUCT_NAME: PRODUCT_SHA256, PRODUCT_MANIFEST: PRODUCT_MANIFEST_SHA256,
    })[PRODUCT_NAME]
    board = project.fixture("derive-p104-board", BOARD_GENERATOR, (earlier_board,), "p104-board",
                            (SV_NAME, SV_SHA256, SV_STDOUT_SHA256))
    return span, engine, filtered, product, board


def native_commands(fill, burst, span, engine, filtered, product, board, cpp, ref):
    hdl = (*(ROOT / role for role in fill["RTL_PREFIX"]), span, engine,
           ROOT / fill["MOUNTED_U64"], filtered, ROOT / burst["OWNER"], ROOT / PAIR_OWNER, product, board)
    require(len(hdl) == len(set(hdl)) == 23 and all(TOOL_PATH.fullmatch(str(p)) for p in (*hdl, cpp, ref))
            and cpp == ROOT / CPP and ref == ROOT / RS_REF and ref.parent == cpp.parent,
            "invalid_explicit_hdl_or_driver", TOP)
    shaped = (*fill["COMMON"], "--top-module", TOP, *hdl)
    lint = ("--lint-only", *shaped, "--Mdir", "lint.obj")
    translate = ("--cc", "--exe", "--output-split", "0", *shaped, "--Mdir", "obj", "-CFLAGS", "-std=c++17", cpp)
    return lint, translate, hdl


def expected_native_opens(hdl, pins, generated, out, tool_paths, fill):
    roles = {}
    for path in hdl:
        if path.is_relative_to(ROOT):
            name = path.relative_to(ROOT).as_posix()
            require(name in pins and path.suffix == ".sv", "undeclared_repo_hdl", name)
            roles[path] = ("repository/" + name, pins[name])
        else:
            require(path.is_relative_to(out), "unbound_generated_unit", path.name)
            name = path.relative_to(out).as_posix()
            require(name in generated and path.suffix == ".sv", "unknown_generated_unit", name)
            roles[path] = (name, generated[name])
    for name, stamp in fill["VERILATOR_OPENED"].items():
        label = "verilator/" + name
        path = tool_paths[label].resolve(strict=True)
        require(path not in roles, "aliased_verilator_input", label)
        roles[path] = (label, stamp)
    require(len(roles) == OPENED_COUNT and len({name for name, _ in roles.values()}) == OPENED_COUNT
            and ledger(dict(roles.values())) == OPENED_LEDGER_SHA256,
            "expected_frontend_source_drift", TOP)
    return roles


def model_ledger(text, command, expected):
    lines = text.splitlines()
    args = " ".join(map(str, command))
    require([line for line in lines if re.match(r"^C\b", line)] == [f'C "{args}"'],
            "unbound_translation", "actual Verilator flags, top or ordered inputs differ")
    files, stamps = {}, {}
    for line in lines:
        if not re.match(r"^S\b", line):
            continue
        row = shlex.split(line)
        require(len(row) == 9 and row[0] == "S" and all(re.fullmatch("[0-9]+", word) for word in row[1:7]),
                "invalid_model_open_record", "malformed native opened-source metadata")
        path = Path(row[-1])
        require(path in expected and str(path) == row[-1], "unexpected_verilator_open", path.name)
        label, expected_stamp = expected[path]
        require(label not in files and canonical(path).stat().st_size == int(row[1])
                and digest(path) == expected_stamp, "duplicate_or_changed_open", label)
        files[label] = path
        stamps[label] = expected_stamp
    require(len(files) == OPENED_COUNT and ledger(stamps) == OPENED_LEDGER_SHA256,
            "opened_ledger_drift", "actual measured opened-source roles differ")
    return files, stamps


def dependency_roles(text, key, cpp, ref, obj, tool_paths, fill):
    words = shlex.split(text.replace("\\\n", " "))
    target = cpp.stem if key == "driver" else "V" + TOP + "__ALL"
    require(words[:1] == [target + ".o:"], "wrong_compiler_dependency_target", key)
    runtime = {str(tool_paths[name]): name for name in fill["DRIVER_HEADERS"]}
    deps = {}
    for word in words[1:]:
        if key == "driver" and word in (str(cpp), str(ref)):
            path = canonical(Path(word))
            role = "repository/" + path.relative_to(ROOT).as_posix()
        elif word in runtime:
            role = runtime[word]
            canonical(tool_paths[role])
        else:
            require(MODULE_UNIT.fullmatch(word), "foreign_compiler_input", word)
            role = "obj/" + word
            canonical(obj / word)
        require(role not in deps, "duplicate_compiler_input", role)
        deps[role] = None
    roles = list(deps)
    if key == "driver":
        require(roles == ["repository/" + CPP.as_posix(), "obj/V" + TOP + ".h",
                          *fill["DRIVER_HEADERS"], "repository/" + RS_REF.as_posix()],
                "wrong_fixture_compiler_inputs", key)
    require(len(roles) == CPP_DEP_COUNTS[key] and sha(("\n".join(roles) + "\n").encode()) == NORMALIZED_DEP_SHA256[key],
            "compiled_dependencies_drift", key)
    return roles


def frontend_controls(check, text, fill, burst):
    cmd = next(line for line in text.splitlines(keepends=True) if line.startswith("C "))
    opened = next(line for line in text.splitlines(keepends=True) if line.startswith("S "))
    size = shlex.split(opened)[1]
    first, second = (p.name for p in fill["RTL_PREFIX"][:2])
    perturb = {
        "wrong_top_module": cmd.replace(TOP, TOP + "_other", 1),
        "wrong_tracked_cpp": cmd.replace(CPP.name, "other.cpp", 1),
        "wrong_cpp_standard": cmd.replace("-std=c++17", "-std=c++20", 1),
        "wrong_generated_board": cmd.replace(SV_NAME, "other.sv", 1),
        "wrong_projected_scalar": cmd.replace(fill["ENGINE_NAME"], fill["LEGACY_U64"].name, 1),
        "wrong_filter": cmd.replace(burst["FILTER_NAME"], fill["WRITE_FILTER"].name, 1),
        "stale_single_owner_top": cmd.replace(PRODUCT_NAME, burst["PRODUCT_NAME"], 1),
        "wrong_pair_owner": cmd.replace(PAIR_OWNER.name, "other_pair_owner.sv", 1),
        "unexpected_include_root": cmd.replace(" -Wall ", " -Wall -I/other ", 1),
        "nonfatal_warnings": cmd.replace(" -Wall ", " -Wall -Wno-fatal ", 1),
        "disabled_assertions": cmd.replace(" --assert", "", 1),
        "wrong_immutable_rtl_order": cmd.replace(first, "phase_first.sv").replace(second, first).replace("phase_first.sv", second),
    }
    return burst["parse_controls"](check, {
        **{name: text.replace(cmd, altered, 1) for name, altered in perturb.items()},
        "extra_command": text + cmd,
        "duplicated_open": text + opened,
        "missing_source_open": text.replace(opened, "", 1),
        "changed_source_size": text.replace(opened, opened.replace(size, str(int(size) + 1), 1), 1),
        "different_open": text.replace(opened, opened[:opened.rindex(' "') + 2] + "/other.sv\"\n", 1),
    })


def verify_trajectory(mode, row):
    refs = [row[f"ref{i}"] for i in range(4)]
    require(row["checks"] > 0 and 0 < row["cycles"] < 5200 and row["mounts"] == 1
            and all(value > 0 for value in refs), "missing_sample_or_lane_refresh", mode)
    if mode == "wrong_first":
        allow = {"checks", "cycles", "mounts", *(f"ref{i}" for i in range(4))}
        require(refs == [1, 1, 1, 1] and all(v == 0 for k, v in row.items() if k not in allow),
                "cold_mount_accepted_work", mode)
        return
    require(row["simultaneous_arm"] == row["aw_a"] == row["aw_b"] == row["b_a"] == row["b_b"] == 1
            and row["w_a"] == row["w_b"] == row["capture_a"] == row["capture_b"]
            == row["c0_req_a"] == row["c0_req_b"] == row["c0_rsp_a"] == row["c0_rsp_b"] == 2
            and row["phy_writes"] == row["phy_reads"] == row["read_while_b_held"] == 4
            and row["loan_a"] == row["release_take_a"] == row["release_a"] == 1
            and row["same_id_aw_hold"] >= 11 and row["a_offer_during_b_lower"] >= 8
            and row["b_hold_a"] >= 11 and row["b_hold_b"] >= 9 and row["span_denials"] >= 9
            and min(row[f"phy_hold_{role}"] for role in ("a0", "a1", "b0", "b1")) >= 7
            and row["loan_hold_a"] >= 8 and row["clean_a"] == 2,
            "serial_owner_peer_hold_or_final_guard_credit_missing", mode)
    if mode == "mounted":
        require(row["arm_a"] == 2 and row["arm_b"] == 1 and row["clean_b"] == 2
                and row["loan_b"] == row["release_take_b"] == row["release_b"] == row["b_loan_with_a"]
                == row["release_b_with_a"] == row["scalar_b_a"] == row["scalar_b_b"] == 1
                and row["phy_write_paid"] == 4 and row["loan_hold_b"] >= 9
                and row["phy_errors"] == row["parked_hold"] == row["release_a_with_b_parked"]
                == row["b_mask"] == row["b_prefix"] == 0,
                "independent_loan_release_or_scalar_protection_drift", mode)
    else:
        require(row["arm_a"] == row["arm_b"] == row["clean_b"] == row["phy_errors"]
                == row["release_a_with_b_parked"] == row["b_mask"] == 1
                and row["phy_write_paid"] == 3 and row["b_prefix"] == 64 and row["parked_hold"] == 22
                and row["loan_b"] == row["loan_hold_b"] == row["release_take_b"] == row["release_b"]
                == row["release_b_with_a"] == row["b_loan_with_a"] == row["scalar_b_a"] == row["scalar_b_b"] == 0,
                "matched_b_upper_media_failure_spent_peer_or_published_unpaid_prefix", mode)


def expected_stdout(mode):
    return MODE_PREFIX[mode] + "".join(f" {key}={value}" for key, value in RESULTS[mode].items()) + "\n"


def counters(mode, text):
    expect = RESULTS[mode]
    pattern = re.escape(MODE_PREFIX[mode]) + "".join(f" {key}=(0|[1-9][0-9]*)" for key in expect) + r"\n"
    match = re.fullmatch(pattern, text)
    require(match is not None, "invalid_result_record", mode)
    row = dict(zip(expect, map(int, match.groups())))
    require(row == expect and sha(text.encode("ascii")) == NATIVE_STDOUT_SHA256[mode], "changed_exact_result", mode)
    verify_trajectory(mode, row)
    return row


def result_controls(mode, text, burst):
    parts = [f"{key}={value}" for key, value in RESULTS[mode].items()]
    cases = {
        "missing_result": "", "duplicate_result": text + text, "extra_error": text + "Error: fail\n",
        "no_lf": text.rstrip("\n"), "crlf": text.replace("\n", "\r\n"),
        "unknown_key": text.replace(" checks=", " other_checks=", 1),
        "repeated_key": text.replace(" checks=", " cycles=", 1),
        "leading_zero": text.replace(" checks=", " checks=0", 1),
        "signed_number": text.replace(" checks=", " checks=+", 1),
        "reordered_fields": MODE_PREFIX[mode] + " " + " ".join([parts[1], parts[0], *parts[2:]]) + "\n",
        **{"wrong_mode_" + other: expected_stdout(other) for other in MODE_ORDER if other != mode},
        **{f"change_{key}": text.replace(f" {key}={value}", f" {key}={value + 1}", 1)
           for key, value in RESULTS[mode].items()},
    }
    return burst["parse_controls"](lambda row: counters(mode, row), cases)


def verify(args, out, receipt, phase):
    phase[0] = "pins"
    stamps = (DIRECT_BINARY_SHA256, DIRECT_VERFILES_SHA256, DIRECT_ARCHIVE_SHA256,
              ANCESTOR_LEDGER_SHA256, SOURCE_LEDGER_SHA256, OPENED_LEDGER_SHA256, SV_SHA256,
              SV_STDOUT_SHA256, PRODUCT_SHA256, PRODUCT_MANIFEST_SHA256, *POLICY_PINS.values(),
              *NEW_PINS.values(), *DIRECT_DEP_SHA256.values(), *DIRECT_FRONTEND_SHA256.values(),
              *DIRECT_BUILD_SHA256.values(), *NORMALIZED_DEP_SHA256.values(), *NATIVE_STDOUT_SHA256.values())
    require(all(GIT_RE.fullmatch(rev) for rev in (DIRECT_SOURCE, DIRECT_TREE, DIRECT_PARENT))
            and all(SHA256_RE.fullmatch(stamp) for stamp in stamps)
            and tuple(RESULTS) == tuple(NATIVE_STDOUT_SHA256) == MODE_ORDER
            and all(len(row) == 54 and tuple(row) == tuple(RESULTS["mounted"]) for row in RESULTS.values())
            and set(CPP_DEP_COUNTS) == set(DIRECT_DEP_SHA256) == set(NORMALIZED_DEP_SHA256) == {"driver", "unity"}
            and set(DIRECT_FRONTEND_SHA256) == {"lint", "translate"}
            and set(DIRECT_BUILD_SHA256) == {"serial_compile", "classes"},
            "unsealed_native_baseline", TOP)
    fill, burst = pinned_policy(FILL_POLICY), pinned_policy(BURST_POLICY)
    pins, source_paths, sources = source_inventory(fill, burst)
    (verilator, make, cxx, git, python), tool_paths, tool_hashes = fill["configure_tools"](args)
    require(len(tool_hashes) == 17 and tool_paths.keys() == tool_hashes.keys(), "tool_scope_drift", TOP)
    receipt.update(
        source_sha256=sources, source_ledger_sha256=SOURCE_LEDGER_SHA256,
        ancestor_policy_sha256=POLICY_PINS, frozen_dependency_sha256=ANCESTOR_LEDGER_SHA256,
        rs_reference_input_sha256=pins[RS_REF.as_posix()], tool_sha256=tool_hashes,
        assertion_flags=["-DASSERTIONS", "--assert"], verilator_version=fill["VERILATOR_VERSION"],
        inherited_warning_baseline={"count": 0, "nonfatal_transport": False, "steps": ["lint", "translate"]},
        storage={
            "free_floor_bytes": fill["FLOOR"], "required_initial_free_bytes": fill["START"],
            "sampled_abort_bytes": fill["ABORT"], "artifact_cap_bytes": fill["CAP"],
            "sample_interval_seconds": fill["POLL_SECONDS"],
        },
    )
    plan = step_plan(burst)
    probe = Probe(out, fill, receipt, phase, plan)
    head = burst["clean_head"](probe, git, "before")
    receipt["checkout_head"] = head
    tracked = probe.step("git-tracked", (git, "--no-optional-locks", "-C", ROOT, "ls-files", "--error-unmatch",
                                        "--", *sorted(source_paths)), timeout=15).splitlines()
    require(len(tracked) == len(set(tracked)) == len(source_paths) and set(tracked) == set(source_paths),
            "untracked_input_role", TOP)
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) == fill["VERILATOR_VERSION"] + "\n",
            "wrong_tool_version", TOP)

    project = burst["Project"](probe, python)
    span, engine, filtered, product, board = prepare(project, fill, burst, pins)
    generated = project.generated_ledger()
    require(len(project.generated) == 16 and len(generated) == 25, "generated_role_count", TOP)
    receipt["generated_source_sha256"] = generated
    cpp, ref = source_paths[CPP.as_posix()], source_paths[RS_REF.as_posix()]
    lint, translate, hdl = native_commands(fill, burst, span, engine, filtered, product, board, cpp, ref)
    probe.step("lint", (verilator, *lint), timeout=LINT_SECONDS)
    probe.step("translate", (verilator, *translate), timeout=TRANSLATE_SECONDS)
    receipt["rejected_warning_controls"] = burst["strict_diagnostic_controls"](fill["no_diagnostics"], fill)

    phase[0] = "actual_frontend_inputs"
    obj, prefix = out / "obj", "V" + TOP
    model_paths = {role: canonical(obj / name) for role, name in (
        ("classes", prefix + "_classes.mk"), ("makefile", prefix + ".mk"), ("manifest", prefix + "__verFiles.dat"),
    )}
    require(re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", model_paths["classes"].read_bytes()) == [b"0"],
            "parallel_or_pch_build", TOP)
    model_hashes = fingerprints(model_paths)
    expected = expected_native_opens(hdl, pins, generated, out, tool_paths, fill)
    bind = lambda text: model_ledger(text, translate, expected)
    manifest = model_paths["manifest"].read_bytes().decode("utf-8", "strict")
    loaded, loaded_hashes = bind(manifest)
    def roleof(path):
        return path.relative_to(ROOT if path.is_relative_to(ROOT) else out).as_posix()
    receipt.update(
        verilator_input_sha256=loaded_hashes, opened_input_ledger_sha256=OPENED_LEDGER_SHA256,
        rejected_manifest_controls=frontend_controls(bind, manifest, fill, burst),
        verilator_command_binding={
            "hdl_top": TOP, "ordered_hdl": [roleof(path) for path in hdl], "ordered_include_dirs": [],
            "cpp": roleof(cpp), "cpp_sha256": sources[CPP.as_posix()], "cpp_standard": "c++17",
            "cpp_local_include": roleof(ref), "cpp_local_include_sha256": sources[RS_REF.as_posix()],
        },
        verfiles_sha256=model_hashes["manifest"], class_manifest_sha256=model_hashes["classes"],
        model_makefile_sha256=model_hashes["makefile"],
    )

    phase[0] = "compile_reserve"
    probe.sample(reserve=True)
    quoted_cxx = shlex.quote(str(cxx))
    probe.step("compile", (make, "-j1", "-f", prefix + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                           f"CXX={quoted_cxx}", f"LINK={quoted_cxx}"), cwd=obj, timeout=COMPILE_SECONDS)
    require(not any(path.suffix in (".pch", ".gch") for path in out.rglob("*"))
            and fingerprints(model_paths) == model_hashes, "changed_translation_or_pch", TOP)

    phase[0] = "actual_compiler_dependencies"
    deps = {role: canonical(obj / name) for role, name in (
        ("driver", cpp.stem + ".d"), ("unity", prefix + "__ALL.d"),
    )}
    dep_sha, dep_parts, dep_controls = fingerprints(deps), {}, {}
    for kind, path in deps.items():
        raw = path.read_bytes().decode("utf-8", "strict")
        parse = lambda text: dependency_roles(text, kind, cpp, ref, obj, tool_paths, fill)
        dep_parts[kind] = parse(raw)
        header = prefix + (".h" if kind == "driver" else "__Syms.h")
        dep_controls[kind] = burst["parse_controls"](parse, {
            "wrong_generated_header": raw.replace(header, "foreign_generated.h", 1),
            "extra_native_dependency": raw + "foreign_dependency.h\n",
            "wrong_tool_header": raw.replace("verilated.h", "foreign_runtime.h", 1),
            **({"wrong_rs_oracle": raw.replace(RS_REF.name, "foreign_rs_reference.hpp", 1)}
               if kind == "driver" else {}),
        })
    binary = canonical(obj / prefix)
    with binary.open("rb") as executable:
        require(executable.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "non_native_executable", TOP)
    binary_sha = digest(binary)
    receipt.update(
        cpp_dependency_roles=dep_parts, cpp_dependency_manifest_sha256=dep_sha["driver"],
        model_dependency_manifest_sha256=dep_sha["unity"], rejected_cpp_dependency_controls=dep_controls["driver"],
        rejected_model_dependency_controls=dep_controls["unity"],
    )

    for mode in MODE_ORDER:
        label, argv = MODE_LOG[mode], MODE_ARGS[mode]
        require(digest(binary) == binary_sha, "changed_shared_native_model", mode)
        raw = probe.step(label, (binary, *argv), timeout=SIMULATE_SECONDS)
        row = counters(mode, raw)
        controls = result_controls(mode, raw, burst)
        require(digest(binary) == binary_sha, "changed_shared_native_model", mode)
        info = probe.steps[label]
        receipt["modes"][mode] = {
            "argv": list(argv), "counts": row, "stdout_sha256": info["log_sha256"], "binary_sha256": binary_sha,
            "steps": {"simulate": info}, "rejected_result_controls": controls,
        }
    require(tuple(receipt["modes"]) == MODE_ORDER and burst["clean_head"](probe, git, "after") == head,
            "changed_checkout_or_modes", TOP)
    phase[0] = "postflight"
    probe.sample()
    project.postflight()
    require(tuple(probe.steps) == plan and probe.call_index == len(plan),
            "incomplete_step_plan", TOP)
    require(fingerprints(source_paths) == sources
            and {name: digest(path) for name, path in tool_paths.items()} == tool_hashes
            and fingerprints(loaded) == loaded_hashes and fingerprints(model_paths) == model_hashes
            and fingerprints(deps) == dep_sha and digest(binary) == binary_sha
            and all(digest(out / info["log"]) == info["log_sha256"] for info in probe.steps.values()),
            "changed_bound_artifact", "tracked source, generated input, tool, native model or log moved during execution")
    receipt.update(
        assertions_enabled=True, binary_sha256=binary_sha,
        counts={mode: receipt["modes"][mode]["counts"] for mode in MODE_ORDER},
        rejected_result_controls={mode: receipt["modes"][mode]["rejected_result_controls"] for mode in MODE_ORDER},
    )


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
        "scope": "Three separate runs of the optional serial AXI writer with two resident source "
                 "reservations in one modeled four-lane RS1 domain. The older original B holds off a "
                 "new AW with the same numeric ID. Each loan requires two exact paid final guard WRITEs "
                 "and its own original accepted B. A's lease remains live through B's actual loan "
                 "and checked release, then A releases and a later epoch rearms. A matched upper-B "
                 "physical WRITE error leaves only B's lower 64-byte paid prefix, no B loan or "
                 "release, and allows A's prior held lease to release normally. Real readbacks use "
                 "the same modeled backing; scoped scalar denials and span intersection block local "
                 "demand. Wrong first format leaves demand unaccepted while all four real REF paths "
                 "advance. No concurrency of accepted AWs, stock kernel, coherence, rollback, "
                 "default route, or physical HBM claim.",
        "mode_order": list(MODE_ORDER), "modes": {}, "steps": {},
        "bound_direct_source": DIRECT_SOURCE, "bound_direct_tree": DIRECT_TREE, "bound_direct_parent": DIRECT_PARENT,
        "bound_direct_model_sha256": DIRECT_BINARY_SHA256, "bound_direct_verfiles_sha256": DIRECT_VERFILES_SHA256,
        "bound_direct_cpp_dependency_sha256": DIRECT_DEP_SHA256["driver"],
        "bound_direct_model_dependency_sha256": DIRECT_DEP_SHA256["unity"],
        "bound_direct_archive_sha256": DIRECT_ARCHIVE_SHA256, "bound_direct_frontend_sha256": DIRECT_FRONTEND_SHA256,
        "bound_direct_build_sha256": DIRECT_BUILD_SHA256, "bound_direct_stdout_sha256": NATIVE_STDOUT_SHA256,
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
    print(f"Two resident modeled RS1 source loans {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
