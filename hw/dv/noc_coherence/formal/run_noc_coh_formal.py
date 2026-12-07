# SPDX-License-Identifier: Apache-2.0
#!/usr/bin/env python3
"""Yosys Slang + Z3 formal verification and leaf synthesis runner for NoC, L2/MOESI, and UCIe RTL.

Executes sequentially (-j1) with strict process-group SIGKILL timeouts:
  1. Formal assertion proofs via Yosys (`read_slang -DFORMAL -DSYNTHESIS ...;
     prep -top ...; flatten; memory_map; async2sync; chformal -cover -remove;
     chformal -lower; opt -fast; dffunmap; write_smt2 -stdt ...`) and
     `yosys-smtbmc -s z3 --unroll --noincr -t <depth>`.
  2. `$cover` reachability proofs (`chformal -assert -remove; chformal -lower; ...`
     + `yosys-smtbmc -s z3 --unroll --noincr -c -t <depth>`), recording exact
     cover point counts reached vs total `$cover` cells elaborated.
  3. Eight leaf Yosys synthesis smokes (`synth -top <mod>; check -assert; stat`)
     covering critical NoC, MOESI directory, L2 ECC, and UCIe RTL units.
  4. Writes structured `formal_results.json` report into `--out-dir`.
"""

from __future__ import annotations

import argparse
from dataclasses import replace, dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import time
from typing import Any

from affine_comb import normal_form


DEFAULT_YOSYS = "/home/antigravity/tools/yosys/bin/yosys"
DEFAULT_SMTBMC = "/home/antigravity/tools/yosys/bin/yosys-smtbmc"
DEFAULT_SOLVER = "z3"
DEFAULT_WORK_DIR = Path("/home/antigravity/vortex_builds/w15_formal")
DEFAULT_OUT_DIR = Path("docs/project/evidence/b2-wave-15")
DEFAULT_BUILD_HW_INC = "/home/antigravity/vortex_builds/build64_b2/hw"
DEFAULT_TIMEOUT_SEC = 60

COMMON_INCLUDE_DIRS: tuple[str, ...] = (
    DEFAULT_BUILD_HW_INC,
    "hw/rtl",
    "hw/rtl/libs",
    "hw/rtl/interfaces",
    "hw/rtl/noc",
    "hw/rtl/noc/router",
    "hw/rtl/noc/fabric",
    "hw/rtl/noc/qos_coll",
    "hw/rtl/coherence",
    "hw/rtl/coherence/dir",
    "hw/rtl/coherence/dir_ext",
    "hw/rtl/coherence/l2_slc",
    "hw/rtl/ucie",
    "hw/rtl/ucie/link",
    "hw/rtl/ucie/bridge",
)


@dataclass(frozen=True)
class FormalHarnessSpec:
    harness_id: str
    top_module: str
    bmc_depth: int
    cover_depth: int
    sources: tuple[str, ...]
    include_dirs: tuple[str, ...] = COMMON_INCLUDE_DIRS
    defines: tuple[str, ...] = ("FORMAL", "SYNTHESIS")
    chparams: tuple[tuple[str, str], ...] = ()
    run_cover: bool = True
    min_expected_covers: int = 8
    assert_mode: str = "yosys_sat"
    cover_mode: str = "yosys_sat"
    properties: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class SynthSmokeSpec:
    module_name: str
    sources: tuple[str, ...]
    include_dirs: tuple[str, ...] = COMMON_INCLUDE_DIRS
    defines: tuple[str, ...] = ("SYNTHESIS",)
    chparams: tuple[tuple[str, str], ...] = ()


