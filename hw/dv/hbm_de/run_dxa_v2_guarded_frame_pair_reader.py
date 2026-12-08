#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reproduce mounted frame-pair and independent reader-boundary evidence."""
from __future__ import annotations

import argparse
from hashlib import file_digest, sha256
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
TARGET = "dxa_v2_guarded_frame_pair_reader"
TOP = "tb_" + TARGET + "_mounted_rs_top"
UNIT_TOP = "VX_" + TARGET
LEAF = Path("hw/rtl/dxa/v2") / (UNIT_TOP + ".sv")
DRIVER = DV / (TOP + ".cpp")
UNIT_DRIVER = DV / ("tb_" + TARGET + ".cpp")
RUNNER = DV / ("run_" + TARGET + ".py")
P91_POLICY = DV / "run_hbm3e_banked_guarded_rs_span_service.py"
P91_POLICY_SHA256 = "7fba9731d3b351133c268258972c62a8f7ba99fe45d0121ce1370135a9bb3660"
P91_INPUT_LEDGER_SHA256 = "1d39225843c560120749c713e82ab83f80b971bbcc817a18b579678016ebc639"
SOURCE_LEDGER_SHA256 = "28602956718a6ca61bcda3d615fb977a5c4e87405932f22973680f081743a1d7"
BOARD_GENERATOR = DV / "derive_p110_mounted_board.py"
BOARD_SHA256 = "4295e77b6d6b67c68710387c49a92db52d41d6cb495b62f65be164baeee10c3f"
BOARD_LOG_SHA256 = "38c92a6a6832302cf9d4b6f9345615cfba0112ec6a57032d61476505359354a9"
NEW_PINS = {
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_frame_pair_reader.sv": "16a9416c5f4b43beceb609540691eee8505367df1a1cdad693bf7581e0968852",
    "hw/dv/hbm_de/tb_dxa_v2_guarded_frame_pair_reader.cpp": "3b70510c9e3b9a48e7522833153600ac85b20bc877aef087e30193a5eb036622",
    "hw/dv/hbm_de/tb_dxa_v2_guarded_frame_pair_reader_mounted_rs_top.cpp": "d135dd0d0bece9b3cbaa994d258dfb133be34ef38b0c2acb8103ad984a7fc12e",
    "hw/dv/hbm_de/derive_p110_mounted_board.py": "5569741daca5ae01ada2998e958e3318bf24a63995313897dd9a79c4162bdc7d"
}

