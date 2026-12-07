#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Source-bound generic mapping of the P42 AXI drain and P43 window-pair control.

Elaborates two exact profiles of each production top. P42 includes its real
AXI core/adapter and native window port; P43 is standalone configuration
control with the two P42 config buses external. No controller, PHY, physical
technology, timing, formal proof or composed system map is substituted.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time


RUNNER = Path(__file__).resolve()
ROOT = RUNNER.parents[3]
RTL = "hw/rtl/hbm3e"
DRAIN = "VX_hbm3e_axi_guarded_window_drain"
PAIR = "VX_hbm3e_axi_window_pair_cfg"
AXI = "VX_hbm3e_axi"
GUARDED = "VX_hbm3e_axi_guarded"
WINDOW = "VX_hbm3e_guarded_window_port"
SOURCE_SHA256 = {
    f"{RTL}/{AXI}.sv": "32719b8d9a1e4f7a5ca25e8d544a04fb395edd0c716580b971da5f2a89480626",
    f"{RTL}/{GUARDED}.sv": "d27524b37f042db21f6200e520277b6cd9f140629866c682c0c39aefdfedfab2",
    f"{RTL}/{WINDOW}.sv": "0deb6f377782f161d9fe3cc1bb9122cfcb0abe9945cb4c6f55196abb29569ee9",
    f"{RTL}/{DRAIN}.sv": "48b35dd56cb67ee4fc81f8db5017df39dfda904fddc3d945cbb6067cccccb96d",
    f"{RTL}/{PAIR}.sv": "df14f100eba64702085c4214f61e9550001dea20e0954538fa223e3110214d8d",
}
TOOL_SHA256 = {
    "bin/yosys": "7c3e3396b38c129dd7485be5a0a0f0da8e495a94c8fd486059e3bea043a588d6",
    "libexec/yosys": "f530db107f363749925193a5f3964edc4de3a257a3b2465ff533ca977ad01d85",
    "bin/yosys-abc": "9a47b87ed0f705246d61b289669c5540a42f31203da2c7971e35baed9fdfb4cf",
    "libexec/yosys-abc": "6438c9642b5d1e4423f8a8e933518cc9937292e12e4f32654c0370d8cf3b5ea7",
    "lib/ld-linux-x86-64.so.2": "c5e80a563850d6ab5c2f2482e4202d9c1b71fbf44854b8c399e63527202c64e1",
    "share/yosys/plugins/slang.so": "7a12fdbdd08e0f515e1271d515ab5d08244959d22a9045bc9c59584f76f91f3d",
    "share/yosys/techmap.v": "9cae09999a99182452bd7a2b384bdf7508e0e8a745df7044a95dd0174665d847",
}
YOSYS_VERSION = "Yosys 0.71+211 (git sha1 bc7e35f27, Release, Clang /usr/bin/clang++ 21.1.8)"
ABC_VERSION = "UC Berkeley, ABC 1.01 (compiled Dec  6 2026 08:06:22)"
SAFE_TOKEN = re.compile(r"[A-Za-z0-9_./+\-]+")
DIAGNOSTIC = re.compile(r"(?im)\b(?:warnings?|errors?|fatal(?: error)?)\s*:")
LOCATION = re.compile(r"([^:|]+):(\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?)?)")
# Use a combinational script; default scorr/dretime is not acceptable here.
ABC_SCRIPT = b"strash;\n&get -n;\n&dch -f;\n&nf;\n&put;\n"
SEQ = re.compile(r"\$_(?:DFF_[PN]|DFFE_[PN]{2}|SDFF_[PN]{2}[01]|SDFF(?:E|CE)_[PN]{2}[01][PN])_")
COMB = frozenset({
    "$_BUF_", "$_NOT_", "$_AND_", "$_OR_", "$_XOR_", "$_XNOR_",
    "$_NAND_", "$_NOR_", "$_ANDNOT_", "$_ORNOT_", "$_MUX_", "$_NMUX_",
    "$_AOI3_", "$_OAI3_", "$_AOI4_", "$_OAI4_", "$_MAJ_",
    "$_MUX4_", "$_MUX8_", "$_MUX16_",
})
MIN_START_FREE = (10 * 1024 + 256) * 1024**2
MIN_RUNNING_FREE = (10 * 1024 + 128) * 1024**2
MAX_RECEIPT_BYTES = 128 * 1024**2
MAX_TIMEOUT = 180
CONFIG_LOGICAL_ROLES = "exact staged project RTL and the pinned suite techmap; src locations retained"