FORMAL_HARNESS_SPECS: tuple[FormalHarnessSpec, ...] = (
    FormalHarnessSpec(
        harness_id="formal_noc_xy_deadlock",
        top_module="VX_noc_formal_xy_deadlock",
        bmc_depth=4,
        cover_depth=6,
        min_expected_covers=8,
        assert_mode="yosys_sat",
        cover_mode="yosys_sat",
        sources=(
            "hw/rtl/noc/VX_noc_pkg.sv",
            "hw/rtl/noc/router/VX_noc_route_comp.sv",
            "hw/rtl/noc/router/VX_noc_escape_vc_ctrl.sv",
            "hw/rtl/noc/qos_coll/VX_noc_adaptive_advisor.sv",
            "hw/dv/noc_coherence/formal/formal_noc_xy_deadlock.sv",
        ),
        properties=(
            "XY routing never emits forbidden Y->X turns (noc_xy_turn_legal)",
            "Unicast routing never loops back to ingress port and selects valid port < 5",
            "Manhattan distance strictly decreases on every non-local hop",
            "Escape VC controller enforces 1-hot promotion rate-limited by cooldown",
            "Multicast child masks are disjoint subsets of input mask summing exactly to mask",
        ),
    ),
    FormalHarnessSpec(
        harness_id="formal_noc_vc_credit",
        top_module="VX_noc_formal_vc_credit",
        bmc_depth=6,
        cover_depth=8,
        min_expected_covers=8,
        assert_mode="yosys_sat",
        cover_mode="yosys_sat",
        sources=(
            "hw/rtl/noc/VX_noc_pkg.sv",
            "hw/rtl/noc/router/VX_noc_credit_ctrl.sv",
            "hw/rtl/noc/qos_coll/VX_noc_age_matrix.sv",
            "hw/rtl/noc/router/VX_noc_qos_arbiter.sv",
            "hw/rtl/noc/router/VX_noc_sw_alloc.sv",
            "hw/dv/noc_coherence/formal/formal_noc_vc_credit.sv",
        ),
        properties=(
            "Credit conservation (0 <= credits <= VC_DEPTH) matches shadow model across all ports/VCs",
            "Simultaneous send+return preserves credit balance without loss or overflow",
            "Unguarded underflow/overflow attempts flag fault without wrapping counter",
            "VX_noc_age_matrix grants are strictly one-hot ($onehot0) and subset of active requests",
            "VX_noc_sw_alloc iSLIP grants are bijectively one-hot and only grant credited active VCs",
        ),
    ),
    FormalHarnessSpec(
        harness_id="formal_moesi_invariants",
        top_module="VX_l2_formal_moesi_invariants",
        bmc_depth=10,
        cover_depth=10,
        min_expected_covers=10,
        assert_mode="yosys_sat",
        cover_mode="yosys_sat",
        sources=(
            "hw/rtl/libs/VX_popcount.sv",
            "hw/rtl/noc/VX_noc_pkg.sv",
            "hw/rtl/coherence/VX_l2_moesi_pkg.sv",
            "hw/rtl/ucie/VX_ucie_pkg.sv",
            "hw/rtl/ucie/VX_p2_coh_bridge_pkg.sv",
            "hw/rtl/coherence/dir/VX_l2_sharer_tracker.sv",
            "hw/rtl/coherence/dir/VX_l2_moesi_fsm.sv",
            "hw/rtl/coherence/dir/VX_l2_race_resolver.sv",
            "hw/rtl/coherence/dir_ext/VX_l2_proto_checker.sv",
            "hw/dv/noc_coherence/formal/formal_moesi_invariants.sv",
        ),
        properties=(
            "SWMR directory invariants: M/E enforce popcount(sharer_vec)==1 && owner bit set",
            "O state enforces owner bit set in sharer_vec; I state enforces sharer_vec==0",
            "VX_l2_proto_checker verifies all live FSM directory transitions are legal",
            "Snoop-vs-writeback race preserves dirty payload via synthetic ack and WB_ACK",
            "Concurrent upgrade race grants at most 1 writer and NACKs losing upgrade",
        ),
    ),
    FormalHarnessSpec(
        harness_id="formal_l2_ecc_atomic",
        top_module="VX_l2_formal_l2_ecc_atomic",
        bmc_depth=4,
        cover_depth=6,
        min_expected_covers=8,
        assert_mode="yosys_sat",
        cover_mode="yosys_sat",
        sources=(
            "hw/rtl/coherence/VX_l2_moesi_pkg.sv",
            "hw/rtl/coherence/l2_slc/VX_l2_ecc_enc.sv",
            "hw/rtl/coherence/l2_slc/VX_l2_ecc_dec.sv",
            "hw/rtl/coherence/l2_slc/VX_l2_atomic_int_alu.sv",
            "hw/dv/noc_coherence/formal/formal_l2_ecc_atomic.sv",
        ),
        properties=(
            "Hsiao(72,64) SECDED: 0-bit error yields bit-exact data with ce=0, ue=0",
            "Hsiao(72,64) SECDED: any 1-bit flip in 72-bit codeword yields bit-exact recovery with ce=1, ue=0",
            "Hsiao(72,64) SECDED: any distinct 2-bit flip triggers ue=1, ce=0",
            "VX_l2_atomic_int_alu exactness for ADD/MIN/MAX/AND/OR/XOR/SWAP/CAS/RED in INT32 & INT64",
            "Non-target lanes preserved bit-exact and CAS writes arg iff old == cmp",
        ),
    ),
    FormalHarnessSpec(
        harness_id="formal_ucie_crc_replay",
        top_module="VX_ucie_formal_crc_replay",
        bmc_depth=8,
        cover_depth=8,
        min_expected_covers=7,
        chparams=(("CHECK_CRC", "0"),),
        assert_mode="yosys_sat_seq",
        cover_mode="yosys_sat",
        sources=(
            "hw/rtl/ucie/VX_ucie_pkg.sv",
            "hw/rtl/ucie/link/VX_ucie_crc_gen.sv",
            "hw/rtl/ucie/link/VX_ucie_crc_chk.sv",
            "hw/rtl/ucie/link/VX_ucie_credit_mgr.sv",
            "hw/rtl/ucie/link/VX_ucie_ack_nak_ctrl.sv",
            "hw/dv/noc_coherence/formal/formal_ucie_crc_replay.sv",
        ),
        properties=(
            "VX_ucie_credit_mgr maintains 0 <= tx_credits_avail <= CREDIT_INIT across all 4 VCs",
            "VX_ucie_ack_nak_ctrl advances expected RX sequence and rejects duplicates/CRC errors within the reset-start bound",
        ),
    ),
    *(
        FormalHarnessSpec(
            harness_id=f"formal_ucie_crc_{name}",
            top_module="VX_ucie_formal_crc_replay",
            bmc_depth=1,
            cover_depth=1,
            min_expected_covers=1,
            chparams=(("CHECK_CTRL", "0"), ("CRC_CASE", str(mode))),
            assert_mode="yosys_affine_comb" if mode == 2 else "yosys_sat_comb",
            cover_mode="yosys_sat",
            sources=(
                "hw/rtl/ucie/VX_ucie_pkg.sv",
                "hw/rtl/ucie/link/VX_ucie_crc_gen.sv",
                "hw/rtl/ucie/link/VX_ucie_crc_chk.sv",
                "hw/rtl/ucie/link/VX_ucie_credit_mgr.sv",
                "hw/rtl/ucie/link/VX_ucie_ack_nak_ctrl.sv",
                "hw/dv/noc_coherence/formal/formal_ucie_crc_replay.sv",
            ),
            properties=(
                coverage_description,
            ),
        )
        for mode, name, coverage_description in (
            (0, "clean", "Uncorrupted flit passes both CRC checks"),
            (1, "header", "Any covered header or header CRC bit flip signals a header error"),
            (2, "payload", "Any single bit flip in symbolic payload slot 0 signals a payload error"),
            (3, "trailer", "Any single trailer CRC bit flip signals a payload error"),
        )
    ),
    FormalHarnessSpec(
        harness_id="formal_ucie_ltssm",
        top_module="VX_ucie_formal_ltssm",
        bmc_depth=20,
        cover_depth=28,
        min_expected_covers=8,
        assert_mode="smtbmc_unroll",
        cover_mode="smtbmc_unroll",
        sources=(
            "hw/rtl/noc/VX_noc_pkg.sv",
            "hw/rtl/coherence/VX_l2_moesi_pkg.sv",
            "hw/rtl/ucie/VX_ucie_pkg.sv",
            "hw/rtl/ucie/VX_p2_coh_bridge_pkg.sv",
            "hw/rtl/ucie/link/VX_ucie_sb_ctrl.sv",
            "hw/rtl/ucie/link/VX_ucie_ltssm_fsm.sv",
            "hw/rtl/ucie/bridge/VX_ucie_d2d_interleave.sv",
            "hw/dv/noc_coherence/formal/formal_ucie_ltssm.sv",
        ),
        properties=(
            "Reset dominance forces LTSSM into UCIE_LTSSM_RESET with link_up=0",
            "Legal LTSSM transition graph only (no RESET->ACTIVE or L2->ACTIVE direct jumps)",
            "link_up == 1 strictly iff ltssm_state == UCIE_LTSSM_ACTIVE",
            "VX_ucie_d2d_interleave 256B dual-die home-die bijection on addr[8] and single-die local lock",
        ),
    ),
)