# Direct-build proof is bound by identity, not used as a model at runtime.
DIRECT = {
    "archive": "7e76fde954589cd87052987be6374187f90cd64d5954ec603c07b98d78ee0822",
    "binary": "fc517068523171710094ea6a62c87cd4e51ae7b039303fc48b812297329df372",
    "artifact_count": 29,
    "verfiles": "438040562e534f266d345148f79fa954c4174b3d15ed15bf8c6bca37dd2ec444",
    "opened_count": 17,
    "role_counts": {
        "tool": 3,
        "generated": 2,
        "git": 12
    },
    "opened_ledger": "0fcd3d41da8d5e95d87c75e1410d9fd6a4aa45055729fd4d6cb51b18d012f956",
    "frontend": {
        "lint": "caff3a685e18addae2efdd017bf267ef954db0a16091eca0b7cda963bdbaff78",
        "translate": "5c75ac39b8818ec0acf8ed63622474dcbdac9f1e6dfd40a90aae8ac1de234ab4"
    },
    "build": {
        "serial_compile": "1d2098f35680f8438c14a7ab48b4cf9dde343dd0b5f48cf5fb10cae8bb14e32f",
        "classes": "7a90c7a7a9794fd715676aea13e6208ed3ac3946403f3646da52a30b938b983a"
    },
    "direct_deps": {
        "driver": "424fcae643e18b799a9b7c9db993a752a1f4e01f7a1ddc5f5b963582bb43033a",
        "unity": "98444240ba9bbfca483534ba381439bbdac563c6f32d72733645fdea1287dae7"
    },
    "dep_count": {
        "driver": 7,
        "unity": 20
    },
    "normalized_deps": {
        "driver": "8f5e7e1cad00fe4c7844ec19eb12492b76da7e4a7be27843ada7fb4184aa52a3",
        "unity": "4baedebe440681b48db31f0212ea413626ddbfdb5be33d428e2d460812f7b861"
    },
    "source": "0f3f2d6a7a18c9ad605be0c231413c1ccf5855ae",
    "tree": "45f14f2bac3eb7a6243cb70b6b393af1321f40c4",
    "parent": "4d1a2586ab49b558a463d0e1d9a66382a3816238",
    "baseline_ledger": "b97a2c87ba34c0cc4b558e4265290024305fb3087b80a8401444ac68ed16970c"
}
UNIT_DIRECT = {
    "archive": "1719581f7e4a4c8bd651fcd9f9969b063363cc4c4402642942d9558e5fdf96e0",
    "binary": "310839dc85b2d3807a46d27ef857fea9b8ddb6d15fd2bdaefd7770563ed05e64",
    "artifact_count": 25,
    "verfiles": "8825215bc4df7c38933890625878bf1a4789c0c64740034dd1c2480c936f9128",
    "opened_count": 4,
    "role_counts": {
        "tool": 3,
        "git": 1
    },
    "opened_ledger": "3cdd9465d6410a760698ee47ce7946ea219793e7257f5eda0b200b92d8c09976",
    "frontend": {
        "lint": "abbc1f5c4057ba67511d58071d1d456e0990038fd19dfdf12b1fd96ddd2b1092",
        "translate": "bc792fc9822ebfc878363ef2d3e32922eb98dee35a57ec99f6d2d1432be0b4a0"
    },
    "build": {
        "serial_compile": "669ed3ee93bbe9077b07040a618ba4aac6bee3cf5b2efb9311f0bbf8b14925d3",
        "classes": "600e2422c0e4a30e22e845f4b6344694e3e9a9ee098db7b16109a5b3d5b315ae"
    },
    "direct_deps": {
        "driver": "5d7073447f05f8317e95eae2dc335c917a9e111fd06d22ca39982bd984bfc98c",
        "unity": "264164b2d9210daa1333e54abe3747a1f5b72e1168fccbfd834bbbb9cfa859e1"
    },
    "dep_count": {
        "driver": 7,
        "unity": 16
    },
    "normalized_deps": {
        "driver": "35f1378b9b478d36a360068cc8468c421d25b64b6822725c85d9062d7f415212",
        "unity": "6273f72e12f494470c1d112475e7475bb2812286b400730b65787d40ac51e8ad"
    }
}
MODE_ORDER = ("mounted", "upper_error", "lower_error", "corrected_final", "bad_span", "scope_loss_under_last")
UNIT_MODE_ORDER = ("full", "early_held_head", "bad_heads", "stale_group")
NATIVE_STDOUT_SHA256 = {
    "mounted": "718af61b0363afa2faa3edd9b8272f3d1967f8606a308751f1203bb38f0b06f7",
    "upper_error": "52dbcc183c90b09283d5b8c37ba0002442be9919189f6dd9509519a5e2c59d60",
    "lower_error": "82e88111bfed7da403cc8ab5d53d974aaacd4292476eb31cbcb38c4da4d3dd21",
    "corrected_final": "efde60e6d7584393517a5ace63c350b4d0a03ee2d3f76ac2219eadc2fd35fc1a",
    "bad_span": "21e93356f8277af1157df856419e6dd0566b2856baff42662db6d6a7211be5d3",
    "scope_loss_under_last": "4e449de61dcb9cc4b41b9130f1097a9c379cec62de22bfcc166b8ed14e86bb47"
}
UNIT_STDOUT_SHA256 = {
    "full": "42d88cc4bfe931aff57e96daa9d54b3f823b06c68aa0b53b6eb769b2558d42e6",
    "early_held_head": "5284f24f443caf94150d42b54afd54a56cf6ad8b580a237f059614cc544accd7",
    "bad_heads": "adcbb77491251ee4fdc3ed06f32205d05c0ef6095b832c585036943d3abf7437",
    "stale_group": "c03f0ac21f6b206ab97e7aa53eba7a7bfca5754867d8c2df24ed0163c3447178"
}
RESULTS = {
    "mounted": {
        "checks": 744, "cycles": 151, "cmd": 1, "guard": 2,
        "phy": 2, "paid": 2, "returns": 2, "prefix": 70,
        "outputs": 2, "corrected_mask": 0, "second_with_older": 1, "both_phy_before_pay": 1,
        "older_held": 8, "drain_held": 0, "output_held": 16, "receipt_held": 8,
        "status": 0, "ref": 12,
    },
    "upper_error": {
        "checks": 508, "cycles": 101, "cmd": 1, "guard": 2,
        "phy": 2, "paid": 2, "returns": 2, "prefix": 40,
        "outputs": 1, "corrected_mask": 0, "second_with_older": 1, "both_phy_before_pay": 1,
        "older_held": 8, "drain_held": 0, "output_held": 8, "receipt_held": 8,
        "status": 2, "ref": 8,
    },
    "lower_error": {
        "checks": 425, "cycles": 89, "cmd": 1, "guard": 2,
        "phy": 2, "paid": 2, "returns": 2, "prefix": 0,
        "outputs": 0, "corrected_mask": 0, "second_with_older": 1, "both_phy_before_pay": 1,
        "older_held": 0, "drain_held": 8, "output_held": 0, "receipt_held": 8,
        "status": 2, "ref": 4,
    },
    "corrected_final": {
        "checks": 856, "cycles": 179, "cmd": 1, "guard": 2,
        "phy": 2, "paid": 2, "returns": 2, "prefix": 70,
        "outputs": 2, "corrected_mask": 2, "second_with_older": 1, "both_phy_before_pay": 1,
        "older_held": 8, "drain_held": 0, "output_held": 16, "receipt_held": 8,
        "status": 0, "ref": 12,
    },
    "bad_span": {
        "checks": 72, "cycles": 12, "cmd": 1, "guard": 0,
        "phy": 0, "paid": 0, "returns": 0, "prefix": 0,
        "outputs": 0, "corrected_mask": 0, "second_with_older": 0, "both_phy_before_pay": 0,
        "older_held": 0, "drain_held": 0, "output_held": 0, "receipt_held": 8,
        "status": 1, "ref": 0,
    },
    "scope_loss_under_last": {
        "checks": 796, "cycles": 158, "cmd": 1, "guard": 2,
        "phy": 2, "paid": 2, "returns": 2, "prefix": 70,
        "outputs": 2, "corrected_mask": 0, "second_with_older": 1, "both_phy_before_pay": 1,
        "older_held": 8, "drain_held": 0, "output_held": 24, "receipt_held": 8,
        "status": 3, "ref": 12,
    },
}
UNIT_RESULTS = {
    "full": {
        "checks": 255, "cycles": 181, "cases": 6, "commands": 9,
        "issues": 13, "replies": 13, "outputs": 7, "receipts": 9,
    },
    "early_held_head": {
        "checks": 22, "cycles": 16, "cases": 1, "commands": 1,
        "issues": 1, "replies": 0, "outputs": 0, "receipts": 0,
    },
    "bad_heads": {
        "checks": 42, "cycles": 33, "cases": 3, "commands": 3,
        "issues": 3, "replies": 0, "outputs": 0, "receipts": 0,
    },
    "stale_group": {
        "checks": 21, "cycles": 18, "cases": 1, "commands": 1,
        "issues": 0, "replies": 0, "outputs": 0, "receipts": 1,
    },
}
MODE_PREFIX = "PASS guarded_frame_pair_mounted"
UNIT_PREFIX = "P110_FRAME_PAIR_UNIT PASS"
STOCK_TIMEOUT = (60, 60, 180, 60)
UNIT_TIMEOUT = (25, 35, 60, 25)
UNIT_CAP = 32 << 20
STOCK_STEPS = ("lint", "translate", "compile")
UNIT_STEPS = ("unit-lint", "unit-translate", "unit-compile")