@dataclass(frozen=True)
class Case:
    label: str
    top: str
    addr: int
    cfg: int
    axi_addr: int = 48
    axi_id: int = 8
    guard_tag: int = 8
    narrow: bool = False

    def params(self) -> dict[str, int]:
        common = {"GUARD_ADDR_BITS": self.addr, "CFG_TAG_BITS": self.cfg}
        if self.top == DRAIN:
            common |= {"AXI_ADDR_BITS": self.axi_addr, "AXI_ID_BITS": self.axi_id,
                       "GUARD_TAG_BITS": self.guard_tag}
        return common

    def sources(self) -> tuple[str, ...]:
        modules = (AXI, GUARDED, WINDOW, DRAIN) if self.top == DRAIN else (PAIR,)
        return tuple(f"{RTL}/{module}.sv" for module in modules)


CASES = (
    Case("drain-default", DRAIN, 25, 8),
    Case("drain-narrow", DRAIN, 6, 3, 32, 4, 7, True),
    Case("pair-default", PAIR, 25, 8),
    Case("pair-narrow", PAIR, 6, 3, narrow=True),
)
Ports = dict[str, tuple[str, int]]


class GateError(Exception):
    """Missing, conflicting or out-of-scope mapping support."""


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise GateError(reason)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def fingerprints(files: dict[str, Path]) -> dict[str, str]:
    return {role: sha256(path) for role, path in files.items()}


def write_bytes(path: Path, data: bytes) -> None:
    with path.open("xb") as file:
        file.write(data)


def prepare_output(requested: Path) -> Path:
    require(not requested.is_symlink(), "output directory is a symlink")
    out = requested.resolve()
    require(not out.is_relative_to(ROOT), "output must be outside the checkout")
    require(bool(SAFE_TOKEN.fullmatch(str(out))), "output path has unsafe flow characters")
    if out.exists():
        require(out.is_dir() and not any(out.iterdir()), "output must be a fresh empty directory")
    else:
        out.mkdir(parents=True, exist_ok=False)
    require(shutil.disk_usage(out).free >= MIN_START_FREE, "not enough free space to start")
    return out


def tool_bundle(args: argparse.Namespace) -> tuple[Path, dict[str, Path]]:
    yosys = args.yosys.resolve(strict=True)
    suite = yosys.parent.parent
    require(yosys == suite / "bin/yosys", "expected pinned suite bin/yosys")
    require(args.abc.resolve(strict=True) == suite / "bin/yosys-abc", "ABC is not from the same suite")
    require(args.slang_plugin.resolve(strict=True) == suite / "share/yosys/plugins/slang.so",
            "Slang is not from the same suite")
    require(bool(SAFE_TOKEN.fullmatch(str(suite))), "suite path has unsafe flow characters")
    paths = {key: suite / key for key in TOOL_SHA256}
    require(all(p.is_file() and p.resolve(strict=True) == p for p in paths.values()),
            "a pinned dependency is missing or not a direct file")
    programs = ("bin/yosys", "bin/yosys-abc", "libexec/yosys", "libexec/yosys-abc", "lib/ld-linux-x86-64.so.2")
    require(all(os.access(paths[key], os.X_OK) for key in programs), "non-executable pinned tool input")
    require(fingerprints(paths) == TOOL_SHA256, "pinned suite dependency hash mismatch")
    return suite, paths


def check_budget(out: Path) -> None:
    require(shutil.disk_usage(out).free >= MIN_RUNNING_FREE, "synthesis free-space floor reached")
    size = 0
    for folder, _, files in os.walk(out):
        for filename in files:
            path = Path(folder) / filename
            try:
                size += path.lstat().st_size
            except FileNotFoundError:
                continue  # A tool may remove its own temporary file.
            require(size <= MAX_RECEIPT_BYTES, "synthesis evidence size limit reached")


