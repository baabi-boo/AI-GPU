#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Source-bound generic mapping of the P34 permit and P35 patrol RTL.

Maps the foreground module alone and the real patrol with its frozen permit
child, with the typed guard boundary left as ports. No guard, controller, PHY,
stock integration, timing library, custom technology or formal proof is run.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[3]
RUNNER = Path(__file__).resolve()
PORT = "VX_hbm3e_guarded_scrub_port"
PATROL = "VX_hbm3e_guarded_scrub_patrol"
RTL = "hw/rtl/hbm3e"
SOURCE_SHA256 = {
    f"{RTL}/{PORT}.sv": "36efff2b0c2c269cb64b9b074b655c33764b80edfe365d08de353e1d7e2fbbd5",
    f"{RTL}/{PATROL}.sv": "9a247656182afd5e1d15450271716f434cae44fa3272b519198c5ce75b0be71c",
}
TOOL_SHA256 = {
    "bin/yosys": "7c3e3396b38c129dd7485be5a0a0f0da8e495a94c8fd486059e3bea043a588d6",
    "libexec/yosys": "f530db107f363749925193a5f3964edc4de3a257a3b2465ff533ca977ad01d85",
    "bin/yosys-abc": "9a47b87ed0f705246d61b289669c5540a42f31203da2c7971e35baed9fdfb4cf",
    "libexec/yosys-abc": "6438c9642b5d1e4423f8a8e933518cc9937292e12e4f32654c0370d8cf3b5ea7",
    "share/yosys/plugins/slang.so": "7a12fdbdd08e0f515e1271d515ab5d08244959d22a9045bc9c59584f76f91f3d",
    "share/yosys/techmap.v": "9cae09999a99182452bd7a2b384bdf7508e0e8a745df7044a95dd0174665d847",
    "lib/ld-linux-x86-64.so.2": "c5e80a563850d6ab5c2f2482e4202d9c1b71fbf44854b8c399e63527202c64e1",
}
YOSYS_VERSION = re.compile(r"Yosys 0\.71\+211 \(git sha1 bc7e35f27(?:,|\))")
SAFE_FLOW_TOKEN = re.compile(r"[A-Za-z0-9_./+\-]+")
DIAGNOSTICS = re.compile(r"(?im)\b(?:warning|error|fatal(?: error)?)\s*:")
# ABC receives only combinational cells. Do not run the default sequential
# scorr/dretime on them. The generated in-case script is a bound input.
ABC_SCRIPT = "strash;\n&get -n;\n&dch -f;\n&nf;\n&put;\n"
SEQ = re.compile(r"\$_(?:(?:A|S)?DFF[A-Z0-9]*|FF)(?:_[A-Z0-9]+)*_")
COMB = {
    "$_BUF_", "$_NOT_", "$_AND_", "$_OR_", "$_XOR_", "$_XNOR_",
    "$_NAND_", "$_NOR_", "$_ANDNOT_", "$_ORNOT_", "$_MUX_", "$_NMUX_",
    "$_AOI3_", "$_OAI3_", "$_AOI4_", "$_OAI4_", "$_MAJ_",
    "$_MUX4_", "$_MUX8_", "$_MUX16_",
}
CASES = (
    ("permit-default", PORT, 25, 8, 8, 8),
    ("patrol-default", PATROL, 25, 8, 8, 8),
    ("permit-narrow", PORT, 1, 2, 2, 2),
    ("patrol-narrow", PATROL, 1, 2, 2, 8),
)


class GateError(Exception):
    """A verifiably incomplete or out-of-scope mapping result."""


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprint(files: dict[str, Path]) -> dict[str, str]:
    return {name: sha256(path) for name, path in files.items()}


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise GateError(reason)


def prepare_output(requested: Path) -> Path:
    require(not requested.is_symlink(), "output directory must not be a symlink")
    out = requested.resolve()
    require(not out.is_relative_to(ROOT), "output must be outside the checkout")
    require(bool(SAFE_FLOW_TOKEN.fullmatch(str(out))), "output path has an unsafe tool token")
    if out.exists():
        require(out.is_dir() and not any(out.iterdir()), "output directory must be fresh and empty")
    else:
        out.mkdir(parents=True, exist_ok=False)
    return out


