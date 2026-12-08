#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh modeled P119 gate for a paid drain before one no-owner lower GETS.

This optional profile keeps actual local order, directory and sharer
authority and a read/write-distinguished backing path. No upper coherent
traffic, default SoC route, physical HBM result, or rollback is certified.
Separate isolated residency/negative-control evidence is not counted here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
from types import ModuleType


RUNNER = Path(__file__).resolve()
ROOT = RUNNER.parents[4]
DV = "hw/dv/noc_coherence/sim"
TOP = "tb_p2_typed_coherent_rs_resident_drain_top"
MODEL = "V" + TOP
BOARD = f"{DV}/{TOP}.sv"
DRIVER = f"{DV}/{TOP}.cpp"
PARENT = "ffa0a16d80e4e8034b2e594b61a1cd5c3fbe036d"
ANCESTOR = f"{DV}/run_p2_typed_coherent_rs_slice.py"
ANCESTOR_SHA = "32cad9b2ad03c362f3d1db81af54244addf8bf2987e7161baba9c09a0554bd9a"

P116_LEAF = "hw/rtl/coherence/l2_slc/VX_l2_sector_residency.sv"
P117_ENDPOINT = "hw/rtl/coherence/l2_slc/VX_l2_paired_sector_backing_endpoint.sv"
P118_LANE = "hw/rtl/coherence/l2_slc/VX_l2_coherent_typed_storage_lane.sv"
P118_BACKEND = "hw/rtl/ucie/bridge/VX_p2_typed_rs_storage_backend_top.sv"
P118_TOP = "hw/rtl/ucie/bridge/VX_p2_typed_coherent_rs_slice_top.sv"
P118_SCRIPT = "hw/scripts/derive_l2_paired_sector_typed_slice.py"
LEAF_SCRIPT = "hw/scripts/derive_l2_sector_residency_drain.py"
LOWER_SCRIPT = "hw/scripts/derive_p119_resident_drain_lower_mount.py"
FRONT_SCRIPT = "hw/scripts/derive_p119_resident_dirty_drain_stack.py"
OVERLAYS = (LEAF_SCRIPT, LOWER_SCRIPT, FRONT_SCRIPT, BOARD, DRIVER)
NEW_SOURCE_PINS = {
    ANCESTOR: ANCESTOR_SHA,
    LEAF_SCRIPT: "1f2e721041bec8c29dd9091ac904b1f77ea93f7d6dd46858827f56ab7f710351",
    LOWER_SCRIPT: "fbc8eed47224636f874213ba12f1d2d6a8a3f48eb8fcc61ac187e3b35dffa578",
    FRONT_SCRIPT: "73823f9e1c9cc95117809f632fd2a800d44ec2f9982ecfcf84025bbb4eadfcff",
    BOARD: "0c03e77956b39963d0150b31f0d11004e59867d28e2414140733ef6cffc68fa7",
}

