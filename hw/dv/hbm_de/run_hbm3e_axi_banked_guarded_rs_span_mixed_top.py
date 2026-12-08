#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the mixed mounted AXI profile and a separate exact R2 dispatcher model."""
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
TARGET = "hbm3e_axi_banked_guarded_rs_span_mixed_top"
TOP = "tb_" + TARGET
CPP_NAME, SV_NAME = TOP + ".cpp", TOP + ".sv"
RUNNER = DV / ("run_" + TARGET + ".py")
P94_POLICY = DV / "run_hbm3e_axi_banked_guarded_rs_span_u64_top.py"
P94_POLICY_SHA256 = "65b8b8dd81bbf5841dfde33674fd1b5b1f241b1ee5e6b868c637233fdffc6a89"
ANCESTOR_LEDGER_SHA256 = "73699acf83d819fe4b0fa1a88fe9ff4ca50ff01b2334f5d4794288d863afec72"
SOURCE_LEDGER_SHA256 = "cdf5b561bdd3e428866bfec64ec7633e54d17ba8595f719ba1455f41787ef422"
UNIT_TOP = "VX_hbm3e_axi_mixed_profile_dispatch"
DISPATCHER = HBM / (UNIT_TOP + ".sv")
UNIT_CPP = DV / "tb_hbm3e_axi_mixed_profile_dispatch.cpp"
PRODUCT_GENERATOR = Path("hw/scripts/derive_hbm3e_axi_banked_guarded_rs_span_mixed.py")
SV_GENERATOR = DV / "derive_p107_axi_mixed_profile_sv.py"
CPP_GENERATOR = DV / "derive_p107_axi_banked_guarded_rs_span_mixed_cpp.py"
PRODUCT_NAME = "VX_" + TARGET + ".sv"
PRODUCT_MANIFEST = "p107-product-manifest.json"
PRODUCT_SHA256 = "6c26f5f1548a31d9da3c4a13b3be9129b11bc146651af783025115ad599954b6"
PRODUCT_MANIFEST_SHA256 = "1eae744e2cc9695354bbc3b754a1fc2e7e4f9801a5e3b5b65247f640999f10d9"
NEW_PINS = {
    "hw/rtl/hbm3e/VX_hbm3e_axi_mixed_profile_dispatch.sv": "f8c941580c778e384f5d10c88b11622275be0eeac2de2c672da2dc7a1c903ca9",
    "hw/dv/hbm_de/tb_hbm3e_axi_mixed_profile_dispatch.cpp": "27ac07832636ed3b26158d016fe482338de904110c9dfc23ffb4ec6d05ad21fb",
    "hw/scripts/derive_hbm3e_axi_banked_guarded_rs_span_mixed.py": "db9104e33614384cf6318183868258fa988cf2ac59ccf857ead65a691806393e",
    "hw/dv/hbm_de/derive_p107_axi_mixed_profile_sv.py": "0825bd729e2deae1524c8ca2986aa8964241140baf14aeb380ede18010ae1fe4",
    "hw/dv/hbm_de/derive_p107_axi_banked_guarded_rs_span_mixed_cpp.py": "06b21cdee3fcbe8765d2a7f7bdcf48900142df6693f70edfdfbc54a26ac7646c"
}
FIXTURE_PINS = {
    "sv": [
        "tb_hbm3e_axi_banked_guarded_rs_span_mixed_top.sv",
        "126101837461e02456fd487e9f7e82142f50d5ec9678bfc51bb6adbc7cff1c01",
        "e51cf9108d3bfee3b06fc9e67b9212be05a315d465064cf8790ad23b011917a7"
    ],
    "cpp": [
        "tb_hbm3e_axi_banked_guarded_rs_span_mixed_top.cpp",
        "48b94c1685000c16f16e8bab8acc80e3cc9511b246a14065c3abfa7289c544d6",
        "a0bc1c9019d125c24a56ff3f276e0efd4f9306888ccdd62797f190f75f93f2e1"
    ]
}