def tool_bundle(args: argparse.Namespace) -> tuple[Path, dict[str, Path]]:
    yosys = args.yosys.resolve(strict=True)
    suite = yosys.parent.parent
    require(yosys == suite / "bin/yosys", "supply the OSS CAD Suite bin/yosys launcher")
    require(args.abc.resolve(strict=True) == suite / "bin/yosys-abc", "ABC is not the same-suite launcher")
    require(args.slang_plugin.resolve(strict=True) == suite / "share/yosys/plugins/slang.so",
            "Slang is not the same-suite plugin")
    require(bool(SAFE_FLOW_TOKEN.fullmatch(str(suite))), "suite path has an unsafe flow token")
    files = {name: suite / name for name in TOOL_SHA256}
    require(all(path.is_file() and path.resolve(strict=True) == path for path in files.values()),
            "a pinned suite input is not a direct file")
    require(all(os.access(files[name], os.X_OK) for name in (
        "bin/yosys", "libexec/yosys", "bin/yosys-abc", "libexec/yosys-abc",
        "lib/ld-linux-x86-64.so.2"
    )), "a pinned suite executable is not executable")
    require(fingerprint(files) == TOOL_SHA256, "pinned suite input hash mismatch")
    return suite, files


def invoke(
    argv: list[str], path: Path, log: str, timeout: int, env: dict[str, str]
) -> tuple[str, float]:
    start = time.monotonic()
    with (path / log).open("xb") as output:
        with subprocess.Popen(argv, cwd=path, env=env, stdin=subprocess.DEVNULL,
                              stdout=output, stderr=subprocess.STDOUT,
                              start_new_session=True) as process:
            try:
                status = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
                raise GateError(f"{log}: tool process group exceeded {timeout}s") from exc
    require(status == 0, f"{log}: tool exited {status}")
    transcript = (path / log).read_text(encoding="utf-8", errors="strict")
    require(not DIAGNOSTICS.search(transcript), f"{log}: unexpected diagnostic")
    return transcript, round(time.monotonic() - start, 3)


def port_spec(top: str, addr: int, client: int, tag: int, ticket: int) -> dict[str, tuple[str, int]]:
    inputs = {"clk": 1, "reset": 1, "guard_req_ready": 1, "guard_rsp_valid": 1,
              "guard_rsp_op": 2, "guard_rsp_tag": client, "guard_rsp_data": 512,
              "guard_rsp_corrected": 1, "guard_rsp_error": 1, "rsp_ready": 1}
    outputs = {"guard_req_valid": 1, "guard_req_op": 2, "guard_req_beat": addr,
               "guard_req_tag": client, "guard_req_data": 512, "guard_req_strobe": 64,
               "guard_rsp_ready": 1, "protocol_fault": 1, "rsp_valid": 1,
               "rsp_tag": tag, "rsp_status": 3}
    if top == PORT:
        inputs.update(permit_valid=1, permit_enable=1, permit_ticket=ticket,
                      permit_beat=addr, cmd_valid=1, cmd_ticket=ticket, cmd_tag=tag, cmd_addr=32)
        outputs.update(permit_ready=1, cmd_ready=1, rsp_ticket=ticket, rsp_addr=32)
    else:
        inputs.update(run_valid=1, run_tag=tag, run_start_addr=32, run_end_addr=32,
                      run_max_attempts=addr + 1, run_max_cycles=32, run_gap_cycles=16,
                      foreground_busy=1, ctrl_valid=1, ctrl_tag=tag, ctrl_op=2)
        outputs.update(run_ready=1, ctrl_ready=1, busy=1, paused=1, control_fault=1,
                       rsp_next_addr=32, rsp_attempted=addr + 1, rsp_clean=addr + 1,
                       rsp_repaired=addr + 1, rsp_failed_valid=1, rsp_failed_addr=32,
                       rsp_port_status=3, rsp_elapsed_cycles=32)
    return {name: ("input", width) for name, width in inputs.items()} | {
        name: ("output", width) for name, width in outputs.items()
    }