def run_tool(
    argv: list[str], cwd: Path, filename: str, timeout: int, env: dict[str, str], out: Path
) -> tuple[str, float]:
    start = time.monotonic()
    target = cwd / filename
    with target.open("xb") as output:
        with subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                              stdout=output, stderr=subprocess.STDOUT, start_new_session=True) as p:
            try:
                while p.poll() is None:
                    require(time.monotonic() - start < timeout, f"{filename}: exceeded {timeout}s")
                    check_budget(out)
                    try:
                        p.wait(timeout=0.2)
                    except subprocess.TimeoutExpired:
                        pass
            except BaseException:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                p.wait()
                raise
    require(p.returncode == 0, f"{filename}: tool exited {p.returncode}")
    check_budget(out)
    log = target.read_text(encoding="utf-8", errors="strict")
    require(not DIAGNOSTIC.search(log), f"{filename}: unexpected diagnostic")
    return log, round(time.monotonic() - start, 3)


def ports(inputs: dict[str, int], outputs: dict[str, int]) -> Ports:
    require(not inputs.keys() & outputs.keys(), "internal port specification repeated a name")
    return {k: ("input", w) for k, w in inputs.items()} | {k: ("output", w) for k, w in outputs.items()}


def axis(case: Case) -> Ports:
    request = {"s_wvalid": 1, "s_wdata": 512, "s_wstrb": 64, "s_wlast": 1, "s_bready": 1, "s_rready": 1}
    response = {"s_wready": 1, "s_bvalid": 1, "s_bid": case.axi_id, "s_bresp": 2,
                "s_rvalid": 1, "s_rid": case.axi_id, "s_rdata": 512, "s_rlast": 1, "s_rresp": 2}
    for direction in ("aw", "ar"):
        prefix = f"s_{direction}"
        request |= {prefix + key: width for key, width in (
            ("valid", 1), ("addr", case.axi_addr), ("id", case.axi_id), ("len", 8), ("size", 3),
            ("burst", 2), ("lock", 1),
        )}
        response[prefix + "ready"] = 1
    return ports(request, response)


def config(case: Case) -> Ports:
    window = case.addr + 7
    return ports({"cfg_valid": 1, "cfg_enable": 1, "cfg_allow_read": 1, "cfg_allow_write": 1,
                  "cfg_window_base": window, "cfg_window_end": window, "cfg_tag": case.cfg, "cfg_rsp_ready": 1},
                 {"cfg_ready": 1, "cfg_rsp_valid": 1, "cfg_rsp_tag": case.cfg, "cfg_rsp_status": 2})


def guard(case: Case, *, corrected: bool) -> Ports:
    inputs = {"guard_req_ready": 1, "guard_rsp_valid": 1, "guard_rsp_op": 2, "guard_rsp_tag": case.guard_tag,
              "guard_rsp_data": 512, "guard_rsp_error": 1}
    if corrected:
        inputs["guard_rsp_corrected"] = 1
    return ports(inputs, {"guard_req_valid": 1, "guard_req_op": 2, "guard_req_beat": case.addr,
                          "guard_req_tag": case.guard_tag, "guard_req_data": 512, "guard_req_strobe": 64,
                          "guard_rsp_ready": 1})


def native(case: Case) -> Ports:
    return ports({"native_req_ready": 1, "native_rsp_valid": 1, "native_rsp_write": 1,
                  "native_rsp_tag": case.guard_tag, "native_rsp_rdata": 512, "native_rsp_error": 1},
                 {"native_req_valid": 1, "native_req_write": 1, "native_req_addr": case.addr,
                  "native_req_tag": case.guard_tag, "native_req_wdata": 512, "native_rsp_ready": 1,
                  "native_protocol_fault": 1})


