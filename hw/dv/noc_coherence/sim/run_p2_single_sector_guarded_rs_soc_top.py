#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""P115 opt-in single-sector admission through the real P114 modeled path.

Bound to the published P114 native execution policy. Only the P115 workload,
source closure and receipt dialect are specialized within a local module.
The isolated guard unit and generic map are separate reference evidence,
not executed or counted by this mounted named target.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tarfile
from types import ModuleType

RUNNER = Path(__file__).resolve()
ROOT = RUNNER.parents[4]
DV = "hw/dv/noc_coherence/sim"
TOP = "tb_p2_single_sector_guarded_rs_soc_top"
GUARD = "hw/rtl/ucie/bridge/VX_p2_single_sector_core_guard.sv"
PRODUCT = "hw/rtl/ucie/bridge/VX_p2_single_sector_guarded_rs_soc_top.sv"
BOARD, DRIVER = (f"{DV}/{TOP}.{suffix}" for suffix in ("sv", "cpp"))
ANCESTOR = f"{DV}/run_p2_guarded_rs_single_die.py"
ANCESTOR_SHA = "4ccee496f585ccf666706b1a4a536b23ec2e8a6a1ec27f445cd842a7841d5e96"
PARENT = "bd13c39f6be8bcb94dc56a887e4538f86e583460"
EXTRA_OPENS = (GUARD, PRODUCT)
HEX = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")
UNIT_REFERENCE = {
    "scope": "separate two-core guard boundary, not this mounted NoC/cache/RS execution",
    "actual_prior_unit_checks": 3605,
    "covered_guard_sha256": "450efb1319e3dd9b04d37756df38145931f0656f7f852750aad4d85dd958f73d",
    "archive_sha256": "90ff42c2b95fa3087d5554be72c9b4458c5dcf7509a66bb13bae0d791da1f2a7",
    "generic_mapped_graph_sha256": "f1b57b70e3648b67be1cf58b06ccacc4044ca163b58da88a27a36fd561a4a0b9",
}
# The canonical unreferenced snapshot identifies the actual overlay bytes;
# the direct receipt itself was observed in separately named private paths.
# The configured run must recompile those tracked bytes and produce its own
# relative opened/dependency graphs, process logs, executable and archive.
DIRECT = {
    "scope": "fresh-mounted-native",
    "source_mode": "fresh private mounted execution used exact parent plus SHA-bound overlays; canonical snapshot records those same bytes",
    "parent": "bd13c39f6be8bcb94dc56a887e4538f86e583460",
    "base_tree": "aa799c0c937bdb3fd04c7b2a163c42f5e52011f8",
    "canonical_snapshot_source": "9cca5e0d4cb69f07950290ca5d4904916be2cd5f",
    "canonical_snapshot_tree": "57795fca85be0334b5ec14391414d79c6d0110f4",
    "overlay_blobs": {
        "hw/rtl/ucie/bridge/VX_p2_single_sector_guarded_rs_soc_top.sv": "fb995ddd5339fd45b1be6e016e829c59702fd49e",
        "hw/dv/noc_coherence/sim/tb_p2_single_sector_guarded_rs_soc_top.sv": "f6b9c38f03acfd38df432059cacec6a1b35f9e55",
        "hw/rtl/ucie/bridge/VX_p2_single_sector_core_guard.sv": "0464e90e367c3e05ef59f9370246ca19048db959",
        "hw/dv/noc_coherence/sim/tb_p2_single_sector_guarded_rs_soc_top.cpp": "5ad19b95bf852bc43bb5e27a5fd982a51aab23de"
    },
    "canonical_snapshot_unit_only_blob": {
        "role": "hw/dv/noc_coherence/sim/tb_p2_single_sector_core_guard.cpp",
        "git_blob": "601e5ecd17c83761c31a17150f1c6063d4618295"
    },
    "guard_sha256": "450efb1319e3dd9b04d37756df38145931f0656f7f852750aad4d85dd958f73d",
    "wrapper_sha256": "6cbece0caef1605d8991acd7a7988750a1919c0d534312ada968cb92e7607465",
    "board_sha256": "c04c3490f764c943379108bb2fb457f2abbd4b1779f9916f50407f5f1344027d",
    "driver_sha256": "f276a3f7c59a7342d78c3e81423a372a1c294ebb67aefe79c29c09124e8eee6a",
    "opened_ledger_sha256": "7e398a453f8216d6272fc92e9a1e43294eeba76345ce4dc33bbeae0181566376",
    "ordered_hdl_sha256": "7601a4da4a72d49a297462fd1053a0727e3b56c3298b9d764de9305417dc09f9",
    "header_sha256": "6ae3ad4d11aac143109b5356ff7d9600b596720c74e5f2e0553d8604227dc377",
    "actual_verfiles_sha256": "64479b1952bde98e7b89b84087fdcf48f7175ecb52b009816751d83ab54d1c07",
    "class_ledger_sha256": "fb93c075f6e670538cbccbc15417b7414be8021821d20216b0979fa47bc7ca81",
    "compiler_prerequisite_ledger_sha256": "b969bebfa19c39695951c8c978d94e3165cd31ab60281469bc103e4e744748b3",
    "compiler_dependency_count": 167,
    "thin_member_count": 164,
    "binary_sha256": "a536bfbc482f2f7c564a8377ef46286a3bd479fa3e27418e42e07e641f72d2cb",
    "thin_sha256": "97344a079ef3c0470647c026a016a0b53692dd142e1614ee95163d54f54c0c44",
    "native_archive_sha256": "ce3665cb2a760545e86c8008b0699b0a0b91279fc46624286b88c269390e8fcb",
    "bound_summary_sha256": "28e4f8ee4c29bd9c967fcc077dded0906715223b02825147d07f6f357a4059c2",
    "raw_frontend_sha256": "3148bb67a3880ca7abc88f4306087f816021678d565f776a0d18130e9f6cf015",
    "raw_compile_sha256": "50452409ffeebe83c170a34d56beb154337d466666b8400f0f466b41114c17b6",
    "direct_model_manifest": {
        "model.sha256": {
            "sha256": "c9689c8f8e05027bb81059ab31ba82d385b8526a18cba05f263e2a50ffd7e75f",
            "entries": 11
        },
        "full-native-members.sha256": {
            "sha256": "9d0f3f35a2b157aa319b58283b70224bef10cfc11f69aa5e0c150b3ffaf281f0",
            "entries": 338
        }
    },
    "storage_samples": 2358,
    "max_sampled_artifacts_bytes": 339795968,
    "min_sampled_available_bytes": 11029716992,
    "native_checks": 7520,
    "modes": {
        "mounted": {
            "argv": [],
            "prefix": "PASS p2_single_sector_guarded_rs_soc_mounted ",
            "counts": {
                "checks": 7520,
                "cycles": 526,
                "core_req": 7,
                "core_rsp": 7,
                "guard_pass": 6,
                "guard_return": 6,
                "east_heads": 1,
                "west_heads": 5,
                "putm_tails": 1,
                "mesh_req": 6,
                "slice_req": 6,
                "slc_hits": 3,
                "slc_fills": 3,
                "slc_writes": 4,
                "owner_req": 3,
                "backing_req": 3,
                "fg_req": 3,
                "lane_req": 3,
                "native_req": 3,
                "phy_reads": 3,
                "phy_writes": 0,
                "phy_complete": 3,
                "typed_reads": 3,
                "local_err": 1,
                "local_hold": 130,
                "peer_during_local": 1,
                "lower_warm": 1,
                "stock_wb_ack": 1,
                "refresh_mask": 15
            },
            "stdout_sha256": "a23c8fe9b27d9f7abdf286ad6c2a9059e2f1562e3f77c653854ff8f933b080cb"
        }
    },
    "archived_obj_files": 508,
    "archived_object_files": 167,
    "archived_dependency_files": 168
}


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def load_frozen():
    path = ROOT / ANCESTOR
    require(path.is_file() and path.resolve(strict=True) == path, "unbound P114 verification policy")
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == ANCESTOR_SHA, "published P114 verification bytes changed")
    # No shared module mutation, implicit import, source rewriting or P114
    # CLI invocation. A fresh namespace is local to this one named process.
    scope = ModuleType("_isolated_p114_workflow_for_p115")
    scope.__file__ = str(path)
    exec(compile(data, str(path), "exec", dont_inherit=True), vars(scope))
    require(scope.ROOT == ROOT and scope.RUNNER == path and scope.TOP == "tb_p2_guarded_rs_single_die_top"
            and scope.FLOOR == 10 << 30 and scope.ABORT == (10 << 30) + (128 << 20)
            and scope.CAP == 416 << 20, "unexpected P114 policy origin or resource bounds")
    return scope


