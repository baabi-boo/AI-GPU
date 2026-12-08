#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify bounded mixed write-pair ownership on the exact mounted RS1 domain and on its isolated leaf."""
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
TARGET = "hbm3e_axi_banked_guarded_rs_span_mixed_write_pair_top"
TOP = "tb_" + TARGET
CPP_NAME, SV_NAME = TOP + ".cpp", TOP + ".sv"
RUNNER = DV / ("run_" + TARGET + ".py")
P107_POLICY = DV / "run_hbm3e_axi_banked_guarded_rs_span_mixed_top.py"
P107_POLICY_SHA256 = "1c1ec294acac8b2d387c0c9b60a6e2fb325ca8e83a13da1d9e5daf3e45a4daa2"
ANCESTOR_LEDGER_SHA256 = "741e800a34031a2706472be19b6f40dd3a6da5233c5275ed4c4e56d2b5a977c8"
UNIT_TOP = "VX_hbm3e_axi_mixed_profile_write_pair"
WRITER_RTL = HBM / (UNIT_TOP + ".sv")
UNIT_CPP = DV / "tb_hbm3e_axi_mixed_profile_write_pair.cpp"
PRODUCT_GENERATOR = Path("hw/scripts/derive_hbm3e_axi_banked_guarded_rs_span_mixed_write_pair.py")
BOARD_GENERATOR = DV / "derive_p108_mounted_board.py"
CPP_GENERATOR = DV / "derive_p108_mounted_cpp.py"
READ_MOUNT = "VX_hbm3e_axi_mixed_profile_read_mount.sv"
PRODUCT_NAME = "VX_" + TARGET + ".sv"
PRODUCT_MANIFEST = "p108-product-manifest.json"

# Exact direct evidence commitments. The named gate opens no historic ELF
# or archive; it rebuilds both native models and checks the fresh evidence.
SOURCE_LEDGER_SHA256 = "9a036fb27755701c398a1458b2133b001fb98962c66f75d5cc25bfc09bb1d856"
READ_SHA256 = "cac2106165f33889083837ab40264de2e22cf7208c04062a346b50d698784ca4"
PRODUCT_SHA256 = "51fa748736a6c6a95b91a8be950637c6651623d91cc7e7db25ddc3f51ba516c5"
PRODUCT_MANIFEST_SHA256 = "5afb68fa3e8310cdaefc7bc4e3318561b781605dca907f5de1ccac41e03895a8"
NEW_PINS = {
    "hw/rtl/hbm3e/VX_hbm3e_axi_mixed_profile_write_pair.sv": "2352dc75ef839a4e12fecbecc54976223d8792ea0c6d7ae955f2fac75e645ad9",
    "hw/dv/hbm_de/tb_hbm3e_axi_mixed_profile_write_pair.cpp": "317afc24004eb47451a2a3c2f78a2952b77b266b7f5ee660dffe33cbb950d895",
    "hw/scripts/derive_hbm3e_axi_banked_guarded_rs_span_mixed_write_pair.py": "a271005f8c1309782b96885cdcc7df271f6aef9dd3a81bfbad684cd39e268c53",
    "hw/dv/hbm_de/derive_p108_mounted_board.py": "701b1852f0260361bb7f461f6b97aec01427819144d9ee4d458b2a5b8272e976",
    "hw/dv/hbm_de/derive_p108_mounted_cpp.py": "cce6d2f3e17e9581f0bc917fe54e27e0d93fa81acd92b908aab75268dd887a8a"
}
FIXTURE_PINS = {
    "sv": [
        "tb_hbm3e_axi_banked_guarded_rs_span_mixed_write_pair_top.sv",
        "a65629e60e65d67a989b06ae043cca129553a1636674af503f6d28b8deba4451",
        "655be11aed0cc5872b214f24d8e8d85ed3e6535fc12a8d88676fffb39d008048",
        4
    ],
    "cpp": [
        "tb_hbm3e_axi_banked_guarded_rs_span_mixed_write_pair_top.cpp",
        "4807ebcdf7c50736a39e58a13f2f1c0bb1cecc545d41bb024f95c045a00f67a0",
        "6c9531e0ed115bd38a79562b80f7d43d32ffac7b99f8525b5ff28ab2cff8eb1c",
        32
    ]
}
DIRECT = {
    "source": "78ac08ff1c65ef7a1fc6c60164465bf140437d40",
    "tree": "629eaa2279ebdd506b8b9b13f776dc50970cedba",
    "parent": "1766b0cbc1d42eeb8eb9db6c6e44f63bb973237d",
    "binary": "3750b0c0dd3cc3b96cfabce52e4f71981de5e28c62f539f1a50109fbaf399fa6",
    "archive": "bafd03ebf1909f7fcaca81ac9b2ccc0e57806f308183210f12b3896de3112070",
    "artifact_count": 29,
    "verfiles": "3ccadb02a620f04cafdc4134c87483e3127429266921f387678013f7ddea7bf6",
    "opened_count": 26,
    "opened_ledger": "e8515d5736f569b3b88d547a909b75814518ac043ddeb794b4d55426683b385c",
    "opened_roles": {
        "tool": 3,
        "generated": 6,
        "git": 17
    },
    "front": {
        "lint": "26e4dbce8578dc285317815120e2ed0fda1a2d9c4bc28216303f2aae6997f4bc",
        "translate": "15b199d2032f3453437e245f0f6cee6f983fb1a54a6ed2380047a18fca41f159"
    },
    "build": {
        "compile": "6e368f58da21b69ab48fe856067754ff8736284bf4f0d08bfa96671cf1ed810f",
        "classes": "f72e9589be755abe017fcc638846782aa8020d3fee4237585a4d1d9705e6765d"
    },
    "dep_raw": {
        "driver": "881e5f0ae25e714e670cbf1bbb9a230342019270f0772fcdd6d904f76eb17164",
        "unity": "47e837d1674dbacd4b469be8f1174c4db8d635bf1746e895f6f960de87f9281c"
    },
    "dep_normal": {
        "driver": "77d4a23a2a94f7d23d0cfb7793fd5322287c5834bbd793007190dd4edac67de4",
        "unity": "d6ec7bcff575fabb3244506878ff0276fb98fd7a51ff1c2e17ea084d36fef09f"
    },
    "dep_count": {
        "driver": 7,
        "unity": 20
    }
}
MODE_RESULT = {
    "mounted": {
        "checks": 23508,
        "cycles": 886,
        "format_accepts": 1,
        "format_fault": 0,
        "bulk_ar": 4,
        "scalar_ar": 6,
        "bulk_r": 6,
        "scalar_r": 7,
        "bulk_aw": 1,
        "scalar_aw": 2,
        "bulk_w": 2,
        "scalar_w": 2,
        "bulk_b": 1,
        "scalar_b": 2,
        "lower_bulk": 8,
        "lower_scalar": 5,
        "lane_admits": 13,
        "native_returns": 14,
        "phy_reads": 11,
        "phy_writes": 3,
        "phy_returns": 14,
        "early_w": 395,
        "younger_scalar_paid": 1,
        "held_r_peer_ready": 8,
        "duplicate_nonlast": 1,
        "duplicate_between": 8,
        "duplicate_last_hold": 8,
        "duplicate_last_edge": 1,
        "duplicate_reacquire": 1,
        "scalar_phy_hold": 8,
        "both_b_held": 8,
        "scalar_r_under_b": 1,
        "ordered_w_wait": 8,
        "ordered_w_release_edge": 1,
        "scalar_b_before_bulk": 1,
        "exact_b_reuse": 1,
        "b_turnover_edge": 1,
        "rejected_r": 3,
        "rejected_b": 1,
        "cold_w_alone": 5,
        "cold_demand": 0,
        "ref0": 0,
        "ref1": 0,
        "ref2": 0,
        "ref3": 0
    },
    "wrong_first": {
        "checks": 1732,
        "cycles": 58,
        "format_accepts": 1,
        "format_fault": 1,
        "bulk_ar": 0,
        "scalar_ar": 0,
        "bulk_r": 0,
        "scalar_r": 0,
        "bulk_aw": 0,
        "scalar_aw": 0,
        "bulk_w": 0,
        "scalar_w": 0,
        "bulk_b": 0,
        "scalar_b": 0,
        "lower_bulk": 0,
        "lower_scalar": 0,
        "lane_admits": 0,
        "native_returns": 0,
        "phy_reads": 0,
        "phy_writes": 0,
        "phy_returns": 0,
        "early_w": 0,
        "younger_scalar_paid": 0,
        "held_r_peer_ready": 0,
        "duplicate_nonlast": 0,
        "duplicate_between": 0,
        "duplicate_last_hold": 0,
        "duplicate_last_edge": 0,
        "duplicate_reacquire": 0,
        "scalar_phy_hold": 0,
        "both_b_held": 0,
        "scalar_r_under_b": 0,
        "ordered_w_wait": 0,
        "ordered_w_release_edge": 0,
        "scalar_b_before_bulk": 0,
        "exact_b_reuse": 0,
        "b_turnover_edge": 0,
        "rejected_r": 0,
        "rejected_b": 0,
        "cold_w_alone": 4,
        "cold_demand": 54,
        "ref0": 1,
        "ref1": 1,
        "ref2": 1,
        "ref3": 1
    }
}
MODE_RAW = {
    "mounted": "50b6b6c9db6ea56b8aca036e8e8067630463b4399ee526903e57676206416e6e",
    "wrong_first": "46ca4816236c774331185e0046a0acbd2aa360aaa840315a902250b4d8e1f18d"
}