def port_spec(role: str, case: Case) -> Ports:
    common = ports({"clk": 1, "reset": 1}, {})
    if role == AXI:
        return common | axis(case) | native(case)
    if role == GUARDED:
        return common | axis(case) | guard(case, corrected=False) | ports({}, {"axi_protocol_fault": 1})
    if role == WINDOW:
        peer = {name.replace("guard_", "client_", 1): ("output" if direction == "input" else "input", width)
                for name, (direction, width) in guard(case, corrected=True).items()}
        return common | config(case) | guard(case, corrected=True) | peer | ports({}, {
            "client_rsp_status": 3, "protocol_fault": 1,
        })
    if role == DRAIN:
        return common | axis(case) | config(case) | guard(case, corrected=True) | ports({}, {
            "window_open": 1, "cfg_busy": 1, "axi_write_pending": 1, "axi_read_pending": 1,
            "axi_protocol_fault": 1, "window_protocol_fault": 1, "drain_protocol_fault": 1,
            "window_result_valid": 1, "window_result_op": 2, "window_result_tag": case.guard_tag,
            "window_result_status": 3, "window_result_corrected": 1,
        })
    require(role == PAIR, "unknown top interface role")
    cfg = config(case)
    child = {"port_" + k: ("output" if direction == "input" else "input", 2 * width)
             for k, (direction, width) in cfg.items()}
    host = cfg | ports({"cfg_target": 1}, {"cfg_rsp_target": 1, "cfg_rsp_status": 3})
    return common | host | child | ports({}, {
        "cfg_busy": 1, "grant_active": 2, "grant_read": 2, "grant_write": 2,
        "grant_window_base": 2 * (case.addr + 7), "grant_window_end": 2 * (case.addr + 7),
        "protocol_fault": 1,
    })


def asserted_attribute(value: object) -> bool:
    return any(ch != "0" for ch in str(value))


def normalize_design(raw: dict, work: Path, origins: dict[Path, str]) -> dict:
    """Canonical JSON retains every cell, bit ID, attribute and source coordinate."""
    cache: dict[str, str] = {}

    def source_value(value: str) -> str:
        pieces = []
        for location in value.split("|"):
            match = LOCATION.fullmatch(location)
            if match is None:
                raise GateError(f"unsupported source location: {location}")
            path, coord = match.groups()
            if path not in cache:
                resolved = (work / path).resolve()
                require(resolved in origins, f"unexpected elaboration source role: {path}")
                cache[path] = origins[resolved]
            pieces.append(f"{cache[path]}:{coord}")
        return "|".join(pieces)

    def visit(value: object) -> object:
        if isinstance(value, dict):
            return {key: source_value(child) if key == "src" else visit(child) for key, child in value.items()}
        if isinstance(value, list):
            return [visit(child) for child in value]
        return value

    normalized = visit(raw)
    if not isinstance(normalized, dict):
        raise GateError("netlist JSON root is not an object")
    return normalized


def check_ports(design: dict, expected: Ports, role: str) -> None:
    got = {name: (value["direction"], len(value["bits"])) for name, value in design["ports"].items()}
    require(got == expected, f"{role}: wrong mapped/elaborated interface")
    require(all(all(isinstance(bit, int) or bit in ("0", "1") for bit in p["bits"])
                for p in design["ports"].values()), f"{role}: undefined physical port bit")


def verify_instance(cell: dict, child: dict, name: str) -> dict:
    ports = child["ports"]
    require(cell["port_directions"] == {pin: value["direction"] for pin, value in ports.items()},
            f"{name}: instance port directions disagree with actual child")
    require({pin: len(bits) for pin, bits in cell["connections"].items()}
            == {pin: len(value["bits"]) for pin, value in ports.items()},
            f"{name}: missing or incorrectly sized instance connection")
    return cell["connections"]