SYNTH_SMOKE_SPECS: tuple[SynthSmokeSpec, ...] = (
    SynthSmokeSpec(
        module_name="VX_noc_route_comp",
        sources=(
            "hw/rtl/noc/VX_noc_pkg.sv",
            "hw/rtl/noc/router/VX_noc_route_comp.sv",
        ),
    ),
    SynthSmokeSpec(
        module_name="VX_noc_credit_ctrl",
        sources=(
            "hw/rtl/noc/VX_noc_pkg.sv",
            "hw/rtl/noc/router/VX_noc_credit_ctrl.sv",
        ),
        chparams=(("VC_DEPTH", "4"), ("CREDIT_W", "3")),
    ),
    SynthSmokeSpec(
        module_name="VX_noc_age_matrix",
        sources=(
            "hw/rtl/noc/VX_noc_pkg.sv",
            "hw/rtl/noc/qos_coll/VX_noc_age_matrix.sv",
        ),
        chparams=(("NUM_REQS", "8"),),
    ),
    SynthSmokeSpec(
        module_name="VX_l2_ecc_dec",
        sources=(
            "hw/rtl/coherence/VX_l2_moesi_pkg.sv",
            "hw/rtl/coherence/l2_slc/VX_l2_ecc_dec.sv",
        ),
        chparams=(("NUM_WORDS", "1"),),
    ),
    SynthSmokeSpec(
        module_name="VX_l2_sharer_tracker",
        sources=(
            "hw/rtl/libs/VX_popcount.sv",
            "hw/rtl/coherence/VX_l2_moesi_pkg.sv",
            "hw/rtl/coherence/dir/VX_l2_sharer_tracker.sv",
        ),
    ),
    SynthSmokeSpec(
        module_name="VX_l2_race_resolver",
        sources=(
            "hw/rtl/coherence/VX_l2_moesi_pkg.sv",
            "hw/rtl/coherence/dir/VX_l2_race_resolver.sv",
        ),
    ),
    SynthSmokeSpec(
        module_name="VX_ucie_credit_mgr",
        sources=(
            "hw/rtl/ucie/VX_ucie_pkg.sv",
            "hw/rtl/ucie/link/VX_ucie_credit_mgr.sv",
        ),
    ),
    SynthSmokeSpec(
        module_name="VX_ucie_ltssm_fsm",
        sources=(
            "hw/rtl/ucie/VX_ucie_pkg.sv",
            "hw/rtl/ucie/link/VX_ucie_ltssm_fsm.sv",
        ),
    ),
)


def run_subprocess(
    cmd: list[str],
    cwd: Path,
    timeout_sec: int,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    t0 = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout_sec)
        elapsed = round(time.monotonic() - t0, 3)
        return {
            "command": " ".join(shlex.quote(c) for c in cmd),
            "returncode": proc.returncode,
            "elapsed_sec": elapsed,
            "timed_out": False,
            "stdout": stdout or "",
            "stderr": stderr or "",
        }
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            proc.kill()
        stdout, stderr = proc.communicate()
        elapsed = round(time.monotonic() - t0, 3)
        return {
            "command": " ".join(shlex.quote(c) for c in cmd),
            "returncode": -1,
            "elapsed_sec": elapsed,
            "timed_out": True,
            "stdout": stdout or "",
            "stderr": stderr or "",
        }


