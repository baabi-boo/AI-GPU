# SPDX-License-Identifier: Apache-2.0
"""Out-of-tree Verilator DV and SVA runner for NoC, L2/SLC MOESI, and UCIe 2.0."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time


REPO_ROOT = Path(__file__).resolve().parents[4]
RTL_ROOT = REPO_ROOT / "hw/rtl"
DV_SIM_DIR = Path(__file__).resolve().parent
BUILD_CFG_HW = Path("/home/antigravity/vortex_builds/build64_b2/hw")
GENERATED_HEADERS = ("VX_config.vh", "VX_types.vh")
VERILATOR_VLT = REPO_ROOT / "hw/unittest/verilator.vlt.in"
DEFAULT_BUILD_DIR = Path("/home/antigravity/vortex_builds/w15_dv_sim")
DEFAULT_OUT_DIR = REPO_ROOT / "docs/project/evidence/b2-wave-15"

COMMON_PKGS = [
    str(RTL_ROOT / "noc/VX_noc_pkg.sv"),
    str(RTL_ROOT / "coherence/VX_l2_moesi_pkg.sv"),
    str(RTL_ROOT / "ucie/VX_ucie_pkg.sv"),
    str(RTL_ROOT / "ucie/VX_p2_coh_bridge_pkg.sv"),
]

COMMON_INC = [
    f"-I{RTL_ROOT}",
    f"-I{RTL_ROOT}/libs",
    f"-I{RTL_ROOT}/interfaces",
    f"-I{RTL_ROOT}/noc",
    f"-I{RTL_ROOT}/noc/router",
    f"-I{RTL_ROOT}/noc/fabric",
    f"-I{RTL_ROOT}/noc/qos_coll",
    f"-I{RTL_ROOT}/coherence",
    f"-I{RTL_ROOT}/coherence/l2_slc",
    f"-I{RTL_ROOT}/coherence/l2_ext",
    f"-I{RTL_ROOT}/coherence/dir",
    f"-I{RTL_ROOT}/coherence/dir_ext",
    f"-I{RTL_ROOT}/ucie",
    f"-I{RTL_ROOT}/ucie/link",
    f"-I{RTL_ROOT}/ucie/bridge",
    f"-I{RTL_ROOT}/ucie/adv",
    f"-I{DV_SIM_DIR}",
]

NOC_ROUTER_RTL = [
    str(RTL_ROOT / "noc/router/VX_noc_input_vc_buf.sv"),
    str(RTL_ROOT / "noc/router/VX_noc_vc_state.sv"),
    str(RTL_ROOT / "noc/router/VX_noc_route_comp.sv"),
    str(RTL_ROOT / "noc/router/VX_noc_mcast_fork.sv"),
    str(RTL_ROOT / "noc/router/VX_noc_qos_arbiter.sv"),
    str(RTL_ROOT / "noc/router/VX_noc_vc_alloc.sv"),
    str(RTL_ROOT / "noc/router/VX_noc_sw_alloc.sv"),
    str(RTL_ROOT / "noc/router/VX_noc_xbar.sv"),
    str(RTL_ROOT / "noc/router/VX_noc_credit_ctrl.sv"),
    str(RTL_ROOT / "noc/router/VX_noc_escape_vc_ctrl.sv"),
    str(RTL_ROOT / "noc/router/VX_noc_flit_latch.sv"),
    str(RTL_ROOT / "noc/router/VX_noc_router_telemetry.sv"),
    str(RTL_ROOT / "noc/router/VX_noc_router_top.sv"),
]

NOC_QOS_RTL = [
    str(RTL_ROOT / "noc/qos_coll/VX_noc_coll_tree_engine.sv"),
    str(RTL_ROOT / "noc/qos_coll/VX_noc_adaptive_advisor.sv"),
    str(RTL_ROOT / "noc/qos_coll/VX_noc_token_bucket.sv"),
    str(RTL_ROOT / "noc/qos_coll/VX_noc_pkt_rob.sv"),
    str(RTL_ROOT / "noc/qos_coll/VX_noc_age_matrix.sv"),
    str(RTL_ROOT / "noc/qos_coll/VX_noc_congestion_ctrl.sv"),
    str(RTL_ROOT / "noc/qos_coll/VX_noc_trace_capture.sv"),
    str(RTL_ROOT / "noc/qos_coll/VX_noc_adv_fabric_ext.sv"),
]

NOC_FABRIC_RTL = [
    str(RTL_ROOT / "noc/fabric/VX_noc_flit_ecc_enc.sv"),
    str(RTL_ROOT / "noc/fabric/VX_noc_flit_ecc_dec.sv"),
    str(RTL_ROOT / "noc/fabric/VX_noc_coh_bridge.sv"),
    str(RTL_ROOT / "noc/fabric/VX_noc_niu_tx.sv"),
    str(RTL_ROOT / "noc/fabric/VX_noc_niu_rx.sv"),
    str(RTL_ROOT / "noc/fabric/VX_noc_link_pipe.sv"),
    str(RTL_ROOT / "noc/fabric/VX_noc_deadlock_wdt.sv"),
    str(RTL_ROOT / "noc/fabric/VX_noc_perf_mon.sv"),
    str(RTL_ROOT / "noc/fabric/VX_noc_mesh_top.sv"),
]

L2_SLC_RTL = [
    str(RTL_ROOT / "coherence/l2_slc/VX_l2_slice_hash_router.sv"),
    str(RTL_ROOT / "coherence/l2_slc/VX_l2_ecc_enc.sv"),
    str(RTL_ROOT / "coherence/l2_slc/VX_l2_ecc_dec.sv"),
    str(RTL_ROOT / "coherence/l2_slc/VX_l2_tag_array.sv"),
    str(RTL_ROOT / "coherence/l2_slc/VX_l2_data_bank.sv"),
    str(RTL_ROOT / "coherence/l2_slc/VX_l2_bank_arbiter.sv"),
    str(RTL_ROOT / "coherence/l2_slc/VX_l2_repl_policy.sv"),
    str(RTL_ROOT / "coherence/l2_slc/VX_l2_mshr_table.sv"),
    str(RTL_ROOT / "coherence/l2_slc/VX_l2_wb_buffer.sv"),
    str(RTL_ROOT / "coherence/l2_slc/VX_l2_ecc_scrubber.sv"),
    str(RTL_ROOT / "coherence/l2_slc/VX_l2_atomic_fp_alu.sv"),
    str(RTL_ROOT / "coherence/l2_slc/VX_l2_atomic_int_alu.sv"),
    str(RTL_ROOT / "coherence/l2_slc/VX_l2_slc_datapath_top.sv"),
]

L2_EXT_RTL = [
    str(RTL_ROOT / "coherence/l2_ext/VX_l2_stride_prefetcher.sv"),
    str(RTL_ROOT / "coherence/l2_ext/VX_l2_line_codec.sv"),
    str(RTL_ROOT / "coherence/l2_ext/VX_l2_mig_way_ctrl.sv"),
    str(RTL_ROOT / "coherence/l2_ext/VX_l2_barrier_coll_seq.sv"),
    str(RTL_ROOT / "coherence/l2_ext/VX_l2_fp_kahan_reduce.sv"),
    str(RTL_ROOT / "coherence/l2_ext/VX_l2_victim_cache.sv"),
    str(RTL_ROOT / "coherence/l2_ext/VX_l2_ecc_hist_log.sv"),
    str(RTL_ROOT / "coherence/l2_ext/VX_l2_slc_adv_ext.sv"),
]

DIR_EXT_RTL = [
    str(RTL_ROOT / "coherence/dir_ext/VX_l2_coarse_dir_ovf.sv"),
    str(RTL_ROOT / "coherence/dir_ext/VX_l2_fair_prog_arb.sv"),
    str(RTL_ROOT / "coherence/dir_ext/VX_l2_spec_snoop_pred.sv"),
    str(RTL_ROOT / "coherence/dir_ext/VX_l2_dir_scrubber.sv"),
    str(RTL_ROOT / "coherence/dir_ext/VX_l2_proto_checker.sv"),
    str(RTL_ROOT / "coherence/dir_ext/VX_l2_d2d_dir_proxy_tbl.sv"),
    str(RTL_ROOT / "coherence/dir_ext/VX_l2_coh_latency_hist.sv"),
    str(RTL_ROOT / "coherence/dir_ext/VX_l2_dir_adv_ext.sv"),
]

MOESI_DIR_RTL = [
    str(RTL_ROOT / "coherence/dir/VX_l2_dir_sram.sv"),
    str(RTL_ROOT / "coherence/dir/VX_l2_snoop_filter.sv"),
    str(RTL_ROOT / "coherence/dir/VX_l2_sharer_tracker.sv"),
    str(RTL_ROOT / "coherence/dir/VX_l2_coh_order_q.sv"),
    str(RTL_ROOT / "coherence/dir/VX_l2_moesi_fsm.sv"),
    str(RTL_ROOT / "coherence/dir/VX_l2_snp_gen.sv"),
    str(RTL_ROOT / "coherence/dir/VX_l2_ack_collector.sv"),
    str(RTL_ROOT / "coherence/dir/VX_l2_race_resolver.sv"),
    str(RTL_ROOT / "coherence/dir/VX_l2_dir_perf_mon.sv"),
    str(RTL_ROOT / "coherence/dir/VX_l2_coh_slice_top.sv"),
    str(RTL_ROOT / "coherence/dir/VX_l2_moesi_cluster_top.sv"),
]

UCIE_ADV_RTL = [
    str(RTL_ROOT / "ucie/adv/VX_ucie_rs_fec_enc.sv"),
    str(RTL_ROOT / "ucie/adv/VX_ucie_rs_fec_dec.sv"),
    str(RTL_ROOT / "ucie/adv/VX_ucie_lane_repair.sv"),
    str(RTL_ROOT / "ucie/adv/VX_ucie_bw_shaper.sv"),
    str(RTL_ROOT / "ucie/adv/VX_ucie_flit_auth.sv"),
    str(RTL_ROOT / "ucie/adv/VX_ucie_d2d_ts_sync.sv"),
    str(RTL_ROOT / "ucie/adv/VX_ucie_link_diag_mon.sv"),
    str(RTL_ROOT / "ucie/adv/VX_ucie_adv_ext.sv"),
]

UCIE_LINK_RTL = [
    str(RTL_ROOT / "ucie/link/VX_ucie_scrambler.sv"),
    str(RTL_ROOT / "ucie/link/VX_ucie_sb_ctrl.sv"),
    str(RTL_ROOT / "ucie/link/VX_ucie_ltssm_fsm.sv"),
    str(RTL_ROOT / "ucie/link/VX_ucie_credit_mgr.sv"),
    str(RTL_ROOT / "ucie/link/VX_ucie_fdi_adapter.sv"),
    str(RTL_ROOT / "ucie/link/VX_ucie_flit_framer.sv"),
    str(RTL_ROOT / "ucie/link/VX_ucie_flit_deframer.sv"),
    str(RTL_ROOT / "ucie/link/VX_ucie_crc_gen.sv"),
    str(RTL_ROOT / "ucie/link/VX_ucie_crc_chk.sv"),
    str(RTL_ROOT / "ucie/link/VX_ucie_replay_buf.sv"),
    str(RTL_ROOT / "ucie/link/VX_ucie_ack_nak_ctrl.sv"),
    str(RTL_ROOT / "ucie/link/VX_ucie_lane_deskew.sv"),
    str(RTL_ROOT / "ucie/link/VX_ucie_rdi_adapter.sv"),
    str(RTL_ROOT / "ucie/link/VX_ucie_d2d_top.sv"),
]

UCIE_BRIDGE_RTL = [
    str(RTL_ROOT / "ucie/bridge/VX_ucie_d2d_interleave.sv"),
    str(RTL_ROOT / "ucie/bridge/VX_ucie_home_proxy.sv"),
    str(RTL_ROOT / "ucie/bridge/VX_p2_noc_l2_ucie_adapter.sv"),
    str(RTL_ROOT / "ucie/bridge/VX_p2_coherent_soc_top.sv"),
]

SVA_RTL = [
    str(DV_SIM_DIR / "VX_noc_sva_monitors.sv"),
    str(DV_SIM_DIR / "VX_moesi_sva_monitors.sv"),
    str(DV_SIM_DIR / "VX_ucie_sva_monitors.sv"),
    str(DV_SIM_DIR / "VX_p2_coh_sva_wrap.sv"),
]

FULL_SOC_RTL = (
    NOC_ROUTER_RTL
    + NOC_QOS_RTL
    + NOC_FABRIC_RTL
    + L2_SLC_RTL
    + L2_EXT_RTL
    + DIR_EXT_RTL
    + MOESI_DIR_RTL
    + UCIE_ADV_RTL
    + UCIE_LINK_RTL
    + UCIE_BRIDGE_RTL
)

LINT_TARGETS: dict[str, dict[str, object]] = {
    "noc_router": {
        "top": "VX_noc_router_top",
        "params": ["-GMESH_X=2", "-GMESH_Y=4", "-GROUTER_X=0", "-GROUTER_Y=1"],
        "rtl": NOC_ROUTER_RTL,
    },
    "noc_mesh": {
        "top": "VX_noc_mesh_top",
        "params": ["-GMESH_X=2", "-GMESH_Y=2"],
        "rtl": NOC_ROUTER_RTL + NOC_QOS_RTL + NOC_FABRIC_RTL,
    },
    "l2_slc_datapath": {
        "top": "VX_l2_slc_datapath_top",
        "params": [],
        "rtl": L2_SLC_RTL,
    },
    "l2_moesi_cluster": {
        "top": "VX_l2_moesi_cluster_top",
        "params": ["-GNUM_SLICES=4"],
        "rtl": L2_SLC_RTL + L2_EXT_RTL + DIR_EXT_RTL + MOESI_DIR_RTL,
    },
    "ucie_d2d_link": {
        "top": "VX_ucie_d2d_top",
        "params": [],
        "rtl": UCIE_ADV_RTL + UCIE_LINK_RTL,
    },
    "p2_coherent_soc": {
        "top": "VX_p2_coherent_soc_top",
        "params": ["-GMESH_X=2", "-GMESH_Y=2", "-GNUM_SLICES=4"],
        "rtl": FULL_SOC_RTL,
    },
    "p2_coh_sva_wrap": {
        "top": "VX_p2_coh_sva_wrap",
        "params": ["-GMESH_X=2", "-GMESH_Y=2", "-GNUM_SLICES=4"],
        "rtl": FULL_SOC_RTL + SVA_RTL,
    },
}

SIM_TARGETS: dict[str, dict[str, object]] = {
    "noc_router": {
        "top": "VX_noc_router_top",
        "tb": "tb_noc_router.cpp",
        "params": ["-GMESH_X=2", "-GMESH_Y=4", "-GROUTER_X=0", "-GROUTER_Y=1"],
        "rtl": NOC_ROUTER_RTL,
    },
    "noc_mesh": {
        "top": "VX_noc_mesh_top",
        "tb": "tb_noc_mesh.cpp",
        "params": ["-GMESH_X=2", "-GMESH_Y=2"],
        "rtl": NOC_ROUTER_RTL + NOC_QOS_RTL + NOC_FABRIC_RTL,
    },
    "l2_slc_datapath": {
        "top": "VX_l2_slc_datapath_top",
        "tb": "tb_l2_slc_datapath.cpp",
        "params": [],
        "rtl": L2_SLC_RTL,
    },
    "moesi_coherence": {
        "top": "VX_l2_moesi_cluster_top",
        "tb": "tb_moesi_coherence.cpp",
        "params": ["-GNUM_SLICES=4"],
        "rtl": L2_SLC_RTL + L2_EXT_RTL + DIR_EXT_RTL + MOESI_DIR_RTL,
    },
    "ucie_d2d_link": {
        "top": "VX_ucie_d2d_top",
        "tb": "tb_ucie_d2d_link.cpp",
        "params": [],
        "rtl": UCIE_ADV_RTL + UCIE_LINK_RTL,
    },
    "dual_die_mesh_stress": {
        "top": "VX_p2_coherent_soc_top",
        "tb": "tb_dual_die_mesh_stress.cpp",
        "params": ["-GMESH_X=2", "-GMESH_Y=2", "-GNUM_SLICES=4"],
        "rtl": FULL_SOC_RTL,
    },
    "p2_sva_integration": {
        "top": "VX_p2_coh_sva_wrap",
        "tb": "tb_p2_sva_integration.cpp",
        "params": ["-GMESH_X=2", "-GMESH_Y=2", "-GNUM_SLICES=4"],
        "rtl": FULL_SOC_RTL + SVA_RTL,
    },
}


def _newest_src_mtime(paths: list[str]) -> float:
    newest = 0.0
    for p_str in paths:
        p = Path(p_str)
        if p.exists():
            newest = max(newest, p.stat().st_mtime)
    return newest


def _generated_config_dir(value: str) -> Path:
    """Validate explicit input before any build/output work; never fall back."""
    if not value:
        raise argparse.ArgumentTypeError("expected a generated-header directory")
    try:
        path = Path(value).expanduser().resolve(strict=True)
        if not path.is_dir():
            raise argparse.ArgumentTypeError(f"not a directory: {path}")
        for name in GENERATED_HEADERS:
            header = path / name
            if not header.is_file():
                raise argparse.ArgumentTypeError(f"missing generated header: {header}")
            with header.open("rb") as stream:
                if not stream.read(1):
                    raise argparse.ArgumentTypeError(f"empty generated header: {header}")
    except (OSError, RuntimeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    return path


def _reject_config_cleanup_overlap(config_dir: Path, build_dir: Path, selected: list[str]) -> None:
    """Protect explicit inputs before *any* selected target can clean its tree."""
    roots = {}
    for name in selected:
        if name not in SIM_TARGETS:  # Unknown names never reach run_sim.
            continue
        target = build_dir / name
        try:
            roots[name] = target.resolve(strict=True)
        except FileNotFoundError:  # Fresh build directories need not exist yet.
            roots[name] = target.resolve(strict=False)

    # A chain such as external header -> link in build -> external file still
    # depends on the middle link. Check actual link entries as well as endpoints.
    config_dir = config_dir.absolute()
    pending = [config_dir, *(config_dir / name for name in GENERATED_HEADERS)]
    seen: set[Path] = set()
    while pending:
        path = pending.pop()
        if path in seen:
            continue
        seen.add(path)
        entries = [path.resolve(strict=True)]
        if path != path.parent:
            pending.append(path.parent)
        if path.is_symlink():
            parent = path.parent.resolve(strict=True)
            entries.append(parent / path.name)
            pending.append(parent / os.readlink(path))
        for entry in entries:
            for name, root in roots.items():
                if entry == root or root in entry.parents:
                    raise argparse.ArgumentTypeError(
                        f"{entry} overlaps simulation cleanup root for {name!r}: {root}; "
                        "keep generated inputs outside selected target directories"
                    )


def _resolve_verilator() -> str:
    env_v = os.environ.get("VERILATOR_BIN")
    if env_v:
        return env_v
    cand = Path("/home/antigravity/tools/verilator/bin/verilator")
    if cand.exists():
        return str(cand)
    return "verilator"


def _verilator_child_env() -> dict[str, str]:
    env = dict(os.environ)
    # run_dv consumes this as the driver selector. The upstream launcher
    # uses the same name for its backend, so keep it out of the child env.
    env.pop("VERILATOR_BIN", None)
    return env


def _parse_check_counts(stdout_text: str) -> dict[str, int]:
    counts = {"checks_passed": 0, "checks_failed": 0, "sva_failures": 0}
    m_p = re.search(r"CHECKS_PASSED=(\d+)", stdout_text)
    m_f = re.search(r"CHECKS_FAILED=(\d+)", stdout_text)
    m_s = re.search(r"SVA_FAILURES=(\d+)", stdout_text)
    if m_p:
        counts["checks_passed"] = int(m_p.group(1))
    if m_f:
        counts["checks_failed"] = int(m_f.group(1))
    if m_s:
        counts["sva_failures"] = int(m_s.group(1))
    return counts


def run_lint(name: str, verilator_bin: str, *, config_dir: Path = BUILD_CFG_HW) -> dict[str, object]:
    cfg = LINT_TARGETS[name]
    top = str(cfg["top"])
    params = list(cfg["params"])  # type: ignore[arg-type]
    rtl_files = list(cfg["rtl"])  # type: ignore[arg-type]

    cmd = [
        verilator_bin,
        "--lint-only",
        "-Wall",
        "--assert",
        "-DSIMULATION",
        "-DASSERTIONS",
        "-Wno-DECLFILENAME",
        "-Wno-REDEFMACRO",
        "-DVX_CFG_XLEN=64",
        "-DVX_CFG_XLEN_64",
        "-y", str(RTL_ROOT / "libs"),
        *params,
        f"-I{config_dir}",
        *COMMON_INC,
        "--top-module", top,
        *COMMON_PKGS,
        *rtl_files,
    ]
    t0 = time.monotonic()
    print(f"[run_dv] LINT {name} ({top}) ...")
    proc = subprocess.run(cmd, cwd=REPO_ROOT, env=_verilator_child_env(),
                          capture_output=True, text=True, check=False, timeout=180)
    if proc.stdout:
        print(proc.stdout, end="")
    if proc.stderr:
        print(proc.stderr, file=sys.stderr, end="")
    return {
        "target": name,
        "top": top,
        "mode": "lint",
        "returncode": proc.returncode,
        "verdict": "PASS" if proc.returncode == 0 else "FAIL",
        "elapsed_sec": round(time.monotonic() - t0, 3),
    }


def run_sim(name: str, verilator_bin: str, build_dir: Path, clean: bool, *,
            config_dir: Path = BUILD_CFG_HW) -> dict[str, object]:
    cfg = SIM_TARGETS[name]
    top = str(cfg["top"])
    tb_cpp = str(DV_SIM_DIR / str(cfg["tb"]))
    ref_cpp = str(DV_SIM_DIR / "p2_golden_ref.cpp")
    ref_h = str(DV_SIM_DIR / "p2_golden_ref.h")
    params = list(cfg["params"])  # type: ignore[arg-type]
    rtl_files = list(cfg["rtl"])  # type: ignore[arg-type]

    target_dir = build_dir / name
    obj_dir = target_dir / "obj_dir"
    exe_path = target_dir / f"sim_{name}"

    all_sources = [*COMMON_PKGS, *rtl_files, ref_h, ref_cpp, tb_cpp]
    newest_src = _newest_src_mtime(all_sources)
    stale = (not exe_path.exists()) or (exe_path.stat().st_mtime <= newest_src)
    if clean or stale:
        if target_dir.exists():
            shutil.rmtree(target_dir)
    obj_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        verilator_bin,
        "--cc",
        "--exe",
        "--build",
        "-j", "1",
        "--assert",
        "-DASSERTIONS",
        "-DSIMULATION",
        "-Wno-DECLFILENAME",
        "-Wno-REDEFMACRO",
        "--x-initial", "unique",
        "--x-assign", "unique",
        "--output-split", "5000",
        "--output-split-cfuncs", "500",
        "-DVX_CFG_XLEN=64",
        "-DVX_CFG_XLEN_64",
        "-y", str(RTL_ROOT / "libs"),
        *params,
        f"-I{config_dir}",
        *COMMON_INC,
        "--Mdir", str(obj_dir),
        "-o", str(exe_path),
        "-CFLAGS", f"-std=c++20 -O0 -I{DV_SIM_DIR}",
        "--top-module", top,
        *COMMON_PKGS,
        *rtl_files,
        ref_cpp,
        tb_cpp,
    ]
    if VERILATOR_VLT.exists():
        cmd.insert(cmd.index("--top-module"), str(VERILATOR_VLT))

    t0 = time.monotonic()
    print(f"[run_dv] BUILD {name} ({top}) -> {exe_path} ...")
    env = _verilator_child_env()
    env.pop("MAKEFLAGS", None)
    build_rc = 0
    build_out = ""
    build_err = ""
    proc = subprocess.Popen(
        cmd,
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        build_out, build_err = proc.communicate(timeout=600)
        build_rc = proc.returncode
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, 9)
        build_out, build_err = proc.communicate()
        build_rc = 124
        print(f"[run_dv] BUILD {name} TIMED OUT after 600s (SIGKILL pg)", file=sys.stderr)
    if build_out:
        print(build_out, end="")
    if build_err:
        print(build_err, file=sys.stderr, end="")
    if build_rc != 0:
        return {
            "target": name,
            "top": top,
            "mode": "build",
            "returncode": build_rc,
            "verdict": "FAIL",
            "elapsed_sec": round(time.monotonic() - t0, 3),
        }

    if not exe_path.exists() or exe_path.stat().st_mtime <= newest_src:
        return {
            "target": name,
            "top": top,
            "mode": "build",
            "returncode": 2,
            "verdict": "FAIL",
            "error": "binary timestamp older than newest source",
            "elapsed_sec": round(time.monotonic() - t0, 3),
        }

    print(f"[run_dv] RUN {name} ...")
    run_rc = 0
    run_out = ""
    run_err = ""
    rproc = subprocess.Popen(
        [str(exe_path)],
        cwd=target_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        run_out, run_err = rproc.communicate(timeout=120)
        run_rc = rproc.returncode
    except subprocess.TimeoutExpired:
        os.killpg(rproc.pid, 9)
        run_out, run_err = rproc.communicate()
        run_rc = 124
        print(f"[run_dv] RUN {name} TIMED OUT after 120s (SIGKILL pg)", file=sys.stderr)
    if run_out:
        print(run_out, end="")
    if run_err:
        print(run_err, file=sys.stderr, end="")

    counts = _parse_check_counts(run_out)
    sva_err = "%Error" in run_err or "$error" in run_err
    if sva_err:
        counts["sva_failures"] += 1
    passed = (
        run_rc == 0
        and counts["checks_passed"] > 0
        and counts["checks_failed"] == 0
        and counts["sva_failures"] == 0
        and not sva_err
    )
    return {
        "target": name,
        "top": top,
        "mode": "sim",
        "assertions_enabled": True,
        "returncode": run_rc if passed else (run_rc or 1),
        "verdict": "PASS" if passed else "FAIL",
        "checks_passed": counts["checks_passed"],
        "checks_failed": counts["checks_failed"],
        "sva_failures": counts["sva_failures"],
        "elapsed_sec": round(time.monotonic() - t0, 3),
        "stdout_lines": [ln for ln in run_out.splitlines() if ln.strip()],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Out-of-tree Verilator DV/SVA runner for Pillar 2 NoC, L2/MOESI, and UCIe 2.0")
    parser.add_argument("--lint-only", action="store_true", help="Run Verilator lint across subsystem tops and write lint_results.json")
    parser.add_argument("--sim-only", action="store_true", help="Build and execute simulations and write sim_results.json")
    parser.add_argument("--test", default="all", help="Single target name or 'all'")
    parser.add_argument("--build-dir", type=Path, default=DEFAULT_BUILD_DIR, help="Out-of-tree build directory")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Evidence JSON output directory")
    parser.add_argument("--config-dir", metavar="DIR",
                        help="Directory containing generated VX_config.vh and VX_types.vh "
                             f"(default: {BUILD_CFG_HW}); keep inputs outside selected simulation targets")
    parser.add_argument("--clean", action="store_true", help="Force clean rebuild")
    args = parser.parse_args()

    do_lint = args.lint_only or (not args.sim_only)
    do_sim = args.sim_only or (not args.lint_only)
    sel_sim = list(SIM_TARGETS) if args.test == "all" else [args.test]
    config_dir = BUILD_CFG_HW
    if args.config_dir is not None:  # Preserve the unvalidated legacy default.
        try:
            config_dir = _generated_config_dir(args.config_dir)
            if do_sim:
                _reject_config_cleanup_overlap(Path(args.config_dir).expanduser(), args.build_dir, sel_sim)
        except (argparse.ArgumentTypeError, OSError, RuntimeError, ValueError) as exc:
            parser.error(f"--config-dir: {exc}")

    verilator_bin = _resolve_verilator()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    overall_rc = 0

    if do_lint:
        sel_lint = list(LINT_TARGETS.keys()) if args.test == "all" else [args.test]
        lint_results: list[dict[str, object]] = []
        lint_rc = 0
        for name in sel_lint:
            if name not in LINT_TARGETS:
                print(f"[run_dv] unknown lint target: {name}", file=sys.stderr)
                return 2
            res = run_lint(name, verilator_bin, config_dir=config_dir)
            lint_results.append(res)
            if int(res["returncode"]) != 0:  # type: ignore[arg-type]
                lint_rc = int(res["returncode"])  # type: ignore[arg-type]
                overall_rc = lint_rc
                break
        lint_payload = {
            "schema_version": 1,
            "lint_only": True,
            "overall_verdict": "PASS" if lint_rc == 0 else "FAIL",
            "targets": lint_results,
        }
        (args.out_dir / "lint_results.json").write_text(json.dumps(lint_payload, indent=2) + "\n", encoding="utf-8")
        if lint_rc != 0:
            return lint_rc

    if do_sim:
        sim_results: list[dict[str, object]] = []
        sim_rc = 0
        for name in sel_sim:
            if name not in SIM_TARGETS:
                print(f"[run_dv] unknown sim target: {name}", file=sys.stderr)
                return 2
            res = run_sim(name, verilator_bin, args.build_dir, args.clean, config_dir=config_dir)
            sim_results.append(res)
            if res["verdict"] != "PASS":
                sim_rc = int(res["returncode"]) or 1  # type: ignore[arg-type]
                overall_rc = sim_rc
                break
        total_passed = sum(int(r.get("checks_passed", 0)) for r in sim_results)  # type: ignore[arg-type]
        total_failed = sum(int(r.get("checks_failed", 0)) for r in sim_results)  # type: ignore[arg-type]
        total_sva_fail = sum(int(r.get("sva_failures", 0)) for r in sim_results)  # type: ignore[arg-type]
        sim_payload = {
            "schema_version": 1,
            "lint_only": False,
            "overall_verdict": "PASS" if sim_rc == 0 else "FAIL",
            "total_checks_passed": total_passed,
            "total_checks_failed": total_failed,
            "total_sva_failures": total_sva_fail,
            "targets": sim_results,
        }
        (args.out_dir / "sim_results.json").write_text(json.dumps(sim_payload, indent=2) + "\n", encoding="utf-8")
        if sim_rc != 0:
            return sim_rc

    print("[run_dv] ALL PASSED")
    return overall_rc


if __name__ == "__main__":
    raise SystemExit(main())