def verify_wiring(modules: dict, names: dict[str, str], case: Case) -> dict:
    if case.top == PAIR:
        return {"topology": "standalone control; both P42 config buses external"}
    top = modules[DRAIN]
    guard_axi = modules[names[GUARDED]]
    native_axi = modules[names[AXI]]
    window = modules[names[WINDOW]]
    a = verify_instance(top["cells"]["u_axi"], guard_axi, "u_axi")
    w = verify_instance(top["cells"]["u_window"], window, "u_window")
    b = verify_instance(guard_axi["cells"]["u_bridge"], native_axi, "u_axi.u_bridge")
    gated = {f"s_{ch}{side}" for ch in ("aw", "ar", "w") for side in ("valid", "ready")}
    for pin in axis(case):
        outer_bits = top["ports"][pin]["bits"]
        if pin in gated:
            require(a[pin] == top["netnames"]["axi_" + pin[2:]]["bits"] and a[pin] != outer_bits,
                    f"{pin}: internal handshake is not distinct from the public gate")
        else:
            require(a[pin] == outer_bits, f"{pin}: AXI payload or response is not direct")
        if pin != "s_wstrb":   # Unchanged AXI adapter uses its own nonzero mask marker.
            require(b[pin] == guard_axi["ports"][pin]["bits"], f"{pin}: legacy AXI inner binding changed")
    for pin in guard(case, corrected=False):
        require(a[pin] == w[pin.replace("guard_", "client_", 1)], f"{pin}: AXI-to-window seam is not direct")
    for pin in guard(case, corrected=True):
        require(w[pin] == top["ports"][pin]["bits"], f"{pin}: physical guard boundary is not direct")
    for pin in config(case):
        role = "window_" + pin if pin.endswith(("_valid", "_ready")) or pin.startswith("cfg_rsp_") else pin + "_q"
        require(w[pin] == top["netnames"][role]["bits"], f"{pin}: private config binding changed")
    return {"topology": "drain -> u_axi -> u_bridge; drain -> u_window",
            "direct_outer_B_R_pins": 10, "direct_outer_AXI_non_gates": 25,
            "distinct_AXI_handshake_pins": 6, "direct_native_seam_pins": 13,
            "direct_external_guard_pins": 14, "private_config_pins": 12}


def inspect_design(design: dict, case: Case, *, mapped: bool) -> dict:
    require(design.get("creator") == YOSYS_VERSION, "unexpected Yosys JSON creator")
    modules = design["modules"]
    names = ({DRAIN: DRAIN, GUARDED: GUARDED + "$" + DRAIN + ".u_axi",
              AXI: AXI + "$" + DRAIN + ".u_axi.u_bridge", WINDOW: WINDOW + "$" + DRAIN + ".u_window"}
             if case.top == DRAIN else {PAIR: PAIR})
    require(set(modules) == set(names.values()), "wrong elaborated or mapped module identities")
    expected = {role: {} for role in names}
    if case.top == DRAIN:
        expected[DRAIN] = {"u_axi": names[GUARDED], "u_window": names[WINDOW]}
        expected[GUARDED] = {"u_bridge": names[AXI]}
    inventory = {}
    for role, name in names.items():
        entry = modules[name]
        attrs = entry.get("attributes", {})
        for flag in ("blackbox", "whitebox"):
            require(not asserted_attribute(attrs.get(flag, "0")), f"{name}: unexpected {flag}")
        require(asserted_attribute(attrs.get("top", "0")) == (name == case.top), f"{name}: wrong top marker")
        require(attrs["src"].split(":", 1)[0] == f"{RTL}/{role}.sv", f"{name}: wrong defining source role")
        require(not entry.get("memories") and not entry.get("processes"), f"{name}: residual memory or process")
        check_ports(entry, port_spec(role, case), name)
        cells = entry["cells"]
        instances = {key: cell["type"] for key, cell in cells.items() if cell["type"] in modules}
        require(instances == expected[role], f"{name}: incorrect explicit child hierarchy")
        generic = Counter(cell["type"] for key, cell in cells.items() if key not in instances)
        require(all("LATCH" not in kind.upper() for kind in generic), f"{name}: latch in netlist")
        report = {"module": name, "instances": instances, "port_count": len(entry["ports"]),
                  "cell_types": dict(generic)}
        if mapped:
            require(all(kind in COMB or SEQ.fullmatch(kind) for kind in generic),
                    f"{name}: unresolved or non-generic mapped primitive")
            ff = sum(number for kind, number in generic.items() if SEQ.fullmatch(kind))
            logic = sum(number for kind, number in generic.items() if kind in COMB)
            min_ff, min_logic = (1024, 512) if role in (AXI, WINDOW) else ((64, 32) if role == GUARDED else (32, 32))
            require(ff >= min_ff and logic >= min_logic, f"{name}: implausibly empty generic datapath/control")
            report |= {"flip_flops": ff, "combinational": logic, "generic_cells": ff + logic}
        inventory[role] = report
    evidence = {"top": case.top, "roles": inventory, "boundaries": verify_wiring(modules, names, case)}
    if mapped:
        evidence |= {
            "generic_cells": sum(row["generic_cells"] for row in inventory.values()),
            "flip_flops": sum(row["flip_flops"] for row in inventory.values()),
            "unresolved_cells": 0, "latches": 0, "blackboxes": 0, "whiteboxes": 0,
        }
    return evidence