class GateError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def require(condition, code, detail):
    if not condition:
        raise GateError(code, detail)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def canonical(path):
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical_file", str(path))
    return path


def fingerprints(paths):
    return {role: digest(p) for role, p in paths.items()}


def ledger(stamps):
    return sha256("".join(f"{role}\t{val}\n" for role, val in sorted(stamps.items())).encode("ascii")).hexdigest()


def rejected(check, cases):
    for name, item in cases.items():
        try:
            check(item)
        except (RuntimeError, ValueError, OSError):
            continue
        raise GateError("parser_control_failed", f"accepted altered input {name}")
    return list(cases)


def mode_arg(mode, unit=False):
    return () if mode == ("full" if unit else "mounted") else ("--" + mode.replace("_", "-"),)


def mode_log(mode, unit=False):
    return ("unit-" if unit else "") + "simulate-" + mode.replace("_", "-")


def step_plan():
    steps = ("git-root-before", "git-head-before", "git-status-before", "git-tracked", "verilator-version",
             "derive-frozen-rs-span", "derive-mounted-board", *STOCK_STEPS,
             *(mode_log(x) for x in MODE_ORDER), *UNIT_STEPS, *(mode_log(x, True) for x in UNIT_MODE_ORDER),
             "git-root-after", "git-head-after", "git-status-after")
    require(len(steps) == len(set(steps)) == 26, "unbound_step_plan", TOP)
    return steps


def load_p91():
    # Reuse the pinned tooling policy and product recipe, never the old
    # native test, old driver, or its generated passive fixture.
    path = canonical(ROOT / P91_POLICY)
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == P91_POLICY_SHA256, "ancestor_policy_changed", str(P91_POLICY))
    scope = {"__file__": str(path), "__name__": "_frozen_p91_frame_policy"}
    exec(compile(raw, str(path), "exec", dont_inherit=True), scope)
    require(scope["ROOT"] == ROOT, "ancestor_checkout_changed", str(P91_POLICY))
    return scope


def source_inventory(p91):
    material = (*p91["RTL"], p91["P80_PRODUCT"], p91["PRODUCT_GENERATOR"])
    known = p91["FROZEN_PINS"] | p91["NEW_PINS"]
    prior = {role.as_posix(): known[role.as_posix()] for role in material}
    require(len(p91["RTL"]) == 11 and len(prior) == 13 and ledger(prior) == P91_INPUT_LEDGER_SHA256,
            "changed_p91_material", TOP)
    require(set(NEW_PINS) == {role.as_posix() for role in (LEAF, DRIVER, UNIT_DRIVER, BOARD_GENERATOR)}
            and prior.keys().isdisjoint(NEW_PINS), "changed_reader_material", TOP)
    pins = prior | {P91_POLICY.as_posix(): P91_POLICY_SHA256} | NEW_PINS
    require(len(pins) == 18 and RUNNER.as_posix() not in pins and ledger(pins) == SOURCE_LEDGER_SHA256,
            "changed_source_scope", TOP)
    paths = {role: canonical(ROOT / role) for role in (*pins, RUNNER.as_posix())}
    source_sha = fingerprints(paths)
    require(len(source_sha) == 19 and {k: source_sha[k] for k in pins} == pins, "changed_pinned_source", TOP)
    return pins, paths, source_sha


class Probe:
    def __init__(self, out, p91, receipt, phase, plan):
        self.out, self.p91, self.receipt, self.phase, self.plan = out, p91, receipt, phase, plan
        self.steps = receipt["steps"]
        self.next_step = 0
        self.env = dict(os.environ, LC_ALL="C", TMPDIR=str(out / "tmp"),
                        PYTHONDONTWRITEBYTECODE="1", CCACHE_DISABLE="1")
        denied = {"MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES", "OBJCACHE", "CC", "CXX", "CFLAGS",
                  "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH", "C_INCLUDE_PATH",
                  "COMPILER_PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "LIBRARY_PATH", "BASH_ENV", "ENV",
                  "PYTHONPATH", "PYTHONHOME"}
        for key in tuple(self.env):
            if key in denied or key.startswith(("VERILATOR_", "BASH_FUNC_", "GIT_")):
                self.env.pop(key)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        self.sample(reserve=True)
        (out / "tmp").mkdir()

    def sample(self, reserve=False):
        free, size = self.p91["disk_sample"](self.out)
        storage = self.receipt["storage"]
        storage.setdefault("initial_available_bytes", free)
        storage["minimum_sampled_available_bytes"] = min(storage.get("minimum_sampled_available_bytes", free), free)
        storage["maximum_sampled_artifact_bytes"] = max(storage.get("maximum_sampled_artifact_bytes", size), size)
        storage["last_sampled_available_bytes"] = free
        floor = self.p91["START"] if reserve else self.p91["ABORT"]
        require(free >= floor and size <= self.p91["CAP"], "storage_envelope",
                f"{free} available bytes, {size} allocated bytes")
        unit = self.out / "unit"
        if unit.exists():
            _, sub = self.p91["disk_sample"](unit)
            row = self.receipt["unit"]
            row["maximum_sampled_artifact_bytes"] = max(row.get("maximum_sampled_artifact_bytes", 0), sub)
            require(sub <= UNIT_CAP, "unit_storage_envelope", f"{sub} allocated bytes")

    def step(self, label, argv, *, cwd=None, timeout=60, exact=None):
        self.phase[0] = label
        require(self.next_step < len(self.plan) and self.plan[self.next_step] == label and label not in self.steps,
                "unplanned_step", label)
        self.next_step += 1
        self.sample()
        file = self.out / (label + ".log")
        started = time.monotonic()
        child = None
        group_exists, stop = self.p91["group_exists"], self.p91["stop_group"]
        try:
            with file.open("xb") as log:
                child = subprocess.Popen(tuple(map(str, argv)), cwd=cwd or self.out, env=self.env,
                                         stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                         start_new_session=True)
                try:
                    while child.poll() is None:
                        self.sample()
                        left = timeout - (time.monotonic() - started)
                        require(left > 0, "step_timeout", label)
                        try:
                            child.wait(timeout=min(left, self.p91["POLL_SECONDS"]))
                        except subprocess.TimeoutExpired:
                            pass
                    require(not group_exists(child.pid), "unsettled_tool_group", label)
                finally:
                    if child.poll() is None or group_exists(child.pid):
                        stop(child)
            self.sample()
            require(time.monotonic() - started <= timeout, "step_timeout", label)
            require(child.returncode == 0, "unexpected_exit", f"{label} returned {child.returncode}")
        finally:
            if file.is_file():
                self.steps[label] = {"exit_code": child.returncode if child else None, "log": file.name,
                                     "log_sha256": digest(file), "limit_seconds": timeout,
                                     "seconds": round(time.monotonic() - started, 3)}
        raw = file.read_bytes()
        text = raw.decode("utf-8", "strict")
        self.p91["no_diagnostics"](text)
        if exact is not None:
            require(sha256(raw).hexdigest() == exact, "exact_stdout_changed", label)
        return text