UNIT_DIRECT = {
    "binary": "860b9a146fb5c53c2443459ddf52f054c26d32b668f8e905fddf9595f9274a86",
    "archive": "b58072d22b68710034b366cbcbc4a5eb1a3d3fae50f482c88ad96b42fab2aa6f",
    "artifact_count": 24,
    "verfiles": "944be0f975c820e5a3b39d05988b6760330d5ee11a2493feb5fdd0d7aa3e569b",
    "opened_count": 4,
    "opened_ledger": "a2d8ea9b476d6c21c5fc60f01529d360083e9a85c2d5b636bf0b1cb8fa3344ee",
    "opened_roles": {
        "tool": 3,
        "git": 1
    },
    "front": {
        "lint": "016f99c9ebe3c9457aae5b57c09270b85feb5fdcd788d9e42ca657e9a1b74c69",
        "translate": "3c6dc520f3616e88f0b0b79e3a68e558b44d6943214be722813d04fa7b85bd58"
    },
    "build": {
        "compile": "eb49af34e209aa79bf7461f34c1b8d559b559d67752979838c9a5373012df54f",
        "classes": "6e70c8873fe2415a072aad6862f98d6181b644ede3ae006e026142879908b8a8"
    },
    "dep_raw": {
        "driver": "fcebc7c340cc9eaf7136379bc92994048dadf964c7c3251f31865fb56520f452",
        "unity": "1c910911a2a2afb0dd4d53178b7aaaa3c44ff3c23ad37a9bd21be7dd3f46a153"
    },
    "dep_normal": {
        "driver": "048b01c9938f1d109339b1b0df3a2de48943ce330f125afa19696e17c6688453",
        "unity": "d08cfa5ad48916ae0fecd130118abad4f00fe8ba1d8f3241f8da3bd1aa986a79"
    },
    "dep_count": {
        "driver": 7,
        "unity": 15
    }
}
MODE_ORDER = ("mounted", "wrong_first")
MODE_ARGS = {"mounted": (), "wrong_first": ("--wrong-first",)}
UNIT_ORDER = ("full", "early_b", "orphan_b")
UNIT_ARGS = {"full": (), "early_b": ("--early-b",), "orphan_b": ("--orphan-b",)}
MODE_PREFIX = {m: "PASS " + TARGET.removesuffix("_top") + "_" + m for m in MODE_ORDER}
UNIT_PREFIX = "P108_WRITE_PAIR_UNIT PASS"
UNIT_RESULT = {
    "full": {
        "checks": 2110,
        "cycles": 318,
        "cases": 6
    },
    "early_b": {
        "checks": 48,
        "cycles": 9,
        "cases": 1
    },
    "orphan_b": {
        "checks": 29,
        "cycles": 9,
        "cases": 2
    }
}
UNIT_RAW = {
    "full": "357a2813d7df7ffa8ee041a7887133c1fc9eb0d6d89044fa10528840000af13c",
    "early_b": "d5d9c94de93c270e601638b5fa13898790b309fe129347f8104e3ee2457849d3",
    "orphan_b": "3f2d6ee0086ad6045dca954340c809ed110442202090bcc6181ef3cfcd8a0278"
}
UNIT_CAP = 32 << 20
UNIT_TIMEOUT = (25, 35, 60, 25)
MODE_TIMEOUT = (60, 60, 210, 60)
UNIT_STEPS = ("unit-lint", "unit-translate", "unit-compile")
PROJECT_STEPS = ("derive-p108-read", "derive-p108-top", "derive-p108-manifest", "derive-p108-sv", "derive-p108-cpp")
TOOL_PATH = re.compile(r"/[A-Za-z0-9_./-]+")