def flow(case: Case, abc: Path, abc_script: Path) -> str:
    params = "".join(f" -G {key}={value}" for key, value in case.params().items()) if case.narrow else ""
    sources = " ".join(f"../inputs/{Path(source).name}" for source in case.sources())
    return (
        f"read_slang -D SYNTHESIS --keep-hierarchy --top {case.top}{params} {sources}\n"
        f"hierarchy -check -top {case.top}\n"
        "proc\n"
        "opt\n"
        "check -assert\n"
        "write_json elaborated.json\n"
        f"synth -top {case.top} -noabc\n"
        f"abc -exe {abc} -script {abc_script}\n"
        "opt_clean\n"
        "check -assert\n"
        f"stat -top {case.top}\n"
        "write_json mapped.json\n"
    )


def transcript_summary(log: str, abc_script: Path) -> dict[str, int]:
    synth = log.find("Executing SYNTH pass")
    abc = list(re.finditer(r"(?m)^\d+\.\s+Executing ABC pass\b", log))
    check = log.rfind("Executing CHECK pass")
    require(synth >= 0 and len(abc) == 1 and synth < abc[0].start() < check,
            "expected one explicit ABC stage after synth -noabc and a later CHECK")
    require(log.count("Build succeeded: 0 errors, 0 warnings") == 1,
            "clean Slang elaboration record missing or duplicated")
    stage = log[abc[0].start():check]
    starts = re.findall(r"(?m)^Running ABC script:\s+(\S+)$", stage)
    completions = len(re.findall(r"(?m)^\d+\.\d+\.\d+\. Executed ABC\.$", stage))
    scripts = re.findall(r"(?m)^ABC: \+ source\s+(\S+)\s*$", stage)
    libraries = re.findall(r"(?m)^ABC: \+ read_library\s+(\S+)\s*$", stage)
    results = len(re.findall(r"(?m)^\d+\.\d+\.\d+\. Re-integrating ABC results\.$", stage))
    require(starts and len(starts) == completions == len(scripts) == len(libraries) == results,
            "ABC starts, bound script, generic library, completion and reintegration disagree")
    require(all(path.endswith("/abc.script") for path in starts)
            and all(path == str(abc_script) for path in scripts)
            and all(path.endswith("/stdcells.genlib") for path in libraries)
            and "ABC RESULTS:" in stage, "observed ABC scripts or generic-library roles differ")
    require(not re.search(r"(?m)^ABC: \+ (?:scorr|dretime|retime)(?:\s|$)", stage),
            "a forbidden sequential ABC stage ran")
    check_tail = log[check:]
    require(check_tail.count("Found and reported 0 problems.") == 1
            and check_tail.count("End of script.") == 1,
            "final clean Yosys check/closure missing or contradictory")
    return {"starts": len(starts), "bound_source_scripts": len(scripts), "executed": completions,
            "generic_library_loads": len(libraries), "reintegrations": results, "check_problems": 0}