def clean_checkout(probe, git, stage):
    argv = (git, "--no-optional-locks", "-C", ROOT, "-c", "core.fsmonitor=false",
            "-c", "core.untrackedCache=false")
    where = probe.step("git-root-" + stage, (*argv, "rev-parse", "--show-toplevel"), timeout=15)
    head = probe.step("git-head-" + stage, (*argv, "rev-parse", "--verify", "HEAD"), timeout=15)
    dirty = probe.step("git-status-" + stage, (*argv, "status", "--porcelain=v1", "--untracked-files=all"), timeout=15)
    require(where == str(ROOT) + "\n" and re.fullmatch(r"[0-9a-f]{40}\n", head) is not None and not dirty,
            "dirty_checkout", "a clean exact Git checkout is required")
    return head.rstrip("\n")


def prepare(probe, p91, python, pins):
    prior_dir, board_dir = probe.out / "generated-rs-span", probe.out / "generated-board"
    tracked = (p91["P80_PRODUCT"], p91["RS_PATROL"], p91["RS_CODEWORD"], p91["SCRUB_PATROL"])
    roles = ("--source", "--rs-patrol", "--rs-codeword", "--scrub-patrol")
    argv = (python, "-B", ROOT / p91["PRODUCT_GENERATOR"],
            *(arg for option, role in zip(roles, tracked) for arg in (option, ROOT / role)),
            "--out-dir", prior_dir)
    raw = probe.step("derive-frozen-rs-span", argv, exact=p91["PRODUCT_INVERSE_SHA256"])
    prod_pins = {p91["PRODUCT_NAME"]: p91["PRODUCT_SHA256"], p91["PRODUCT_MANIFEST"]: p91["PRODUCT_INVERSE_SHA256"]}
    prod = p91["checked_projection"](prior_dir, prod_pins)
    require(raw.encode() == prod[p91["PRODUCT_MANIFEST"]].read_bytes() and json.loads(raw) == {
        "artifact": {"filename": p91["PRODUCT_NAME"], "sha256": p91["PRODUCT_SHA256"]},
        "format_version": 1, "inverse_verified": True, "recipe": "banked-rs-span-v1",
        "sources": {p.name: pins[p.as_posix()] for p in tracked},
    }, "changed_frozen_span_inverse", TOP)
    span = prod[p91["PRODUCT_NAME"]]
    board_dir.mkdir()
    raw = probe.step("derive-mounted-board", (
        python, "-B", ROOT / BOARD_GENERATOR, span, ROOT / LEAF, board_dir / (TOP + ".sv"),
    ), exact=BOARD_LOG_SHA256)
    require(json.loads(raw) == {
        "span_service_sha256": p91["PRODUCT_SHA256"], "reader_sha256": pins[LEAF.as_posix()],
        "board_sha256": BOARD_SHA256, "public_and_observation_ports": 130,
        "memory_named_pins": 75, "reader_named_pins": 53,
    }, "changed_mount_board_manifest", TOP)
    board_pins = {TOP + ".sv": BOARD_SHA256}
    board = p91["checked_projection"](board_dir, board_pins)[TOP + ".sv"]
    hdl = (*(ROOT / role for role in p91["RTL"]), span, ROOT / LEAF, board)
    require(len(hdl) == len(set(hdl)) == 14, "unexpected_mounted_scope", TOP)
    generated = {span: ("generated-rs-span/" + span.name, p91["PRODUCT_SHA256"]),
                 board: ("generated-board/" + board.name, BOARD_SHA256)}
    return hdl, generated, {prior_dir: prod_pins, board_dir: board_pins}


def command_lines(p91, hdl, driver, top, unit):
    for path in (*hdl, driver):
        require(re.fullmatch(r"/[A-Za-z0-9_./-]+", str(path)) is not None,
                "ambiguous_frontend_path", path.name)
    require(len(hdl) == (1 if unit else 14)
            and (not unit or (hdl == (ROOT / LEAF,) and driver == ROOT / UNIT_DRIVER)),
            "wrong_frontend_scope", top)
    flags = ("--language", "1800-2012", *p91["ASSERTIONS"], "-Wall") if unit else p91["COMMON"]
    base = (*flags, "--top-module", top)
    flags_cpp = "-std=c++17 -O0 -g0" if unit else "-std=c++17"
    return (("--lint-only", *base, "--Mdir", "lint.obj", *hdl) if unit
            else ("--lint-only", *base, *hdl, "--Mdir", "lint.obj"),
            ("--cc", "--exe", "--output-split", "0", *base, "--Mdir", "obj", "-CFLAGS", flags_cpp, *hdl, driver)
            if unit else ("--cc", "--exe", "--output-split", "0", *base, *hdl,
                          "--Mdir", "obj", "-CFLAGS", flags_cpp, driver))