def sim_label(mode, unit=False):
    return ("unit-" if unit else "") + "simulate-" + mode.replace("_", "-")


class GateError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def require(condition, code, detail):
    if not condition:
        raise GateError(code, detail)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(path):
    require(path.is_file() and path.resolve(strict=True) == path, "not_canonical_regular_file", path.name)
    return path


def rejects(action, cases):
    for name, malformed in cases.items():
        try:
            action(malformed)
        except (ValueError, RuntimeError, OSError):
            continue
        raise GateError("parser_negative_not_rejected", name)
    return list(cases)


def load_p107():
    path = canonical(ROOT / P107_POLICY)
    raw = path.read_bytes()
    require(sha(raw) == P107_POLICY_SHA256, "changed_p107_named_policy", path.name)
    p107 = {"__file__": str(path), "__name__": "_frozen_p107_projection_policy"}
    exec(compile(raw, str(path), "exec", dont_inherit=True), p107)
    require(p107["ROOT"] == ROOT and p107["RUNNER"] == P107_POLICY, "changed_p107_checkout_or_role", path.name)
    return p107


def inventory(p107, p94):
    old, old_paths, prior = p107["sources"](p94)
    role = P107_POLICY.as_posix()
    require(len(old) == 44 and len(old_paths) == len(prior) == 45 and set(prior) - set(old) == {role}
            and prior[role] == P107_POLICY_SHA256 and p94["manifest_sha"](prior) == ANCESTOR_LEDGER_SHA256,
            "changed_p107_immutable_source_closure", TOP)
    require(prior.keys().isdisjoint(NEW_PINS)
            and set(NEW_PINS) == {p.as_posix() for p in (WRITER_RTL, UNIT_CPP, PRODUCT_GENERATOR, BOARD_GENERATOR, CPP_GENERATOR)},
            "incorrect_p108_source_scope", TOP)
    pins = prior | NEW_PINS
    require(len(pins) == 50 and RUNNER.as_posix() not in pins and p94["manifest_sha"](pins) == SOURCE_LEDGER_SHA256,
            "unsealed_extra_source_roles", TOP)
    paths = {name: canonical(ROOT / name) for name in (*pins, RUNNER.as_posix())}
    observed = p94["fingerprints"](paths)
    require(len(observed) == 51 and {k: observed[k] for k in pins} == pins, "changed_exact_source_roles", TOP)
    return pins, paths, observed


def ordered_steps(p107):
    before = p107["STEP_PLAN"]
    unit = ("git-root-before", "git-head-before", "git-status-before", "git-tracked", "verilator-version",
            *UNIT_STEPS, *(sim_label(m, True) for m in UNIT_ORDER))
    last = ("lint", "translate", "compile", *(sim_label(m) for m in MODE_ORDER),
            "git-root-after", "git-head-after", "git-status-after")
    require(len(before) == len(set(before)) == 41 and before[:8] == unit[:8]
            and before[8:11] == ("unit-simulate-full", "unit-simulate-premature-b", "unit-simulate-prior-unowned-r")
            and before[11] == "derive-p91-product" and before[-9] == "derive-p107-cpp" and before[-8:] == last,
            "different_p107_recipe_order", TOP)
    complete = (*unit, *before[11:-8], *PROJECT_STEPS, *last)
    require(len(complete) == len(set(complete)) == 46, "unplanned_or_repeated_step_label", TOP)
    return complete


def prepare(p107, p94, p, pins):
    original, parent_opens, old_cpp = p107["ready_sources"](p94, p, pins)
    old_dispatcher = ROOT / p107["DISPATCHER"]
    require(len(original) == len(set(original)) == 22 and len(parent_opens) == 5
            and p94["digest"](original[-2]) == p107["PRODUCT_SHA256"]
            and original[-3:] == (old_dispatcher, parent_opens[-2], parent_opens[-1])
            and parent_opens[-1].name == p107["SV_NAME"] and old_cpp.name == p107["CPP_NAME"]
            and len(p.staged) == 17 and len(p.ledger()) == 23,
            "qualified_p107_projection_ancestry_changed", TOP)
    base = (p.python, "-B", ROOT / PRODUCT_GENERATOR, "--old-read", old_dispatcher)
    read = p.probe.step(PROJECT_STEPS[0], (*base, "--emit", "read"), exact_stdout=READ_SHA256)
    args = (*base, "--old-top", original[-2], "--writer", ROOT / WRITER_RTL, "--emit")
    mixed = p.probe.step(PROJECT_STEPS[1], (*args, "top"), exact_stdout=PRODUCT_SHA256)
    receipt = p.probe.step(PROJECT_STEPS[2], (*args, "manifest"), exact_stdout=PRODUCT_MANIFEST_SHA256)
    require(json.loads(receipt) == {
        "entire_old_p94_port_map_unchanged": True, "old_read_reservation_unchanged": True,
        "p107_owner": pins[p107["DISPATCHER"].as_posix()], "p107_wrapper": p107["PRODUCT_SHA256"],
        "projected_read": READ_SHA256, "projected_top": PRODUCT_SHA256, "writer": pins[WRITER_RTL.as_posix()],
    }, "mixed_writer_inverse_manifest_drift", TOP)
    projected = p.emit(p.out / "p108-prod", {
        READ_MOUNT: (read, READ_SHA256), PRODUCT_NAME: (mixed, PRODUCT_SHA256),
        PRODUCT_MANIFEST: (receipt, PRODUCT_MANIFEST_SHA256),
    })

    def fixture(kind, previous, generator, label):
        name, stamp, log_sha, edits = FIXTURE_PINS[kind]
        directory = p.out / ("p108-board" if kind == "sv" else "p108-cpp")
        directory.mkdir()
        manifest = p.probe.step(label, (p.python, "-B", ROOT / generator, previous, directory / name),
                                exact_stdout=log_sha)
        prefix = p107["FIXTURE_PINS"][kind][1]
        expected = ({"board": stamp, "edits": edits, "inverse": True, "old_board": prefix} if kind == "sv" else
                    {"edit_count": edits, "exact_old_sha256": prefix, "inverse": True, "output_sha256": stamp})
        require(json.loads(manifest) == expected, "bad_previous_fixture_inverse", kind)
        return p.remember(directory, {name: stamp})[name]

    board = fixture("sv", parent_opens[-1], BOARD_GENERATOR, PROJECT_STEPS[3])
    cpp = fixture("cpp", old_cpp, CPP_GENERATOR, PROJECT_STEPS[4])
    hdl = (*original[:-3], projected[READ_MOUNT], ROOT / WRITER_RTL, projected[PRODUCT_NAME], board)
    generated = (*parent_opens[:-2], projected[READ_MOUNT], projected[PRODUCT_NAME], board)
    require(len(hdl) == len(set(hdl)) == 23 and len(generated) == len(set(generated)) == 6
            and old_dispatcher not in hdl and original[-2] not in hdl and original[-1] not in hdl
            and {f for f in hdl if not f.is_relative_to(ROOT)} == set(generated)
            and len(p.staged) == 20 and len(p.ledger()) == 28
            and all(TOOL_PATH.fullmatch(str(f)) for f in (*hdl, cpp)),
            "changed_mixed_write_pair_compile_roles", TOP)
    return hdl, generated, cpp