def build_read_slang_cmd(
    sources: tuple[str, ...],
    include_dirs: tuple[str, ...],
    defines: tuple[str, ...],
    top_module: str,
    chparams: tuple[tuple[str, str], ...] = (),
) -> str:
    inc_flags = " ".join(f"-I {shlex.quote(d)}" for d in include_dirs)
    def_flags = " ".join(f"-D {shlex.quote(d)}" for d in defines)
    gp_flags = " ".join(f"-G {shlex.quote(f'{k}={v}')}" for k, v in chparams)
    src_flags = " ".join(shlex.quote(s) for s in sources)
    return f"read_slang {def_flags} {inc_flags} {gp_flags} --top {shlex.quote(top_module)} {src_flags}"


def parse_rtlil_sat_covers(text: str) -> list[tuple[str, str, str]]:
    covers = []
    cells = re.finditer(
        r"^[ \t]*cell[ \t]+\$cover[ \t]+(\S+)[^\n]*\n(.*?)^[ \t]*end[ \t]*(?:\n|$)",
        text,
        flags=re.MULTILINE | re.DOTALL,
    )
    for cell in cells:
        ports = {}
        for port, expr in re.findall(
            r"^[ \t]*connect[ \t]+\\(A|EN)[ \t]+([^\n]+)$",
            cell[2],
            re.MULTILINE,
        ):
            match = re.fullmatch(r"(\S+)(?:[ \t]+#[ \t]+\\" + port + r"[ \t]+(\S+))?[ \t]*", expr)
            if match is None or port in ports:
                raise ValueError(f"cover {cell[1]} has a non-scalar or duplicate {port} connection")
            signal, original = match.groups()
            # Recent Yosys RTLIL serializes names as twine handles; SAT uses their original names.
            if re.fullmatch(r"\$(?:priv|pub)@\d+", signal):
                if not original:
                    raise ValueError(f"cover {cell[1]} has a twine handle without an original signal name")
                signal = original
            ports[port] = signal
        if ports.keys() != {"A", "EN"}:
            raise ValueError(f"cover {cell[1]} has no scalar A/EN connection")
        covers.append((cell[1], ports["A"], ports["EN"]))
    return covers