def check_ports(module: dict, expected: dict[str, tuple[str, int]]) -> None:
    observed = {name: (value["direction"], len(value["bits"]))
                for name, value in module.get("ports", {}).items()}
    require(observed == expected, "mapped or elaborated interface changed")


def no_boxes(modules: dict) -> None:
    for entry in modules.values():
        for key in ("blackbox", "whitebox"):
            value = entry.get("attributes", {}).get(key, "0")
            require(str(value).strip("0") == "", f"unexpected {key} module")


def inspect_design(
    json_file: Path, top: str, addr: int, client: int, tag: int, ticket: int, *, mapped: bool
) -> dict:
    modules = json.loads(json_file.read_text(encoding="utf-8", errors="strict"))["modules"]
    require(isinstance(modules, dict) and top in modules, "expected production top is absent")
    root = modules[top]
    require(len(modules) == (1 if top == PORT else 2), "unexpected hierarchy in synthesis scope")
    no_boxes(modules)
    check_ports(root, port_spec(top, addr, client, tag, ticket))
    leaf_name = top
    if top == PATROL:
        children = [(name, cell) for name, cell in root["cells"].items() if cell["type"] in modules]
        require(len(children) == 1, "patrol must have one actual foreground child")
        name, child = children[0]
        leaf_name = child["type"]
        require(name == "u_scrub_port" and PORT in leaf_name and leaf_name != top,
                "patrol does not bind the production foreground child")
        check_ports(modules[leaf_name], port_spec(PORT, addr, client, tag, 8))
        if not mapped:
            attachments = child["connections"]
            for pin, value in root["ports"].items():
                if pin.startswith("guard_"):
                    require(attachments.get(pin) == value["bits"],
                            "patrol guard pin is not a direct child binding")

    # The real foreground leaf's complete typed guard offer is SCRUB-only.
    leaf_ports = modules[leaf_name]["ports"]
    require(leaf_ports["guard_req_op"]["bits"] == ["0", "1"], "foreground opcode is not constant SCRUB")
    for pin in ("guard_req_data", "guard_req_strobe"):
        require(set(leaf_ports[pin]["bits"]) == {"0"}, "foreground maintenance offer has unexpected data or strobes")

    if not mapped:
        return {"top": top, "foreground_module": leaf_name, "modules": sorted(modules)}
    counts = {}
    for name, module in modules.items():
        require(not module.get("memories") and not module.get("processes"),
                "unmapped storage or process in generic netlist")
        types = Counter(cell["type"] for cell in module["cells"].values())
        submodules = {t: n for t, n in types.items() if t in modules}
        generic = {t: n for t, n in types.items() if t not in modules}
        require(submodules == ({leaf_name: 1} if top == PATROL and name == top else {}),
                "mapped hierarchy does not match exact foreground binding")
        require(not any("LATCH" in t for t in generic), "generic mapping contains a latch")
        require(all(t in COMB or SEQ.fullmatch(t) for t in generic),
                "mapped design has an unresolved or non-generic cell")
        ff = sum(n for t, n in generic.items() if SEQ.fullmatch(t))
        combinational = sum(n for t, n in generic.items() if t in COMB)
        require(ff >= 32 and combinational >= 32, "mapped module lacks meaningful sequential or logic cells")
        counts[name] = {"flip_flops": ff, "combinational": combinational,
                        "generic_cell_count": ff + combinational, "cell_types": dict(types)}
    return {"top": top, "foreground_module": leaf_name, "by_module": counts,
            "flip_flops": sum(value["flip_flops"] for value in counts.values()),
            "generic_cell_count": sum(value["generic_cell_count"] for value in counts.values()),
            "latches": 0, "unresolved_or_non_generic_cells": 0, "blackbox_modules": 0}