def commands(top, hdl, cpp, unit):
    settings = ("--language", "1800-2012", *(("-DSIMULATION",) if not unit else ()),
                "-DASSERTIONS", "--assert", "-Wall", "--top-module", top)
    if unit:
        require(top == UNIT_TOP and hdl == (ROOT / WRITER_RTL,) and cpp == ROOT / UNIT_CPP,
                "incorrect_standalone_writer_compile_role", top)
        return (("--lint-only", *settings, "--Mdir", "lint.obj", *hdl),
                ("--cc", "--exe", "--output-split", "0", *settings, "--Mdir", "obj",
                 "-CFLAGS", "-std=c++17 -O0 -g0", *hdl, cpp))
    require(top == TOP and len(hdl) == 23 and cpp.name == CPP_NAME, "incorrect_mounted_compile_role", top)
    return (("--lint-only", *settings, *hdl, "--Mdir", "lint.obj"),
            ("--cc", "--exe", "--output-split", "0", *settings, *hdl, "--Mdir", "obj", "-CFLAGS", "-std=c++17", cpp))


class Probe:
    def __init__(self, p94, out, receipt, phase, plan):
        self.p94, self.out, self.receipt, self.phase = p94, out, receipt, phase
        self.steps, self.calls = receipt["steps"], 0
        require(len(plan) == len(set(plan)) == 46, "ambiguous_step_sequence", TOP)
        self.plan = plan
        self.env = dict(os.environ, LC_ALL="C", PYTHONDONTWRITEBYTECODE="1", CCACHE_DISABLE="1")
        denied = {"MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES", "OBJCACHE", "CC", "CXX", "CFLAGS",
                  "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH",
                  "C_INCLUDE_PATH", "COMPILER_PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "LIBRARY_PATH",
                  "BASH_ENV", "ENV", "PYTHONPATH", "PYTHONHOME", "PYTHONOPTIMIZE", "PYTHONINSPECT"}
        for name in tuple(self.env):
            if name in denied or name.startswith(("VERILATOR_", "BASH_FUNC_", "GIT_")):
                self.env.pop(name)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        self.sample(reserve=True)
        (out / "tmp").mkdir()

    def sample(self, reserve=False):
        p94 = self.p94
        free, used = p94["disk_sample"](self.out)
        storage = self.receipt["storage"]
        storage.setdefault("initial_available_bytes", free)
        storage["minimum_sampled_available_bytes"] = min(free, storage.get("minimum_sampled_available_bytes", free))
        storage["maximum_sampled_artifact_bytes"] = max(used, storage.get("maximum_sampled_artifact_bytes", 0))
        storage["last_sampled_available_bytes"] = free
        require(free >= (p94["START"] if reserve else p94["ABORT"]) and used <= p94["CAP"],
                "storage_envelope", f"{free} available bytes and {used} allocated bytes")
        unit = self.out / "unit"
        if unit.exists():
            _, size = p94["disk_sample"](unit)
            result = self.receipt["unit"]
            result["maximum_sampled_artifact_bytes"] = max(size, result.get("maximum_sampled_artifact_bytes", 0))
            require(size <= UNIT_CAP, "unit_storage_envelope", f"{size} allocated bytes")

    def step(self, name, argv, *, cwd=None, timeout=60, exact_stdout=None):
        self.phase[0] = name
        require(self.calls < len(self.plan) and self.plan[self.calls] == name and name not in self.steps,
                "unplanned_step", name)
        self.calls += 1
        self.sample()
        log = self.out / (name + ".log")
        start = time.monotonic()
        cwd = cwd or self.out
        unit_dir = self.out / "unit"
        tmp = (unit_dir if cwd.is_relative_to(unit_dir) else self.out) / "tmp"
        child = None
        p94 = self.p94
        try:
            with log.open("xb") as stream:
                child = subprocess.Popen(list(map(str, argv)), cwd=cwd, env=dict(self.env, TMPDIR=str(tmp)),
                                         start_new_session=True, stdout=stream, stderr=subprocess.STDOUT)
                try:
                    while child.poll() is None:
                        self.sample()
                        remaining = timeout - (time.monotonic() - start)
                        require(remaining > 0, "step_timeout", name)
                        try:
                            child.wait(timeout=min(p94["POLL_SECONDS"], remaining))
                        except subprocess.TimeoutExpired:
                            pass
                    require(not p94["group_exists"](child.pid), "unsettled_process_group", name)
                finally:
                    if child.poll() is None or p94["group_exists"](child.pid):
                        p94["stop_group"](child)
            self.sample()
            require(time.monotonic() - start <= timeout, "step_timeout", name)
            require(child.returncode == 0, "unexpected_exit", f"{name} returned {child.returncode}; see {log.name}")
        finally:
            if log.is_file():
                self.steps[name] = {"exit_code": child.returncode if child else None, "log": log.name,
                                    "log_sha256": p94["digest"](log), "limit_seconds": timeout,
                                    "seconds": round(time.monotonic() - start, 3)}
        raw = log.read_bytes()
        if exact_stdout is not None:
            require(sha(raw) == exact_stdout, "projection_stdout_drift", name)
        text = raw.decode("utf-8", "strict")
        if exact_stdout is None:
            p94["no_diagnostics"](text)
        return text