def opened_inputs(text, argv, p91, hdl, source_pins, generated, tool_paths, proof):
    lines = text.splitlines()
    expected_command = 'C "' + " ".join(map(str, argv)) + '"'
    require([row for row in lines if re.match(r"^C\b", row)] == [expected_command],
            "unbound_translation", "actual frontend flags, ordered HDL, top or driver changed")
    allowed = {path: generated[path] if path in generated else
               ("repository/" + path.relative_to(ROOT).as_posix(), source_pins[path.relative_to(ROOT).as_posix()])
               for path in hdl}
    require(generated.keys() <= allowed.keys() and len(allowed) == len(hdl),
            "changed_compile_inputs", "expected each real explicit HDL once")
    tools = {tool_paths["verilator/" + k].resolve(strict=True): ("verilator/" + k, v)
             for k, v in p91["VERILATOR_OPENED"].items()}
    require(len(tools) == 3 and not allowed.keys() & tools.keys(),
            "frontend_tool_source_alias", "tool sources must be independent")
    expected = allowed | tools
    opened, stamps, counts = {}, {}, {}
    for line in lines:
        if not re.match(r"^S\b", line):
            continue
        fields = shlex.split(line)
        require(len(fields) == 9 and fields[0] == "S"
                and all(re.fullmatch(r"[0-9]+", value) for value in fields[1:7]),
                "malformed_source_record", "malformed actual Verilator source observation")
        path = Path(fields[-1])
        require(str(path) == fields[-1] and path in expected, "unbound_source_record", path.name)
        role, pin = expected[path]
        require(role not in opened and canonical(path).stat().st_size == int(fields[1]) and digest(path) == pin,
                "changed_or_duplicate_source_record", role)
        kind = "tool" if path in tools else "generated" if path in generated else "git"
        counts[kind] = 1 + counts.get(kind, 0)
        opened[role], stamps[role] = path, pin
    require(len(opened) == len(expected) == proof["opened_count"] and counts == proof["role_counts"]
            and ledger(stamps) == proof["opened_ledger"],
            "opened_source_ledger_changed", "actual mounted/unit frontend source closure changed")
    return opened, stamps


def manifest_controls(check, text, top, driver, generated, hdl):
    command = next(row for row in text.splitlines(keepends=True) if row.startswith("C "))
    first = next(row for row in text.splitlines(keepends=True) if row.startswith("S "))
    fields = shlex.split(first)
    resized = re.sub(r"^S( +)[0-9]+", lambda m: "S" + m[1] + str(int(fields[1]) + 1), first, count=1)
    cases = {
        "wrong_top": command.replace("--top-module " + top, "--top-module foreign_top", 1),
        "wrong_driver": command.replace(driver.name, "foreign_driver.cpp", 1),
        "different_cpp_standard": command.replace("-std=c++17", "-std=c++20", 1),
        "assertion_removed": command.replace(" --assert", "", 1),
        "assertion_define_removed": command.replace(" -DASSERTIONS", "", 1),
        "warning_waiver_added": command.replace(" -Wall ", " -Wall -Wno-fatal ", 1),
        "wrong_leaf": command.replace(LEAF.name, "foreign_reader.sv", 1),
    }
    if generated:
        first_hdl, second_hdl = (x.name for x in hdl[:2])
        cases["wrong_explicit_order"] = command.replace(first_hdl, "swap.sv", 1).replace(
            second_hdl, first_hdl, 1).replace("swap.sv", second_hdl, 1)
        for path, (role, _) in generated.items():
            cases["wrong_" + role.split("/")[0]] = command.replace(path.name, "foreign.sv", 1)
    else:
        cases["different_unit_optimization"] = command.replace("-O0 -g0", "-O3 -g0", 1)
    return rejected(check, {
        **{key: text.replace(command, value, 1) for key, value in cases.items()},
        "extra_command": text + command, "duplicate_open": text + first,
        "missing_open": text.replace(first, "", 1), "incorrect_size": text.replace(first, resized, 1),
        "foreign_source": text.replace(first, first[:first.rindex(' "') + 2] + '/foreign.sv"\n', 1),
    })


def compiler_roles(raw, kind, p91, top, obj, driver, driver_role, tool_paths, proof):
    tokens = shlex.split(raw.replace("\\\n", " "))
    prefix = "V" + top
    target = driver.stem if kind == "driver" else prefix + "__ALL"
    require(tokens[:1] == [target + ".o:"], "wrong_compiler_target", kind)
    runtime = {str(tool_paths[role]): role for role in p91["DRIVER_HEADERS"]}
    model_file = re.compile(re.escape(prefix) + r"[A-Za-z0-9_]*\.(?:cpp|h)")
    deps = {}
    for token in tokens[1:]:
        if kind == "driver" and token == str(driver):
            role, path = driver_role, driver
        elif token in runtime:
            role, path = runtime[token], tool_paths[runtime[token]]
        else:
            require(model_file.fullmatch(token) is not None, "unbound_compiler_dependency", token)
            role, path = "obj/" + token, obj / token
        require(role not in deps, "duplicate_compiler_dependency", role)
        deps[role] = canonical(path)
    roles = list(deps)
    if kind == "driver":
        require(roles == [driver_role, "obj/" + prefix + ".h", *p91["DRIVER_HEADERS"]],
                "wrong_driver_dependencies", top)
    require(len(roles) == proof["dep_count"][kind]
            and sha256(("\n".join(roles) + "\n").encode("ascii")).hexdigest() == proof["normalized_deps"][kind],
            "compiled_dependencies_changed", kind)
    return roles, deps