def flow_script(
    top: str, addr: int, client: int, tag: int, ticket: int, abc: Path, abc_script: Path
) -> str:
    parms = ""
    if addr != 25:
        parms = f" -G ADDR_BITS={addr} -G CLIENT_TAG_BITS={client} -G TAG_BITS={tag}"
        if top == PORT:
            parms += f" -G TICKET_BITS={ticket}"
    sources = f"../inputs/{PORT}.sv" + (f" ../inputs/{PATROL}.sv" if top == PATROL else "")
    return (
        f"read_slang -D SYNTHESIS --keep-hierarchy --top {top}{parms} {sources}\n"
        f"hierarchy -check -top {top}\n"
        "proc\n"
        # Fold transient Slang port buffers without flattening the hierarchy.
        "opt_expr\n"
        "opt_clean\n"
        "write_json elaborated.json\n"
        f"synth -top {top} -noabc\n"
        f"abc -exe {abc} -script {abc_script}\n"
        "clean\n"
        "check -assert\n"
        f"stat -top {top}\n"
        "write_json mapped.json\n"
    )


def check_transcript(log: str) -> dict[str, int]:
    last_abc = log.rfind("Executing ABC pass")
    final_check = log.rfind("Executing CHECK pass")
    require("Executing SYNTH pass" in log and last_abc >= 0 and final_check > last_abc,
            "generic synthesis, ABC or final CHECK was not observed")
    abc_phase = log[last_abc:final_check]
    records = abc_phase.splitlines()
    scripts = sum(line.strip().startswith("Running ABC script: ")
                  and bool(line.split("Running ABC script:", 1)[1].strip()) for line in records)
    executed = sum(line.strip().endswith("Executed ABC.") for line in records)
    generic_loads = len(re.findall(r"(?m)^ABC: \+ read_library .*[/\\]stdcells\.genlib\b", abc_phase))
    require(scripts > 0 and scripts == executed == generic_loads and "ABC RESULTS:" in abc_phase,
            "missing or incomplete observed generic ABC executions")
    require(not re.search(r"(?m)^ABC: \+ (?:scorr|dretime|retime)(?:\s|$)", abc_phase),
            "a sequential ABC stage ran in the combinational flow")
    require("Found and reported 0 problems." in log[final_check:]
            and "End of script." in log[final_check:], "final clean Yosys CHECK receipt is incomplete")
    return {"scripts_started": scripts, "scripts_executed": executed, "generic_library_loads": generic_loads}