def opened_manifest(p94, text, argv, pins, generated, tooling, proof, unit):
    lines = text.splitlines()
    expected_cmd = " ".join(map(str, argv))
    require([line for line in lines if re.match(r"^C\b", line)] == [f'C "{expected_cmd}"'],
            "changed_actual_translation_command", TOP)
    tools = {tooling["verilator/" + name].resolve(strict=True): ("verilator/" + name, stamp)
             for name, stamp in p94["VERILATOR_OPENED"].items()}
    tracked = (WRITER_RTL,) if unit else (*p94["REPOSITORY_HDL"], WRITER_RTL)
    repo = {ROOT / role: ("repository/" + role.as_posix(), pins[role.as_posix()]) for role in tracked}
    expect = {**repo, **tools, **generated}
    require(len(generated) == (0 if unit else 6) and len(expect) == proof["opened_count"]
            and len(expect) == len(repo) + len(tools) + len(generated),
            "unexpected_source_alias", TOP)
    paths, found, kinds = {}, {}, {}
    for line in lines:
        if not re.match(r"^S\b", line):
            continue
        fields = shlex.split(line)
        require(len(fields) == 9 and fields[0] == "S" and all(re.fullmatch(r"[0-9]+", x) for x in fields[1:7]),
                "invalid_actual_open_record", TOP)
        path = Path(fields[-1])
        require(str(path) == fields[-1] and path in expect, "unbound_actual_open", path.name)
        role, stamp = expect[path]
        require(role not in paths and canonical(path).stat().st_size == int(fields[1]) and p94["digest"](path) == stamp,
                "duplicate_or_changed_actual_open", role)
        paths[role] = path
        found[role] = stamp
        kind = "git" if path in repo else "generated" if path in generated else "tool"
        kinds[kind] = kinds.get(kind, 0) + 1
    require(len(paths) == proof["opened_count"] and kinds == proof["opened_roles"]
            and p94["manifest_sha"](found) == proof["opened_ledger"],
            "unsealed_translation_source_inventory", TOP)
    return paths, found


def manifest_controls(p94, check, text, top, cpp, unit):
    cmd = next(line for line in text.splitlines(keepends=True) if line.startswith("C "))
    row = next(line for line in text.splitlines(keepends=True) if line.startswith("S "))
    size = shlex.split(row)[1]
    def sub(old, new):
        require(cmd.count(old) == 1, "ambiguous_manifest_control_anchor", old)
        return cmd.replace(old, new, 1)

    cases = {
        "foreign_top": sub("--top-module " + top, "--top-module foreign_top"),
        "foreign_cpp": sub(cpp.name, "foreign_driver.cpp"),
        "wrong_writer": sub(WRITER_RTL.name, "foreign_writer.sv"),
        "assertions_disabled": sub(" --assert", ""),
        "assertions_macro_disabled": sub(" -DASSERTIONS", ""),
        "different_cpp_standard": sub("-std=c++17", "-std=c++20"),
        "diagnostic_waiver": sub(" -Wall ", " -Wall -Wno-fatal "),
    }
    if unit:
        cases["different_unit_optimization"] = sub("-O0 -g0", "-O3 -g0")
    else:
        cases.update(wrong_board=sub(SV_NAME, "foreign_board.sv"),
                     wrong_wrapper=sub(PRODUCT_NAME, "foreign_wrapper.sv"),
                     wrong_p94_scalar_child=sub(p94["PRODUCT_NAME"], "foreign_p94.sv"),
                     old_mixed_leaf=sub(READ_MOUNT, "VX_hbm3e_axi_mixed_profile_dispatch.sv"),
                     missing_simulation_define=sub(" -DSIMULATION", ""))
        first, second = (path.name for path in p94["RTL_PREFIX"][:2])
        cases["reordered_hdl"] = sub(first, "placeholder.sv").replace(second, first, 1).replace("placeholder.sv", second, 1)
    return rejects(check, {
        **{key: text.replace(cmd, addition, 1) for key, addition in cases.items()},
        "extra_c_record": text + cmd, "extra_s_record": text + row, "missing_s_record": text.replace(row, "", 1),
        "changed_input_byte_size": text.replace(row, row.replace(size, str(int(size) + 1), 1), 1),
        "foreign_opened_path": text.replace(row, row[:row.rindex(' "') + 2] + '/foreign.sv"\n', 1),
    })


