#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify two protected source beats, stock raw Snappy, and the true upper READ failure."""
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
TARGET = "dxa_v2_rv64_guarded_role_pair_rs_host_burst_snappy_tile"
TOP = "tb_" + TARGET + "_top"
SV_NAME = TOP + ".sv"
CPP_NAME = "tb_" + TARGET + ".cpp"
RUNNER = DV / ("run_" + TARGET + ".py")
SNAPPY_POLICY = DV / "run_dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile.py"
POLICY_PIN = {
    "hw/dv/hbm_de/run_dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile.py": "df3d035f4d70887a5bc56ebffbdb1e020f0aff4bd491bbfca91dedfa6038ad18"
}
ANCESTOR_LEDGER_SHA256 = "b29478c458235d986aae73b231ccd369ef9f0c706970f2a27887c83526e2d07d"
BURST_OWNER = Path("hw/rtl/dxa/v2/VX_dxa_v2_guarded_host_fill_burst_owner.sv")
BURST_FILTER_GENERATOR = Path("hw/scripts/derive_hbm3e_guarded_exchange_burst_write_filter.py")
BURST_TOP_GENERATOR = Path("hw/scripts/derive_hbm3e_axi_banked_guarded_rs_span_u64_fill_burst.py")
BURST_PINS = {
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_host_fill_burst_owner.sv": "4113fc5f768ad6d6099945933ec62253bae115dcad1063214c1e63adeccfcda6",
    "hw/scripts/derive_hbm3e_guarded_exchange_burst_write_filter.py": "58d4c5a7bd17de849f198a57f642beb8408997cc12c0038a2a818a16d70535bb",
    "hw/scripts/derive_hbm3e_axi_banked_guarded_rs_span_u64_fill_burst.py": "bce8dcfffb9502a8e75df5d1efd3742e75978da227080e091fe96b7a480ede9e"
}
FILTER_NAME = "VX_hbm3e_guarded_exchange_burst_write_filter.sv"
FILTER_SHA256 = "c1e2282a37c82aac17e626a4139b63f0b74f918bea49ffa9279adec276d31432"
FILTER_MANIFEST = "burst-filter-manifest.json"
FILTER_MANIFEST_SHA256 = "fc1cb7303c99ba371175863aa88dc1508ce325b18e06f28c7af2735b57ff6f35"
BURST_TOP_NAME = "VX_hbm3e_axi_banked_guarded_rs_span_u64_fill_burst_top.sv"
BURST_TOP_SHA256 = "f4b7291be214cb20f39907d1d0bbf8c50079ad35ac102d08c2fbad3404184454"
BURST_MANIFEST = "burst-top-manifest.json"
BURST_MANIFEST_SHA256 = "2997f9531d56103fc5b87a6ec01b01e66d6668b4f8ccbe74258acaef881c6a84"
PRODUCT_GENERATOR = Path("hw/scripts/derive_dxa_v2_rv64_guarded_role_pair_rs_host_burst_snappy_tile.py")
SV_GENERATOR = DV / "derive_p103_rs_host_burst_snappy_tile_sv.py"
CPP_GENERATOR = DV / "derive_p103_rs_host_burst_snappy_tile_cpp.py"
NEW_PINS = {
    "hw/scripts/derive_dxa_v2_rv64_guarded_role_pair_rs_host_burst_snappy_tile.py": "fbb9f650aaa5713b167f2a7a24816349fd0b38cc285a48e3aba821d1289efd19",
    "hw/dv/hbm_de/derive_p103_rs_host_burst_snappy_tile_sv.py": "30e40b1822aa90a07bdc77f9df72118d5a50d3faac40f25af318940e13052f65",
    "hw/dv/hbm_de/derive_p103_rs_host_burst_snappy_tile_cpp.py": "e0cdcafaa113ff9128995c0d0bb2a3c2066c28ade851800d8f8bf2977f0a2cd4"
}
PRODUCT_NAME = "VX_" + TARGET + ".sv"
BINDER_NAME = "VX_dxa_v2_guarded_host_loan_pair_bind_src128.sv"
PRODUCT_MANIFEST_NAME = "p103-projection.json"
PRODUCT_RECIPE = "stock-pair-rs-host-burst-snappy-v1"
PRODUCT_SHA256 = "13944145ca69b17c7fc62b82c188cc0783379372e544ea96ee79e1b991eca3d1"
BINDER_SHA256 = "df3d3d36f91db519bfd3abcc6e5f5128c7e02b1922f9966df1ff1622e0a1bc07"
PRODUCT_MANIFEST_SHA256 = "37808878345b1d522828443fce4f98445cba66d0186603ab4e6d831f968f310a"
FIXTURE_PINS = {
    "sv": (SV_NAME, "26e66f1f4203bf301ddf709d245a52c66fd7bcbb085175a532af9a4836e24942", "bd5f55d825e80fbea93feae9d1a88a7ba530e3cd63d1ca3995b12bacc4cd51f5"),
    "cpp": (CPP_NAME, "14f9add24d69b8d3e20050df686a8d4101620118f3779883cd6b049abb5a22e0", "424e366bf7fffbf4c3f510a6705c2038819a56000eec4b77f3b3b30cb6be7ad1"),
}
SOURCE_LEDGER_SHA256 = "154b5d2e33662579ff839e0671c0484840bba6a37a168bee954d8566263bc7ea"
OPENED_LEDGER_SHA256 = "420ece2fc206a686cd100e1e409d35832eccff4555969d091e4d93a7fcbdedf1"
ACTUAL_OPENED_COUNT = 190
NORMALIZED_CPP_DEPENDENCIES_SHA256 = {
    "driver": "a776f364bc36d47f66490a1637c39a5da39e95721a67989def0315ffc93d6f23",
    "unity": "140b2b71f7a97107c8a458f7d3b5f370d28000d1a6d3bb1ff4c5ee1db1f14085"
}
CPP_DEPENDENCY_COUNTS = {
    "driver": 7,
    "unity": 99
}
DIRECT_SOURCE = "600c2a8e2dc824651f14662131f1a20487486ad3"
DIRECT_TREE = "bfb0dafbe1fac2c2322dede3a950d91ed42514b1"
DIRECT_BINARY_SHA256 = "517ae81f16dda10d2c38432eddc1741595ffcb54d355c513c9b44000b19f3b79"
DIRECT_VERFILES_SHA256 = "b5621020ec70b7c19a433e1b3e45ee8beeba5f497cc17588b4aa271405cc5fd7"
DIRECT_DEPENDENCIES_SHA256 = {
    "driver": "05cb969b5a674ba969fe629d9de8843e88f8d341af4a177173293698ca117eb4",
    "unity": "f9b7f4baf5beef1373c9c996370fec17e4a95fbbcf7634e540996c31290656a2"
}
DIRECT_ARCHIVE_SHA256 = "869779d0db6d8d9284cdd575b35b2e463da844e79a96d3adcc162708c62e68ba"
DIRECT_FRONTEND_SHA256 = {
    "lint": "6ed5e88734bcab002918b01d309191078cf258fe721f5373cbc43ee350030544",
    "translate": "cca62416a2c3e01edf808e382b4d0d01409b7246249bc775c19fc8564c1f40b7"
}
DIRECT_BUILD_SHA256 = {
    "serial_compile": "15e634dbe66b3bed406303743125aa24f6da60105c809de76cfd7dbe21c6fe08",
    "classes": "a7d207b843469b8e9082e35d0257ad5a6e6d7632b7ad3e2e7798c734f500578a"
}
WARNING_BLOCK_ORDER = (
    "b043b7677a058fa214f07eb7c289ba1e78f837f355922e794c07107817bd1ae0",
    "be9b2c7e440d932172c9ca90fee0f14ee32fe350971a1916582edac13565f711",
    "bb85c660c7f1afc9447384bae6aa1b9773c22c4931a862b1def15f0973c4df26",
    "c9a71c918ec7b35429a9a3bb9ea2c869654f51c41cfbc06d9a9968c3236bcaac",
    "a52a5cfdd871b3d4eab3c6d5ce11c720e5a346af47d16325fa79a9f98dc00b8a",
    "27122034483f40313adea7f65bc2c163e947c2c4158161de84e843b2dcb1eeec",
    "84b226565280fc73d2ecce0a74a0a5bca766dbd7c667f64cef0c5b0210fb7eb7",
    "445f86ef7cfa7a3be6b52a61ae94ac9923074ab50e6ee2c598121c7482a109f1",
    "1ad1391b23053ef60f7abbfd982631f93ac6498a50956a7009ff5d4959173cf1",
    "fd6335192458099429d371a159e92d2fe22c88e1b7fb65c341f5622022e1bd26",
    "f85cba37ad674a1c709330587bd950544aed782233677fe0ed1e2c04bf79ba73",
)
MODE_ORDER = ("mounted", "upper_read_media_error", "wrong_first")
MODE_ARGS = {mode: () if mode == "mounted" else ("--" + mode.replace("_", "-"),) for mode in MODE_ORDER}
MODE_LOG = {mode: "simulate-" + mode.replace("_", "-") for mode in MODE_ORDER}
MODE_PREFIX = {mode: "PASS " + TARGET + "_" + mode for mode in MODE_ORDER}
RESULTS = {
    "mounted": {
        "checks": 71136,
        "cycles": 2066,
        "fill_aw": 1,
        "fill_w": 2,
        "fill_b": 1,
        "fill_lower_wr_hold": 9,
        "fill_upper_wr_hold": 9,
        "fill_b_hold": 8,
        "fill_paid_beats": 2,
        "loans": 1,
        "loan_hold": 14,
        "pre_i_paid": 1,
        "pre_d_paid": 1,
        "pre_dcr_paid": 1,
        "prebind_hold": 10,
        "first_payload_hold": 75,
        "upper_read_hold": 8,
        "scalar_audit_r": 1,
        "peer_r": 1,
        "payload_reads": 10,
        "codec_input": 70,
        "held_upper_prefix0": 32,
        "held_upper_prefix2": 32,
        "result_prefix0": 72,
        "result_prefix2": 72,
        "engine_status": 0,
        "codec_status": 0,
        "decoded_bytes": 72,
        "bank_commits": 18,
        "stock_waits": 2,
        "stock_txbar": 2,
        "stock_wakes": 2,
        "stock_loads": 2,
        "owner_drains": 2,
        "group_retires": 1,
        "release_takes": 1,
        "release_checks": 1,
        "phy_reads": 14,
        "phy_writes": 4,
        "phy_errors": 0,
        "native_returns": 18,
        "guard_admits": 18,
    },
    "upper_read_media_error": {
        "checks": 44770,
        "cycles": 1311,
        "fill_aw": 1,
        "fill_w": 2,
        "fill_b": 1,
        "fill_lower_wr_hold": 9,
        "fill_upper_wr_hold": 9,
        "fill_b_hold": 8,
        "fill_paid_beats": 2,
        "loans": 1,
        "loan_hold": 0,
        "pre_i_paid": 0,
        "pre_d_paid": 0,
        "pre_dcr_paid": 0,
        "prebind_hold": 0,
        "first_payload_hold": 4,
        "upper_read_hold": 8,
        "scalar_audit_r": 0,
        "peer_r": 0,
        "payload_reads": 6,
        "codec_input": 40,
        "held_upper_prefix0": 32,
        "held_upper_prefix2": 32,
        "result_prefix0": 32,
        "result_prefix2": 32,
        "engine_status": 3,
        "codec_status": 0,
        "decoded_bytes": 37,
        "bank_commits": 8,
        "stock_waits": 0,
        "stock_txbar": 0,
        "stock_wakes": 0,
        "stock_loads": 0,
        "owner_drains": 2,
        "group_retires": 0,
        "release_takes": 0,
        "release_checks": 0,
        "phy_reads": 8,
        "phy_writes": 4,
        "phy_errors": 1,
        "native_returns": 12,
        "guard_admits": 12,
    },
    "wrong_first": {
        "checks": 1708,
        "cycles": 64,
        "format_accepts": 1,
        "arms": 0,
        "loans": 0,
        "jobs": 0,
        "cold_early_w": 57,
        "phy_reads": 0,
        "phy_writes": 0,
        "ref0": 1,
        "ref1": 1,
        "ref2": 1,
        "ref3": 1,
    },
}
NATIVE_STDOUT_SHA256 = {
    "mounted": "38a3dca60da42f3edcf8f1fda2fcc9fc97cb1ee25baffa3beea80c6d8628d139",
    "upper_read_media_error": "d0302a8e7d545b30df70b34e8746bf42795ade84d85cd7a4ad9545a58df9bad3",
    "wrong_first": "f4586f03f876546f6156d42b5b9b91600656d65ae020400a24d9ebc8f7d4cb29"
}
STEP_PLAN = (
    "git-root-before", "git-head-before", "git-status-before", "verilator-version",
    "configure-stock-config", "configure-stock-types", "check-stock-core-generator",
    "derive-stock-core", "derive-stock-fixture",
    "derive-p91-product", "derive-p92-product", "derive-p92-product-manifest",
    "derive-p93-product", "derive-p93-product-manifest",
    "derive-p94-product-top", "derive-p94-product-engine", "derive-p94-product-manifest",
    "derive-p95-product", "derive-p95-product-manifest", "derive-p96-product", "derive-p96-product-manifest",
    *(f"derive-p{phase}-{kind}" for phase in range(90, 97) for kind in ("sv", "cpp")),
    "derive-p101-product", "derive-p101-product-manifest", "derive-p101-sv", "derive-p101-cpp",
    "derive-p102-filter", "derive-p102-filter-manifest", "derive-p102-product", "derive-p102-product-manifest",
    "derive-p103-product-top", "derive-p103-product-loan-bind", "derive-p103-product-manifest",
    "derive-p103-sv", "derive-p103-cpp",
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
    r = row
    if mode == "wrong_first":
        require(r["format_accepts"] == 1 and 16 <= r["cold_early_w"] < r["cycles"]
                and r["arms"] == r["loans"] == r["jobs"] == r["phy_reads"] == r["phy_writes"] == 0
                and all(r[f"ref{i}"] == 1 for i in range(4)),
                "wrong_first_mount_or_refresh_drift", mode)
        return
    require(r["fill_aw"] == r["fill_b"] == r["loans"] == 1
            and r["fill_w"] == r["fill_paid_beats"] == r["owner_drains"] == 2
            and r["held_upper_prefix0"] == r["held_upper_prefix2"] == 32
            and r["codec_status"] == 0 and r["phy_writes"] == 4
            and r["native_returns"] == r["guard_admits"] == r["phy_reads"] + r["phy_writes"]
            and 8*r["bank_commits"] == r["result_prefix0"] + r["result_prefix2"]
            and all(8 <= r[k] < r["cycles"] for k in
                    ("fill_lower_wr_hold", "fill_upper_wr_hold", "fill_b_hold", "upper_read_hold")),
            "burst_upload_credit_or_true_stock_prefix_drift", mode)
    if mode == "mounted":
        require(r["engine_status"] == r["phy_errors"] == 0
                and r["result_prefix0"] == r["result_prefix2"] == r["decoded_bytes"] == 72
                and r["codec_input"] == 70 and r["payload_reads"] == 10 and r["phy_reads"] == 14
                and r["stock_waits"] == r["stock_txbar"] == r["stock_wakes"] == r["stock_loads"] == 2
                and r["group_retires"] == r["release_takes"] == r["release_checks"] == 1
                and r["pre_i_paid"] == r["pre_d_paid"] == r["pre_dcr_paid"] == r["scalar_audit_r"] == r["peer_r"] == 1
                and all(8 <= r[k] < r["cycles"] for k in ("loan_hold", "prebind_hold", "first_payload_hold")),
                "successful_cross_beat_snappy_or_stock_release_drift", mode)
    else:
        require(r["engine_status"] == 3 and r["phy_errors"] == 1 and r["phy_reads"] == 8
                and r["result_prefix0"] == r["held_upper_prefix0"] and r["result_prefix2"] == r["held_upper_prefix2"]
                and r["codec_input"] == 40 and r["decoded_bytes"] == 37 and r["payload_reads"] == 6
                and r["decoded_bytes"] > r["result_prefix0"] and r["first_payload_hold"] > 0
                and all(r[k] == 0 for k in ("stock_waits", "stock_txbar", "stock_wakes", "stock_loads",
                                          "group_retires", "release_takes", "release_checks", "scalar_audit_r",
                                          "peer_r", "loan_hold", "pre_i_paid", "pre_d_paid", "pre_dcr_paid",
                                          "prebind_hold")),
                "upper_read_media_error_was_not_the_true_fenced_prefix", mode)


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
        require(len(STEP_PLAN) == len(set(STEP_PLAN)) == 57, "ambiguous_step_plan", "expected unique step names")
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

def source_inventory(snappy, host, stock, rs):
    old, prior_paths, predecessor = snappy["source_inventory"](host, stock, rs)
    require(len(old) == 225 and len(predecessor) == len(prior_paths) == 226
            and ledger(old) == snappy["SOURCE_LEDGER_SHA256"]
            and set(predecessor) - set(old) == {SNAPPY_POLICY.as_posix()}
            and predecessor[SNAPPY_POLICY.as_posix()] == POLICY_PIN[SNAPPY_POLICY.as_posix()],
            "p101_source_scope_drift", "exact prior stock Snappy product and fixture chain")
    require(predecessor.keys().isdisjoint(BURST_PINS)
            and set(BURST_PINS) == {k.as_posix() for k in (BURST_OWNER, BURST_FILTER_GENERATOR, BURST_TOP_GENERATOR)},
            "burst_ancestor_role_drift", "only P102 production dependencies, not its unrelated driver")
    ancestors = predecessor | BURST_PINS
    require(len(ancestors) == 229 and ledger(ancestors) == ANCESTOR_LEDGER_SHA256
            and ancestors.keys().isdisjoint(NEW_PINS)
            and set(NEW_PINS) == {p.as_posix() for p in (PRODUCT_GENERATOR, SV_GENERATOR, CPP_GENERATOR)},
            "changed_stock_burst_source_scope", "exact predecessor and P103 derivation roles required")
    pins = ancestors | NEW_PINS
    require(len(pins) == 232 and ledger(pins) == SOURCE_LEDGER_SHA256 and RUNNER.as_posix() not in pins,
            "source_ledger_drift", "P103 exact tracked dependency bytes")
    paths = {role: canonical(ROOT / role) for role in (*pins, RUNNER.as_posix())}
    observed = stable_paths(paths)
    require(len(observed) == 233 and {role: observed[role] for role in pins} == pins,
            "source_bytes_changed", "P103 source closure")
    return pins, paths, observed


def one_source_product(project, label, generator, source, source_stamp, role, outputs, recipe):
    """P102 burst projectors return one exact source/output pair, not a source-map manifest."""
    name, stamp, manifest_name, manifest_stamp = outputs
    require(digest(canonical(source)) == source_stamp, "burst_projection_input_drift", label)
    argv = (project.python, "-B", ROOT / generator, "--source", source)
    rtl = project.probe.step(label, argv, exact_stdout=stamp)
    manifest = project.probe.step(label + "-manifest", (*argv, "--manifest"), exact_stdout=manifest_stamp)
    expect = {"format_version": 1, "inverse_verified": True, "recipe": recipe,
              "source": {"filename": source.name, "sha256": source_stamp},
              "output": {"filename": name, "sha256": stamp}}
    require(json.loads(manifest) == expect, "burst_pair_inverse_drift", label)
    directory = project.out / role
    directory.mkdir()
    for filename, content in ((name, rtl), (manifest_name, manifest)):
        with (directory / filename).open("xb") as fh:
            fh.write(content.encode("utf-8"))
    return project.remember(directory, {name: stamp, manifest_name: manifest_stamp})[name]


def prepare(project, pins, snappy, host, stock, rs):
    configure, headers, core, span, engine, p101_product, p101_board, p101_cpp = snappy["prepare"](
        project, pins, host, stock, rs,
    )
    # The prior P96 production factory really emitted this ancestor P95 variant.
    p95_product = project.out / "p95-prod" / rs["PRODUCT_NAME"]
    p102_filter = one_source_product(
        project, "derive-p102-filter", BURST_FILTER_GENERATOR, ROOT / rs["WRITE_FILTER"],
        pins[rs["WRITE_FILTER"].as_posix()], "p102-filter",
        (FILTER_NAME, FILTER_SHA256, FILTER_MANIFEST, FILTER_MANIFEST_SHA256),
        "guarded-exchange-burst-write-filter-v1",
    )
    p102_product = one_source_product(
        project, "derive-p102-product", BURST_TOP_GENERATOR, p95_product, rs["PRODUCT_SHA256"], "p102-prod",
        (BURST_TOP_NAME, BURST_TOP_SHA256, BURST_MANIFEST, BURST_MANIFEST_SHA256),
        "guarded-axi-rs-span-u64-host-burst-v1",
    )
    inputs = (
        ("--stock", p101_product, snappy["PRODUCT_SHA256"]),
        ("--burst", p102_product, BURST_TOP_SHA256),
        ("--loan-bind", ROOT / host["ADAPTER"], pins[host["ADAPTER"].as_posix()]),
        ("--burst-owner", ROOT / BURST_OWNER, pins[BURST_OWNER.as_posix()]),
        ("--burst-filter", p102_filter, FILTER_SHA256),
    )
    products = project.producer(
        "derive-p103-product", PRODUCT_GENERATOR, inputs, "p103-prod",
        (("top", PRODUCT_NAME, PRODUCT_SHA256), ("loan-bind", BINDER_NAME, BINDER_SHA256)),
        PRODUCT_MANIFEST_NAME, PRODUCT_MANIFEST_SHA256, PRODUCT_RECIPE,
    )
    board = project.fixture("derive-p103-sv", SV_GENERATOR, (p101_board,), "p103-board", FIXTURE_PINS["sv"])
    cpp = project.fixture("derive-p103-cpp", CPP_GENERATOR, (p101_cpp,), "p103-cpp", FIXTURE_PINS["cpp"])
    return configure, headers, core, span, engine, p102_filter, products[BINDER_NAME], products[PRODUCT_NAME], board, cpp


def stock_diagnostics(stock, core, expected_core_sha256):
    # The retained P66 warning policy checks each source byte fingerprint
    # and exact warning header. Only normalize placement-dependent details
    # in the additional full-block measurement.
    core_path = str(canonical(core))
    require(digest(core) == expected_core_sha256, "unexpected_warning_veneer", core.name)

    def normalize(raw):
        records = stock["check_stock_diagnostics"](raw)
        prefix, separator, _ = raw.partition("- V e r i l a t i o n")
        require(bool(separator), "missing_frontend_footer", TOP)
        prefix = prefix.replace(str(ROOT) + "/", "repository/").replace(core_path, "generated-veneer/" + core.name)
        prefix = prefix.replace(f"In instance '{TOP}.", "In instance 'root-board.")
        blocks = re.split(r"(?m)(?=^%Warning-)", prefix)
        normalized = tuple(
            sha(("\n".join(line.strip() for line in block.strip().splitlines()) + "\n").encode())
            for block in blocks if block.strip()
        )
        require(len(records) == 11 and normalized == WARNING_BLOCK_ORDER,
                "changed_full_stock_diagnostic", "only the 11 measured stock blocks are allowed")
        return records

    return normalize


def inherited_diagnostic_controls(stock, check, text):
    frozen = stock["reject_stock_controls"](check, text)
    full = parse_controls(check, {
        "changed_continuation_source": text.replace(
            "In file included from 'VX_backend_slice.sv'", "In file included from 'foreign_slice.sv'", 1),
        "changed_stock_instance": text.replace(f"In instance '{TOP}.u_dut", f"In instance '{TOP}.other", 1),
        "changed_macro_body": text.replace("ram[waddr]", "ram[otheraddr]", 1),
    })
    return [*frozen, *full]

def command_inputs(host, stock, rs, config, core, span, engine, filtered, binder, product, board, cpp):
    bases = (role for role in stock["PARTS"] if role.name not in host['STOCK_LEGACY_HBM'])
    # Two old private P66 controller modules belong to source provenance,
    # but this mounted domain uses the actual striped RS controller instead.
    memory = (*rs["RTL_PREFIX"], rs["MOUNTED_U64"], rs["WRITE_FILTER"], rs["HOST_FILL_LEASE"])
    repository = tuple(dict.fromkeys((*bases, *memory)))
    replaced = {rs["WRITE_FILTER"]: filtered, rs["HOST_FILL_LEASE"]: ROOT / BURST_OWNER}
    require(replaced.keys() <= set(repository) and host["ADAPTER"] not in repository,
            "wrong_burst_replacement_roles", "prior exact filter/owner positions and separate adapter")
    hdl = (*(replaced.get(role, ROOT / role) for role in repository), core, span, engine, binder, product, board)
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
    require(len(generated_paths) == len(compiled_generated) == 9 and not (generated_paths.keys() & tools.keys()),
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
            role = "p103-cpp/" + cpp.name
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
        require(rows == ["p103-cpp/" + cpp.name, "obj/V" + TOP + ".h", *rs["DRIVER_HEADERS"]],
                "wrong_fixture_compiler_inputs", key)
    require(len(rows) == CPP_DEPENDENCY_COUNTS[key]
            and sha("\n".join(rows).encode() + b"\n") == NORMALIZED_CPP_DEPENDENCIES_SHA256[key],
            "compiled_dependencies_drift", key)
    return rows

def frontend_controls(check, text, host, rs):
    lines = text.splitlines(keepends=True)
    cmd = next(l for l in lines if l.startswith("C "))
    opened = next(l for l in lines if l.startswith("S "))
    row = shlex.split(opened)
    first, second = "VX_gpu_pkg.sv", "VX_dxa_pkg.sv"
    cases = {
        "wrong_top_module": cmd.replace(TOP, TOP + "_unbound", 1),
        "wrong_authorized_driver": cmd.replace(CPP_NAME, "other.cpp", 1),
        "wrong_generated_board": cmd.replace(SV_NAME, "other_board.sv", 1),
        "old_narrow_loan_adapter": cmd.replace(BINDER_NAME, host["ADAPTER"].name, 1),
        "old_one_beat_guard_filter": cmd.replace(FILTER_NAME, rs["WRITE_FILTER"].name, 1),
        "old_one_beat_fill_owner": cmd.replace(BURST_OWNER.name, rs["HOST_FILL_LEASE"].name, 1),
        "wrong_guarded_product": cmd.replace(PRODUCT_NAME, "other_product.sv", 1),
        "old_cpp_standard": cmd.replace("-std=c++17", "-std=c++20", 1),
        "suppressed_old_warnings": cmd.replace(" -Wall ", " -Wall -Wno-UNUSEDPARAM ", 1),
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
                     OPENED_LEDGER_SHA256, ANCESTOR_LEDGER_SHA256, PRODUCT_SHA256, BINDER_SHA256, PRODUCT_MANIFEST_SHA256,
                     FILTER_SHA256, FILTER_MANIFEST_SHA256, BURST_TOP_SHA256, BURST_MANIFEST_SHA256,
                     *POLICY_PIN.values(), *BURST_PINS.values(), *NEW_PINS.values(), *WARNING_BLOCK_ORDER,
                     *DIRECT_BUILD_SHA256.values(),
                     *(x for y in FIXTURE_PINS.values() for x in y[1:]), *DIRECT_DEPENDENCIES_SHA256.values(),
                     *NORMALIZED_CPP_DEPENDENCIES_SHA256.values(), *NATIVE_STDOUT_SHA256.values(),
                     *DIRECT_FRONTEND_SHA256.values())
    require(GIT_RE.fullmatch(DIRECT_SOURCE or "") and GIT_RE.fullmatch(DIRECT_TREE or "")
            and all(SHA256_RE.fullmatch(stamp or "") for stamp in direct_hashes)
            and tuple(RESULTS) == tuple(NATIVE_STDOUT_SHA256) == MODE_ORDER
            and set(CPP_DEPENDENCY_COUNTS) == set(DIRECT_DEPENDENCIES_SHA256) == set(NORMALIZED_CPP_DEPENDENCIES_SHA256)
            == {"driver", "unity"} and isinstance(ACTUAL_OPENED_COUNT, int)
            and set(DIRECT_FRONTEND_SHA256) == {"lint", "translate"}
            and set(DIRECT_BUILD_SHA256) == {"serial_compile", "classes"},
            "unsealed_native_baseline", "expected exact measured source, model and independent mode evidence")
    snappy = pinned_policy(ROOT / SNAPPY_POLICY, POLICY_PIN[SNAPPY_POLICY.as_posix()])
    p96_path = snappy["HOST_POLICY"]
    host = pinned_policy(ROOT / p96_path, snappy["HOST_POLICY_PIN"][p96_path.as_posix()])
    lineage = host["ANCESTORS"]
    stock_policy, rs_policy = host["STOCK_POLICY"], host["RS_POLICY"]
    stock = pinned_policy(ROOT / stock_policy, lineage[stock_policy.as_posix()])
    rs = pinned_policy(ROOT / rs_policy, lineage[rs_policy.as_posix()])
    pins, source_paths, sources = source_inventory(snappy, host, stock, rs)
    (verilator, make, cxx, git, python), tool_paths, tool_hashes = rs["configure_tools"](args)
    require(len(tool_hashes) == 17 and tool_paths.keys() == tool_hashes.keys(), "tool_scope_drift", TOP)
    receipt.update(
        source_sha256=sources, source_ledger_sha256=SOURCE_LEDGER_SHA256, tool_sha256=tool_hashes,
        ancestor_policy_sha256=lineage | snappy["HOST_POLICY_PIN"] | POLICY_PIN,
        ancestor_ledger_sha256=ANCESTOR_LEDGER_SHA256, burst_predecessor_sha256=BURST_PINS,
        frozen_stock_dependency_sha256=stock["FROZEN_SHA256"], frozen_stock_candidate_hdl_sha256=stock["RTL_SHA256"],
        frozen_rs_dependency_sha256=rs["SOURCE_LEDGER_SHA256"],
        inherited_warning_baseline={"count": len(stock["STOCK_RECORDS"]), "records": stock["STOCK_RECORDS"],
                                    "steps": ["lint", "translate"], "nonfatal_transport": True,
                                    "full_normalized_block_sha256": WARNING_BLOCK_ORDER},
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
    project = host["Project"](probe, python)
    configure, headers, core, span, engine, filtered, binder, product, board, cpp = prepare(
        project, pins, snappy, host, stock, rs,
    )
    generated = project.generated_ledger()
    require(len(project.generated) == 31 and len(generated) == 46,
            "generated_role_drift", "unexpected production, fixture or stock configuration outputs")
    receipt["generated_source_sha256"] = generated
    receipt["generated_fixture_sha256"] = {role: generated[role] for role in
                                           ("p103-board/" + SV_NAME, "p103-cpp/" + CPP_NAME)}
    receipt["configured_header_sha256"] = stock["CONFIGURED_HEADER_SHA256"]
    (lint, translate), hdl, includes = command_inputs(
        host, stock, rs, configure, core, span, engine, filtered, binder, product, board, cpp,
    )
    check_stock = stock_diagnostics(stock, core, stock["DERIVED_SHA"])
    result_lint = probe.step("lint", (verilator, *lint), timeout=90, stock_policy=check_stock)
    result_translate = probe.step("translate", (verilator, *translate), timeout=100, stock_policy=check_stock)
    receipt["rejected_warning_controls"] = {
        role: inherited_diagnostic_controls(stock, check_stock, text)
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
    compiled_generated = {p.relative_to(out).as_posix(): p for p in (*headers.values(), core, span, engine, filtered, binder, product, board)}
    bind = lambda text: model_ledger(text, translate, pins, compiled_generated, generated, tool_paths, rs)
    manifest_text = model_paths["manifest"].read_bytes().decode("utf-8", errors="strict")
    loaded, loaded_hashes = bind(manifest_text)
    roleof = lambda path: path.relative_to(ROOT if path.is_relative_to(ROOT) else out).as_posix()
    receipt.update(
        verilator_input_sha256=loaded_hashes, opened_input_ledger_sha256=OPENED_LEDGER_SHA256,
        rejected_manifest_controls=frontend_controls(bind, manifest_text, host, rs),
        verilator_command_binding={"hdl_top": TOP, "cpp": roleof(cpp), "cpp_sha256": digest(cpp),
                                   "cpp_standard": "c++17", "ordered_hdl": [roleof(path) for path in hdl],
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
        "scope": "Three separately reset models of the optional protected 128-byte AXI loan "
                 "feeding the real stock raw Snappy pair. Success observes separate physical WRITE "
                 "credits for both uploaded beats and the held original B, then a held real first "
                 "upper READ after a paid lower prefix. Hardware decodes all 70 input bytes to 72 "
                 "bytes, each stock role performs its real WAIT/TXBAR, wake and tagged LMEM load "
                 "(including the upper-derived 0x1a0 word), and both drain before group retirement "
                 "and checked release. The distinct true upper READ media error preserves the paid "
                 "source and only the exact 32 already committed bytes per role, despite 37 decoded "
                 "bytes. It reports original GMEM error, not decoder success, and both roles drain "
                 "without waits, wakes, data loads, group retirement or release. Wrong-first emits "
                 "REF on all lanes but no host, stock or data activity. No default change, combined "
                 "cache/coherence, physical HBM or general failure recovery claim.",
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
    print(f"Mounted guarded RS1 burst Snappy stock tile {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