def run(args: argparse.Namespace, output: Path, receipt: dict) -> None:
    sources = {key: ROOT / key for key in SOURCE_SHA256}
    require(all(path.is_file() and path.resolve(strict=True) == path for path in sources.values()),
            "production source is unavailable or not a direct checkout file")
    require(fingerprint(sources) == SOURCE_SHA256, "exact P34/P35 RTL hash mismatch")
    suite, tools = tool_bundle(args)
    runner_hash = sha256(RUNNER)
    receipt.update(source_sha256=SOURCE_SHA256, runner_sha256=runner_hash,
                   tool_sha256=TOOL_SHA256, evidence_scope={
                       "models": [PORT, PATROL], "typed_guard_is_external": True,
                       "generic_technology_only": True, "formal": False,
                       "memory_controller_or_phy_mapping": False,
                   })
    stage = output / "inputs"
    stage.mkdir()
    snapshots = {}
    for key, original in sources.items():
        snapshot = stage / original.name
        snapshot.write_bytes(original.read_bytes())
        snapshots[key] = snapshot
    require(fingerprint(snapshots) == SOURCE_SHA256, "staged RTL differs from the source seal")

    env = {"PATH": str(suite / "bin") + os.pathsep + os.defpath,
           "LC_ALL": "C", "LANG": "C", "HOME": str(output / "home"),
           "TMPDIR": str(output / "tmp")}
    for var in ("HOME", "TMPDIR"):
        Path(env[var]).mkdir()
    version, _ = invoke([str(tools["bin/yosys"]), "-V"], output, "yosys-version.log", 10, env)
    require(len(version.splitlines()) == 1 and bool(YOSYS_VERSION.search(version)),
            "Yosys version disagrees with the pinned synthesis suite")
    receipt.update(yosys_version=version.strip(),
                   yosys_version_log_sha256=sha256(output / "yosys-version.log"))
    for label, top, addr, client, tag, ticket in CASES:
        receipt["phase"] = label
        path = output / label
        path.mkdir()
        case_env = env | {"TMPDIR": str(path / "tmp")}
        Path(case_env["TMPDIR"]).mkdir()
        abc_executable = tools["bin/yosys-abc"]
        abc_script = path / "abc-combinational.script"
        abc_script.write_bytes(ABC_SCRIPT.encode("ascii"))
        flow = path / "flow.ys"
        flow.write_text(flow_script(top, addr, client, tag, ticket, abc_executable, abc_script),
                        encoding="utf-8")
        binding = f"abc -exe {abc_executable} -script {abc_script}"
        require([line for line in flow.read_text(encoding="utf-8").splitlines() if line.startswith("abc ")]
                == [binding], "the bound script does not select exactly one pinned ABC and combinational flow")
        flow_hash = sha256(flow)
        abc_script_hash = sha256(abc_script)
        argv = [str(tools["bin/yosys"]), "-Q", "-m", str(tools["share/yosys/plugins/slang.so"]), "-s", flow.name]
        transcript, elapsed = invoke(argv, path, "mapping.log", args.timeout, case_env)
        abc_observed = check_transcript(transcript)
        require(sha256(flow) == flow_hash and sha256(abc_script) == abc_script_hash,
                "the measured Yosys or ABC script changed during mapping")
        elaboration = inspect_design(path / "elaborated.json", top, addr, client, tag, ticket, mapped=False)
        mapping = inspect_design(path / "mapped.json", top, addr, client, tag, ticket, mapped=True)
        require(elaboration["foreground_module"] == mapping["foreground_module"],
                "mapped foreground specialization differs from elaboration")
        output_files = ("flow.ys", abc_script.name, "mapping.log", "elaborated.json", "mapped.json")
        receipt["cases"][label] = {
            "parameters": {"ADDR_BITS": addr, "CLIENT_TAG_BITS": client, "TAG_BITS": tag,
                           "TICKET_BITS" if top == PORT else "foreground_TICKET_BITS": ticket},
            "rtl_inputs": [f"{RTL}/{PORT}.sv"] + ([f"{RTL}/{PATROL}.sv"] if top == PATROL else []),
            "invocation": argv, "abc_flow_binding": binding, "observed_abc": abc_observed,
            "elapsed_seconds": elapsed, "elaboration": elaboration,
            "mapping": mapping, "check_problems": 0,
            "output_sha256": {file: sha256(path / file) for file in output_files},
        }
    receipt["phase"] = "final-source-and-tool-readback"
    require(fingerprint(sources) == SOURCE_SHA256 and fingerprint(snapshots) == SOURCE_SHA256
            and sha256(RUNNER) == runner_hash and fingerprint(tools) == TOOL_SHA256,
            "a source, staged input, runner or tool changed during synthesis")
    require(tuple(receipt["cases"]) == tuple(row[0] for row in CASES), "missing or redundant synthesis cases")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--yosys", required=True, type=Path, help="pinned suite bin/yosys launcher")
    p.add_argument("--slang-plugin", required=True, type=Path, help="pinned suite share/yosys/plugins/slang.so")
    p.add_argument("--abc", required=True, type=Path, help="pinned suite bin/yosys-abc launcher")
    p.add_argument("--out-dir", required=True, type=Path, help="fresh directory outside the checkout")
    p.add_argument("--timeout", type=int, default=90, help="per-case seconds, maximum 180")
    args = p.parse_args()
    if not 1 <= args.timeout <= 180:
        p.error("--timeout must be in 1..180 seconds")
    try:
        output = prepare_output(args.out_dir)
    except (GateError, OSError) as exc:
        print(f"guarded scrub synthesis: {exc}", file=sys.stderr)
        return 1
    receipt = {
        "schema_version": 1, "outcome": "fail", "phase": "preflight",
        "cases": {}, "timeout_per_case_seconds": args.timeout,
    }
    try:
        run(args, output, receipt)
    except (GateError, OSError, ValueError, KeyError, TypeError) as exc:
        receipt["error"] = str(exc)
        print(f"guarded scrub synthesis: {exc}", file=sys.stderr)
    else:
        receipt.update(outcome="pass", phase="complete")
    try:
        (output / "summary.json").write_text(
            json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        print(f"guarded scrub synthesis: cannot write receipt: {exc}", file=sys.stderr)
        return 1
    if receipt["outcome"] == "pass":
        print("guarded scrub generic synthesis PASS: 4 exact maps, summary.json")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