def parse_sat_cover_results(stdout: str) -> tuple[int, int]:
    outcomes = re.findall(
        r"^\s*SAT solving finished\s*-\s*(model found:|no model found\.)\s*$",
        stdout,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    return len(outcomes), sum(outcome.casefold() == "model found:" for outcome in outcomes)


def parse_smtbmc_status(output: str) -> str:
    if "Status: PASSED" in output:
        return "PASS"
    if "Status: FAILED" in output:
        return "FAIL"
    return "UNKNOWN"


def count_cover_cells_from_rtlil(il_path: Path) -> int:
    if not il_path.exists():
        return 0
    text = il_path.read_text(encoding="utf-8", errors="replace")
    return len(re.findall(r"^\s*cell\s+\$cover\b", text, flags=re.M))


def parse_synth_stats(stdout: str) -> dict[str, int]:
    stats: dict[str, int] = {}
    patterns = {
        "wires": (r"Number of wires:\s+(\d+)", r"^\s*(\d+)\s+wires\b"),
        "wire_bits": (r"Number of wire bits:\s+(\d+)", r"^\s*(\d+)\s+wire bits\b"),
        "cells": (r"Number of cells:\s+(\d+)", r"^\s*(\d+)\s+cells\b"),
        "memories": (r"Number of memories:\s+(\d+)", r"^\s*(\d+)\s+memories\b"),
    }
    for key, pats in patterns.items():
        for pat in pats:
            m = re.search(pat, stdout, flags=re.M)
            if m:
                stats[key] = int(m.group(1))
                break
    return stats


def run_affine_comb(
    spec: FormalHarnessSpec,
    result: dict[str, Any],
    read_cmd: str,
    repo_root: Path,
    harness_dir: Path,
    yosys_bin: str,
    solver: str,
    timeout_sec: int,
    env: dict[str, str],
) -> dict[str, Any]:
    netlist = harness_dir / "comb.json"
    formula = harness_dir / "comb.smt2"
    elaborate = (
        f"{read_cmd}; prep -top {shlex.quote(spec.top_module)}; flatten; "
        f"chformal -lower; techmap; opt -full; clean; write_json {shlex.quote(str(netlist))}"
    )
    built = run_subprocess([yosys_bin, "-q", "-p", elaborate], repo_root, timeout_sec, env)
    result.update(yosys_returncode=built["returncode"], yosys_elapsed_sec=built["elapsed_sec"])
    if built["returncode"] != 0 or built["timed_out"]:
        result.update(verdict="FAIL", stage_failed="affine_elaboration",
                      yosys_stderr_tail=built["stderr"].strip().splitlines()[-15:])
        return result
    try:
        smt, count = normal_form(netlist)
        if count["$cover"] < spec.min_expected_covers:
            raise ValueError(f"Only {count['$cover']} cover cells elaborated")
        formula.write_text(smt, encoding="utf-8")
    except (OSError, KeyError, TypeError, ValueError, RecursionError) as exc:
        result.update(verdict="FAIL", stage_failed="affine_translation", detail=str(exc))
        return result
    query = run_subprocess([solver, "-smt2", str(formula)], repo_root, timeout_sec, env)
    lines = [line.strip().strip('"') for line in query["stdout"].splitlines() if line.strip()]
    labels = ["assumptions", "assertions", *(f"cover_{i}" for i in range(count["$cover"]))]
    well_formed = (
        query["returncode"] == 0 and not query["timed_out"] and
        not query["stderr"].strip() and len(lines) == 2 * len(labels) and lines[::2] == labels
    )
    outcomes = dict(zip(labels, lines[1::2])) if well_formed else {}
    bmc_ok = outcomes.get("assumptions") == "sat" and outcomes.get("assertions") == "unsat"
    covers_reached = sum(outcomes.get(label) == "sat" for label in labels[2:])
    cover_ok = outcomes.get("assumptions") == "sat" and covers_reached == count["$cover"]
    result.update(
        verdict="PASS" if bmc_ok and cover_ok else "FAIL",
        assertion_verdict="PASS" if bmc_ok else "FAIL",
        cover_verdict="PASS" if cover_ok else "FAIL",
        assertion_solver=f"{solver} via affine-normalized Yosys combinational netlist",
        cover_solver=f"{solver} via affine-normalized Yosys combinational netlist",
        netlist_path=str(netlist),
        smt2_path=str(formula),
        formal_cell_counts=count,
        outcomes=outcomes,
        bmc=dict(command=query["command"], returncode=query["returncode"],
                 timed_out=query["timed_out"], status="PASS" if bmc_ok else "FAIL",
                 elapsed_sec=query["elapsed_sec"], log_tail=lines[-12:],
                 stderr_tail=query["stderr"].strip().splitlines()[-12:]),
        cover=dict(covers_reached=covers_reached, covers_total=count["$cover"],
                   min_expected_covers=spec.min_expected_covers, status="PASS" if cover_ok else "FAIL"),
    )
    return result


def run_formal_harness(
    spec: FormalHarnessSpec,
    repo_root: Path,
    work_dir: Path,
    yosys_bin: str,
    smtbmc_bin: str,
    solver: str,
    timeout_sec: int,
    elab_only: bool,
    env: dict[str, str],
) -> dict[str, Any]:
    if spec.bmc_depth < 2 and spec.assert_mode not in ("yosys_sat_comb", "yosys_affine_comb"):
        raise ValueError(f"Non-vacuous formal requires bmc_depth >= 2 (got {spec.bmc_depth})")

    harness_dir = work_dir / spec.harness_id
    harness_dir.mkdir(parents=True, exist_ok=True)
    smt2_assert_path = harness_dir / f"{spec.harness_id}.smt2"
    smt2_cover_path = harness_dir / f"{spec.harness_id}_cover.smt2"
    rtlil_cover_path = harness_dir / f"{spec.harness_id}_cover.il"

    read_cmd = build_read_slang_cmd(
        sources=spec.sources,
        include_dirs=spec.include_dirs,
        defines=spec.defines,
        top_module=spec.top_module,
        chparams=spec.chparams,
    )

    result: dict[str, Any] = {
        "harness_id": spec.harness_id,
        "top_module": spec.top_module,
        "bmc_depth": spec.bmc_depth,
        "cover_depth": spec.cover_depth,
        "params": {k: int(v) if v.isdigit() else v for k, v in spec.chparams},
        "properties": list(spec.properties),
    }

    if elab_only:
        elab_script = f"{read_cmd}; prep -top {shlex.quote(spec.top_module)}; check -assert"
        e_res = run_subprocess([yosys_bin, "-q", "-p", elab_script], cwd=repo_root, timeout_sec=timeout_sec, env=env)
        result["yosys_returncode"] = e_res["returncode"]
        result["yosys_elapsed_sec"] = e_res["elapsed_sec"]
        result["verdict"] = "PASS_ELAB_ONLY" if (e_res["returncode"] == 0 and not e_res["timed_out"]) else "FAIL"
        if result["verdict"] != "PASS_ELAB_ONLY":
            result["yosys_stderr_tail"] = e_res["stderr"].strip().splitlines()[-15:]
        return result

    if spec.assert_mode == "yosys_affine_comb":
        return run_affine_comb(spec, result, read_cmd, repo_root, harness_dir,
                               yosys_bin, solver, timeout_sec, env)

    # 1. Assertion Bounded Model Check
    if spec.assert_mode == "smtbmc_unroll":
        assert_script = (
            f"{read_cmd}; "
            f"prep -top {shlex.quote(spec.top_module)}; "
            f"flatten; memory_map; async2sync; chformal -cover -remove; chformal -lower; "
            f"select -assert-any t:$assert; opt -fast; dffunmap; "
            f"write_smt2 {shlex.quote(str(smt2_assert_path))}"
        )
        y_res = run_subprocess([yosys_bin, "-q", "-p", assert_script], cwd=repo_root, timeout_sec=timeout_sec, env=env)
        result["yosys_returncode"] = y_res["returncode"]
        result["yosys_elapsed_sec"] = y_res["elapsed_sec"]
        result["smt2_path"] = str(smt2_assert_path)
        if y_res["returncode"] != 0 or y_res["timed_out"]:
            result["verdict"] = "FAIL"
            result["stage_failed"] = "yosys_elaboration"
            result["yosys_stderr_tail"] = y_res["stderr"].strip().splitlines()[-15:]
            return result

        bmc_cmd = [
            smtbmc_bin,
            "-s", solver,
            "--unroll",
            "-t", str(spec.bmc_depth),
            "--noprogress",
            "--dump-vcd", str(harness_dir / f"{spec.harness_id}_cex.vcd"),
            str(smt2_assert_path),
        ]
        bmc_res = run_subprocess(bmc_cmd, cwd=repo_root, timeout_sec=timeout_sec, env=env)
        bmc_status = parse_smtbmc_status(bmc_res["stdout"])
        steps_checked = len(re.findall(r"Checking assertions in step", bmc_res["stdout"]))
        bmc_ok = (bmc_res["returncode"] == 0) and (not bmc_res["timed_out"]) and (bmc_status == "PASS")
        result["assertion_solver"] = f"yosys-smtbmc -s {solver} --unroll -t {spec.bmc_depth}"
        result["assertion_verdict"] = "PASS" if bmc_ok else "FAIL"
        result["assertion_elapsed_sec"] = bmc_res["elapsed_sec"]
        result["bmc"] = {
            "command": bmc_res["command"],
            "returncode": bmc_res["returncode"],
            "elapsed_sec": bmc_res["elapsed_sec"],
            "timed_out": bmc_res["timed_out"],
            "steps_checked": steps_checked,
            "status": bmc_status,
            "stderr_tail": bmc_res["stderr"].strip().splitlines()[-10:],
            "log_tail": bmc_res["stdout"].strip().splitlines()[-10:],
        }
    else:
        if spec.assert_mode == "yosys_sat_comb":
            sat_flag = "-set-assumes -prove-asserts -verify"
            solver_desc = f"yosys sat {sat_flag}"
        elif spec.assert_mode == "yosys_sat_seq":
            sat_flag = f"-set-assumes -prove-asserts -verify -seq {spec.bmc_depth}"
            solver_desc = f"yosys sat {sat_flag}"
        else:
            sat_flag = f"-tempinduct-baseonly -maxsteps {spec.bmc_depth} -set-assumes -prove-asserts -verify"
            solver_desc = f"yosys sat {sat_flag}"

        assert_script = (
            f"{read_cmd}; "
            f"prep -top {shlex.quote(spec.top_module)}; "
            f"flatten; memory_map; async2sync; dffunmap; chformal -cover -remove; chformal -lower; "
            f"select -assert-any t:$assert; opt -fast; "
            f"sat {sat_flag}"
        )
        bmc_res = run_subprocess([yosys_bin, "-p", assert_script], cwd=repo_root, timeout_sec=timeout_sec, env=env)
        bmc_ok = (
            (bmc_res["returncode"] == 0)
            and (not bmc_res["timed_out"])
            and ("SUCCESS!" in bmc_res["stdout"])
        )
        bmc_status = "PASS" if bmc_ok else "FAIL"
        result["yosys_returncode"] = bmc_res["returncode"]
        result["yosys_elapsed_sec"] = bmc_res["elapsed_sec"]
        result["assertion_solver"] = solver_desc
        result["assertion_verdict"] = bmc_status
        result["assertion_elapsed_sec"] = bmc_res["elapsed_sec"]
        result["bmc"] = {
            "command": bmc_res["command"],
            "returncode": bmc_res["returncode"],
            "elapsed_sec": bmc_res["elapsed_sec"],
            "timed_out": bmc_res["timed_out"],
            "steps_checked": spec.bmc_depth,
            "status": bmc_status,
            "stderr_tail": bmc_res["stderr"].strip().splitlines()[-10:],
            "log_tail": bmc_res["stdout"].strip().splitlines()[-10:],
        }

    # 2. Cover Reachability Check
    cover_ok = True
    if spec.run_cover:
        if spec.cover_mode == "smtbmc_unroll":
            cov_script = (
                f"{read_cmd}; "
                f"prep -top {shlex.quote(spec.top_module)}; "
                f"flatten; memory_map; async2sync; chformal -assert -remove; "
                f"dump -o {shlex.quote(str(rtlil_cover_path))}; "
                f"chformal -lower; opt -fast; dffunmap; "
                f"write_smt2 {shlex.quote(str(smt2_cover_path))}"
            )
            cy_res = run_subprocess([yosys_bin, "-q", "-p", cov_script], cwd=repo_root, timeout_sec=timeout_sec, env=env)
            covers_total = count_cover_cells_from_rtlil(rtlil_cover_path)
            if cy_res["returncode"] != 0 or cy_res["timed_out"] or covers_total < spec.min_expected_covers:
                cover_ok = False
                cov_elapsed = cy_res["elapsed_sec"]
                cov_status = "FAIL"
                covers_reached = 0
                cov_cmd_str = cy_res["command"]
                cov_rc = cy_res["returncode"] if cy_res["returncode"] != 0 else 1
                cov_to = cy_res["timed_out"]
                cov_tail = cy_res["stderr"].strip().splitlines()[-10:]
            else:
                cov_cmd = [
                    smtbmc_bin,
                    "-s", solver,
                    "--unroll",
                    "-c",
                    "-t", str(spec.cover_depth),
                    "--noprogress",
                    str(smt2_cover_path),
                ]
                cov_res = run_subprocess(cov_cmd, cwd=repo_root, timeout_sec=timeout_sec, env=env)
                cov_status = parse_smtbmc_status(cov_res["stdout"])
                reached_matches = re.findall(r"Reached cover statement", cov_res["stdout"])
                covers_reached = len(reached_matches)
                cover_ok = (
                    (cov_res["returncode"] == 0)
                    and (not cov_res["timed_out"])
                    and (cov_status == "PASS")
                    and (covers_reached == covers_total)
                    and (covers_reached >= spec.min_expected_covers)
                )
                cov_elapsed = round(cy_res["elapsed_sec"] + cov_res["elapsed_sec"], 3)
                cov_cmd_str = cov_res["command"]
                cov_rc = cov_res["returncode"]
                cov_to = cov_res["timed_out"]
                cov_tail = cov_res["stdout"].strip().splitlines()[-12:]

            result["cover_solver"] = f"yosys-smtbmc -s {solver} --unroll -c -t {spec.cover_depth}"
        else:
            cov_seq = int(spec.cover_depth)
            dump_script = (
                f"{read_cmd}; "
                f"prep -top {shlex.quote(spec.top_module)}; "
                f"flatten; memory_map; async2sync; dffunmap; chformal -assert -remove; opt -fast; "
                f"dump -o {shlex.quote(str(rtlil_cover_path))}"
            )
            dump_res = run_subprocess([yosys_bin, "-q", "-p", dump_script], cwd=repo_root, timeout_sec=timeout_sec, env=env)
            covers: list[tuple[str, str, str]] = []
            cover_parse_error = None
            if dump_res["returncode"] == 0 and rtlil_cover_path.exists():
                il_text = rtlil_cover_path.read_text(encoding="utf-8")
                try:
                    covers = parse_rtlil_sat_covers(il_text)
                except ValueError as exc:
                    cover_parse_error = str(exc)
            covers_total = len(covers)

            if not covers or covers_total < spec.min_expected_covers:
                cover_ok = False
                cov_elapsed = dump_res["elapsed_sec"]
                cov_status = "FAIL"
                covers_reached = 0
                cov_cmd_str = dump_res["command"]
                cov_rc = dump_res["returncode"] if dump_res["returncode"] != 0 else 1
                cov_to = dump_res["timed_out"]
                cov_tail = dump_res["stderr"].strip().splitlines()[-10:]
                if cover_parse_error is not None:
                    cov_tail.append(cover_parse_error)
            else:
                sat_cmds = [
                    f"sat -set-assumes -set-at {cov_seq} {en} 1 -set-at {cov_seq} {a} 1 -seq {cov_seq}"
                    for _, a, en in covers
                ]
                cov_script = (
                    f"read_rtlil {shlex.quote(str(rtlil_cover_path))}; chformal -cover -remove; "
                    + "; ".join(sat_cmds)
                )
                cov_res = run_subprocess([yosys_bin, "-p", cov_script], cwd=repo_root, timeout_sec=timeout_sec, env=env)
                solved_cnt, covers_reached = parse_sat_cover_results(cov_res["stdout"])
                cover_ok = (
                    (cov_res["returncode"] == 0)
                    and (not cov_res["timed_out"])
                    and (solved_cnt == covers_total)
                    and (covers_reached == covers_total)
                    and (covers_reached >= spec.min_expected_covers)
                )
                cov_status = "PASS" if cover_ok else "FAIL"
                cov_elapsed = round(dump_res["elapsed_sec"] + cov_res["elapsed_sec"], 3)
                cov_cmd_str = cov_res["command"]
                cov_rc = cov_res["returncode"]
                cov_to = cov_res["timed_out"]
                cov_tail = (cov_res["stdout"] + "\n" + cov_res["stderr"]).strip().splitlines()[-10:]

            result["cover_solver"] = f"yosys sat -set-assumes -set-at {cov_seq} EN=1,A=1 -seq {cov_seq} ({covers_total} covers)"

        result["cover_verdict"] = "PASS" if cover_ok else "FAIL"
        result["cover_elapsed_sec"] = cov_elapsed
        result["cover"] = {
            "command": cov_cmd_str,
            "returncode": cov_rc,
            "elapsed_sec": cov_elapsed,
            "timed_out": cov_to,
            "covers_total": covers_total,
            "covers_reached": covers_reached,
            "min_expected_covers": spec.min_expected_covers,
            "status": cov_status,
            "log_tail": cov_tail,
        }

    result["verdict"] = "PASS" if (bmc_ok and cover_ok) else "FAIL"
    return result


def run_synth_smoke(
    spec: SynthSmokeSpec,
    repo_root: Path,
    yosys_bin: str,
    timeout_sec: int,
    env: dict[str, str],
) -> dict[str, Any]:
    read_cmd = build_read_slang_cmd(
        sources=spec.sources,
        include_dirs=spec.include_dirs,
        defines=spec.defines,
        top_module=spec.module_name,
        chparams=spec.chparams,
    )
    yosys_script = (
        f"{read_cmd}; "
        f"synth -top {shlex.quote(spec.module_name)}; "
        f"check -assert; "
        f"stat"
    )
    s_res = run_subprocess(
        [yosys_bin, "-p", yosys_script],
        cwd=repo_root,
        timeout_sec=timeout_sec,
        env=env,
    )
    stats = parse_synth_stats(s_res["stdout"])
    verdict = "PASS" if (s_res["returncode"] == 0 and not s_res["timed_out"]) else "FAIL"
    entry: dict[str, Any] = {
        "module": spec.module_name,
        "params": {k: int(v) if v.isdigit() else v for k, v in spec.chparams},
        "command": yosys_script,
        "verdict": verdict,
        "returncode": s_res["returncode"],
        "timed_out": s_res["timed_out"],
        "elapsed_sec": s_res["elapsed_sec"],
        "stats": stats,
    }
    if verdict != "PASS":
        entry["stderr_tail"] = s_res["stderr"].strip().splitlines()[-15:]
    return entry


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yosys", default=os.environ.get("YOSYS_BIN", DEFAULT_YOSYS))
    parser.add_argument("--smtbmc", default=os.environ.get("YOSYS_SMTBMC_BIN", DEFAULT_SMTBMC))
    parser.add_argument("--solver", default=DEFAULT_SOLVER)
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK_DIR)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--config-hw", type=Path, help="Directory containing configure-generated RTL headers")
    parser.add_argument("--target", action="append", default=[], help="Filter specific formal harness_id or synth module")
    parser.add_argument("--synth-only", action="store_true", help="Run only leaf Yosys synthesis smokes")
    parser.add_argument("--elab-only", action="store_true", help="Run only fast Yosys Slang elaboration checks")
    parser.add_argument("--skip-synth", action="store_true", help="Skip leaf Yosys synthesis smokes")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC)
    args = parser.parse_args(argv)
    if args.config_hw is not None and not args.config_hw.is_dir():
        parser.error(f"--config-hw is not a directory: {args.config_hw}")
    return args