# Historical direct evidence pins only; no captured executable or archive is
# required or run by the named gate. Both models are rebuilt from clean source.
DIRECT = {
    "source": "1c4be7130e6df2fb95f16257f3176323de6d7e6d",
    "tree": "d07aa5458cfd733254bc023cd6a60e6265361a6f",
    "parent": "d42aa387c9fe9238160c6c404e282e8ef1a7f8b8",
    "binary": "670b85615ac309109a5669cb3a2c8d48615874f2ce1193e572a00bcbd2aa4031",
    "archive": "4ac30449deeeb69005023c499b14e29e5a9b52fa2c3704967db2de02b684b4de",
    "artifact_count": 29,
    "verfiles": "da4faca2dbfd5c1cc7a6c6c9c3498fb6bcba5d281c74b1d8ee8888173891dd0a",
    "opened_count": 25,
    "opened_ledger": "f65b5cf43d8e7432525e68b1ee8ede815ca6cc1f59805a286c3a085e44c7179b",
    "opened_roles": {
        "tool": 3,
        "generated": 5,
        "git": 17
    },
    "front": {
        "lint": "f070bd9dbe076f4dc195ac40f403d08efa67ede82c514e0d7d311bf889517700",
        "translate": "de6a3ab630789304daa504efe268d1db43e82cb82b11d935ac50189de2b33b06"
    },
    "build": {
        "compile": "5562f5f742fc1bb250a52931644e1438eb925d850d3d28424dd59743e5204bab",
        "classes": "e488635398295760bcf2445a252e3744a0e58a7f86b2e8b60697b9e8251995c1"
    },
    "dep_raw": {
        "driver": "96444cd7d92285c6c829bd3058aa27bbd37d9e3e8e71baa12af20f1c6091d003",
        "unity": "199a28efb563795950f394fc31d1406a32297a19655ccf69be7933be254e764e"
    },
    "dep_normal": {
        "driver": "952e88afe8ac14a3d2aa892738687f5bdd1723f20ec464c7544b96d11c62de86",
        "unity": "68d910d7125aefbc2dd5aa0c3d18fbcc62eae6f155d02faf9bab63e84c452db0"
    },
    "dep_count": {
        "driver": 7,
        "unity": 20
    }
}
UNIT_DIRECT = {
    "binary": "80b7127fccd53d2b31c0f5975b2db2f7f55495c7283cbd156c337a0a59ebc62b",
    "archive": "299ce0b7d043ec192771ae16b4f0afba1032a54fd20e5cf2269a782022cb71bc",
    "artifact_count": 25,
    "verfiles": "20be4129b071de4e01226cfbbceb4fe5bf702f7afdd2d919c0be96199e9e6a57",
    "opened_count": 4,
    "opened_ledger": "3de516a1096afc5f4ec97cca26142598ea3e8e1291237d05b6e4c06a1376c0d5",
    "opened_roles": {
        "tool": 3,
        "git": 1
    },
    "front": {
        "lint": "c758144f30a4536e9622907e0addef0f27ddbfbb3a94338d49faf367dc8340f3",
        "translate": "d21150525c56b57c4849f99e9ca6f09495a8087cd036a6f16edf1614c0442456"
    },
    "build": {
        "compile": "923276632902dab74edfd295e8b7fb408b6761091e15a700dc54ce8ba0696a5e",
        "classes": "d9be9ca44af06ad1914a88894d11504a185c6faab5fe9625ea3746fb20a89f50"
    },
    "dep_raw": {
        "driver": "fe6bf1f9e8edec44955bf71c9abef8e56bae025b1f3e0371d588571e1e14776b",
        "unity": "3100a3307ab35bc301a3bc5a96c4f00f3284758d3264b45657f037fa129fea3d"
    },
    "dep_normal": {
        "driver": "d957e5ece106e293602239382996737c9be36b812adbf572fd6abf7d89466d50",
        "unity": "9c355febb90f4852fe02a38861b53825c56a94e2f70735e3c0be6256225d6899"
    },
    "dep_count": {
        "driver": 7,
        "unity": 16
    }
}
MODE_ORDER = ("mounted", "wrong_first")
UNIT_ORDER = ("full", "premature_b", "prior_unowned_r")
MODE_ARGS = {"mounted": (), "wrong_first": ("--wrong-first",)}
UNIT_ARGS = {"full": (), "premature_b": ("--premature-b",), "prior_unowned_r": ("--prior-unowned-r",)}
MODE_PREFIX = {mode: "PASS " + TARGET.removesuffix("_top") + "_" + mode for mode in MODE_ORDER}
UNIT_PREFIX = "P107_MIXED_DISPATCH_UNIT PASS"
MODE_RESULT = {
    "mounted": {
        "checks": 23850,
        "cycles": 912,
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
        "scalar_b_blocks_aw_w": 65,
        "scalar_r_under_b": 1,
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
        "scalar_b_blocks_aw_w": 0,
        "scalar_r_under_b": 0,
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
    "mounted": "062ffdeb9daef349abcd2cc7c41fa6c41e4a741a1cccd5f89e61abc7899a1019",
    "wrong_first": "83638db6a4922386f7f913379065f9f526c64d28ac40002e95868aa35b0ac4e3"
}
UNIT_RESULT = {
    "full": {
        "checks": 2763,
        "cycles": 337,
        "cases": 9
    },
    "premature_b": {
        "checks": 24,
        "cycles": 5,
        "cases": 1
    },
    "prior_unowned_r": {
        "checks": 24,
        "cycles": 5,
        "cases": 1
    }
}
UNIT_RAW = {
    "full": "5f7ebc603eac43aaf290989238ca567138b28063cb4fb50b79611e457fdf0cf3",
    "premature_b": "0a0dd349aae38c7ea19d50253c6fb7203e5fb4bf64e082ffd20b191d181c73d2",
    "prior_unowned_r": "0a0dd349aae38c7ea19d50253c6fb7203e5fb4bf64e082ffd20b191d181c73d2"
}

UNIT_CAP = 32 << 20
UNIT_TIMEOUT = (25, 35, 60, 25)
MODE_TIMEOUT = (60, 60, 200, 60)
UNIT_STEPS = ("unit-lint", "unit-translate", "unit-compile")
FIXTURE_ROLES = tuple(f"p{phase}_{kind}" for phase in range(90, 95) for kind in ("sv", "cpp"))


def sim_label(mode, unit=False):
    return ("unit-" if unit else "") + "simulate-" + mode.replace("_", "-")


STEP_PLAN = ("git-root-before", "git-head-before", "git-status-before", "git-tracked", "verilator-version",
             *UNIT_STEPS, *(sim_label(m, True) for m in UNIT_ORDER), "derive-p91-product",
             *("derive-" + role.replace("_", "-") for role in FIXTURE_ROLES),
             "derive-p92-product", "derive-p92-product-manifest",
             "derive-p93-product", "derive-p93-product-manifest",
             "derive-p94-top", "derive-p94-engine", "derive-p94-manifest",
             "derive-p107-top", "derive-p107-manifest", "derive-p107-sv", "derive-p107-cpp",
             "lint", "translate", "compile", *(sim_label(m) for m in MODE_ORDER),
             "git-root-after", "git-head-after", "git-status-after")
TOOL_PATH = re.compile(r"/[A-Za-z0-9_./-]+")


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


def load_p94():
    path = canonical(ROOT / P94_POLICY)
    raw = path.read_bytes()
    require(sha(raw) == P94_POLICY_SHA256, "changed_p94_policy", path.name)
    p94 = {"__name__": "_frozen_p94_policy", "__file__": str(path)}
    exec(compile(raw, str(path), "exec", dont_inherit=True), p94)
    require(p94["ROOT"] == ROOT and tuple(p94["FIXTURE_PROJECTIONS"]) == FIXTURE_ROLES,
            "different_p94_projection_scope", path.name)
    return p94


def sources(p94):
    ancestor = p94["FROZEN_PINS"] | p94["NEW_PINS"]
    ledger = p94["manifest_sha"]
    require(len(p94["FROZEN_PINS"]) == 34 and len(p94["NEW_PINS"]) == 4 and len(ancestor) == 38
            and ledger(p94["FROZEN_PINS"]) == p94["FROZEN_SHA256"]
            and ledger(ancestor) == p94["SOURCE_LEDGER_SHA256"] and P94_POLICY.as_posix() not in ancestor,
            "changed_p94_full_source_scope", TOP)
    ancestor[P94_POLICY.as_posix()] = P94_POLICY_SHA256
    require(ledger(ancestor) == ANCESTOR_LEDGER_SHA256 and ancestor.keys().isdisjoint(NEW_PINS)
            and set(NEW_PINS) == {p.as_posix() for p in (DISPATCHER, UNIT_CPP, PRODUCT_GENERATOR, SV_GENERATOR, CPP_GENERATOR)},
            "unexpected_mixed_source_roles", TOP)
    pins = ancestor | NEW_PINS
    require(len(pins) == 44 and ledger(pins) == SOURCE_LEDGER_SHA256 and RUNNER.as_posix() not in pins,
            "changed_sealed_source_ledger", TOP)
    paths = {name: canonical(ROOT / name) for name in (*pins, RUNNER.as_posix())}
    measured = p94["fingerprints"](paths)
    require(len(measured) == 45 and {k: measured[k] for k in pins} == pins, "changed_exact_source_bytes", TOP)
    return pins, paths, measured

class Probe:
    def __init__(self, p94, out, receipt, phase):
        self.p94, self.out, self.receipt, self.phase = p94, out, receipt, phase
        self.steps, self.calls = receipt["steps"], 0
        require(len(STEP_PLAN) == len(set(STEP_PLAN)) == 41, "ambiguous_step_sequence", TOP)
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
        require(self.calls < len(STEP_PLAN) and STEP_PLAN[self.calls] == name and name not in self.steps,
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


class Projections:
    def __init__(self, p94, probe, python):
        self.p94, self.probe, self.python, self.out = p94, probe, python, probe.out
        self.staged = {}

    def remember(self, directory, rows):
        require(directory not in self.staged, "duplicate_projected_role", directory.name)
        result = self.p94["checked_projection"](directory, rows)
        self.staged[directory] = rows
        return result

    def fixture(self, step, gen, inputs, directory, pins):
        require(len(pins) == 3, "invalid_artifact_receipt", step)
        name, stamp, log_sha = pins
        self.probe.step(step, (self.python, "-B", ROOT / gen, *inputs, directory), exact_stdout=log_sha)
        return self.remember(directory, {name: stamp})[name]

    def emit(self, directory, files):
        directory.mkdir()
        for name, (text, _) in files.items():
            with (directory / name).open("xb") as stream:
                stream.write(text.encode("utf-8"))
        return self.remember(directory, {name: stamp for name, (_, stamp) in files.items()})

    def ledger(self):
        return {(directory.relative_to(self.out) / name).as_posix(): stamp
                for directory, rows in self.staged.items() for name, stamp in rows.items()}

    def postflight(self):
        for directory, rows in self.staged.items():
            self.p94["checked_projection"](directory, rows)


def ready_sources(p94, p, pins):
    def get(label):
        return p94[label]

    def port_fixture(role, gen, inputs, location):
        return p.fixture("derive-" + role.replace("_", "-"), get(gen), inputs, p.out / location,
                         get("FIXTURE_PROJECTIONS")[role])

    def input_role(flag, name):
        path = get(name)
        return flag, ROOT / path, pins[path.as_posix()]

    def argv(gen, inputs):
        return (p.python, "-B", ROOT / gen, *(item for flag, path, _ in inputs for item in (flag, path)))

    def inverse(inputs, recipe, name, stamp):
        return {"artifact": {"filename": name, "sha256": stamp}, "format_version": 1,
                "inverse_verified": True, "recipe": recipe, "sources": {path.name: h for _, path, h in inputs}}

    port = get("P91_PRODUCT_NAME")
    span_sha = get("P91_PRODUCT_SHA256")
    span_meta = get("P91_PRODUCT_MANIFEST")
    span_meta_sha = get("P91_PRODUCT_INVERSE_SHA256")
    span_dir = p.out / get("P91_PROD_ROLE")
    span_inputs = tuple(input_role(flag, role) for flag, role in (
        ("--source", "P80_PRODUCT"), ("--rs-patrol", "RS_PATROL"),
        ("--rs-codeword", "RS_CODEWORD"), ("--scrub-patrol", "SCRUB_PATROL"),
    ))
    log = p.probe.step("derive-p91-product", (*argv(get("P91_PRODUCT_GENERATOR"), span_inputs), "--out-dir", span_dir),
                       exact_stdout=span_meta_sha)
    span = p.remember(span_dir, {port: span_sha, span_meta: span_meta_sha})
    require(json.loads(log) == inverse(span_inputs, "banked-rs-span-v1", port, span_sha)
            and log.encode() == span[span_meta].read_bytes(), "p91_exact_inverse_drift", port)
    span = span[port]

    sv90 = port_fixture("p90_sv", "P90_SV_GENERATOR", (ROOT / get("P83_BOARD"),), "p90-board")
    cpp90 = port_fixture("p90_cpp", "P90_CPP_GENERATOR", (ROOT / get("P83_DRIVER"), ROOT / get("P82_DRIVER")), "p90-cpp")
    sv91 = port_fixture("p91_sv", "P91_SV_GENERATOR", (ROOT / get("P80_BOARD"),), "p91-board")
    cpp91 = port_fixture("p91_cpp", "P91_CPP_GENERATOR", (ROOT / get("P80_DRIVER"), ROOT / get("P82_DRIVER")), "p91-cpp")
    sv92 = port_fixture("p92_sv", "P92_SV_GENERATOR", (sv90, sv91), "p92-board")
    cpp92 = port_fixture("p92_cpp", "P92_CPP_GENERATOR", (cpp90, cpp91), "p92-cpp")
    sv93 = port_fixture("p93_sv", "P93_SV_GENERATOR", (sv92,), "p93-board")
    cpp93 = port_fixture("p93_cpp", "P93_CPP_GENERATOR", (cpp92,), "p93-cpp")
    sv94 = port_fixture("p94_sv", "SV_GENERATOR", (sv93,), get("SV_ROLE"))
    cpp94 = port_fixture("p94_cpp", "CPP_GENERATOR", (cpp93,), get("CPP_ROLE"))

    def prod_ancestor(stage, inputs, recipe):
        root = f"P{stage}_PRODUCT_"
        role = f"derive-p{stage}-product"
        name, stamp, manifest = (get(root + field) for field in ("NAME", "SHA256", "MANIFEST"))
        inv_sha = get(root + "INVERSE_SHA256")
        cmd = argv(get(root + "GENERATOR"), inputs)
        rendered = p.probe.step(role, cmd, exact_stdout=stamp)
        receipt = p.probe.step(role + "-manifest", (*cmd, "--manifest"), exact_stdout=inv_sha)
        require(json.loads(receipt) == inverse(inputs, recipe, name, stamp), "ancestor_product_inverse_drift", role)
        output = p.emit(p.out / get(f"P{stage}_PROD_ROLE"),
                        {name: (rendered, stamp), manifest: (receipt, inv_sha)})
        return output[name]

    shared = "--rs-span", span, span_sha
    bulk92 = prod_ancestor(92, (input_role("--source", "P90_PRODUCT"), shared), "axi-banked-rs-span-v1")
    bulk93 = prod_ancestor(93, (("--source", bulk92, get("P92_PRODUCT_SHA256")), shared,
                               input_role("--read-pair", "READ_PAIR")), "axi-banked-rs-span-read-pair-v1")
    inputs94 = (("--source", bulk93, get("P93_PRODUCT_SHA256")), shared,
                input_role("--u64-source", "LEGACY_U64"), input_role("--mounted-u64", "MOUNTED_U64"))
    args94 = argv(get("PRODUCT_GENERATOR"), inputs94)
    stems94 = (("top", get("PRODUCT_NAME"), get("PRODUCT_SHA256")),
               ("engine", get("ENGINE_NAME"), get("ENGINE_SHA256")),
               ("manifest", get("PRODUCT_MANIFEST"), get("PRODUCT_INVERSE_SHA256")))
    emitted94 = {name: (p.probe.step("derive-p94-" + kind, (*args94, "--emit", kind), exact_stdout=digest), digest)
                 for kind, name, digest in stems94}
    require(json.loads(emitted94[get("PRODUCT_MANIFEST")][0]) == {
        "artifacts": {filename: stamp for kind, filename, stamp in stems94 if kind != "manifest"},
        "format_version": 1, "inverse_verified": True, "recipe": "axi-banked-rs-span-bulk-and-u64-v1",
        "sources": {source.name: digest for _, source, digest in inputs94},
    }, "p94_two_product_inverse_drift", TOP)
    outputs94 = p.emit(p.out / get("PROD_ROLE"), emitted94)
    split, engine = outputs94[get("PRODUCT_NAME")], outputs94[get("ENGINE_NAME")]

    args107 = (*argv(PRODUCT_GENERATOR, (("--source", split, get("PRODUCT_SHA256")),
                                        ("--dispatcher", ROOT / DISPATCHER, pins[DISPATCHER.as_posix()]))), "--emit")
    text107 = p.probe.step("derive-p107-top", (*args107, "top"), exact_stdout=PRODUCT_SHA256)
    receipt107 = p.probe.step("derive-p107-manifest", (*args107, "manifest"), exact_stdout=PRODUCT_MANIFEST_SHA256)
    require(json.loads(receipt107) == {
        "connected_p94_pins": 131, "dispatcher_sha256": pins[DISPATCHER.as_posix()], "header_inverse_verified": True,
        "output_sha256": PRODUCT_SHA256, "unchanged_p94_sha256": get("PRODUCT_SHA256"),
    }, "mixed_wrapper_not_exact_p94_child", TOP)
    mixed = p.emit(p.out / "p107-prod", {
        PRODUCT_NAME: (text107, PRODUCT_SHA256), PRODUCT_MANIFEST: (receipt107, PRODUCT_MANIFEST_SHA256),
    })[PRODUCT_NAME]
    board = p.fixture("derive-p107-sv", SV_GENERATOR, (sv94,), p.out / "p107-board", FIXTURE_PINS["sv"])
    cpp = p.fixture("derive-p107-cpp", CPP_GENERATOR, (cpp94,), p.out / "p107-cpp", FIXTURE_PINS["cpp"])
    explicit = (*(ROOT / f for f in get("RTL_PREFIX")), span, engine, ROOT / get("MOUNTED_U64"), split,
                ROOT / DISPATCHER, mixed, board)
    require(len(explicit) == len(set(explicit)) == 22 and len(p.staged) == 17 and len(p.ledger()) == 23
            and all(TOOL_PATH.fullmatch(str(path)) for path in (*explicit, cpp)),
            "wrong_mixed_projected_source_scope", TOP)
    return explicit, (span, engine, split, mixed, board), cpp


def commands(top, hdl, cpp, unit):
    common = ("--language", "1800-2012", *(("-DSIMULATION",) if not unit else ()),
              "-DASSERTIONS", "--assert", "-Wall", "--top-module", top)
    if unit:
        require(top == UNIT_TOP and hdl == (ROOT / DISPATCHER,) and cpp == ROOT / UNIT_CPP, "wrong_unit_frontend_role", top)
        return (("--lint-only", *common, "--Mdir", "lint.obj", *hdl),
                ("--cc", "--exe", "--output-split", "0", *common, "--Mdir", "obj",
                 "-CFLAGS", "-std=c++17 -O0 -g0", *hdl, cpp))
    require(top == TOP and len(hdl) == 22 and cpp.name == CPP_NAME, "wrong_mounted_frontend_role", top)
    return (("--lint-only", *common, *hdl, "--Mdir", "lint.obj"),
            ("--cc", "--exe", "--output-split", "0", *common, *hdl, "--Mdir", "obj",
             "-CFLAGS", "-std=c++17", cpp))

def opened_manifest(p94, text, argv, pins, generated, tooling, proof, unit):
    lines = text.splitlines()
    expected_cmd = " ".join(map(str, argv))
    require([line for line in lines if re.match(r"^C\b", line)] == [f'C "{expected_cmd}"'],
            "changed_actual_translation_command", TOP)
    tools = {tooling["verilator/" + name].resolve(strict=True): ("verilator/" + name, stamp)
             for name, stamp in p94["VERILATOR_OPENED"].items()}
    tracked = (DISPATCHER,) if unit else (*p94["REPOSITORY_HDL"], DISPATCHER)
    repo = {ROOT / role: ("repository/" + role.as_posix(), pins[role.as_posix()]) for role in tracked}
    expect = {**repo, **tools, **generated}
    require(len(generated) == (0 if unit else 5) and len(expect) == proof["opened_count"]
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
    lib = next(line for line in text.splitlines(keepends=True) if line.startswith("S "))
    size = shlex.split(lib)[1]
    options = {
        "foreign_top": cmd.replace("--top-module " + top, "--top-module foreign_top", 1),
        "foreign_cpp": cmd.replace(cpp.name, "foreign_driver.cpp", 1),
        "wrong_leaf": cmd.replace(DISPATCHER.name, "foreign_dispatcher.sv", 1),
        "assertions_disabled": cmd.replace(" --assert", "", 1),
        "assertions_macro_disabled": cmd.replace(" -DASSERTIONS", "", 1),
        "different_cpp_standard": cmd.replace("-std=c++17", "-std=c++20", 1),
        "diagnostic_waiver": cmd.replace(" -Wall ", " -Wall -Wno-fatal ", 1),
    }
    if unit:
        options["different_unit_optimization"] = cmd.replace("-O0 -g0", "-O3 -g0", 1)
    else:
        first, second = (path.name for path in p94["RTL_PREFIX"][:2])
        options.update(wrong_board=cmd.replace(SV_NAME, "foreign_board.sv", 1),
                       wrong_wrapper=cmd.replace(PRODUCT_NAME, "foreign_wrapper.sv", 1),
                       wrong_p94_scalar_child=cmd.replace(p94["PRODUCT_NAME"], "foreign_p94.sv", 1),
                       reordered_hdl=cmd.replace(first, "placeholder.sv", 1).replace(second, first, 1)
                       .replace("placeholder.sv", second, 1),
                       missing_simulation_define=cmd.replace(" -DSIMULATION", "", 1))
    return rejects(check, {**{key: text.replace(cmd, addition, 1) for key, addition in options.items()},
                           "extra_c_record": text + cmd, "extra_s_record": text + lib,
                           "missing_s_record": text.replace(lib, "", 1),
                           "changed_input_byte_size": text.replace(lib, lib.replace(size, str(int(size) + 1), 1), 1),
                           "foreign_opened_path": text.replace(lib, lib[:lib.rindex(' "') + 2] + '/foreign.sv"\n', 1)})


def dep_roles(p94, raw, kind, top, cpp, cpp_role, obj, tools, proof):
    words = shlex.split(raw.replace("\\\n", " "))
    prefix = "V" + top
    target = cpp.stem if kind == "driver" else prefix + "__ALL"
    require(words[:1] == [target + ".o:"], "wrong_cxx_dependency_target", kind)
    runtime = {str(tools[k]): k for k in p94["DRIVER_HEADERS"]}
    local = re.compile(re.escape(prefix) + r"[A-Za-z0-9_]*\.(?:cpp|h)")
    paths = {}
    for item in words[1:]:
        if kind == "driver" and item == str(cpp):
            role, file = cpp_role, cpp
        elif item in runtime:
            role, file = runtime[item], tools[runtime[item]]
        else:
            require(local.fullmatch(item), "unbound_compiler_dependency", item)
            role, file = "obj/" + item, obj / item
        require(role not in paths, "duplicate_compiler_dependency", role)
        paths[role] = canonical(file)
    roles = list(paths)
    if kind == "driver":
        require(roles == [cpp_role, "obj/" + prefix + ".h", *p94["DRIVER_HEADERS"]],
                "wrong_driver_dependency_scope", kind)
    require(len(roles) == proof["dep_count"][kind] and
            sha(("\n".join(roles) + "\n").encode("ascii")) == proof["dep_normal"][kind],
            "unsealed_exact_compiler_dependency_order", kind)
    return roles, paths


def compile_model(p94, probe, directory, top, cpp, cpp_role, toolchain, tool_paths, command, pins,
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
        bind = lambda text: dep_roles(p94, text, kind, top, cpp, cpp_role, obj, tool_paths, proof)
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


def checked_result(mode, text, unit=False):
    values = (UNIT_RESULT if unit else MODE_RESULT)[mode]
    raw = (UNIT_RAW if unit else MODE_RAW)[mode]
    prefix = UNIT_PREFIX if unit else MODE_PREFIX[mode]
    expected = re.escape(prefix) + "".join(f" {key}=(0|[1-9][0-9]*)" for key in values) + r"\n"
    found = re.fullmatch(expected, text)
    require(found is not None, "bad_exact_native_pass_record", mode)
    actual = dict(zip(values, map(int, found.groups())))
    require(actual == values and sha(text.encode("ascii")) == raw and actual["checks"] > 0 and actual["cycles"] > 0,
            "changed_exact_native_counts", mode)
    if unit:
        require(actual["cases"] == (9 if mode == "full" else 1), "wrong_r2_unit_case_scope", mode)
    elif mode == "wrong_first":
        cold = {"checks", "cycles", "format_accepts", "format_fault", "cold_w_alone", "cold_demand",
                *(f"ref{i}" for i in range(4))}
        require(actual["format_accepts"] == actual["format_fault"] == 1 and actual["cold_w_alone"] >= 4
                and actual["cold_demand"] >= 16 and [actual[f"ref{i}"] for i in range(4)] == [1]*4
                and all(value == 0 for key, value in actual.items() if key not in cold),
                "wrong_first_leaked_mounted_demand", mode)
    else:
        require(actual["format_accepts"] == actual["younger_scalar_paid"] == actual["duplicate_nonlast"]
                == actual["duplicate_last_edge"] == actual["duplicate_reacquire"] == actual["scalar_r_under_b"]
                == actual["b_turnover_edge"] == 1 and actual["format_fault"] == 0
                and min(actual[key] for key in ("early_w", "held_r_peer_ready", "duplicate_between",
                                                 "duplicate_last_hold", "scalar_b_blocks_aw_w", "scalar_phy_hold")) >= 8
                and actual["lower_bulk"] + actual["lower_scalar"] == actual["lane_admits"] == 13
                and actual["rejected_r"] == 3 and actual["rejected_b"] == 1
                and actual["phy_reads"] + actual["phy_writes"] == actual["native_returns"] == actual["phy_returns"] == 14,
                "unproven_mixed_causal_transcript", mode)
    return actual


def result_controls(mode, raw, unit):
    rows = (UNIT_RESULT if unit else MODE_RESULT)[mode]
    prefix = UNIT_PREFIX if unit else MODE_PREFIX[mode]
    items = [f"{key}={value}" for key, value in rows.items()]
    return rejects(lambda text: checked_result(mode, text, unit), {
        "missing": "", "multiple": raw + raw, "trailing_noise": raw + "unexpected\n",
        "no_last_lf": raw.rstrip("\n"), "crlf_not_exact": raw.replace("\n", "\r\n"),
        "invalid_key": raw.replace(" checks=", " other=", 1),
        "duplicate_key": raw.replace(" checks=", " cycles=", 1),
        "noncanonical_count": raw.replace(" checks=", " checks=0", 1),
        "signed_count": raw.replace(" checks=", " checks=+", 1),
        "reordered_fields": prefix + " " + " ".join((items[1], items[0], *items[2:])) + "\n",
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
        counts = checked_result(mode, log, unit)
        rejected = result_controls(mode, log, unit)
        require(p94["digest"](binary) == watched["binary"], "shared_native_model_changed_after_mode", label)
        step = probe.steps[label]
        modes[mode] = {"argv": list(argv), "counts": counts, "stdout_sha256": step["log_sha256"],
                       "binary_sha256": watched["binary"], "steps": {"simulate": step},
                       "rejected_result_controls": rejected}

def check_static_pins():
    shas = (P94_POLICY_SHA256, ANCESTOR_LEDGER_SHA256, SOURCE_LEDGER_SHA256, PRODUCT_SHA256,
            PRODUCT_MANIFEST_SHA256, *NEW_PINS.values(), *MODE_RAW.values(), *UNIT_RAW.values(),
            *(stamp for row in FIXTURE_PINS.values() for stamp in row[1:]))
    for proof in (DIRECT, UNIT_DIRECT):
        require(set(proof["front"]) == {"lint", "translate"} and set(proof["build"]) == {"compile", "classes"}
                and set(proof["dep_count"]) == set(proof["dep_raw"]) == set(proof["dep_normal"]) == {"driver", "unity"}
                and proof["opened_count"] == sum(proof["opened_roles"].values()),
                "unsealed_direct_ledger_shape", TOP)
        shas += (proof["archive"], proof["binary"], proof["verfiles"], proof["opened_ledger"],
                 *proof["front"].values(), *proof["build"].values(), *proof["dep_raw"].values(), *proof["dep_normal"].values())
    require(all(re.fullmatch(r"[0-9a-f]{64}", x) for x in shas)
            and all(re.fullmatch(r"[0-9a-f]{40}", DIRECT[key]) for key in ("source", "tree", "parent"))
            and tuple(MODE_RESULT) == tuple(MODE_RAW) == tuple(MODE_ARGS) == MODE_ORDER
            and tuple(UNIT_RESULT) == tuple(UNIT_RAW) == tuple(UNIT_ARGS) == UNIT_ORDER
            and all(len(row) == 41 and tuple(row) == tuple(MODE_RESULT["mounted"]) for row in MODE_RESULT.values())
            and all(tuple(row) == ("checks", "cycles", "cases") for row in UNIT_RESULT.values())
            and sum(row["checks"] for row in MODE_RESULT.values()) == 25582,
            "unsealed_source_or_result_pins", TOP)


def clean_checkout(probe, git, stage):
    cmd = (git, "--no-optional-locks", "-C", ROOT, "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false")
    root = probe.step("git-root-" + stage, (*cmd, "rev-parse", "--show-toplevel"), timeout=15)
    head = probe.step("git-head-" + stage, (*cmd, "rev-parse", "--verify", "HEAD"), timeout=15)
    dirty = probe.step("git-status-" + stage, (*cmd, "status", "--porcelain=v1", "--untracked-files=all"), timeout=15)
    require(root == str(ROOT) + "\n" and not dirty and re.fullmatch(r"[0-9a-f]{40}\n", head),
            "dirty_or_unbound_checkout", stage)
    return head.strip()


def qualify_unit(p94, probe, pins, toolchain, tool_paths, result):
    directory = probe.out / "unit"
    directory.mkdir()
    (directory / "tmp").mkdir()
    cpp, hdl = canonical(ROOT / UNIT_CPP), (canonical(ROOT / DISPATCHER),)
    cpp_role = "repository/" + UNIT_CPP.as_posix()
    lint, translate = commands(UNIT_TOP, hdl, cpp, True)
    result.update(scope="Isolated exact R2 dispatcher with modeled port offers/receipts. Full and two focused "
                        "processes on one native model. This is not mounted AXI, RS1, PHY, or generic AXI credit.",
                  assertions_enabled=True, top=UNIT_TOP, hdl_roles=[DISPATCHER.as_posix()], cpp_role=cpp_role,
                  artifact_cap_bytes=UNIT_CAP, warning_count=0, bound_direct=UNIT_DIRECT,
                  bound_direct_stdout_sha256=UNIT_RAW, mode_order=list(UNIT_ORDER))
    for step, argv, seconds in zip(UNIT_STEPS, (lint, translate), UNIT_TIMEOUT[:2]):
        probe.step(step, (toolchain[0], *argv), cwd=directory, timeout=seconds)
    binary, paths, evidence = compile_model(p94, probe, directory, UNIT_TOP, cpp, cpp_role, toolchain, tool_paths,
                                            translate, pins, {}, UNIT_DIRECT, result, True)
    run_modes(p94, probe, binary, evidence, result["modes"], UNIT_ORDER, UNIT_ARGS, UNIT_TIMEOUT[3], True)
    result.update(binary_sha256=evidence["binary"],
                  counts={m: result["modes"][m]["counts"] for m in UNIT_ORDER},
                  steps={step.removeprefix("unit-"): probe.steps[step] for step in (
                      *UNIT_STEPS, *(sim_label(m, True) for m in UNIT_ORDER),
                  )})
    require(p94["fingerprints"](paths) == evidence, "changed_unit_after_simulation", UNIT_TOP)
    return paths, evidence


def verify(args, out, receipt, phase):
    phase[0] = "pins"
    check_static_pins()
    p94 = load_p94()
    pins, source_paths, source_sha = sources(p94)
    toolchain, tools, tool_sha = p94["configure_tools"](args)
    require(len(tool_sha) == 17 and tool_sha.keys() == tools.keys(), "different_external_tool_scope", TOP)
    require((p94["FLOOR"], p94["START"], p94["ABORT"], p94["CAP"], p94["POLL_SECONDS"])
            == (10737418240, 11005853696, 10871635968, 134217728, 0.2),
            "unexpected_resource_guard", TOP)
    verilator, _, _, git, python = toolchain
    receipt.update(source_sha256=source_sha, source_ledger_sha256=SOURCE_LEDGER_SHA256,
                   ancestor_ledger_sha256=ANCESTOR_LEDGER_SHA256,
                   ancestor_policy_sha256={P94_POLICY.as_posix(): P94_POLICY_SHA256},
                   frozen_dependency_sha256=p94["FROZEN_SHA256"], tool_sha256=tool_sha,
                   verilator_version=p94["VERILATOR_VERSION"], assertion_flags=["-DASSERTIONS", "--assert"],
                   storage={"free_floor_bytes": p94["FLOOR"], "required_initial_free_bytes": p94["START"],
                            "sampled_abort_bytes": p94["ABORT"], "artifact_cap_bytes": p94["CAP"],
                            "sample_interval_seconds": p94["POLL_SECONDS"]},
                   rejected_strict_diagnostic_controls=rejects(p94["no_diagnostics"], {
                       "warning": "%Warning-WIDTH: unexpected\n", "error": "%Error: unexpected\n",
                       "fatal": "%Fatal: unexpected\n", "native_warning": "fixture.cpp:1:4: warning: unexpected\n",
                   }))
    probe = Probe(p94, out, receipt, phase)
    head = clean_checkout(probe, git, "before")
    receipt["checkout_head"] = head
    tracked = probe.step("git-tracked", (git, "--no-optional-locks", "-C", ROOT, "ls-files", "--error-unmatch",
                                        "--", *sorted(source_paths)), timeout=15).splitlines()
    require(len(tracked) == len(set(tracked)) == len(source_paths) and set(tracked) == set(source_paths),
            "unbound_tracked_source_role", TOP)
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) == p94["VERILATOR_VERSION"] + "\n",
            "wrong_verilator_version", TOP)
    unit_paths, unit_evidence = qualify_unit(p94, probe, pins, toolchain, tools, receipt["unit"])

    projections = Projections(p94, probe, python)
    hdl, generated_open, cpp = ready_sources(p94, projections, pins)
    ledger = projections.ledger()
    receipt["generated_source_sha256"] = ledger
    receipt["generated_fixture_sha256"] = {name: ledger[name] for name in ("p107-board/" + SV_NAME, "p107-cpp/" + CPP_NAME)}
    def role(path):
        return path.relative_to(ROOT if path.is_relative_to(ROOT) else out).as_posix()
    gen = {path: (role(path), ledger[role(path)]) for path in generated_open}
    lint, translate = commands(TOP, hdl, cpp, False)
    receipt["verilator_command_binding"] = {"hdl_top": TOP, "ordered_hdl": [role(path) for path in hdl],
                                          "cpp": role(cpp), "cpp_sha256": p94["digest"](cpp), "cpp_standard": "c++17"}
    for step, cmd, seconds in zip(("lint", "translate"), (lint, translate), MODE_TIMEOUT[:2]):
        probe.step(step, (verilator, *cmd), timeout=seconds)
    binary, paths, evidence = compile_model(p94, probe, out, TOP, cpp, role(cpp), toolchain, tools, translate,
                                            pins, gen, DIRECT, receipt, False)
    require(unit_evidence["binary"] != evidence["binary"], "aliased_dispatcher_and_mounted_models", TOP)
    run_modes(p94, probe, binary, evidence, receipt["modes"], MODE_ORDER, MODE_ARGS, MODE_TIMEOUT[3], False)
    require(clean_checkout(probe, git, "after") == head, "checkout_changed_during_native_gate", TOP)
    phase[0] = "postflight"
    projections.postflight()
    probe.sample()
    stable = p94["fingerprints"]
    require(tuple(probe.steps) == STEP_PLAN and probe.calls == len(STEP_PLAN)
            and tuple(receipt["unit"]["modes"]) == UNIT_ORDER and tuple(receipt["modes"]) == MODE_ORDER
            and stable(source_paths) == source_sha and stable(tools) == tool_sha and stable(paths) == evidence
            and stable(unit_paths) == unit_evidence
            and all(p94["digest"](out / row["log"]) == row["log_sha256"] for row in probe.steps.values()),
            "changed_bound_proof", "tracked, generated, model, compiler, tool or log bytes changed")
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
        "scope": "One mixed AXI ingress into the exact original mounted bulk/two-reader and aligned u64 validators. "
                 "Modeled RS1 reads prove younger scalar progress under older bulk physical debt, an original held "
                 "scalar R despite a true completed bulk peer, and full cross-profile ID retention through accepted RLAST. "
                 "Real scalar masked RMW and original held B block later bulk AW/W until actual B pay, then both "
                 "profiles return authentic committed readbacks. The original scalar length/lock errors do not "
                 "create guarded work. Wrong first format is accepted only as a declaration; no tested demand pays "
                 "and modeled REF still occurs on all four lanes. Three separately invoked exact R2 unit modes "
                 "are independent of mounted credit. No default routing, arbitrary AXI, mounted span workload, physical "
                 "HBM, coherence, or throughput claim.",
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
    print(f"Modeled mixed guarded AXI {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