def compile_model(p107, p94, probe, directory, top, cpp, cpp_role, toolchain, tool_paths, command, pins,
                  generated, proof, result, unit):
    digest, hashes = p94["digest"], p94["fingerprints"]
    base, prefix = ("unit" if unit else "mounted"), "V" + top
    probe.phase[0] = base + "-verilator-inputs"
    obj = directory / "obj"
    info = {key: canonical(obj / name) for key, name in (
        ("classes", prefix + "_classes.mk"), ("makefile", prefix + ".mk"), ("manifest", prefix + "__verFiles.dat"),
    )}
    require(re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", info["classes"].read_bytes()) == [b"0"],
            "parallel_unity_model", top)
    stamps = hashes(info)
    text = info["manifest"].read_text(encoding="utf-8")
    check = lambda raw: opened_manifest(p94, raw, command, pins, generated, tool_paths, proof, unit)
    opens, opened = check(text)
    result.update(verilator_input_sha256=opened, opened_input_ledger_sha256=proof["opened_ledger"],
                  verfiles_sha256=stamps["manifest"], class_manifest_sha256=stamps["classes"],
                  model_makefile_sha256=stamps["makefile"],
                  rejected_manifest_controls=manifest_controls(p94, check, text, top, cpp, unit))
    probe.sample(reserve=True)
    _, make, cxx, _, _ = toolchain
    quoted = shlex.quote(str(cxx))
    probe.step(UNIT_STEPS[2] if unit else "compile",
               (make, "-j1", "-f", prefix + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                "CXX=" + quoted, "LINK=" + quoted), cwd=obj, timeout=(UNIT_TIMEOUT if unit else MODE_TIMEOUT)[2])
    require(not any(path.suffix in (".pch", ".gch") for path in obj.rglob("*")) and hashes(info) == stamps,
            "compiled_pch_or_changed_translation", top)
    probe.phase[0] = base + "-compiler-dependencies"
    dependencies = {key: canonical(obj / name) for key, name in (
        ("driver", cpp.stem + ".d"), ("unity", prefix + "__ALL.d"),
    )}
    depfiles, roles, dep_tests = {}, {}, {}
    for kind, path in dependencies.items():
        raw = path.read_text(encoding="utf-8")
        bind = lambda text: p107["dep_roles"](p94, text, kind, top, cpp, cpp_role, obj, tool_paths, proof)
        roles[kind], inputs = bind(raw)
        depfiles.update({kind + "/" + label: file for label, file in inputs.items()})
        anchor = prefix + (".h" if kind == "driver" else "__Syms.h")
        dep_tests[kind] = rejects(bind, {
            "foreign_model_header": raw.replace(anchor, "foreign_model_header.h", 1),
            "foreign_verilated_runtime": raw.replace("verilated.h", "wrong_runtime.h", 1),
            "extra_compiler_dependency": raw + "foreign_unit.hpp\n",
        })
    binary = canonical(obj / prefix)
    with binary.open("rb") as elf:
        require(elf.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "not_executable_native_elf", top)
    result.update(cpp_dependency_roles=roles,
                  cpp_dependency_manifest_sha256=digest(dependencies["driver"]),
                  model_dependency_manifest_sha256=digest(dependencies["unity"]),
                  rejected_cpp_dependency_controls=dep_tests["driver"], rejected_model_dependency_controls=dep_tests["unity"])
    watched = {**info, **opens, **dependencies, **depfiles, "binary": binary}
    return binary, watched, hashes(watched)


def exact_output(mode, text, unit):
    expect = (UNIT_RESULT if unit else MODE_RESULT)[mode]
    stamp = (UNIT_RAW if unit else MODE_RAW)[mode]
    prefix = UNIT_PREFIX if unit else MODE_PREFIX[mode]
    pat = re.escape(prefix) + "".join(f" {key}=(0|[1-9][0-9]*)" for key in expect) + r"\n"
    found = re.fullmatch(pat, text)
    require(found is not None, "bad_exact_pass_record", mode)
    row = dict(zip(expect, map(int, found.groups())))
    require(row == expect and sha(text.encode("ascii")) == stamp and row["checks"] > 0 and row["cycles"] > 0,
            "changed_exact_native_trajectory", mode)
    if unit:
        require(row["cases"] == {"full": 6, "early_b": 1, "orphan_b": 2}[mode], "changed_unit_case_scope", mode)
    elif mode == "wrong_first":
        allow = {"checks", "cycles", "format_accepts", "format_fault", "cold_w_alone", "cold_demand",
                 *(f"ref{i}" for i in range(4))}
        require(row["format_accepts"] == row["format_fault"] == 1 and row["cold_w_alone"] == 4
                and row["cold_demand"] >= 16 and [row[f"ref{i}"] for i in range(4)] == [1]*4
                and all(v == 0 for k, v in row.items() if k not in allow),
                "wrong_first_admitted_tested_work", mode)
    else:
        require(row["format_accepts"] == row["younger_scalar_paid"] == row["duplicate_nonlast"]
                == row["duplicate_last_edge"] == row["duplicate_reacquire"] == row["scalar_r_under_b"]
                == row["scalar_b_before_bulk"] == row["exact_b_reuse"] == row["b_turnover_edge"] == 1
                and row["format_fault"] == 0 and row["ordered_w_wait"] == 8 and row["ordered_w_release_edge"] == 1
                and min(row[k] for k in ("early_w", "held_r_peer_ready", "duplicate_between", "duplicate_last_hold",
                                         "both_b_held", "scalar_phy_hold")) >= 8
                and row["rejected_r"] == 3 and row["rejected_b"] == 1
                and row["lower_bulk"] + row["lower_scalar"] == row["lane_admits"] == 13
                and row["phy_reads"] == 11 and row["phy_writes"] == 3
                and row["phy_reads"] + row["phy_writes"] == row["native_returns"] == row["phy_returns"] == 14,
                "unproven_mixed_pair_paid_original_evidence", mode)
    return row


def result_controls(mode, raw, unit):
    rows = (UNIT_RESULT if unit else MODE_RESULT)[mode]
    prefix = UNIT_PREFIX if unit else MODE_PREFIX[mode]
    items = [f"{k}={v}" for k, v in rows.items()]
    transcripts = UNIT_RESULT if unit else MODE_RESULT
    def original(other):
        stem = UNIT_PREFIX if unit else MODE_PREFIX[other]
        return stem + "".join(f" {k}={v}" for k, v in transcripts[other].items()) + "\n"
    return rejects(lambda text: exact_output(mode, text, unit), {
        "missing": "", "duplicate": raw + raw, "extraneous_output": raw + "unexpected\n",
        "wrong_lf": raw.replace("\n", "\r\n"), "missing_lf": raw.rstrip("\n"),
        "foreign_field": raw.replace(" checks=", " other=", 1), "duplicate_field": raw.replace(" checks=", " cycles=", 1),
        "noncanonical_count": raw.replace(" checks=", " checks=0", 1), "signed_count": raw.replace(" checks=", " checks=+", 1),
        "wrong_order": prefix + " " + " ".join((items[1], items[0], *items[2:])) + "\n",
        **{"wrong_mode_" + other: original(other) for other in transcripts if other != mode},
        **{f"changed_{k}": raw.replace(f" {k}={v}", f" {k}={v+1}", 1) for k, v in rows.items()},
    })