LEAF = "derived/VX_l2_sector_residency_drain.sv"
LEAF_RECEIPT = "derived/sector-residency-drain.json"
ENDPOINT = "derived/VX_l2_paired_sector_resident_drain_endpoint.sv"
LANE = "derived/VX_l2_coherent_typed_resident_drain_lane.sv"
BACKEND = "derived/VX_p2_typed_rs_resident_drain_backend_top.sv"
LOWER_RECEIPT = "derived/resident-drain-lower-mount.json"
FSM = "derived/frontend/VX_l2_moesi_paired_sector_typed_drain_fsm.sv"
SLICE = "derived/frontend/VX_l2_coh_paired_sector_typed_drain_slice_top.sv"
PRODUCT = "derived/frontend/VX_p2_typed_coherent_rs_resident_drain_top.sv"
FRONT_RECEIPT = "derived/frontend/resident-dirty-drain-stack.json"
GENERATED = {
    LEAF: "4324a6421c33420fc05d698bdbdc25dfaf01d6cdc1ad26f193d1d0614423789e",
    LEAF_RECEIPT: "1fc8e208feaf983a72da79b4614342475d4b9db23b5d9d5492654becc1f2c768",
    ENDPOINT: "5ae3811d61dee2fd7f240e3e2fc9cf80445c8389cff4193639355d3ab22f232e",
    LANE: "1cfdfbe393dbb1e70abca21e24aa0525b8f257b01ef323e620a4873f65fbcea0",
    BACKEND: "1c71b4af61ff2242d40581377e0967f0fc175b6c65a4e59cf2cac22474f343a4",
    LOWER_RECEIPT: "1f294a2f3fc288a5bcbe1adb867e2a3f950e87c2512e019137c575093e9d29c7",
    FSM: "e55b871b663fe89da543c1e253f7370c78935c092a9737a7e1bea208139cbf34",
    SLICE: "3b1f5343f414687558d1ce488acffb64ea0f1e39ead7c2035e04e04588785c45",
    PRODUCT: "142e799818a052a27229eca18edf3a72937eb0fa7c28ae68caaa2ae873369444",
    FRONT_RECEIPT: "3398b7fbc4eaea7d0535f0bd993d5bba02040b2ca7585e805325d43fdefb7c0c",
}
PREV_FSM = "derived/paired/VX_l2_moesi_paired_sector_typed_fsm.sv"
PREV_SLICE = "derived/paired/VX_l2_coh_paired_sector_typed_slice_top.sv"
FRONT_OUTPUTS = (FSM, SLICE, PRODUCT, FRONT_RECEIPT)
PROJECTION_STEPS = (
    "derive-residency", "manifest-residency", "derive-lower-endpoint", "derive-lower-lane",
    "derive-lower-backend", "manifest-lower", "derive-resident-drain-frontend",
)
MODES = {"mounted": (), "write_failure": ("--write-failure",)}
FIELDS = (
    "checks", "cycles", "coverage", "formats", "requests", "results", "result_hold", "order_issue",
    "order_alloc", "order_retire", "sf_eval", "sf_hit", "dir_transient", "dir_commit", "dir_invalid",
    "ownerless_cancel", "storage_cmd", "storage_rsp", "resident_putm", "drain_authorized", "leaf_cmds",
    "leaf_drain", "leaf_install", "leaf_write", "bank_reads", "bank_writes", "bank_ack", "owner",
    "backing", "foreground", "phy_reads", "phy_writes", "phy_paid", "typed_reads", "typed_writes",
    "resident_write", "resident_cleanup", "phy_write_error", "held_wr", "held_active_directory",
    "recall_denied", "dirty_getm_denied", "warm_hit", "refresh_mask", "final_dirty", "parked",
)

