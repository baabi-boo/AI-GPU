#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""P113: fresh asserted native ownership oracle and fresh generic leaf mapping.

Only the exact two-slice P2 record/response adapter is exercised. Neither
process includes P97 memory, a coherent slice route, a default SoC, a device
or a physical flow. Generic graph reproducibility is not formal equivalence.
"""

from __future__ import annotations

import argparse
from collections import Counter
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
from types import ModuleType

RUNNER = Path(__file__).resolve()
ROOT = RUNNER.parents[3]
TOP = "VX_hbm3e_p2_response_owner"
MODEL = "V" + TOP
RTL = f"hw/rtl/hbm3e/{TOP}.sv"
DV = "hw/dv/hbm_de"
DRIVER = f"{DV}/tb_hbm3e_p2_response_owner.cpp"
VERILATOR_POLICY = f"{DV}/run_hbm3e_banked_guarded_rs_span_service.py"
SYNTH_POLICY = f"{DV}/run_hbm3e_axi_window_synthesis.py"
PARENT = "f42423a56dc3528ea5df5a3df075374f274dd15f"
DIRECT_REVISION = {
    "source": "e0099e271e4a6fd1dea203a69889a9d98e96784d",
    "tree": "b0b71afbe8d916f9b1a08dc0e953b6cf67d3cd98",
    "verified_summary_sha256": "1b35fd692f50866ce38395b7f3bc89f0ed78ac1f26b773f9b775313db7953cf5"
}
PROFILE = {
    "NUM_SLICES": "2",
    "TRUSTED_PARTITIONS": "6'h31",
    "WINDOW_BASE": "96'h0000ffffff00000000002000",
    "WINDOW_END": "96'h000100000000000000002440",
}
ASSERTIONS = ("-DASSERTIONS", "--assert")
SRC_TOKEN = re.compile(r"/[A-Za-z0-9_./+\-]+")
PINS = {
    "hw/rtl/noc/VX_noc_pkg.sv": "cff63bc554d2a11e93242e5d069880909dc67b23d8aa827bfe74a07df4150085",
    "hw/rtl/coherence/VX_l2_moesi_pkg.sv": "0f3b1e303e053d614233aa0e58970f72ab4bad884d9b6f30794f868b31c5eeae",
    "hw/rtl/ucie/VX_ucie_pkg.sv": "5c32dcf08ec081547bb45e7f9c5d483928650f6498dde9d9413b8d94885458e9",
    "hw/rtl/ucie/VX_p2_coh_bridge_pkg.sv": "b5a51615856191ef68f54ca70f7e44f1dd46f94378e639d6cf8c6c4851d607a8",
    "hw/rtl/hbm3e/VX_hbm3e_p2_response_owner.sv": "26bafa5331514eb590594d5da18601410c7237d191a9f5ca5f5808d017938f25",
    "hw/dv/hbm_de/tb_hbm3e_p2_response_owner.cpp": "09459fbaeed1bfdb2000257480b9dfc46db3936042d7bc00e24e238b9047a424",
    "hw/dv/hbm_de/run_hbm3e_axi_window_synthesis.py": "4106dd85cd90fdf07371fea3a5329b8b31a8a46c6bb07874be466b2eb98f1232",
    "hw/dv/hbm_de/run_hbm3e_banked_guarded_rs_span_service.py": "7fba9731d3b351133c268258972c62a8f7ba99fe45d0121ce1370135a9bb3660"
}
HDL = tuple(role for role in PINS if role.endswith(".sv"))
RUNTIME = {
    "verilator/share/verilator/include/verilated_imp.h": "3a46a5c6bec8eb788e0d1f1519a7ee1c4589a65099082cfe615620b5e97cc28c",
    "verilator/share/verilator/include/verilated_sym_props.h": "0a18ffd1dd35c31357afd88986d46a3aa0b471f6fd175e3f9da5303013552595",
    "verilator/share/verilator/include/verilated_syms.h": "5d71fa961defff9ff63f495252e9def7b7a20559ceec25d70e6ba1941dc8b710",
    "verilator/share/verilator/include/verilated_threads.h": "3246dad434cb75c92ac5b311cdb52b7d3314fa3f0ab6f1b3be7df0202ede6049",
    "verilator/share/verilator/include/verilated_trace.h": "0763107ae6bce1e673ddb2dced2d0c86d60a5d5c59839187cfa2e15622d9eb0e",
    "verilator/share/verilator/include/verilatedos_c.h": "c837bb28411b7f767e4ab2d9f69ff3cf2a1e0f27bf1bf7d6a03447def77f066a"
}
DEPS = {
    "tb_hbm3e_p2_response_owner.d": [
        "hw/dv/hbm_de/tb_hbm3e_p2_response_owner.cpp",
        "obj/VVX_hbm3e_p2_response_owner.h",
        "verilator/share/verilator/include/verilated.h",
        "verilator/share/verilator/include/verilated_config.h",
        "verilator/share/verilator/include/verilatedos.h",
        "verilator/share/verilator/include/verilated_types.h",
        "verilator/share/verilator/include/verilated_funcs.h"
    ],
    "VVX_hbm3e_p2_response_owner__ALL.d": [
        "obj/VVX_hbm3e_p2_response_owner__ALL.cpp",
        "obj/VVX_hbm3e_p2_response_owner.cpp",
        "obj/VVX_hbm3e_p2_response_owner__pch.h",
        "verilator/share/verilator/include/verilated.h",
        "verilator/share/verilator/include/verilated_config.h",
        "verilator/share/verilator/include/verilatedos.h",
        "verilator/share/verilator/include/verilated_types.h",
        "verilator/share/verilator/include/verilated_funcs.h",
        "obj/VVX_hbm3e_p2_response_owner__Syms.h",
        "obj/VVX_hbm3e_p2_response_owner.h",
        "obj/VVX_hbm3e_p2_response_owner___024root.h",
        "obj/VVX_hbm3e_p2_response_owner___024root__0.cpp",
        "obj/VVX_hbm3e_p2_response_owner__ConstPool__0__Slow.cpp",
        "obj/VVX_hbm3e_p2_response_owner___024root__Slow.cpp",
        "obj/VVX_hbm3e_p2_response_owner___024root__0__Slow.cpp",
        "obj/VVX_hbm3e_p2_response_owner__Syms__Slow.cpp"
    ],
    "verilated.d": [
        "verilator/share/verilator/include/verilated.cpp",
        "verilator/share/verilator/include/verilated_config.h",
        "verilator/share/verilator/include/verilatedos.h",
        "verilator/share/verilator/include/verilated.h",
        "verilator/share/verilator/include/verilated_types.h",
        "verilator/share/verilator/include/verilated_funcs.h",
        "verilator/share/verilator/include/verilated_imp.h",
        "verilator/share/verilator/include/verilated_syms.h",
        "verilator/share/verilator/include/verilated_sym_props.h",
        "verilator/share/verilator/include/verilated_threads.h",
        "verilator/share/verilator/include/verilated_trace.h",
        "verilator/share/verilator/include/verilatedos_c.h"
    ],
    "verilated_threads.d": [
        "verilator/share/verilator/include/verilated_threads.cpp",
        "verilator/share/verilator/include/verilatedos.h",
        "verilator/share/verilator/include/verilated_threads.h",
        "verilator/share/verilator/include/verilated.h",
        "verilator/share/verilator/include/verilated_config.h",
        "verilator/share/verilator/include/verilated_types.h",
        "verilator/share/verilator/include/verilated_funcs.h"
    ]
}
OPENED_SHA = "831364cc1c455839265b6ed126c697a427dd21f4f5754dd20bf24681df3ace48"
DIRECT_NATIVE = {
    "binary_sha256": "133862e5823ddd118e93488c0e0e1b88ed4083728093d02f844de17eaf8022a0",
    "model_archive_sha256": "a23033a12da53e210ec2751c28733c04b44496b024e616bdce64dea6ddd1277a",
    "verfiles_sha256": "43aae4b17866b24e044a63d83d87a1fb811f519f63788ff7ec4e3952b2b22149",
    "deps_sha256": {
        "tb_hbm3e_p2_response_owner.d": "12190913bc43aa30611bf148d92431376c0256ab43c802f0406e76100b7277ff",
        "VVX_hbm3e_p2_response_owner__ALL.d": "d6ea9eb8db603fa26ddc8f5c5b62b4fff583e0ad7bc779a31f9f2e0dd8dddd1b",
        "verilated.d": "0fad8fae103d7072c4431bd938c94893d6130cb73d76d8624fdca8b3616f26d3",
        "verilated_threads.d": "ab89d9f226068b3ec5f243c50939cfba18d1fe0532a6eb7e0b8e79951627928e"
    },
    "logs_sha256": {
        "compile.log": "ebce9ba640eb42880691de4125f4c9a70a82319330b9c4bc5015f7996e376c28",
        "lint.log": "7a8249f74b78b52db9c6153e20ec5b3086e11e15357332ed649da1df95596e30",
        "simulate-full.log": "f7d3e09386577bc5fd8e536d320ef33e92a7af3d8f8cb7c8381c592ca6e6cb81",
        "simulate-held-early-head.log": "d1ac7f9d102aaad6d8ec66fe2f70a3dc1c9f3fcf60f474c2b4687af5abe0dd9c",
        "simulate-malformed-head.log": "44a70ca909f7acff9f909f7dd8b62826c74fc507e818806f04e74070b4e461e7",
        "simulate-typed.log": "b07fe331871b6b0faa487250753b457211891b9ebc93fde74628b13350906974",
        "translate.log": "9ac263b74ff386aed1e9dd3e0551084d31abd096b62a5233af1b464b14dc68b3"
    },
    "source_list_sha256": "006d3b00845faac4da6dc673dbda2635e6909badcdbb2b8daca3dbccab16e5b9"
}
DIRECT_SYNTH = {
    "abc-combinational.script": "e1d4b34d95dab96ec2a0c52e2cb447242f353c7775197adb99a60f0e5b8c2dd7",
    "abc-version.log": "5ecb40f234c42011a568e71596c65c3e44f123c990baf46974e1f57846f7c9a0",
    "elaborated.json": "fc5113b1077ddd6f41dd748c90b53a7482aeaf8c875a987b2a1e8b28aa006e8c",
    "flow.ys": "3a49a329819637e4fd5fe86734b4e1d07e7371164376c48f2ee054979ef297d3",
    "mapped.json": "6251583666dbd95bb48dd61087dde6eb011ad198828123baf2c4dc58ec1a04cd",
    "mapping.log": "f5c99f42f1f92c8135527d1bf8860a7e1edb10a42553d85c8bda7a574a3b4a48",
    "yosys-version.log": "25bac3e60ba293f587f75294053ba26d6bda568463c968bcd6de9fec2f350b91",
    "lane-cones.json": "3e36fe3214deb38e672e650bad2a5c520de013ce41c8b98dbf330c4043290cf4"
}
EXPECTED = {
    "full": {
        "checks": 881,
        "cycles": 54,
        "cases": 1,
        "captures": 4,
        "lower_issues": 4,
        "lower_payments": 4,
        "read_receipts": 2,
        "write_receipts": 2,
        "local_rejects": 0
    },
    "typed": {
        "checks": 1202,
        "cycles": 70,
        "cases": 1,
        "captures": 13,
        "lower_issues": 3,
        "lower_payments": 3,
        "read_receipts": 10,
        "write_receipts": 3,
        "local_rejects": 10
    },
    "held-early-head": {
        "checks": 324,
        "cycles": 21,
        "cases": 1,
        "captures": 2,
        "lower_issues": 2,
        "lower_payments": 1,
        "read_receipts": 0,
        "write_receipts": 1,
        "local_rejects": 0
    },
    "malformed-head": {
        "checks": 1295,
        "cycles": 85,
        "cases": 5,
        "captures": 10,
        "lower_issues": 10,
        "lower_payments": 5,
        "read_receipts": 5,
        "write_receipts": 0,
        "local_rejects": 0
    }
}
FIELDS = tuple(EXPECTED["full"])
MODES = {mode: (() if mode == "full" else ("--" + mode,)) for mode in EXPECTED}
PREFIX = "P113_RESPONSE_OWNER_UNIT PASS "
PORTS = {
    "clk": ["input",1],
    "reset": ["input",1],
    "media_open": ["input",1],
    "backing_windows_ok": ["input",1],
    "backing_slice_parked": ["input",2],
    "configuration_ok": ["output",1],
    "p2_req_in": ["input",1276],
    "p2_req_ready": ["output",2],
    "p2_read_rsp_out": ["output",1142],
    "p2_read_rsp_ready": ["input",2],
    "mem_req_out": ["output",1276],
    "mem_req_ready": ["input",2],
    "mem_rsp_in": ["input",1142],
    "mem_rsp_ready": ["output",2],
    "write_receipt_valid": ["output",2],
    "write_receipt_ready": ["input",2],
    "write_receipt_id": ["output",16],
    "write_receipt_addr": ["output",96],
    "write_receipt_partition": ["output",6],
    "write_receipt_strobe": ["output",128],
    "write_receipt_status": ["output",6],
    "slice_busy": ["output",2],
    "slice_backing_owed": ["output",2],
    "slice_parked": ["output",2],
    "slice_protocol_fault": ["output",2],
}
GATES = {
    "$_ANDNOT_": 38,
    "$_AND_": 5079,
    "$_MUX_": 12,
    "$_NAND_": 55,
    "$_NOR_": 1233,
    "$_NOT_": 23,
    "$_ORNOT_": 15,
    "$_OR_": 116,
    "$_SDFFE_PP0P_": 2314,
    "$_SDFF_PP0_": 2,
    "$_XNOR_": 6,
    "$_XOR_": 115
}
NETLIST_SHA = {
    "elaborated": "711c99508946526792aafe00077bad10f4de467ed6e20b74af6c0a912ba9c5e6",
    "mapped": "f6a065f14ea4e85ab47b56a0be6986c3900aeec493ca30635fe4f77ef2627ba2"
}
ABC_COUNTS = {
    "starts": 11,
    "bound_source_scripts": 11,
    "executed": 11,
    "generic_library_loads": 11,
    "reintegrations": 11,
    "check_problems": 0
}
HEADER_SHA = "57757919c410002f19671b40f96a15c979a6c061b50416f648446b760c266983"
PLAN = (
    "git-root-before", "git-head-before", "git-status-before", "git-index-before",
    "verilator-version", "lint", "translate", "compile",
    *("simulate-" + mode for mode in MODES),
    "yosys-version", "abc-version", "generic-mapping",
    "git-root-after", "git-head-after", "git-status-after", "git-index-after",
)


class GateError(RuntimeError):
    """Unexpected, unsigned or out-of-scope evidence."""


def require(ok, reason):
    if not ok:
        raise GateError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stamp(paths):
    return {role: sha(path) for role, path in paths.items()}


def blob(path):
    data = path.read_bytes()
    return hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest()


def regular(path):
    require(path.is_file() and path.resolve(strict=True) == path, f"noncanonical file: {path}")
    return path


def policy(role):
    # Import neither mutable sys.path content nor an unmeasured second load.
    data = regular(ROOT / role).read_bytes()
    require(digest(data) == PINS[role], f"frozen policy changed: {role}")
    m = ModuleType("_p113_" + Path(role).stem)
    m.__file__ = str(ROOT / role)
    sys.modules[m.__name__] = m
    exec(compile(data, m.__file__, "exec", dont_inherit=True), vars(m))
    require(m.ROOT == ROOT, f"frozen policy rooted outside this checkout: {role}")
    return m


def rejected(check, cases):
    for name, bad in cases.items():
        try:
            check(bad)
        except (GateError, ValueError):
            continue
        raise GateError(f"parser accepted {name}")
    return list(cases)


def write(path, data):
    with path.open("xb") as stream:
        stream.write(data)


class Run:
    def __init__(self, out, v, s, report):
        self.out, self.v, self.s = out, v, s
        self.report = report
        self.steps = report["steps"]
        self.phase = "storage"
        self.env = dict(os.environ, LC_ALL="C", LANG="C", PYTHONDONTWRITEBYTECODE="1", CCACHE_DISABLE="1",
                        TMPDIR=str(out / "tmp"))
        denied = {"MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES", "OBJCACHE", "CC", "CXX",
                  "CFLAGS", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH",
                  "C_INCLUDE_PATH", "COMPILER_PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "LIBRARY_PATH",
                  "BASH_ENV", "ENV", "PYTHONPATH", "PYTHONHOME"}
        for key in tuple(self.env):
            if key in denied or key.startswith(("VERILATOR_", "BASH_FUNC_", "GIT_")):
                self.env.pop(key)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        self.sample(reserve=True)
        (out / "tmp").mkdir()

    def sample(self, *, reserve=False):
        free, size = self.v.disk_sample(self.out)
        row = self.report["storage"]
        row.setdefault("initial_available_bytes", free)
        row["minimum_sampled_available_bytes"] = min(row.get("minimum_sampled_available_bytes", free), free)
        row["maximum_sampled_artifact_bytes"] = max(row.get("maximum_sampled_artifact_bytes", size), size)
        row["last_sampled_available_bytes"] = free
        limit = self.v.START if reserve else self.v.ABORT
        require(free >= limit and size <= self.v.CAP, f"storage envelope: {free} free, {size} retained bytes")

    def step(self, name, argv, *, timeout=60, cwd=None, environment=None, generic=False):
        self.phase = name
        require(name not in self.steps and tuple(self.steps) + (name,) == PLAN[:len(self.steps)+1],
                f"unplanned execution: {name}")
        self.sample()
        log = self.out / (name + ".log")
        child = None
        start = time.monotonic()
        try:
            with log.open("xb") as stream:
                child = subprocess.Popen(list(map(str, argv)), cwd=cwd or self.out,
                                         env=self.env if environment is None else environment,
                                         stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                                         start_new_session=True)
                try:
                    while child.poll() is None:
                        self.sample()
                        left = timeout - (time.monotonic() - start)
                        require(left > 0, f"{name}: exceeded {timeout}s")
                        try:
                            child.wait(timeout=min(left, self.v.POLL_SECONDS))
                        except subprocess.TimeoutExpired:
                            pass
                    require(not self.v.group_exists(child.pid), f"{name}: tool group has not settled")
                finally:
                    if child.poll() is None or self.v.group_exists(child.pid):
                        self.v.stop_group(child)
            self.sample()
            require(time.monotonic() - start <= timeout and child.returncode == 0,
                    f"{name}: timeout or exit {child.returncode}; see {log.name}")
        finally:
            if log.is_file():
                self.steps[name] = {"exit_code": None if child is None else child.returncode,
                                    "log": log.name, "log_sha256": sha(log), "limit_seconds": timeout,
                                    "seconds": round(time.monotonic() - start, 3)}
        text = log.read_bytes().decode("utf-8", "strict")
        if generic:
            self.s.require(not self.s.DIAGNOSTIC.search(text), f"{name}: unexpected synthesis diagnostic")
        else:
            self.v.no_diagnostics(text)
        return text


def checkout(gate, git, files, when):
    command = (git, "--no-optional-locks", "-C", ROOT, "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false")
    top = gate.step(f"git-root-{when}", (*command, "rev-parse", "--show-toplevel"), timeout=15)
    head = gate.step(f"git-head-{when}", (*command, "rev-parse", "--verify", "HEAD^{commit}"), timeout=15)
    status = gate.step(f"git-status-{when}", (*command, "status", "--porcelain=v1", "--untracked-files=no"), timeout=15)
    index = gate.step(f"git-index-{when}", (*command, "ls-files", "--stage", "--", *files), timeout=15)
    observed = {}
    for line in index.splitlines():
        match = re.fullmatch(r"100(?:644|755) ([0-9a-f]{40}) 0\t(.+)", line)
        require(match is not None, "expected regular stage-zero committed input")
        oid, role = match.groups()
        require(role not in observed, "duplicate committed role")
        observed[role] = oid
    require(top == str(ROOT) + "\n" and re.fullmatch(r"[0-9a-f]{40}\n", head) and not status
            and observed == {role: blob(path) for role, path in files.items()},
            "dirty checkout or a pinned byte sequence is not committed")
    return head.strip()


def native_arguments(files):
    hdl = tuple(files[role] for role in HDL)
    common = ("--language", "1800-2012", *ASSERTIONS, "-Wall", "--top-module", TOP,
              *("-G" + name + "=" + value for name, value in PROFILE.items()))
    return (("--lint-only", *common, "--Mdir", "lint.obj", *hdl),
            ("--cc", "--exe", "--output-split", "0", *common, "--Mdir", "obj", "-CFLAGS",
             "-std=c++17 -O0 -g0", *hdl, files[DRIVER]))


def opened_inputs(raw, translate, files, native_tools, v):
    rows = raw.splitlines()
    require([line for line in rows if re.match(r"^C\b", line)] ==
            ['C "' + " ".join(map(str, translate)) + '"'], "unbound Verilator invocation")
    pins = {role: PINS[role] for role in HDL}
    pins.update({"verilator/" + role: value for role, value in v.VERILATOR_OPENED.items()})
    need = {str((files if role in files else native_tools)[role]): role for role in pins}
    seen = {}
    for line in rows:
        if not re.match(r"^S\b", line):
            continue
        words = shlex.split(line)
        require(len(words) == 9 and words[0] == "S" and all(w.isdecimal() for w in words[1:7])
                and words[-1] in need, "unexpected or malformed Verilator open")
        role = need[words[-1]]
        path = regular(Path(words[-1]))
        require(role not in seen and path.stat().st_size == int(words[1]) and sha(path) == pins[role],
                f"duplicate or altered Verilator open: {role}")
        seen[role] = path
    require(seen.keys() == pins.keys() and len(seen) == 8 and v.manifest_sha(pins) == OPENED_SHA,
            "Verilator observed open inventory differs")
    return seen


def compiler_inputs(raw, name, obj, driver, tools):
    words = shlex.split(raw.replace("\\\n", " "))
    require(words[:1] == [name.removesuffix(".d") + ".o:"], f"bad dependency target: {name}")
    paths = {}
    for role in DEPS[name]:
        if role == DRIVER:
            word, path = str(driver), driver
        elif role.startswith("obj/"):
            word = role.removeprefix("obj/")
            path = obj / word
        else:
            path = tools[role]
            word = str(path)
        paths[word] = (role, regular(path))
    require(words[1:] == list(paths), f"wrong compiler prerequisites: {name}")
    return dict(paths.values())


def native_counts(mode, raw):
    pairs = raw.removeprefix(PREFIX).removesuffix("\n").split(" ")
    require(raw.startswith(PREFIX) and raw.endswith("\n") and len(pairs) == len(FIELDS),
            f"wrong native result closure: {mode}")
    values = {}
    for field, pair in zip(FIELDS, pairs):
        match = re.fullmatch(re.escape(field) + r"=(0|[1-9][0-9]*)", pair)
        require(match is not None, f"wrong canonical result field: {mode}/{field}")
        values[field] = int(match[1])
    require(values == EXPECTED[mode] and digest(raw.encode("utf-8")) ==
            DIRECT_NATIVE["logs_sha256"][f"simulate-{mode}.log"], f"unexpected result/provenance: {mode}")
    return values


def native(gate, out, commands, native_tools, files, v):
    verilator, make, cxx, _, _ = commands
    require(gate.step("verilator-version", (verilator, "--version"), timeout=10) == v.VERILATOR_VERSION + "\n",
            "Verilator version drift")
    lint, translate = native_arguments(files)
    gate.step("lint", (verilator, *lint))
    gate.step("translate", (verilator, *translate))
    obj = out / "obj"
    model = {k: regular(obj / k) for k in (MODEL + "__verFiles.dat", MODEL + ".mk",
                                           MODEL + "_classes.mk", MODEL + ".h")}
    require(sha(model[MODEL + ".h"]) == HEADER_SHA
            and re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", model[MODEL + "_classes.mk"].read_bytes()) == [b"0"],
            "wrong exact generated port header or non-unity configuration")
    model_stamps = stamp(model)
    verfiles = model[MODEL + "__verFiles.dat"].read_text(encoding="utf-8")
    front = lambda raw: opened_inputs(raw, translate, files, native_tools, v)
    opened = front(verfiles)
    commands_only = next(line for line in verfiles.splitlines(keepends=True) if line.startswith("C "))
    source_line = next(line for line in verfiles.splitlines(keepends=True) if line.startswith("S "))
    gate.report["rejected_frontend_controls"] = rejected(front, {
        "lost_assertions": verfiles.replace(commands_only, commands_only.replace(" --assert ", " "), 1),
        "removed_source": verfiles.replace(source_line, "", 1),
        "duplicated_source": verfiles + source_line,
    })
    gate.sample(reserve=True)
    cxxarg = shlex.quote(str(cxx))
    gate.step("compile", (make, "-j1", "-f", MODEL + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                          "CXX=" + cxxarg, "LINK=" + cxxarg), cwd=obj, timeout=90)
    require(stamp(model) == model_stamps and not any(p.suffix in (".gch", ".pch") for p in obj.rglob("*")),
            "compiler changed translation or used PCH")
    dependencies, inputs, rejected_dependencies = {}, {}, {}
    for name in DEPS:
        dependency = regular(obj / name)
        raw = dependency.read_text(encoding="utf-8")
        check = lambda text: compiler_inputs(text, name, obj, files[DRIVER], native_tools)
        dependencies[name] = check(raw)
        inputs[name] = dependency
        rejected_dependencies[name] = rejected(check, {"extra_header": raw + " extra_header.h\n",
                                                        "inexact_target": "different.o:" + raw.split(":", 1)[1]})
    binary = regular(obj / MODEL)
    with binary.open("rb") as stream:
        require(stream.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "not an actual native executable")
    binary_sha = sha(binary)
    watched = {**model, **opened, **inputs, "binary": binary,
               **{role: path for files in dependencies.values() for role, path in files.items()}}
    before = stamp(watched)
    gate.report.update(verilator_version=v.VERILATOR_VERSION, actual_opened_sources=stamp(opened),
                       opened_input_ledger_sha256=OPENED_SHA, verfiles_sha256=sha(model[MODEL + "__verFiles.dat"]),
                       compiler_prerequisite_roles={k: list(x) for k, x in dependencies.items()},
                       compiler_dependency_sha256=stamp(inputs), rejected_compiler_controls=rejected_dependencies,
                       generated_model_sha256=model_stamps, binary_sha256=binary_sha,
                       ordered_hdl=list(HDL), assertion_flags=list(ASSERTIONS))
    for mode, argv in MODES.items():
        require(sha(binary) == binary_sha, f"{mode}: changed same-binary boundary")
        label = "simulate-" + mode
        raw = gate.step(label, (binary, *argv), timeout=30)
        counts = native_counts(mode, raw)
        trials = {field: raw.replace(f" {field}={value}", f" {field}={value+1}", 1)
                  for field, value in counts.items()}
        trials["extra_record"] = raw + raw
        reject = rejected(lambda text: native_counts(mode, text), trials)
        require(sha(binary) == binary_sha, f"{mode}: simulator binary changed")
        gate.report["modes"][mode] = {"argv": list(argv), "counts": counts, "binary_sha256": binary_sha,
                                      "stdout_sha256": gate.steps[label]["log_sha256"], "rejected_controls": reject}
    require(tuple(gate.report["modes"]) == tuple(MODES) and stamp(watched) == before,
            "native model, compiler files or execution modes changed")
    gate.report.update(assertions_enabled=True,
                       counts={mode: row["counts"] for mode, row in gate.report["modes"].items()},
                       native_checks=sum(row["counts"]["checks"] for row in gate.report["modes"].values()))
    require(gate.report["native_checks"] == 3702, "did not execute all four exact native receipts")
    return watched, before


def netlist(s, design, name, work, origins):
    require(design.get("creator") == s.YOSYS_VERSION and set(design["modules"]) == {TOP},
            f"{name}: unexpected synthesis creator/top")
    m = design["modules"][TOP]
    s.check_ports(m, {port: tuple(pin) for port, pin in PORTS.items()}, TOP)
    attrs = m.get("attributes", {})
    require(s.asserted_attribute(attrs.get("top", 0))
            and not any(s.asserted_attribute(attrs.get(flag, 0)) for flag in ("blackbox", "whitebox")),
            f"{name}: hidden or non-top module")
    kinds = Counter(cell["type"] for cell in m["cells"].values())
    require(not any("latch" in key.lower() for key in kinds), "inferred latch")
    norm = s.normalize_design(design, work, origins)
    data = (json.dumps(norm, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    require(digest(data) == NETLIST_SHA[name], f"{name}: exact scoped generic graph changed")
    result = {"ports": len(m["ports"]), "port_bits": sum(len(pin["bits"]) for pin in m["ports"].values()),
              "cells": sum(kinds.values()), "cell_histogram": dict(sorted(kinds.items())),
              "normalized_sha256": digest(data)}
    if name == "mapped":
        require(kinds == GATES and all(key in s.COMB or s.SEQ.fullmatch(key) for key in kinds),
                "unexpected generic primitive, unresolved cell or changed inventory")
        result["flip_flops"] = sum(count for key, count in kinds.items() if s.SEQ.fullmatch(key))
        require(result["ports"] == 25 and result["port_bits"] == 5115 and result["cells"] == 9008
                and result["flip_flops"] == 2316, "wrong pinned two-slice inventory")
    return result, data


def lane_cones(s, design):
    """Trace Q, then every FF D/CE/reset/clock to the existing input boundary."""
    top = design["modules"][TOP]
    ports, cells = top["ports"], top["cells"]
    shared = {"clk", "reset", "media_open", "backing_windows_ok", "configuration_ok"}
    require(ports["configuration_ok"]["bits"] == ["1"], "configured static geometry is not live")
    ingress, drivers = {}, {}
    for name, pin in ports.items():
        if pin["direction"] != "input":
            continue
        width = len(pin["bits"]) // 2
        for i, bit in enumerate(pin["bits"]):
            require(type(bit) is int and bit not in ingress, "aliased generic top input")
            ingress[bit] = (name, None if name in shared else i // width)
    ffs = {name for name, cell in cells.items() if s.SEQ.fullmatch(cell["type"])}
    for name, cell in cells.items():
        for pin, direction in cell["port_directions"].items():
            if direction == "output":
                for bit in cell["connections"][pin]:
                    require(type(bit) is int and bit not in ingress and bit not in drivers,
                            "multiply driven, constant-driven or aliased generic cell")
                    drivers[bit] = name

    def walk(bits, cross_ff):
        pending, visited, banks, dependencies = list(bits), set(), set(), set()
        while pending:
            bit = pending.pop()
            if bit in visited:
                continue
            visited.add(bit)
            if bit in ingress:
                dependencies.add(ingress[bit])
                continue
            require(bit in drivers, "generic output/next-state cone contains an undriven bit")
            name = drivers[bit]
            if name in ffs:
                banks.add(name)
                if not cross_ff:
                    continue
            cell = cells[name]
            pending.extend(b for pin, direction in cell["port_directions"].items() if direction == "input"
                           for b in cell["connections"][pin] if type(b) is int)
        return banks, dependencies

    results, seen = [], set()
    for lane in range(2):
        bits = set()
        for name, pin in ports.items():
            if pin["direction"] == "output" and name not in shared:
                width = len(pin["bits"]) // 2
                bits.update(b for b in pin["bits"][lane * width:(lane + 1) * width] if type(b) is int)
        q, shallow = walk(bits, False)
        bank, deep = walk(bits, True)
        require(q == bank and len(bank) == 1158 and not bank & seen
                and all(index is None or index == lane for _, index in deep | shallow)
                and {name for name, _ in deep} == {name for name, pin in ports.items() if pin["direction"] == "input"},
                f"slice {lane} Q/next-state bank is not independently owned")
        seen.update(bank)
        results.append({"lane": lane, "distinct_output_ff": len(q), "ff_after_following_next_state": len(bank),
                        "input_port_cone": sorted({name for name, _ in deep})})
    require(seen == ffs and len(seen) == 2316, "slice cones do not account for every generic FF")
    return {"slices": results, "disjoint_register_banks": True, "configuration_ok": True}


def synth_flow(files, abc, script):
    params = "".join(f" -G {key}={value}" for key, value in PROFILE.items())
    hdl = " ".join(str(files[role]) for role in HDL)
    return (f"read_slang -D SYNTHESIS --keep-hierarchy --top {TOP}{params} {hdl}\n"
            f"hierarchy -check -top {TOP}\nproc\nopt\ncheck -assert\nwrite_json elaborated.json\n"
            f"synth -top {TOP} -noabc\nabc -exe {abc} -script {script}\nopt_clean\ncheck -assert\n"
            f"stat -top {TOP}\nwrite_json mapped.json\n").encode("ascii")


def synthesis(gate, out, s, suite, tools, files, timeout):
    work = out / "synthesis"
    work.mkdir()
    home, tmp = work / "home", work / "tmp"
    home.mkdir()
    tmp.mkdir()
    env = {"PATH": str(suite / "bin") + os.pathsep + os.defpath, "LC_ALL": "C", "LANG": "C",
           "HOME": str(home), "TMPDIR": str(tmp)}
    yosys, abc, slang = (tools[k] for k in ("bin/yosys", "bin/yosys-abc", "share/yosys/plugins/slang.so"))
    version = gate.step("yosys-version", (yosys, "-V"), environment=env, timeout=10, generic=True)
    abc_ver = gate.step("abc-version", (abc, "-c", "version"), environment=env, timeout=10, generic=True)
    require(version == s.YOSYS_VERSION + "\n" and digest(abc_ver.encode("utf-8")) == DIRECT_SYNTH["abc-version.log"]
            and abc_ver.splitlines().count(s.ABC_VERSION) == 1, "wrong actual synthesis tool version")
    script = work / "abc-combinational.script"
    write(script, s.ABC_SCRIPT)
    flow = synth_flow(files, abc, script)
    write(work / "flow.ys", flow)
    gate.sample(reserve=True)
    log = gate.step("generic-mapping", (yosys, "-Q", "-m", slang, "-s", "flow.ys"),
                    cwd=work, environment=env, timeout=timeout, generic=True)
    check = lambda raw: s.transcript_summary(raw, script)
    observed = check(log)
    require(observed == ABC_COUNTS and sha(script) == DIRECT_SYNTH[script.name]
            and sha(work / "flow.ys") == digest(flow), "wrong observed ABC stage or altered mapping recipe")
    # Frozen synthesis GateError is distinct from the native runner's.
    invalid_logs = {}
    for label, bad in {
        "unbound_script": log.replace(str(script), str(script) + ".other", 1),
        "unobserved_generic_stage": log.replace("Executing ABC pass", "Executing non-ABC pass", 1),
        "dirty_final_check": log[:log.rfind("Found and reported 0 problems.")]
            + log[log.rfind("Found and reported 0 problems."):].replace(
                "Found and reported 0 problems.", "Found and reported 1 problems.", 1),
    }.items():
        require(bad != log, f"unchanged proof control: {label}")
        try:
            check(bad)
        except s.GateError:
            invalid_logs[label] = "rejected"
        else:
            raise GateError(f"synthesis parser accepted {label}")
    origins = {files[role]: role for role in HDL}
    origins[tools["share/yosys/techmap.v"]] = "yosys/share/yosys/techmap.v"
    rows = {}
    for role in ("elaborated", "mapped"):
        raw = regular(work / (role + ".json"))
        design = json.loads(raw.read_bytes())
        result, normalized = netlist(s, design, role, work, origins)
        write(work / (role + ".normalized.json"), normalized)
        rows[role] = {**result, "raw_sha256": sha(raw)}
        if role == "mapped":
            cones = {"mapped_json_sha256": rows[role]["raw_sha256"], **lane_cones(s, design)}
            cone_file = work / "lane-cones.json"
            write(cone_file, s.receipt_bytes(cones))
            rows[role].update(cones=cones, cones_sha256=sha(cone_file))
    gate.report["generic_mapping"] = {"yosys": s.YOSYS_VERSION, "abc": s.ABC_VERSION,
                                      "observed_abc": observed, "rejected_log_controls": invalid_logs,
                                      "flow_sha256": digest(flow), "abc_script_sha256": sha(script), **rows}


def verify(args, out, report, v, s):
    gate = Run(out, v, s, report)
    files = {role: regular(ROOT / role) for role in (*PINS, RUNNER.relative_to(ROOT).as_posix())}
    sources = stamp(files)
    require(len(HDL) == 5 and bool(SRC_TOKEN.fullmatch(str(ROOT))) and
            all(sources[role] == value for role, value in PINS.items()), "bound checkout inputs changed")
    commands, native_tools, native_pins = v.configure_tools(args)
    vroot = commands[0].parent.parent
    runtime = {role: regular(vroot / role.removeprefix("verilator/")) for role in RUNTIME}
    require(v.fingerprints(runtime) == RUNTIME and not native_tools.keys() & runtime.keys(),
            "native runtime implementation header changed or aliased")
    native_tools = {**native_tools, **runtime}
    native_pins = {**native_pins, **RUNTIME}
    suite, synth_tools = s.tool_bundle(args)
    tools = {**native_tools, **{"yosys/" + role: path for role, path in synth_tools.items()}}
    pins = {**native_pins, **{"yosys/" + role: value for role, value in s.TOOL_SHA256.items()}}
    require(not any(path.resolve(strict=True).is_relative_to(ROOT) for path in tools.values()),
            "tool is not independent of the project checkout")
    report.update(source_sha256=sources, source_ledger_sha256=v.manifest_sha(sources), tool_sha256=pins,
                  rejected_diagnostic_controls=v.rejects(v.no_diagnostics, {
                      "verilator_warning": "%Warning-WIDTH: must fail\n",
                      "verilator_error": "%Error: must fail\n",
                      "host_warning": "file.cpp:1:1: warning: must fail\n",
                  }))
    git = commands[3]
    head = checkout(gate, git, files, "before")
    report["checkout_head"] = head
    watched, old = native(gate, out, commands, native_tools, files, v)
    synthesis(gate, out, s, suite, synth_tools, files, args.timeout)
    require(checkout(gate, git, files, "after") == head and tuple(gate.steps) == PLAN,
            "checkout changed or required production/verification step missing")
    gate.sample()
    require(stamp(files) == sources and v.fingerprints(tools) == pins and stamp(watched) == old
            and all(sha(out / row["log"]) == row["log_sha256"] for row in gate.steps.values()),
            "source, tool or measured receipt changed between preflight and postflight")


def finish(out, report, s):
    # Retain actual model/dependencies and raw/normalized generic graphs.
    # Do not include ephemeral tool HOME/TMP data among qualified outputs.
    artifacts = list(out.glob("*.log")) + list((out / "obj").rglob("*")) + list((out / "synthesis").glob("*.*"))
    retained = {p.relative_to(out).as_posix(): regular(p) for p in artifacts if p.is_file()}
    frozen = stamp(retained)
    report["retained_artifact_count"] = len(frozen)
    require(len(frozen) >= 40 and f"obj/{MODEL}" in frozen
            and {"synthesis/elaborated.json", "synthesis/mapped.json"} <= frozen.keys(),
            "missing fresh executable or mapped receipts")
    summary = s.receipt_bytes(report)
    stamps = {**frozen, "summary.json": digest(summary)}
    write(out / "verification.sha256", "".join(f"{h}  {name}\n" for name, h in sorted(stamps.items())).encode("ascii"))
    require(stamp(retained) == frozen, "retained raw/normalized artifact readback failed")
    s.check_budget(out)
    write(out / "summary.json", summary)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--verilator", default="verilator")
    p.add_argument("--make", default="make")
    p.add_argument("--yosys", type=Path, required=True)
    p.add_argument("--slang-plugin", type=Path, required=True)
    p.add_argument("--abc", type=Path, required=True)
    p.add_argument("--timeout", type=int, default=90, help="generic mapping seconds, max 180")
    args = p.parse_args()
    if not 1 <= args.timeout <= 180:
        p.error("--timeout must be 1..180 seconds")
    out = None
    report = {"schema_version": 1, "outcome": "fail", "steps": {}, "modes": {}, "storage": {},
              "profile": PROFILE, "pinned_parent": PARENT, "bound_direct_source": DIRECT_REVISION,
              "direct_native": DIRECT_NATIVE, "direct_synthesis": DIRECT_SYNTH,
              "scope": "Exact opt-in two-slice response owner only: four asserted native boundary modes and standalone "
                       "generic Slang/Yosys/ABC mapping. No fitted memory, coherent/default route, physical/timing, "
                       "reset recovery or equivalence claim."}
    faults = (RuntimeError, OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError)
    try:
        v, s = policy(VERILATOR_POLICY), policy(SYNTH_POLICY)
        faults += (s.GateError,)
        out = s.prepare_output(args.out_dir)
        report["storage"].update(free_floor_bytes=v.FLOOR, required_initial_free_bytes=v.START,
                                 sampled_abort_bytes=v.ABORT, artifact_cap_bytes=v.CAP,
                                 sample_interval_seconds=v.POLL_SECONDS)
        verify(args, out, report, v, s)
        report["outcome"] = "pass"
        finish(out, report, s)
    except faults as exc:
        report.update(outcome="fail", error=str(exc))
        if out is not None:
            try:
                write(out / "summary.failed.json", s.receipt_bytes(report))
            except OSError as failure:
                print(f"P113 failure receipt: {failure}", file=sys.stderr)
        print(f"P113 response owner: {exc}", file=sys.stderr)
        return 1
    print("P113 response owner PASS: 3,702 asserted native checks and one fresh generic two-slice map")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