def run_modes(p94, probe, binary, watched, modes, order, arguments, timeout, unit):
    require(tuple(arguments) == order and not modes and len(set(arguments.values())) == len(order),
            "ambiguous_exact_process_invocations", TOP)
    for mode in order:
        argv = arguments[mode]
        label = sim_label(mode, unit)
        require(p94["digest"](binary) == watched["binary"], "shared_native_model_changed_before_mode", label)
        log = probe.step(label, (binary, *argv), cwd=binary.parent.parent, timeout=timeout)
        counts = exact_output(mode, log, unit)
        rejected = result_controls(mode, log, unit)
        require(p94["digest"](binary) == watched["binary"], "shared_native_model_changed_after_mode", label)
        step = probe.steps[label]
        modes[mode] = {"argv": list(argv), "counts": counts, "stdout_sha256": step["log_sha256"],
                       "binary_sha256": watched["binary"], "steps": {"simulate": step},
                       "rejected_result_controls": rejected}

def check_pins():
    shas = (P107_POLICY_SHA256, ANCESTOR_LEDGER_SHA256, SOURCE_LEDGER_SHA256, READ_SHA256, PRODUCT_SHA256,
            PRODUCT_MANIFEST_SHA256, *NEW_PINS.values(), *MODE_RAW.values(), *UNIT_RAW.values(),
            *(stamp for entry in FIXTURE_PINS.values() for stamp in entry[1:3]))
    for proof in (DIRECT, UNIT_DIRECT):
        require(set(proof["front"]) == {"lint", "translate"} and set(proof["build"]) == {"compile", "classes"}
                and set(proof["dep_count"]) == set(proof["dep_raw"]) == set(proof["dep_normal"]) == {"driver", "unity"}
                and proof["opened_count"] == sum(proof["opened_roles"].values()),
                "changed_direct_evidence_schema", TOP)
        shas += (proof["archive"], proof["binary"], proof["verfiles"], proof["opened_ledger"],
                 *proof["front"].values(), *proof["build"].values(), *proof["dep_raw"].values(), *proof["dep_normal"].values())
    require(all(re.fullmatch(r"[0-9a-f]{64}", x) for x in shas)
            and all(re.fullmatch(r"[0-9a-f]{40}", DIRECT[key]) for key in ("source", "tree", "parent"))
            and tuple(MODE_RESULT) == tuple(MODE_RAW) == tuple(MODE_ARGS) == MODE_ORDER
            and tuple(UNIT_RESULT) == tuple(UNIT_RAW) == tuple(UNIT_ARGS) == UNIT_ORDER
            and all(len(row) == 45 and tuple(row) == tuple(MODE_RESULT["mounted"]) for row in MODE_RESULT.values())
            and all(tuple(row) == ("checks", "cycles", "cases") for row in UNIT_RESULT.values())
            and sum(row["checks"] for row in MODE_RESULT.values()) == 25240,
            "unsealed_measured_result_or_source", TOP)


def qualify_unit(p107, p94, probe, pins, toolchain, tool_paths, result):
    directory = probe.out / "unit"
    directory.mkdir()
    (directory / "tmp").mkdir()
    cpp, hdl = canonical(ROOT / UNIT_CPP), (canonical(ROOT / WRITER_RTL),)
    cpp_role = "repository/" + UNIT_CPP.as_posix()
    lint, translate = commands(UNIT_TOP, hdl, cpp, True)
    result.update(scope="Isolated exact writer leaf with modeled peer offers. Full, early B, and orphan B "
                        "mode invocations share one fresh native model; no mounted AXI, RS1 or PHY credit.",
                  assertions_enabled=True, top=UNIT_TOP, hdl_roles=[WRITER_RTL.as_posix()], cpp_role=cpp_role,
                  artifact_cap_bytes=UNIT_CAP, warning_count=0, bound_direct=UNIT_DIRECT,
                  bound_direct_stdout_sha256=UNIT_RAW, mode_order=list(UNIT_ORDER))
    for step, argv, seconds in zip(UNIT_STEPS, (lint, translate), UNIT_TIMEOUT[:2]):
        probe.step(step, (toolchain[0], *argv), cwd=directory, timeout=seconds)
    binary, paths, evidence = compile_model(p107, p94, probe, directory, UNIT_TOP, cpp, cpp_role,
                                            toolchain, tool_paths, translate, pins, {}, UNIT_DIRECT, result, True)
    run_modes(p94, probe, binary, evidence, result["modes"], UNIT_ORDER, UNIT_ARGS, UNIT_TIMEOUT[3], True)
    result.update(binary_sha256=evidence["binary"], counts={m: result["modes"][m]["counts"] for m in UNIT_ORDER},
                  steps={step.removeprefix("unit-"): probe.steps[step] for step in (
                      *UNIT_STEPS, *(sim_label(m, True) for m in UNIT_ORDER),
                  )})
    require(p94["fingerprints"](paths) == evidence, "changed_writer_unit_after_modes", UNIT_TOP)
    return paths, evidence