def resolve_tool_env(yosys_bin: str) -> dict[str, str]:
    env = os.environ.copy()
    yosys_dir = str(Path(yosys_bin).resolve().parent)
    if yosys_dir not in env.get("PATH", ""):
        env["PATH"] = f"{yosys_dir}:{env.get('PATH', '')}"
    return env


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    repo_root = Path(__file__).resolve().parents[4]
    args.work_dir.mkdir(parents=True, exist_ok=True)
    out_dir = args.out_dir if args.out_dir.is_absolute() else (repo_root / args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    env = resolve_tool_env(args.yosys)

    yosys_ver_res = run_subprocess([args.yosys, "-V"], cwd=repo_root, timeout_sec=30, env=env)
    z3_ver_res = run_subprocess([args.solver, "--version"], cwd=repo_root, timeout_sec=30, env=env)

    selected_harnesses = list(FORMAL_HARNESS_SPECS)
    selected_synths = list(SYNTH_SMOKE_SPECS)
    if args.target:
        wanted = set(args.target)
        selected_harnesses = [h for h in FORMAL_HARNESS_SPECS if h.harness_id in wanted]
        selected_synths = [s for s in SYNTH_SMOKE_SPECS if s.module_name in wanted]
        if not selected_harnesses and not selected_synths:
            print(f"No formal harnesses or synth targets matched {sorted(wanted)}", file=sys.stderr)
            return 2

    if args.config_hw is not None:
        config_hw = args.config_hw.resolve()
        selected_harnesses = [replace(spec, include_dirs=(str(config_hw), *spec.include_dirs[1:])) for spec in selected_harnesses]
        selected_synths = [replace(spec, include_dirs=(str(config_hw), *spec.include_dirs[1:])) for spec in selected_synths]

    formal_results: list[dict[str, Any]] = []
    overall_pass = True

    if not args.synth_only:
        for spec in selected_harnesses:
            print(f"[RUN  ] {spec.harness_id} (top={spec.top_module}, bmc={spec.bmc_depth}, cov={spec.cover_depth})")
            res = run_formal_harness(
                spec=spec,
                repo_root=repo_root,
                work_dir=args.work_dir,
                yosys_bin=args.yosys,
                smtbmc_bin=args.smtbmc,
                solver=args.solver,
                timeout_sec=args.timeout,
                elab_only=args.elab_only,
                env=env,
            )
            formal_results.append(res)
            if res["verdict"] not in ("PASS", "PASS_ELAB_ONLY"):
                overall_pass = False
            cov_str = ""
            if "cover" in res:
                cov_str = f", covers={res['cover']['covers_reached']}/{res['cover']['covers_total']}"
            print(f"[{res['verdict']:4s}] {spec.harness_id} ({res['yosys_elapsed_sec']}s elab{cov_str})")

    synth_results: list[dict[str, Any]] = []
    if not args.skip_synth and not args.elab_only:
        for s_spec in selected_synths:
            print(f"[SYNTH] {s_spec.module_name}")
            s_entry = run_synth_smoke(
                spec=s_spec,
                repo_root=repo_root,
                yosys_bin=args.yosys,
                timeout_sec=args.timeout,
                env=env,
            )
            synth_results.append(s_entry)
            if s_entry["verdict"] != "PASS":
                overall_pass = False
            print(f"[{s_entry['verdict']:4s}] synth {s_spec.module_name} ({s_entry['elapsed_sec']}s)")

    summary = {
        "schema_version": 1,
        "wave_id": "W15",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "yosys_version": yosys_ver_res["stdout"].strip(),
        "solver": args.solver,
        "solver_version": z3_ver_res["stdout"].strip(),
        "work_dir": str(args.work_dir),
        "elab_only": args.elab_only,
        "synth_only": args.synth_only,
        "overall_verdict": "PASS" if overall_pass else "FAIL",
        "formal_harnesses": formal_results,
        "synth_smoke": synth_results,
    }

    out_json = out_dir / "formal_results.json"
    out_json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Summary written to {out_json}")
    return 0 if overall_pass else 1


if __name__ == "__main__":
    sys.exit(main())