# Filled only from the exact sealed mounted native predecessor. Neither
# provisional translation nor isolated leaf runs or controls may set it.
DIRECT = {
    "scope": "fresh-modeled-typed-local-coherence",
    "profile": "P119-ordered-directory-vacant-lower-gets-resident-drain",
    "parent": "ffa0a16d80e4e8034b2e594b61a1cd5c3fbe036d",
    "canonical_snapshot_source": "aa7854166f333fcfedd82a5403d29f9420df937c",
    "canonical_snapshot_tree": "44f857bfbd1f33336ad63a6245af8e2b1c1812f8",
    "direct_source_mapping": "Fresh private overlays matched the canonical pinned blobs byte for byte; that snapshot was not the direct compile checkout.",
    "overlay_blobs": {
        "hw/scripts/derive_l2_sector_residency_drain.py": "402fae6473b633f5978a8cb3f90079e7f4481e1f",
        "hw/scripts/derive_p119_resident_drain_lower_mount.py": "05538759056a072c9e7776d66ada794830ed117e",
        "hw/scripts/derive_p119_resident_dirty_drain_stack.py": "faedb640ccedd43fcf8c0004bc0a994729a99650",
        "hw/dv/noc_coherence/sim/tb_p2_typed_coherent_rs_resident_drain_top.sv": "282ea18f66c2bd72a20e5c940a314e7b60f4a59b",
        "hw/dv/noc_coherence/sim/tb_p2_typed_coherent_rs_resident_drain_top.cpp": "cc23f47ded42db9683ab6debb4652c8e20163754"
    },
    "explicit_hdl": 36,
    "actual_opened": 46,
    "advisories": [
        "11fbe6e5b6a2ebcd1fe0dc3be7a1f3f097acb8c672d1247596d626e52dcc01c5",
        "c619e5a99cc6390b1c7628e79dcf8bb7e7221a75671338036440ed058b9ccb78",
        "2026bb11944d5ee2dfaf7ac0c2ead4c270f62aaaaafd7895cb07fe9b3bce89c4"
    ],
    "driver_sha256": "3999d07baedeaa8e5ddfac9c938c1f4274ffab1f494eeb241aadcd30043ed333",
    "ordered_hdl_sha256": "015e8511e369840b9a2aef98307fd5059724b0728a86c89b474b757899c59446",
    "actual_opened_ledger_sha256": "ae86db8bdba2aebb5c7b84b7f798829bd61fd25af65c28bbff6c10172f60c53a",
    "header_sha256": "403395ce235af6cea346c2c1019d271cb7a9a9db6251c9416c144765d4703a0c",
    "binary_sha256": "0c6ecd7ded48c56f7e133ddf3733b84e037d86995e97f6362ec23af17a2d1733",
    "verfiles_sha256": "34c17fc52a857ff437f82643db3851b1caf0ed1d5008dd384be2862417ef5f5c",
    "compiler_graph_sha256": "eeab5371ebdb95a90299e283b61b88d46aae0e36b81994a297ebee69c333a5e7",
    "compiler_role_counts": {
        "tb_p2_typed_coherent_rs_resident_drain_top": 9,
        "p2_golden_ref": 2,
        "Vtb_p2_typed_coherent_rs_resident_drain_top__ALL": 20,
        "verilated": 12,
        "verilated_threads": 7
    },
    "model_artifact_count": 31,
    "model_inventory_sha256": "cedd3334eba7562bad5c6dcca8aa3caac8c682fe5d2cd6a899dd6034b4cb220f",
    "direct_archive_sha256": "b00e935df06a45562dfc629c7801d8e065131bac4a36e24dafe6d5fa03797cca",
    "direct_archive_ledger_sha256": "cd253e24a7e97d3fa6862a6a7a97aba147e40d2dad189671b48ae7124ec4278b",
    "direct_archive_member_count": 40,
    "direct_exit_ledger_sha256": "28188ea851213946e84f20a752f837ddfa069dd49acba226ae79abb278ddd845",
    "max_sampled_logical_file_bytes": 47679534,
    "min_available_file_system_bytes": 11255377920,
    "native_checks": 25128,
    "modes": {
        "mounted": {
            "argv": [],
            "exit_code": 0,
            "counts": {
                "checks": 13156,
                "cycles": 350,
                "coverage": 255,
                "formats": 1,
                "requests": 7,
                "results": 7,
                "result_hold": 63,
                "order_issue": 7,
                "order_alloc": 7,
                "order_retire": 7,
                "sf_eval": 7,
                "sf_hit": 4,
                "dir_transient": 5,
                "dir_commit": 6,
                "dir_invalid": 2,
                "ownerless_cancel": 1,
                "storage_cmd": 6,
                "storage_rsp": 6,
                "resident_putm": 1,
                "drain_authorized": 2,
                "leaf_cmds": 7,
                "leaf_drain": 2,
                "leaf_install": 1,
                "leaf_write": 1,
                "bank_reads": 4,
                "bank_writes": 2,
                "bank_ack": 6,
                "owner": 2,
                "backing": 2,
                "foreground": 2,
                "phy_reads": 1,
                "phy_writes": 1,
                "phy_paid": 2,
                "typed_reads": 1,
                "typed_writes": 1,
                "resident_write": 1,
                "resident_cleanup": 1,
                "phy_write_error": 0,
                "held_wr": 8,
                "held_active_directory": 8,
                "recall_denied": 1,
                "dirty_getm_denied": 1,
                "warm_hit": 1,
                "refresh_mask": 15,
                "final_dirty": 0,
                "parked": 0
            },
            "stdout_sha256": "275693f6811408cbe86fa90f21de9a2292edf7f8ed53b5faf7222eccf03fd3e1"
        },
        "write_failure": {
            "argv": [
                "--write-failure"
            ],
            "exit_code": 0,
            "counts": {
                "checks": 11972,
                "cycles": 321,
                "coverage": 319,
                "formats": 1,
                "requests": 6,
                "results": 6,
                "result_hold": 54,
                "order_issue": 6,
                "order_alloc": 6,
                "order_retire": 6,
                "sf_eval": 6,
                "sf_hit": 3,
                "dir_transient": 5,
                "dir_commit": 5,
                "dir_invalid": 3,
                "ownerless_cancel": 2,
                "storage_cmd": 5,
                "storage_rsp": 5,
                "resident_putm": 1,
                "drain_authorized": 2,
                "leaf_cmds": 6,
                "leaf_drain": 2,
                "leaf_install": 1,
                "leaf_write": 1,
                "bank_reads": 3,
                "bank_writes": 2,
                "bank_ack": 5,
                "owner": 2,
                "backing": 2,
                "foreground": 2,
                "phy_reads": 1,
                "phy_writes": 1,
                "phy_paid": 2,
                "typed_reads": 1,
                "typed_writes": 1,
                "resident_write": 1,
                "resident_cleanup": 0,
                "phy_write_error": 1,
                "held_wr": 8,
                "held_active_directory": 8,
                "recall_denied": 1,
                "dirty_getm_denied": 1,
                "warm_hit": 0,
                "refresh_mask": 15,
                "final_dirty": 1,
                "parked": 1
            },
            "stdout_sha256": "07a1344b0094db1a3c0701da3ed0e5c16a66e5926f698880b6908ba9b49b67b9"
        }
    }
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def projections(origin, scope, gate, out, python, paths):
    reused = origin.projected_roles(gate, scope, out, python, paths)
    require(scope.stamp(reused) == origin.GENERATED and not reused.keys() & GENERATED.keys(),
            "wrong unchanged P97 backing projections")
    fresh = {}

    def retain(label, argv, role):
        body = gate.step(label, argv, timeout=35).encode("utf-8")
        require(scope.digest(body) == GENERATED[role], f"changed generated role: {role}")
        path = out / role
        scope.write(path, body)
        fresh[role] = scope.regular(path)

    leaf_cmd = (python, "-B", paths[LEAF_SCRIPT], "--source", paths[P116_LEAF])
    retain("derive-residency", leaf_cmd, LEAF)
    retain("manifest-residency", (*leaf_cmd, "--manifest"), LEAF_RECEIPT)
    lower_cmd = (python, "-B", paths[LOWER_SCRIPT], "--endpoint-source", paths[P117_ENDPOINT],
                 "--lane-source", paths[P118_LANE], "--backend-source", paths[P118_BACKEND],
                 "--resident-leaf", fresh[LEAF])
    for selection, name, role in (
        ("endpoint", "derive-lower-endpoint", ENDPOINT), ("lane", "derive-lower-lane", LANE),
        ("backend", "derive-lower-backend", BACKEND), ("manifest", "manifest-lower", LOWER_RECEIPT),
    ):
        retain(name, (*lower_cmd, "--emit", selection), role)
    projected = gate.step("derive-resident-drain-frontend", (
        python, "-B", paths[FRONT_SCRIPT], "--p118-projector", paths[P118_SCRIPT],
        "--fsm-source", paths["hw/rtl/coherence/dir/VX_l2_moesi_fsm.sv"],
        "--slice-source", paths["hw/rtl/coherence/dir/VX_l2_coh_slice_top.sv"],
        "--top-source", paths[P118_TOP], "--out-dir", out / "derived/frontend",
    ), timeout=35)
    fresh.update({role: scope.regular(out / role) for role in FRONT_OUTPUTS})
    require(projected.encode("utf-8") == fresh[FRONT_RECEIPT].read_bytes()
            and scope.stamp(fresh) == GENERATED, "wrong optional resident-drain projections")
    active = {**reused, **fresh}
    require({f.relative_to(out).as_posix() for f in (out / "derived").rglob("*") if f.is_file()}
            == active.keys(), "unexpected generated resident-drain artifact")
    return active


def result(scope, mode, log, direct):
    prefix = "PASS p2_typed_coherent_rs_resident_drain_" + mode + " "
    require(log.startswith(prefix) and log.endswith("\n"), f"{mode}: malformed mounted result")
    tokens = log[len(prefix):-1].split(" ")
    require(len(tokens) == len(FIELDS), f"{mode}: wrong actual field count")
    row = {}
    for field, token in zip(FIELDS, tokens):
        match = re.fullmatch(re.escape(field) + r"=(0|[1-9][0-9]*)", token)
        require(match is not None, f"{mode}: missing, repeated or malformed {field}")
        row[field] = int(match[1])
    expected = direct["modes"][mode]
    require(row == expected["counts"] and row["checks"] > 0 and row["cycles"] > 0
            and scope.digest(log.encode("utf-8")) == expected["stdout_sha256"],
            f"{mode}: exact measured mounted receipt changed")
    # Independently check that actual original order, resident SRAM and media
    # receipts closed. Authorization alone is not a physical write.
    fail = mode == "write_failure"
    require(row["formats"] == 1
            and row["requests"] == row["results"] == row["order_issue"] == row["order_alloc"]
                == row["order_retire"] == row["sf_eval"]
            and row["dir_commit"] + row["recall_denied"] == row["requests"]
            and row["storage_cmd"] == row["storage_rsp"] == row["dir_commit"]
            and row["bank_ack"] == row["bank_reads"] + row["bank_writes"]
            and row["owner"] == row["backing"] == row["foreground"] == row["phy_paid"]
                == row["phy_reads"] + row["phy_writes"]
            and row["typed_reads"] == row["phy_reads"] == 1
            and row["resident_write"] == row["typed_writes"] == row["phy_writes"] == 1
            and row["resident_putm"] == row["recall_denied"] == row["dirty_getm_denied"] == 1
            and row["leaf_drain"] == row["drain_authorized"] == 2
            and row["held_wr"] == row["held_active_directory"] == 8,
            f"{mode}: inconsistent original-order/write-payment ledger")
    require(row["coverage"] == (0x13f if fail else 0xff) and row["refresh_mask"] == 15
            and row["parked"] == row["final_dirty"] == row["phy_write_error"] == int(fail)
            and row["resident_cleanup"] == row["warm_hit"] == int(not fail)
            and row["ownerless_cancel"] == 1 + int(fail),
            f"{mode}: typed success and retained/error paths did not separate")
    return row


def private_workflow():
    """Configure only a fresh, hash-pinned P118 instance for this scope."""
    path = ROOT / ANCESTOR
    require(path.resolve(strict=True) == path, "expected canonical frozen P118 runner")
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == ANCESTOR_SHA, "published P118 workflow changed")
    h = ModuleType("_isolated_p118_for_p119")
    h.__file__ = str(path)
    exec(compile(raw, str(path), "exec", dont_inherit=True), vars(h))
    require(h.ROOT == ROOT and h.RUNNER == path and h.CAP == 144 << 20 and
            h.TOP == "tb_p2_typed_coherent_rs_slice_top" and len(h.HDL) == 36 and len(h.IMPLICIT) == 7,
            "wrong inherited P118 tracked workflow")
    mapping = {P116_LEAF: LEAF, P117_ENDPOINT: ENDPOINT, P118_LANE: LANE, P118_BACKEND: BACKEND,
               PREV_FSM: FSM, PREV_SLICE: SLICE, P118_TOP: PRODUCT, h.BOARD: BOARD}
    require(set(mapping) <= set(h.HDL), "incomplete replacement of original ordered HDL roles")
    h.HDL = tuple(mapping.get(role, role) for role in h.HDL)
    h.PINS = {**{role: pin for role, pin in h.PINS.items() if role != h.BOARD}, **NEW_SOURCE_PINS}
    require(len(h.HDL) == len(set(h.HDL)) == 36 and len(h.PINS) + 2 == 59,
            "wrong mounted source inventory")
    plan_start = h.PLAN.index("derive-paired-slice")
    plan_lint = h.PLAN.index("lint")
    plan_native = h.PLAN.index("compile") + 1
    plan_after = h.PLAN.index("git-root-after")
    h.PLAN = (*h.PLAN[:plan_start], *PROJECTION_STEPS, *h.PLAN[plan_lint:plan_native],
              *("simulate-" + mode.replace("_", "-") for mode in MODES), *h.PLAN[plan_after:])
    require(len(h.PLAN) == len(set(h.PLAN)) == 27, "wrong fresh mounted step plan")
    h.RUNNER, h.TOP, h.MODEL, h.BOARD, h.DRIVER = RUNNER, TOP, MODEL, BOARD, DRIVER
    h.PARENT, h.DIRECT, h.OVERLAYS, h.MODES = PARENT, DIRECT, OVERLAYS, MODES
    h.PAIR, h.projections, h.result = GENERATED, projections, result
    return h


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    out = None
    report = {
        "schema_version": 1, "outcome": "fail", "steps": {}, "modes": {}, "storage": {},
        "scope": "P119 optional ordered vacant local lower GETS resident drain on typed modeled RS1 media.",
        "bound_workflow_sha256": ANCESTOR_SHA,
        "isolated_residency_or_control_checks_in_mounted_total": False,
    }
    try:
        require(isinstance(DIRECT, dict), "P119 exact mounted native reference has not been sealed")
        workflow = private_workflow()
        direct = workflow.sealed()
        origin, scope, span = workflow.private_workflow()
        require(scope.sha(Path(sys.executable)) == span.HOST_TOOLS["python"],
                "runner and projection subprocesses require the pinned Python bytes")
        target = args.out_dir.resolve()
        require(target == args.out_dir.absolute() and workflow.SAFE.fullmatch(str(target))
                and not target.is_relative_to(ROOT), "canonical out-of-tree output required")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "empty fresh output required")
        out = target
        report["bound_direct"] = direct
        report["storage"].update(free_floor_bytes=span.FLOOR, required_initial_free_bytes=span.START,
                                 sampled_abort_bytes=span.ABORT, artifact_cap_bytes=span.CAP,
                                 sample_interval_seconds=span.POLL_SECONDS)
        workflow.verify(args, out, report, direct, origin, scope, span)
        require(len(report["archive_members"]) == direct["model_artifact_count"] + len(origin.GENERATED) + len(GENERATED),
                "incomplete freshly read back mounted artifact archive")
        report["outcome"] = "pass"
        body = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode("utf-8")
        files = {path.name: scope.regular(path) for path in out.iterdir() if path.is_file()}
        initial = scope.stamp(files)
        ledger = {**initial, "summary.json": scope.digest(body)}
        scope.write(out / "verification.sha256",
                    "".join(f"{sha}  {name}\n" for name, sha in sorted(ledger.items())).encode("ascii"))
        require(scope.stamp(files) == initial, "retained verification ledger input changed")
        scope.write(out / "summary.json", body)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError,
            subprocess.SubprocessError, tarfile.TarError) as error:
        report.update(outcome="fail", error=str(error))
        if out is not None:
            try:
                with (out / "summary.failed.json").open("x", encoding="utf-8") as stream:
                    stream.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
            except OSError as write_error:
                print(f"P119 failure receipt: {write_error}", file=sys.stderr)
        print(f"P119 typed coherent RS resident drain: {error}", file=sys.stderr)
        return 1
    print("P119 typed coherent RS resident drain PASS: exact fresh configured mounted modes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