def extend_opened(scope, base_opened, raw, command, paths, pins, signature):
    require(paths.keys() == pins.keys() and len(paths) == 137 and set(EXTRA_OPENS) <= paths.keys(),
            "wrong full P115 open closure")
    extra = {str(paths[role]): role for role in EXTRA_OPENS}
    require(len(extra) == 2, "P115 extra opens alias")
    inherited, observed = [], {}
    for line in raw.splitlines():
        if re.match(r"^S\b", line):
            row = shlex.split(line)
            require(len(row) == 9 and row[0] == "S" and all(word.isdecimal() for word in row[1:7]),
                    "malformed actual opened-source record")
            if row[-1] in extra:
                role = extra[row[-1]]
                path = scope.regular(Path(row[-1]))
                require(role not in observed and path == paths[role] and path.stat().st_size == int(row[1])
                        and scope.digest(path) == pins[role], f"repeated or changed real P115 open: {role}")
                observed[role] = path
                continue
        inherited.append(line)
    require(observed.keys() == set(EXTRA_OPENS), "both actual admission RTL opens did not occur")
    left = {role: path for role, path in paths.items() if role not in EXTRA_OPENS}
    left_pins = {role: pins[role] for role in left}
    # P114 owns all original command and record checks; only the two real
    # new rows have been separately consumed. The new passive board remains
    # one of these inherited 135 slots and is independently hash-bound.
    ancestry = base_opened("\n".join(inherited) + "\n", command, left, left_pins, scope.ledger(left_pins))
    all_opens = {**ancestry, **observed}
    require(all_opens.keys() == paths.keys() and scope.ledger(scope.stamp(all_opens)) == signature,
            "whole measured P115 open ledger changed")
    return all_opens