def compiled(probe, p91, row, directory, hdl, generated, driver, driver_role, source_pins, tools, tool_paths, unit):
    proof, top, labels, limits = (UNIT_DIRECT, UNIT_TOP, UNIT_STEPS, UNIT_TIMEOUT) if unit else (
        DIRECT, TOP, STOCK_STEPS, STOCK_TIMEOUT)
    lint, translate = command_lines(p91, hdl, driver, top, unit)
    verilator, make, cxx, _, _ = tools
    for label, argv, seconds in zip(labels[:2], (lint, translate), limits[:2]):
        probe.step(label, (verilator, *argv), cwd=directory, timeout=seconds)
        probe.steps[label]["warnings"] = 0
    probe.phase[0] = "unit-frontend-bind" if unit else "mounted-frontend-bind"
    obj, prefix = directory / "obj", "V" + top
    model = {role: canonical(obj / name) for role, name in (
        ("classes", prefix + "_classes.mk"), ("makefile", prefix + ".mk"), ("manifest", prefix + "__verFiles.dat"),
    )}
    require(re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", model["classes"].read_bytes()) == [b"0"],
            "parallel_or_pch_model", top)
    before = fingerprints(model)
    raw = model["manifest"].read_bytes().decode("utf-8", "strict")
    check = lambda transcript: opened_inputs(transcript, translate, p91, hdl, source_pins, generated, tool_paths, proof)
    opened, stamps = check(raw)
    row.update(verilator_input_sha256=stamps, opened_input_ledger_sha256=proof["opened_ledger"],
               verfiles_sha256=before["manifest"], class_manifest_sha256=before["classes"],
               model_makefile_sha256=before["makefile"],
               rejected_manifest_controls=manifest_controls(check, raw, top, driver, generated, hdl),
               verilator_command_binding={
                   "hdl_top": top, "cpp": driver_role.removeprefix("repository/"),
                   "cpp_sha256": digest(driver), "cpp_standard": "c++17",
                   "ordered_hdl": [generated[p][0] if p in generated else p.relative_to(ROOT).as_posix() for p in hdl],
               })
    probe.sample(reserve=True)
    cxxarg = shlex.quote(str(cxx))
    probe.step(labels[2], (make, "-j1", "-f", prefix + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                           "CXX=" + cxxarg, "LINK=" + cxxarg), cwd=obj, timeout=limits[2])
    require(not any(p.suffix in (".gch", ".pch") for p in directory.rglob("*"))
            and fingerprints(model) == before, "serial_build_changed_model", top)
    probe.phase[0] = "unit-compiler-dependencies" if unit else "mounted-compiler-dependencies"
    dep = {"driver": canonical(obj / (driver.stem + ".d")), "unity": canonical(obj / (prefix + "__ALL.d"))}
    roles, rejects, inputs = {}, {}, {}
    for key, path in dep.items():
        raw = path.read_bytes().decode("utf-8", "strict")
        check_dep = lambda transcript: compiler_roles(transcript, key, p91, top, obj, driver, driver_role, tool_paths, proof)
        roles[key], files = check_dep(raw)
        inputs.update({key + "/" + role: file for role, file in files.items()})
        needle = prefix + (".h" if key == "driver" else "__Syms.h")
        rejects[key] = rejected(check_dep, {
            "foreign_model_header": raw.replace(needle, "different_model.h", 1),
            "other_verilator_runtime": raw.replace("verilated.h", "different_runtime.h", 1),
            "added_compiler_dependency": raw + "foreign_dependency.h\n",
        })
    binary = canonical(obj / prefix)
    with binary.open("rb") as model_blob:
        require(model_blob.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "non_native_executable", top)
    row.update(cpp_dependency_roles=roles, cpp_dependency_manifest_sha256=digest(dep["driver"]),
               model_dependency_manifest_sha256=digest(dep["unity"]),
               rejected_cpp_dependency_controls=rejects["driver"], rejected_model_dependency_controls=rejects["unity"])
    watched = {**model, **opened, **dep, **inputs, "binary": binary}
    return binary, watched, fingerprints(watched)


def expected_stdout(mode, unit):
    prefix, table = (UNIT_PREFIX, UNIT_RESULTS) if unit else (MODE_PREFIX, RESULTS)
    return prefix + "".join(f" {key}={val}" for key, val in table[mode].items()) + "\n"


def counters(mode, raw, unit):
    prefix, table, stamps = (UNIT_PREFIX, UNIT_RESULTS, UNIT_STDOUT_SHA256) if unit else (
        MODE_PREFIX, RESULTS, NATIVE_STDOUT_SHA256)
    expect = table[mode]
    grammar = re.escape(prefix) + "".join(f" {key}=(0|[1-9][0-9]*)" for key in expect) + r"\n"
    found = re.fullmatch(grammar, raw)
    require(found is not None, "invalid_native_record", mode)
    row = dict(zip(expect, map(int, found.groups())))
    require(row == expect and sha256(raw.encode("ascii")).hexdigest() == stamps[mode]
            and row["checks"] > 0 and row["cycles"] > 0, "changed_exact_native_trajectory", mode)
    if unit:
        # These are isolated modeled boundary cases, never mounted transport evidence.
        if mode in ("early_held_head", "bad_heads"):
            require(row["issues"] == row["commands"] == row["cases"]
                    and not (row["replies"] or row["outputs"] or row["receipts"]), "false_boundary_credit", mode)
        elif mode == "stale_group":
            require(row["commands"] == row["receipts"] == 1 and
                    not (row["issues"] or row["replies"] or row["outputs"]), "same_old_group_spent_again", mode)
        else:
            require(row["commands"] == row["receipts"] == 9 and row["issues"] == row["replies"] == 13
                    and row["outputs"] == 7, "changed_boundary_work", mode)
        return row

    proof = {
        "mounted": (0, 70, 2, 0), "upper_error": (2, 40, 1, 0), "lower_error": (2, 0, 0, 0),
        "corrected_final": (0, 70, 2, 2), "bad_span": (1, 0, 0, 0),
        "scope_loss_under_last": (3, 70, 2, 0),
    }
    require((row["status"], row["prefix"], row["outputs"], row["corrected_mask"]) == proof[mode]
            and row["cmd"] == 1 and row["receipt_held"] == 8, "changed_typed_paid_prefix", mode)
    if mode == "bad_span":
        require(all(not row[k] for k in (
            "guard", "phy", "paid", "returns", "second_with_older", "both_phy_before_pay",
            "older_held", "drain_held", "output_held",
        )), "local_bad_span_created_physical_demand", mode)
    else:
        require(row["guard"] == row["phy"] == row["paid"] == row["returns"] == 2
                and row["second_with_older"] == row["both_phy_before_pay"] == 1,
                "unsettled_original_frame_demand", mode)
        if mode == "lower_error":
            require(row["drain_held"] == 8 and not row["older_held"] and not row["output_held"],
                    "early_terminal_ignored_owed_peer_drain", mode)
        else:
            require(row["drain_held"] == 0 and row["older_held"] == 8
                    and row["output_held"] == 8 * row["outputs"] + 8 * (mode == "scope_loss_under_last"),
                    "changed_older_order_or_real_output_hold", mode)
    return row