def verify(args, out, receipt, phase):
    phase[0] = "pins"
    check_pins()
    p107 = load_p107()
    p94 = p107["load_p94"]()
    pins, source_paths, source_sha = inventory(p107, p94)
    toolchain, tools, tool_sha = p94["configure_tools"](args)
    require(len(tool_sha) == 17 and tool_sha.keys() == tools.keys(), "different_pinned_tool_scope", TOP)
    require((p94["FLOOR"], p94["START"], p94["ABORT"], p94["CAP"], p94["POLL_SECONDS"])
            == (10737418240, 11005853696, 10871635968, 134217728, 0.2),
            "changed_verified_resource_guard", TOP)
    plan = ordered_steps(p107)
    verilator, _, _, git, python = toolchain
    receipt.update(source_sha256=source_sha, source_ledger_sha256=SOURCE_LEDGER_SHA256,
                   ancestor_ledger_sha256=ANCESTOR_LEDGER_SHA256,
                   ancestor_policy_sha256={P107_POLICY.as_posix(): P107_POLICY_SHA256,
                                           p107["P94_POLICY"].as_posix(): p107["P94_POLICY_SHA256"]},
                   frozen_dependency_sha256=p94["FROZEN_SHA256"], tool_sha256=tool_sha,
                   verilator_version=p94["VERILATOR_VERSION"], assertion_flags=["-DASSERTIONS", "--assert"],
                   storage={"free_floor_bytes": p94["FLOOR"], "required_initial_free_bytes": p94["START"],
                            "sampled_abort_bytes": p94["ABORT"], "artifact_cap_bytes": p94["CAP"],
                            "sample_interval_seconds": p94["POLL_SECONDS"]},
                   rejected_strict_diagnostic_controls=rejects(p94["no_diagnostics"], {
                       "warning": "%Warning-WIDTH: unexpected\n", "error": "%Error: unexpected\n",
                       "fatal": "%Fatal: unexpected\n", "native_warning": "fixture.cpp:1:4: warning: unexpected\n",
                   }))
    probe = Probe(p94, out, receipt, phase, plan)
    head = p107["clean_checkout"](probe, git, "before")
    receipt["checkout_head"] = head
    tracked = probe.step("git-tracked", (git, "--no-optional-locks", "-C", ROOT, "ls-files", "--error-unmatch",
                                        "--", *sorted(source_paths)), timeout=15).splitlines()
    require(len(tracked) == len(set(tracked)) == len(source_paths) and set(tracked) == set(source_paths),
            "untracked_bound_source_role", TOP)
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) == p94["VERILATOR_VERSION"] + "\n",
            "different_verilator_version", TOP)
    unit_paths, unit_evidence = qualify_unit(p107, p94, probe, pins, toolchain, tools, receipt["unit"])

    projections = p107["Projections"](p94, probe, python)
    hdl, generated_open, cpp = prepare(p107, p94, projections, pins)
    ledger = projections.ledger()
    receipt["generated_source_sha256"] = ledger
    receipt["generated_fixture_sha256"] = {name: ledger[name] for name in ("p108-board/" + SV_NAME, "p108-cpp/" + CPP_NAME)}

    def role(path):
        return path.relative_to(ROOT if path.is_relative_to(ROOT) else out).as_posix()
    generated = {path: (role(path), ledger[role(path)]) for path in generated_open}
    lint, translate = commands(TOP, hdl, cpp, False)
    receipt["verilator_command_binding"] = {"hdl_top": TOP, "ordered_hdl": [role(path) for path in hdl],
                                          "cpp": role(cpp), "cpp_sha256": p94["digest"](cpp), "cpp_standard": "c++17"}
    for step, command, seconds in zip(("lint", "translate"), (lint, translate), MODE_TIMEOUT[:2]):
        probe.step(step, (verilator, *command), timeout=seconds)
    binary, paths, evidence = compile_model(p107, p94, probe, out, TOP, cpp, role(cpp), toolchain, tools, translate,
                                            pins, generated, DIRECT, receipt, False)
    require(unit_evidence["binary"] != evidence["binary"], "aliased_writer_unit_and_mounted_exe", TOP)
    run_modes(p94, probe, binary, evidence, receipt["modes"], MODE_ORDER, MODE_ARGS, MODE_TIMEOUT[3], False)
    require(p107["clean_checkout"](probe, git, "after") == head, "checkout_changed_during_native_gate", TOP)
    phase[0] = "postflight"
    projections.postflight()
    probe.sample()
    stable = p94["fingerprints"]
    require(tuple(probe.steps) == plan and probe.calls == len(plan)
            and tuple(receipt["unit"]["modes"]) == UNIT_ORDER and tuple(receipt["modes"]) == MODE_ORDER
            and stable(source_paths) == source_sha and stable(tools) == tool_sha and stable(paths) == evidence
            and stable(unit_paths) == unit_evidence
            and all(p94["digest"](out / row["log"]) == row["log_sha256"] for row in probe.steps.values()),
            "changed_bound_evidence", "tracked, generated, model, compiler, tool or step log changed")
    receipt.update(assertions_enabled=True, binary_sha256=evidence["binary"], warning_count=0,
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
        "scope": "Optional mixed AXI can hold one genuine original AW per bulk and scalar port. "
                 "Original AW order governs shared W even with a younger private-ready port. The younger scalar B "
                 "offers while the older distinct bulk WRITE is physically owed, holds while both original Bs "
                 "become eligible, and is accepted first. Full duplicate AWID stays fenced through the older "
                 "accepted B. This specific "
                 "modeled RS1 workload pays a scalar masked readback while a distinct older physical WRITE "
                 "is owed, then verifies both bulk words and all scalar unstrobed bytes. The original read and mount "
                 "paths are retained. Wrong first format accepts only the declaration, blocks tested demand and "
                 "observes modeled REF on all four lanes. The three isolated writer modes are separate from "
                 "the mounted credit. No default integration, arbitrary AXI outstanding behavior, physical HBM, "
                 "bandwidth, or mounted patrol workload claim.",
        "mode_order": list(MODE_ORDER), "modes": {}, "unit": {"modes": {}}, "steps": {},
        "bound_direct_source": DIRECT["source"], "bound_direct_tree": DIRECT["tree"], "bound_direct_parent": DIRECT["parent"],
        "bound_direct_model_sha256": DIRECT["binary"], "bound_direct_verfiles_sha256": DIRECT["verfiles"],
        "bound_direct_cpp_dependency_sha256": DIRECT["dep_raw"]["driver"],
        "bound_direct_model_dependency_sha256": DIRECT["dep_raw"]["unity"],
        "bound_direct_archive_sha256": DIRECT["archive"], "bound_direct_frontend_sha256": DIRECT["front"],
        "bound_direct_build_sha256": DIRECT["build"], "bound_direct_stdout_sha256": MODE_RAW,
    }
    phase = ["preflight"]
    try:
        verify(args, out, receipt, phase)
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure={"phase": phase[0], "code": getattr(error, "code", "tool_or_io_error")})
        print(f"{phase[0]}: {error}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    with (out / "summary.json").open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(receipt, indent=2) + "\n")
    print(f"Modeled mixed guarded write pair {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