def extended_inventory(scope, ancestral, direct):
    original_roles, old_paths, old_pins = ancestral
    predecessor_board = f"{DV}/tb_p2_guarded_rs_single_die_top.sv"
    predecessor_product = "hw/rtl/ucie/bridge/VX_p2_guarded_rs_single_die_top.sv"
    require(len(original_roles) == 117 and original_roles[-2:] == (predecessor_product, predecessor_board),
            "upstream P114 source order not the expected unchanged profile")
    require(old_pins[ANCESTOR] == ANCESTOR_SHA, "unbound inherited workflow input")
    overlay = {GUARD: direct["guard_sha256"], PRODUCT: direct["wrapper_sha256"],
               BOARD: direct["board_sha256"], DRIVER: direct["driver_sha256"]}
    require(not overlay.keys() & old_paths.keys(), "new P115 source aliases frozen ancestry")
    paths = {**old_paths, **{key: scope.regular(ROOT / key) for key in (*overlay, RUNNER.relative_to(ROOT).as_posix())}}
    pins = scope.stamp(paths)
    require(all(old_pins[key] == pins[key] for key in old_pins)
            and all(overlay[key] == pins[key] for key in overlay)
            and all(scope.path_ok(path) for path in paths.values())
            and {key: scope.git_blob_digest(paths[key]) for key in overlay} == direct["overlay_blobs"],
            "changed exact inherited or P115 project input")
    roles = (*original_roles[:-1], GUARD, PRODUCT, BOARD)
    require(len(roles) == len(set(roles)) == 119, "wrong mounted P115 explicit source order")
    return roles, paths, pins


def result(scope, mode, raw, direct):
    expected = direct["modes"][mode]
    prefix = expected["prefix"]
    require(raw.startswith(prefix) and raw.endswith("\n"), f"{mode}: wrong mounted receipt prefix")
    words = raw[len(prefix):-1].split(" ")
    require(all(re.fullmatch(r"[a-z0-9_]+=(?:0|[1-9][0-9]*)", word) for word in words),
            f"{mode}: noncanonical native metric")
    fields = [word.split("=", 1) for word in words]
    counts = {key: int(value) for key, value in fields}
    require(len(counts) == len(fields) and counts == expected["counts"]
            and scope.sha(raw.encode()) == expected["stdout_sha256"], f"{mode}: fresh mounted output changed")
    return counts


def sealed():
    require(isinstance(DIRECT, dict), "P115 actual fresh mounted receipts not sealed")
    pins = ("guard_sha256", "wrapper_sha256", "board_sha256", "driver_sha256", "opened_ledger_sha256",
            "ordered_hdl_sha256", "header_sha256", "class_ledger_sha256", "compiler_prerequisite_ledger_sha256",
            "binary_sha256", "thin_sha256", "actual_verfiles_sha256", "native_archive_sha256", "bound_summary_sha256")
    require(all(HEX.fullmatch(DIRECT.get(key, "")) for key in pins)
            and DIRECT.get("parent") == PARENT and DIRECT.get("scope") == "fresh-mounted-native"
            and all(OID.fullmatch(DIRECT.get(key, "")) for key in
                    ("base_tree", "canonical_snapshot_source", "canonical_snapshot_tree"))
            and DIRECT.get("canonical_snapshot_unit_only_blob", {}).get("role") ==
            f"{DV}/tb_p2_single_sector_core_guard.cpp"
            and OID.fullmatch(DIRECT["canonical_snapshot_unit_only_blob"].get("git_blob", ""))
            and DIRECT.get("guard_sha256") == UNIT_REFERENCE["covered_guard_sha256"]
            and tuple(DIRECT.get("modes", ())) == ("mounted",)
            and set(DIRECT.get("overlay_blobs", {})) == {GUARD, PRODUCT, BOARD, DRIVER}
            and all(OID.fullmatch(v) for v in DIRECT["overlay_blobs"].values())
            and DIRECT.get("native_checks", 0) > 0 and DIRECT["native_checks"] ==
            DIRECT["modes"]["mounted"].get("counts", {}).get("checks")
            and DIRECT["modes"]["mounted"].get("argv") == []
            and DIRECT["modes"]["mounted"].get("prefix") == "PASS p2_single_sector_guarded_rs_soc_mounted "
            and HEX.fullmatch(DIRECT["modes"]["mounted"].get("stdout_sha256", ""))
            and DIRECT.get("compiler_dependency_count", 0) == DIRECT.get("thin_member_count", -4) + 3
            and DIRECT["compiler_dependency_count"] == DIRECT["archived_object_files"]
            and DIRECT["archived_dependency_files"] == DIRECT["archived_object_files"] + 1
            and DIRECT["archived_obj_files"] > DIRECT["compiler_dependency_count"] * 3,
            "incomplete or non-mounted P115 direct reference")
    return DIRECT