def result_controls(mode, raw, unit):
    table, prefix = (UNIT_RESULTS, UNIT_PREFIX) if unit else (RESULTS, MODE_PREFIX)
    fields = [f"{key}={value}" for key, value in table[mode].items()]
    return rejected(lambda text: counters(mode, text, unit), {
        "empty": "", "second_summary": raw + raw, "trailing_output": raw + "foreign output\n",
        "missing_lf": raw.rstrip("\n"), "carriage_return": raw.replace("\n", "\r\n"),
        "changed_field": raw.replace(" checks=", " foreign_checks=", 1),
        "duplicated_key": raw.replace(" checks=", " cycles=", 1),
        "leading_zero": raw.replace(" checks=", " checks=0", 1),
        "signed_decimal": raw.replace(" checks=", " checks=+", 1),
        "wrong_order": prefix + " " + " ".join((fields[1], fields[0], *fields[2:])) + "\n",
        **{f"wrong_mode_{m}": expected_stdout(m, unit) for m in table if m != mode},
        **{f"changed_{key}": raw.replace(f" {key}={val}", f" {key}={val+1}", 1)
           for key, val in table[mode].items()},
    })


def run_modes(probe, row, binary, binary_sha, directory, unit):
    order, limits = (UNIT_MODE_ORDER, UNIT_TIMEOUT) if unit else (MODE_ORDER, STOCK_TIMEOUT)
    for mode in order:
        label, argv = mode_log(mode, unit), mode_arg(mode, unit)
        require(digest(binary) == binary_sha, "shared_model_changed_before_mode", mode)
        raw = probe.step(label, (binary, *argv), cwd=directory, timeout=limits[3])
        counts = counters(mode, raw, unit)
        controls = result_controls(mode, raw, unit)
        require(digest(binary) == binary_sha, "shared_model_changed_after_mode", mode)
        info = probe.steps[label]
        row["modes"][mode] = {
            "argv": list(argv), "counts": counts, "steps": {"simulate": info},
            "stdout_sha256": info["log_sha256"], "binary_sha256": binary_sha,
            "rejected_result_controls": controls,
        }
    require(tuple(row["modes"]) == order, "changed_mode_order", str(binary.name))
    row.update(binary_sha256=binary_sha, counts={m: row["modes"][m]["counts"] for m in order},
               rejected_result_controls={m: row["modes"][m]["rejected_result_controls"] for m in order})


def check_recorded_pins():
    stamps = [P91_POLICY_SHA256, P91_INPUT_LEDGER_SHA256, SOURCE_LEDGER_SHA256, BOARD_SHA256, BOARD_LOG_SHA256,
              DIRECT["baseline_ledger"], *NEW_PINS.values(), *NATIVE_STDOUT_SHA256.values(), *UNIT_STDOUT_SHA256.values()]
    for proof, opens, artifact_count, unity in ((DIRECT, 17, 29, 20), (UNIT_DIRECT, 4, 25, 16)):
        require(proof["artifact_count"] == artifact_count and proof["opened_count"] == opens == sum(proof["role_counts"].values())
                and set(proof["frontend"]) == {"lint", "translate"}
                and set(proof["build"]) == {"serial_compile", "classes"}
                and set(proof["dep_count"]) == set(proof["direct_deps"]) == set(proof["normalized_deps"])
                == {"driver", "unity"} and proof["dep_count"] == {"driver": 7, "unity": unity},
                "unsealed_model_evidence", TOP)
        stamps.extend((proof["archive"], proof["binary"], proof["verfiles"], proof["opened_ledger"],
                       *proof["frontend"].values(), *proof["build"].values(),
                       *proof["direct_deps"].values(), *proof["normalized_deps"].values()))
    require(all(re.fullmatch(r"[0-9a-f]{64}", pin) for pin in stamps)
            and all(re.fullmatch(r"[0-9a-f]{40}", DIRECT[k]) for k in ("source", "tree", "parent"))
            and tuple(RESULTS) == tuple(NATIVE_STDOUT_SHA256) == MODE_ORDER
            and tuple(UNIT_RESULTS) == tuple(UNIT_STDOUT_SHA256) == UNIT_MODE_ORDER
            and all(len(v) == 18 and tuple(v) == tuple(RESULTS["mounted"]) for v in RESULTS.values())
            and all(len(v) == 8 and tuple(v) == tuple(UNIT_RESULTS["full"]) for v in UNIT_RESULTS.values())
            and sum(v["checks"] for v in RESULTS.values()) == 3401
            and sum(v["checks"] for v in UNIT_RESULTS.values()) == 340,
            "unsealed_exact_mode_pin", TOP)