def make_cases(args: argparse.Namespace, out: Path, receipt: dict) -> list[Path]:
    sources = {key: ROOT / key for key in SOURCE_SHA256}
    require(all(path.is_file() and path.resolve(strict=True) == path for path in sources.values()),
            "pinned production source missing or not a direct checkout file")
    require(fingerprints(sources) == SOURCE_SHA256, "pinned P42/P43 RTL hash mismatch")
    suite, tools = tool_bundle(args)
    runner_hash = sha256(RUNNER)
    receipt.update(source_sha256=SOURCE_SHA256, runner_sha256=runner_hash, tool_sha256=TOOL_SHA256,
                   scope={"p42_contains_real_axi_and_window": True, "p43_coordinator_standalone": True,
                          "external_guard_boundary": True, "generic_mapping_only": True,
                          "formal_or_physical": False, "logical_path_roles": CONFIG_LOGICAL_ROLES})

    stage = out / "inputs"
    stage.mkdir()
    copies = {key: stage / original.name for key, original in sources.items()}
    require(len(set(copies.values())) == len(copies), "staged input filenames are not unique")
    for key, path in copies.items():
        write_bytes(path, sources[key].read_bytes())
    require(fingerprints(copies) == SOURCE_SHA256, "staged inputs differ from exact checkout inputs")
    retained = list(copies.values())

    env = {"PATH": str(suite / "bin") + os.pathsep + os.defpath,
           "LC_ALL": "C", "LANG": "C", "HOME": str(out / "home"), "TMPDIR": str(out / "tmp")}
    for key in ("HOME", "TMPDIR"):
        Path(env[key]).mkdir()
    yosys = tools["bin/yosys"]
    abc = tools["bin/yosys-abc"]
    slang = tools["share/yosys/plugins/slang.so"]
    yosys_log, _ = run_tool([str(yosys), "-V"], out, "yosys-version.log", 10, env, out)
    abc_log, _ = run_tool([str(abc), "-c", "version"], out, "abc-version.log", 10, env, out)
    require(yosys_log.splitlines() == [YOSYS_VERSION], "Yosys version disagrees with pinned suite")
    require(abc_log.splitlines().count(ABC_VERSION) == 1, "ABC version disagrees with pinned suite")
    retained.extend((out / "yosys-version.log", out / "abc-version.log"))
    receipt["versions"] = {"yosys": YOSYS_VERSION, "abc": ABC_VERSION, "slang_sha256": TOOL_SHA256["share/yosys/plugins/slang.so"]}

    for case in CASES:
        receipt["phase"] = case.label
        work = out / case.label
        work.mkdir()
        temp = work / "tmp"
        temp.mkdir()
        abc_script = work / "abc-combinational.script"
        flow_file = work / "flow.ys"
        logical_flow_file = work / "flow.logical.ys"
        actual_flow = flow(case, abc, abc_script)
        binding = f"abc -exe {abc} -script {abc_script}"
        require([line for line in actual_flow.splitlines() if line.startswith("abc ")] == [binding]
                and [line for line in actual_flow.splitlines() if line.startswith("synth ")]
                    == [f"synth -top {case.top} -noabc"], "unbound synth/ABC path")
        write_bytes(abc_script, ABC_SCRIPT)
        write_bytes(flow_file, actual_flow.encode("ascii"))
        logical_flow = actual_flow.replace(binding, "abc -exe TOOL/bin/yosys-abc -script CASE/abc-combinational.script")
        for key in case.sources():
            logical_flow = logical_flow.replace(f"../inputs/{Path(key).name}", key)
        write_bytes(logical_flow_file, logical_flow.encode("ascii"))
        inputs = {f"case/{path.name}": path for path in (abc_script, flow_file, logical_flow_file)}
        input_hashes = fingerprints(inputs)
        require(fingerprints(copies) == SOURCE_SHA256 and fingerprints(tools) == TOOL_SHA256,
                "a staged source or pinned tool changed before invocation")

        argv = [str(yosys), "-Q", "-m", str(slang), "-s", flow_file.name]
        log, elapsed = run_tool(argv, work, "mapping.log", args.timeout, env | {"TMPDIR": str(temp)}, out)
        observed = transcript_summary(log, abc_script)
        require(fingerprints(inputs) == input_hashes and fingerprints(copies) == SOURCE_SHA256
                and fingerprints(tools) == TOOL_SHA256, "a measured source, script or pinned tool changed")

        raw_roles = {copies[key]: key for key in case.sources()}
        raw_roles[tools["share/yosys/techmap.v"]] = "TOOL/share/yosys/techmap.v"
        inspections = {}
        outputs = [flow_file, logical_flow_file, abc_script, work / "mapping.log"]
        raw_hashes = {}
        logical_hashes = {"flow": sha256(logical_flow_file), "abc_script": sha256(abc_script)}
        for phase in ("elaborated", "mapped"):
            raw = work / f"{phase}.json"
            logical = work / f"{phase}.logical.json"
            require(raw.is_file() and raw.resolve(strict=True) == raw, f"{phase} artifact missing or indirect")
            source_json = json.loads(raw.read_bytes())
            norm = normalize_design(source_json, work, raw_roles)
            inspections[phase] = inspect_design(norm, case, mapped=phase == "mapped")
            write_bytes(logical, (json.dumps(norm, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii"))
            raw_hashes[phase] = sha256(raw)
            logical_hashes[phase] = sha256(logical)
            outputs.extend((raw, logical))

        require(inspections["elaborated"]["boundaries"] == inspections["mapped"]["boundaries"],
                "mapped hierarchy/bindings disagree with the elaboration")
        check_budget(out)
        retained.extend(outputs)
        raw_hashes |= {"flow": sha256(flow_file), "abc_script": sha256(abc_script),
                       "mapping_log": sha256(work / "mapping.log")}
        receipt["cases"][case.label] = {
            "parameters": case.params(), "rtl_inputs": case.sources(), "timeout_seconds": args.timeout,
            "synthesis_seconds": elapsed, "invocation": argv, "abc_binding": binding, "observed_abc": observed,
            "raw_sha256": raw_hashes, "logical_sha256": logical_hashes,
            "elaboration": inspections["elaborated"], "mapping": inspections["mapped"],
        }

    receipt["phase"] = "final-readback"
    require(tuple(receipt["cases"]) == tuple(case.label for case in CASES), "wrong completed case sequence")
    require(fingerprints(sources) == SOURCE_SHA256 and fingerprints(copies) == SOURCE_SHA256
            and fingerprints(tools) == TOOL_SHA256 and sha256(RUNNER) == runner_hash,
            "checkout, staged input, pinned suite or runner changed during mapping")
    require(len(set(retained)) == len(retained), "duplicate verification artifact")
    return retained


def receipt_bytes(receipt: dict) -> bytes:
    return (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yosys", type=Path, required=True)
    parser.add_argument("--slang-plugin", type=Path, required=True)
    parser.add_argument("--abc", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True, help="fresh directory outside checkout")
    parser.add_argument("--timeout", type=int, default=90, help="per-case seconds, max 180")
    args = parser.parse_args()
    if not 1 <= args.timeout <= MAX_TIMEOUT:
        parser.error(f"--timeout must be in 1..{MAX_TIMEOUT} seconds")
    try:
        out = prepare_output(args.out_dir)
    except (GateError, OSError) as exc:
        print(f"AXI window synthesis: {exc}", file=sys.stderr)
        return 1

    receipt = {"schema_version": 1, "outcome": "fail", "phase": "preflight", "cases": {},
               "limits": {"min_start_free_bytes": MIN_START_FREE, "min_running_free_bytes": MIN_RUNNING_FREE,
                          "max_artifact_bytes": MAX_RECEIPT_BYTES, "timeout_seconds": args.timeout}}
    try:
        retained = make_cases(args, out, receipt)
        check_budget(out)
        receipt.update(outcome="pass", phase="complete")
        summary = receipt_bytes(receipt)
        manifest = {path.relative_to(out).as_posix(): sha256(path) for path in retained}
        manifest["summary.json"] = hashlib.sha256(summary).hexdigest()
        write_bytes(out / "verification.sha256", "".join(
            f"{digest}  {role}\n" for role, digest in sorted(manifest.items())
        ).encode("ascii"))
        write_bytes(out / "summary.json", summary)
        require(all(sha256(out / role) == digest for role, digest in manifest.items()), "receipt readback mismatch")
    except (GateError, OSError, ValueError, KeyError, TypeError) as exc:
        receipt.update(outcome="fail", error=str(exc))
        try:
            summary_path = out / "summary.json"
            if summary_path.exists():
                failed = out / "summary.failed.tmp"
                write_bytes(failed, receipt_bytes(receipt))
                failed.replace(summary_path)
            else:
                write_bytes(summary_path, receipt_bytes(receipt))
        except OSError as write_error:
            print(f"AXI window synthesis: cannot write failure receipt: {write_error}", file=sys.stderr)
        print(f"AXI window synthesis: {exc}", file=sys.stderr)
        return 1

    print("AXI window generic synthesis PASS: 4 exact maps; summary.json and verification.sha256")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