def bind_workflow(scope, direct):
    ancestor_pins = scope.release_seal()
    span, backing = scope.read_policy(scope.SPAN), scope.read_policy(scope.BACKING)
    ancestral = scope.inventory(backing, span, ancestor_pins)
    open_base = scope.opened
    roles, paths, pins = extended_inventory(scope, ancestral, direct)
    modes = {label: tuple(receipt["argv"]) for label, receipt in direct["modes"].items()}
    plan = scope.PLAN
    a, b = plan.index("list-thin-archive") + 1, plan.index("git-root-after")
    require(plan[a:b] == ("simulate-mounted", "simulate-read-media-error", "simulate-wrong-first"),
            "changed inherited native operation stage")
    # These are the only changed input dialect bindings in this fresh scope.
    scope.RUNNER, scope.TOP, scope.MODEL, scope.DRIVER = RUNNER, TOP, "V" + TOP, DRIVER
    scope.MODES = modes
    scope.PLAN = (*plan[:a], *("simulate-" + name.replace("_", "-") for name in modes), *plan[b:])
    scope.inventory = lambda _backing, _span, _direct: (roles, paths, pins)
    scope.opened = lambda raw, cmd, paths, pins, digest: extend_opened(scope, open_base, raw, cmd, paths, pins, digest)
    scope.receipt_result = lambda mode, raw, direct: result(scope, mode, raw, direct)
    return scope


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    report = {"schema_version": 1, "outcome": "fail", "steps": {}, "modes": {},
              "scope": "Opt-in single-sector core admission with authentic frozen P114 single-die P2/guarded RS.",
              "unit_reference_not_counted": UNIT_REFERENCE, "bound_workflow_sha256": ANCESTOR_SHA}
    out = None
    try:
        d = sealed()
        workflow = bind_workflow(load_frozen(), d)
        require(not args.out_dir.is_symlink(), "symbolic output alias")
        requested = args.out_dir.resolve()
        require(workflow.path_ok(requested) and not requested.is_relative_to(ROOT), "safely external output required")
        requested.mkdir(parents=True, exist_ok=True)
        require(not any(requested.iterdir()), "fresh empty named output required")
        out = requested
        report.update(bound_direct=d, storage={
            "free_floor_bytes": workflow.FLOOR, "required_initial_free_bytes": workflow.START,
            "sampled_abort_bytes": workflow.ABORT, "artifact_cap_bytes": workflow.CAP,
            "translation_artifact_cap_bytes": workflow.TRANSLATION_CAP,
        })
        workflow.execute(args, out, d, report)
        report.update(outcome="pass", named_source={
            "checkout": report["checkout_head"],
            "scope": "fresh configured tracked checkout; direct snapshot is reference provenance only",
        })
        raw = (json.dumps(report, indent=2, sort_keys=True) + "\n").encode()
        files = {f.name: workflow.regular(f) for f in out.iterdir() if f.is_file()}
        pins = workflow.stamp(files)
        ledger = {**pins, "summary.json": workflow.sha(raw)}
        workflow.write(out / "verification.sha256",
                       "".join(f"{v}  {k}\n" for k, v in sorted(ledger.items())).encode())
        require(workflow.stamp(files) == pins, "named evidence readback failed")
        workflow.write(out / "summary.json", raw)
    except (ValueError, OSError, RuntimeError, KeyError, AttributeError, TypeError,
            subprocess.SubprocessError, tarfile.TarError) as exc:
        report.update(outcome="fail", error=str(exc))
        if out is not None:
            try:
                with (out / "summary.failed.json").open("x", encoding="utf-8") as file:
                    file.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
            except OSError as failure:
                print(f"P115 failure receipt: {failure}", file=sys.stderr)
        print(f"P115 single-sector guarded RS: {exc}", file=sys.stderr)
        return 1
    print("P115 single-sector guarded RS PASS: fresh configured mounted mode")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