def verify(args, out, receipt, phase):
    phase[0] = "pins"
    check_recorded_pins()
    p91 = load_p91()
    pins, source_paths, source_sha = source_inventory(p91)
    tools, tool_paths, tool_sha = p91["configure_tools"](args)
    verilator, _, _, git, python = tools
    require(len(tool_sha) == 17 and tool_sha.keys() == tool_paths.keys(), "unexpected_tool_scope", TOP)
    receipt.update(
        source_sha256=source_sha, source_ledger_sha256=SOURCE_LEDGER_SHA256, tool_sha256=tool_sha,
        ancestor_policy_sha256={P91_POLICY.as_posix(): P91_POLICY_SHA256},
        frozen_p91_source_ledger_sha256=P91_INPUT_LEDGER_SHA256,
        verilator_version=p91["VERILATOR_VERSION"], assertion_flags=list(p91["ASSERTIONS"]),
        storage={"free_floor_bytes": p91["FLOOR"], "required_initial_free_bytes": p91["START"],
                 "sampled_abort_bytes": p91["ABORT"], "artifact_cap_bytes": p91["CAP"],
                 "unit_artifact_cap_bytes": UNIT_CAP, "sample_interval_seconds": p91["POLL_SECONDS"]},
        rejected_diagnostic_controls=rejected(p91["no_diagnostics"], {
            "verilator_warning": "%Warning-UNUSED: foreign input\n",
            "warning_waiver_attempt": "warning: unexpected warning\n",
            "verilator_error": "%Error: foreign input\n",
            "verilator_fatal": "%Fatal: unexpected\n",
            "compiler_warning": "driver.cpp:1:1: warning: unexpected\n",
        }),
    )
    plan = step_plan()
    probe = Probe(out, p91, receipt, phase, plan)
    head = clean_checkout(probe, git, "before")
    receipt["checkout_head"] = head
    tracked = probe.step("git-tracked", (git, "--no-optional-locks", "-C", ROOT, "ls-files",
                                        "--error-unmatch", "--", *sorted(source_paths)), timeout=15).splitlines()
    require(len(tracked) == len(set(tracked)) == len(source_paths) and set(tracked) == set(source_paths),
            "untracked_pinned_input", TOP)
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) == p91["VERILATOR_VERSION"] + "\n",
            "wrong_tool_version", TOP)
    hdl, opened_gen, generated = prepare(probe, p91, python, pins)
    receipt["generated_source_sha256"] = {str(location.relative_to(out) / name): stamp
                                          for location, items in generated.items() for name, stamp in items.items()}
    require(len(receipt["generated_source_sha256"]) == 3, "unexpected_generated_evidence_scope", TOP)
    receipt["generated_fixture_sha256"] = {"generated-board/" + TOP + ".sv": BOARD_SHA256}
    mounted_binary, mt_paths, mt_sha = compiled(probe, p91, receipt, out, hdl, opened_gen, ROOT / DRIVER,
                                             "repository/" + DRIVER.as_posix(), pins, tools, tool_paths, False)
    run_modes(probe, receipt, mounted_binary, mt_sha["binary"], out, False)

    unit = receipt["unit"]
    unit["source_sha256"] = {role.as_posix(): pins[role.as_posix()] for role in (LEAF, UNIT_DRIVER)}
    unit_dir = out / "unit"
    unit_dir.mkdir()
    unit_binary, unit_paths, unit_sha = compiled(probe, p91, unit, unit_dir, (ROOT / LEAF,), {},
                                                 ROOT / UNIT_DRIVER, "repository/" + UNIT_DRIVER.as_posix(),
                                                 pins, tools, tool_paths, True)
    require(mt_sha["binary"] != unit_sha["binary"], "mounted_and_unit_models_aliased", TOP)
    run_modes(probe, unit, unit_binary, unit_sha["binary"], unit_dir, True)
    unit["steps"] = {label: probe.steps[label] for label in (*UNIT_STEPS, *(mode_log(x, True) for x in UNIT_MODE_ORDER))}

    require(clean_checkout(probe, git, "after") == head, "checkout_changed_during_native_run", TOP)
    phase[0] = "postflight"
    probe.sample()
    for directory, files in generated.items():
        p91["checked_projection"](directory, files)
    require(tuple(probe.steps) == plan and probe.next_step == len(plan) and fingerprints(source_paths) == source_sha
            and fingerprints(tool_paths) == tool_sha and fingerprints(mt_paths) == mt_sha
            and fingerprints(unit_paths) == unit_sha
            and all(digest(out / record["log"]) == record["log_sha256"] for record in probe.steps.values()),
            "evidence_changed_after_run", "bound inputs, build products or raw evidence changed")
    receipt["assertions_enabled"] = unit["assertions_enabled"] = True
    unit["outcome"] = "pass"


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        parser.error("--out-dir must be outside the source checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    receipt = {
        "schema_version": 1,
        "scope": "One explicit bounded frame request through one frozen modeled P91 RS1 foreground client. "
                 "Two private guard tags and distinct lane/token pairs are physically admitted before either "
                 "pays. The upper result can pay first, but output remains in address order. A genuine "
                 "matching upper PHY media error retains the 40-byte lower prefix without a successful LAST. "
                 "A lower error drains the real opposite beat before the zero-prefix receipt. An actual "
                 "upper single-symbol codeword correction returns the full 70 bytes and records the upper "
                 "correction, not a repair WRITE. Local BAD_SPAN does no work below the leaf. A typed scope "
                 "transport fault while LAST is already exposed preserves that held output and later reports "
                 "its accepted 70-byte prefix, not clean completion. The leaf boundary model is separate. "
                 "No stock servicing, transparent prefetch, real platform lease revocation, default path, "
                 "physical RS, or performance qualification.",
        "mode_order": list(MODE_ORDER), "modes": {}, "steps": {},
        "bound_direct_source": DIRECT["source"], "bound_direct_tree": DIRECT["tree"], "bound_direct_parent": DIRECT["parent"],
        "bound_direct_model_sha256": DIRECT["binary"], "bound_direct_verfiles_sha256": DIRECT["verfiles"],
        "bound_direct_cpp_dependency_sha256": DIRECT["direct_deps"]["driver"],
        "bound_direct_model_dependency_sha256": DIRECT["direct_deps"]["unity"],
        "bound_direct_archive_sha256": DIRECT["archive"], "bound_direct_artifact_count": DIRECT["artifact_count"],
        "bound_direct_baseline_ledger_sha256": DIRECT["baseline_ledger"],
        "bound_direct_frontend_sha256": DIRECT["frontend"], "bound_direct_build_sha256": DIRECT["build"],
        "bound_direct_stdout_sha256": NATIVE_STDOUT_SHA256,
        "unit": {
            "scope": "Separate unmounted reader boundary: ordinary typed reply and group handling, "
                     "early held echo stays refused, malformed response heads stay uncredited, and a "
                     "paid local BAD_SPAN spends the original full group. No mounted negative variant.",
            "mode_order": list(UNIT_MODE_ORDER), "modes": {},
            "bound_direct": UNIT_DIRECT, "bound_direct_stdout_sha256": UNIT_STDOUT_SHA256,
        },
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
    print(f"Modeled guarded frame-pair reader {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
