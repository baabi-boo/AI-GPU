#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Assemble the optional clean paired buffered P2 SoC's production RTL BOM.

This is an out-of-tree source assembler, not a simulator or a DV runner.
Use the exact supported configured headers and the independently observed
P137 production roles. No testbench, C++ or fault projection is an input or
output. Reuse the existing licensed reversible hardware projectors; only the
twelve active derived modules are emitted.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from hashlib import sha1, sha256
import json
from pathlib import Path
import re
import stat
import sys

PROFILE = "clean-paired-buffered"
TOP = "VX_p2_clean_paired_buffer_guarded_rs_soc_top"
SCHEMA = 1
LICENSE = "Apache-2.0"
SAFE_ABS = re.compile(r"/[A-Za-z0-9_./-]+")
FLAGS = ("+define+SIMULATION", "+define+ASSERTIONS")

# Exactly the P137 production HDL arguments, excluding its single board.
# '@<name>' selects an active generated module (never an added tracked copy).
ORDER = tuple("""
hw/rtl/noc/VX_noc_pkg.sv
hw/rtl/coherence/VX_l2_moesi_pkg.sv
hw/rtl/coherence/dir/VX_l2_clean_paired_dir_row_pkg.sv
hw/rtl/ucie/bridge/VX_p2_disjoint_clean_home_policy_pkg.sv
hw/rtl/coherence/dir/VX_l2_clean_paired_release_policy_pkg.sv
hw/rtl/ucie/bridge/VX_p2_clean_same_home_buffer_policy_pkg.sv
hw/rtl/ucie/VX_ucie_pkg.sv
hw/rtl/ucie/VX_p2_coh_bridge_pkg.sv
hw/rtl/libs/VX_sp_ram.sv
hw/rtl/coherence/l2_slc/VX_l2_data_bank.sv
hw/rtl/coherence/l2_slc/VX_l2_ecc_enc.sv
hw/rtl/coherence/l2_slc/VX_l2_ecc_dec.sv
hw/rtl/coherence/l2_slc/VX_l2_sector_residency.sv
hw/rtl/hbm3e/VX_hbm3e_scheduler.sv
hw/rtl/hbm3e/VX_hbm3e_secded.sv
hw/rtl/hbm3e/VX_hbm3e_symbol_ecc.sv
hw/rtl/hbm3e/VX_hbm3e_codeword_port.sv
hw/rtl/hbm3e/VX_hbm3e_codeword_channel.sv
hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv
hw/rtl/hbm3e/VX_hbm3e_channel_guard_router.sv
hw/rtl/hbm3e/VX_hbm3e_guarded_scrub_port.sv
hw/rtl/hbm3e/VX_hbm3e_guarded_scrub_patrol.sv
hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_codeword_top.sv
hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_patrol_service.sv
@VX_hbm3e_banked_guarded_rs_span_service.sv
@VX_hbm3e_rs_slice_backing_port_addr26.sv
hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_p2_backing_top.sv
@VX_hbm3e_p2_paired_sector_response_owner.sv
hw/rtl/coherence/l2_slc/VX_l2_paired_sector_backing_endpoint.sv
@VX_l2_clean_paired_typed_storage_lane.sv
@VX_p2_clean_paired_rs_storage_backend.sv
hw/rtl/coherence/dir/VX_l2_coh_order_q.sv
hw/rtl/noc/router/VX_noc_input_vc_buf.sv
hw/rtl/noc/router/VX_noc_vc_state.sv
hw/rtl/noc/router/VX_noc_route_comp.sv
hw/rtl/noc/router/VX_noc_mcast_fork.sv
hw/rtl/noc/router/VX_noc_qos_arbiter.sv
hw/rtl/noc/router/VX_noc_vc_alloc.sv
hw/rtl/noc/router/VX_noc_sw_alloc.sv
hw/rtl/noc/router/VX_noc_xbar.sv
hw/rtl/noc/router/VX_noc_credit_ctrl.sv
hw/rtl/noc/router/VX_noc_escape_vc_ctrl.sv
hw/rtl/noc/router/VX_noc_flit_latch.sv
hw/rtl/noc/router/VX_noc_router_telemetry.sv
hw/rtl/noc/router/VX_noc_router_top.sv
hw/rtl/noc/qos_coll/VX_noc_coll_tree_engine.sv
hw/rtl/noc/qos_coll/VX_noc_adaptive_advisor.sv
hw/rtl/noc/qos_coll/VX_noc_token_bucket.sv
hw/rtl/noc/qos_coll/VX_noc_pkt_rob.sv
hw/rtl/noc/qos_coll/VX_noc_age_matrix.sv
hw/rtl/noc/qos_coll/VX_noc_congestion_ctrl.sv
hw/rtl/noc/qos_coll/VX_noc_trace_capture.sv
hw/rtl/noc/qos_coll/VX_noc_adv_fabric_ext.sv
hw/rtl/noc/fabric/VX_noc_flit_ecc_enc.sv
hw/rtl/noc/fabric/VX_noc_flit_ecc_dec.sv
hw/rtl/noc/fabric/VX_noc_coh_bridge.sv
hw/rtl/noc/fabric/VX_noc_niu_tx.sv
hw/rtl/noc/fabric/VX_noc_niu_rx.sv
hw/rtl/noc/fabric/VX_noc_link_pipe.sv
hw/rtl/noc/fabric/VX_noc_deadlock_wdt.sv
hw/rtl/noc/fabric/VX_noc_perf_mon.sv
hw/rtl/noc/fabric/VX_noc_mesh_top.sv
hw/rtl/ucie/bridge/VX_ucie_d2d_interleave.sv
hw/rtl/ucie/bridge/VX_p2_noc_l2_ucie_adapter.sv
@VX_p2_clean_paired_buffer_core_guard.sv
@VX_l2_clean_paired_release_dir.sv
@VX_l2_clean_paired_release_coordinator.sv
@VX_l2_clean_paired_release_slice.sv
@VX_p2_clean_paired_release_rs_slices_top.sv
@VX_p2_clean_paired_buffer_mesh_channel.sv
@VX_p2_clean_paired_buffer_guarded_rs_soc_top.sv
""".split())

# Implicit non-tool opens from P137, excluding the explicitly ordered HDL.
IMPLICIT = tuple("""
hw/rtl/VX_define.vh
hw/rtl/VX_platform.vh
hw/rtl/VX_scope.vh
hw/rtl/libs/VX_demux.sv
hw/rtl/libs/VX_dp_ram.sv
hw/rtl/libs/VX_fifo_queue.sv
hw/rtl/libs/VX_find_first.sv
hw/rtl/libs/VX_onehot_encoder.sv
hw/rtl/libs/VX_onehot_mux.sv
hw/rtl/libs/VX_pending_size.sv
hw/rtl/libs/VX_popcount.sv
hw/rtl/libs/VX_rr_arbiter.sv
""".split())
CONFIGURED = {
    "hw/VX_config.vh": "d9a123de82f2fce0a7f5df526be6498c899e379cc0e63613c1534711e5566508",
    "hw/VX_types.vh": "1896f4b7c3872b40bd0f953e0f200ffa143da631f49150399ca098cc7f5cb120",
}
PROJECT_INPUTS = tuple("""
LICENSE
hw/rtl/hbm3e/VX_hbm3e_banked_guarded_secded_span_service.sv
hw/rtl/hbm3e/VX_hbm3e_rs_slice_backing_port.sv
hw/rtl/hbm3e/VX_hbm3e_p2_response_owner.sv
hw/rtl/ucie/bridge/VX_p2_single_sector_core_guard.sv
hw/rtl/ucie/bridge/VX_p2_typed_coherent_rs_slice_top.sv
hw/rtl/ucie/bridge/VX_p2_typed_rs_storage_backend_top.sv
hw/rtl/coherence/l2_slc/VX_l2_coherent_typed_storage_lane.sv
hw/rtl/ucie/bridge/VX_p2_upper_clean_guarded_rs_soc_top.sv
hw/rtl/ucie/bridge/VX_p2_upper_clean_mesh_channel.sv
hw/rtl/coherence/dir/VX_l2_clean_paired_permission_dir.sv
hw/rtl/coherence/l2_slc/VX_l2_clean_paired_permission_coordinator.sv
hw/rtl/coherence/dir/VX_l2_clean_paired_permission_slice.sv
""".split())

DERIVED = {
    "VX_hbm3e_banked_guarded_rs_span_service.sv": "374f1286db5e3ad4781e1307fbaa042c05be9ea11012ea7f44b73a8c30c88095",
    "VX_hbm3e_rs_slice_backing_port_addr26.sv": "ac8cfdb64d7b24b1e947be437ef3601fb4207e8079ecd50edcbc34b1198edeee",
    "VX_hbm3e_p2_paired_sector_response_owner.sv": "5ad8296b57bfbb506b65ca3aadbb6301f63538b596673da172fd86e57b0b4835",
    "VX_l2_clean_paired_typed_storage_lane.sv": "1e92594b2523f88bec7b413623195f9624c8bfbbea0dc0c8b890cd4c45c439c8",
    "VX_p2_clean_paired_rs_storage_backend.sv": "2d1e27e03ed0e786a7ea6a53a7acb92a5497c11534582381e121307de7451938",
    "VX_p2_clean_paired_buffer_core_guard.sv": "bc80369f7eaa54e881ce74226549e2cb200f170f8a4cb67498d4463d68923edd",
    "VX_l2_clean_paired_release_dir.sv": "436ad330aed6875dbcc517a1f403191b79f20b79125b19ff60ca622a095687d5",
    "VX_l2_clean_paired_release_coordinator.sv": "a7ed0dbece11dcc789d6c8349a70dd745cd09be6782f5b5609d963be3cce3b4a",
    "VX_l2_clean_paired_release_slice.sv": "bb69d7d580dde0709dc76d89f301f619be334278e67f4ae6ad84849dc14a7ff1",
    "VX_p2_clean_paired_release_rs_slices_top.sv": "1ab34b273f3a045481da53b78d49330156e88dfaf5dd820b19d8755bea8090b5",
    "VX_p2_clean_paired_buffer_mesh_channel.sv": "005c846a69f6a40fd185529fe23ee16a3b103f07fd15c73230f480e6bca0d4bb",
    "VX_p2_clean_paired_buffer_guarded_rs_soc_top.sv": "e185cf01fea823ac03506f78ad17955b197667a0bce61600fe770cc142ff309a",
}
GROUP_SHA = {
    "explicit": "5be239a542cb6b84bdcc0e711c1a5cc09dfed0033dd0a6456c8e7a405625545b",
    "implicit": "225b1aec4503631fb580833308c016a0c40aa26d1166f0a108ab0537aaff17f6",
    "project": "179b7f5e2511b6dd25f20a76166072c4545a7f2f6b92643b9aa5ef5261625e24",
    "recipes": "43a51da93309f768fa2c1ad461f8566fde319d052a79db4af7c44035280b9234",
}
CORPUS_SHA = "98c6c8c59f2129cd5ebb75f02c9bc8adc9f971d0036b0667bdc72e215611ab3c"


@dataclass(frozen=True)
class Stage:
    recipe: str
    output: str
    args: tuple[tuple[str, str], ...]
    result: str = "bytes"
    entry: str = "project"


def sv(name: str) -> str:
    return name + ".sv"


def staged(
    recipe: str, output: str, inputs: tuple[str, ...], *,
    role: str | None = None, text: str | None = None, named_blob: bool = False,
    result: str = "bytes", entry: str = "project",
) -> Stage:
    mode = "blob" if named_blob else "bytes"
    args = ([] if role is None else [("literal", role)]) + [(mode, sv(x)) for x in inputs]
    if text is not None:
        args.append(("text", sv(text)))
    return Stage("hw/scripts/derive_" + recipe + ".py", sv(output), tuple(args), result, entry)


# Only product-node functions are invoked; none of their CLI mains is run.
# A few historic CLIs require a board to emit a batch. Their explicit
# single-product functions are already reversible and do not use a board.
STAGES: list[Stage] = [
    staged("hbm3e_banked_guarded_rs_span", "VX_hbm3e_banked_guarded_rs_span_service",
           ("VX_hbm3e_banked_guarded_secded_span_service", "VX_hbm3e_banked_guarded_rs_patrol_service",
            "VX_hbm3e_banked_guarded_rs_codeword_top", "VX_hbm3e_guarded_scrub_patrol"), entry="derive"),
    staged("hbm3e_rs_slice_backing_port_addr26", "VX_hbm3e_rs_slice_backing_port_addr26",
           ("VX_hbm3e_rs_slice_backing_port",), entry="derive"),
    staged("hbm3e_p2_paired_sector_response_owner", "VX_hbm3e_p2_paired_sector_response_owner",
           ("VX_hbm3e_p2_response_owner",), entry="derive"),
    staged("p129_upper_clean_core_guard", "VX_p2_upper_clean_core_guard",
           ("VX_p2_single_sector_core_guard",), result="edit-count"),
    staged("p130_upper_clean_release_core_guard", "VX_p2_upper_clean_release_core_guard",
           ("VX_p2_upper_clean_core_guard",)),
    staged("p131_disjoint_clean_core_guard", "VX_p2_disjoint_clean_core_guard",
           ("VX_p2_upper_clean_release_core_guard",)),
    staged("p133_clean_paired_sector_core_guard", "VX_p2_clean_paired_sector_core_guard",
           ("VX_p2_disjoint_clean_core_guard",)),
]
for old, new in (
    ("VX_p2_typed_coherent_rs_slice_top", "VX_p2_upper_clean_rs_slices_top"),
    ("VX_p2_typed_rs_storage_backend_top", "VX_p2_upper_clean_rs_storage_backend"),
    ("VX_l2_coherent_typed_storage_lane", "VX_l2_upper_clean_typed_storage_lane"),
):
    STAGES.append(staged("p129_upper_clean_backend", new, (old,), role=old, result="named"))
for suffix in ("mesh_channel", "guarded_rs_soc_top", "rs_slices_top"):
    old = "VX_p2_upper_clean_" + suffix
    bridge = "VX_p2_upper_clean_release_" + suffix
    new = "VX_p2_disjoint_clean_" + suffix
    STAGES.extend((
        staged("p130_upper_clean_release_mount", bridge, (old,), role=old, result="named"),
        staged("p131_disjoint_clean_mount", new, (bridge,), role=bridge, result="named"),
    ))
for old, new in (
    ("VX_l2_upper_clean_typed_storage_lane", "VX_l2_disjoint_clean_typed_storage_lane"),
    ("VX_p2_upper_clean_rs_storage_backend", "VX_p2_disjoint_clean_rs_storage_backend"),
):
    STAGES.append(staged("p131_disjoint_clean_storage", new, (old,), role=old))
STAGES.append(staged("p133_clean_paired_storage_lane", "VX_l2_clean_paired_typed_storage_lane",
                     ("VX_l2_disjoint_clean_typed_storage_lane",)))
for old, new in (
    ("VX_p2_disjoint_clean_mesh_channel", "VX_p2_clean_paired_sector_mesh_channel"),
    ("VX_p2_disjoint_clean_rs_storage_backend", "VX_p2_clean_paired_rs_storage_backend"),
):
    STAGES.append(staged("p133_paired_mesh_backing", new, (old,), named_blob=True, result="named"))
for suffix in ("guarded_rs_soc_top", "rs_slices_top"):
    STAGES.append(staged("p133_real_permission_mount", "VX_p2_clean_paired_permission_" + suffix,
                         ("VX_p2_disjoint_clean_" + suffix,), named_blob=True,
                         text="VX_l2_clean_paired_permission_slice", result="named"))
for selector, old, new in (
    ("guard", "VX_p2_clean_paired_sector_core_guard", "VX_p2_clean_paired_release_core_guard"),
    ("mesh", "VX_p2_clean_paired_sector_mesh_channel", "VX_p2_clean_paired_release_mesh_channel"),
    ("directory", "VX_l2_clean_paired_permission_dir", "VX_l2_clean_paired_release_dir"),
    ("coordinator", "VX_l2_clean_paired_permission_coordinator", "VX_l2_clean_paired_release_coordinator"),
    ("slice", "VX_l2_clean_paired_permission_slice", "VX_l2_clean_paired_release_slice"),
    ("slices", "VX_p2_clean_paired_permission_rs_slices_top", "VX_p2_clean_paired_release_rs_slices_top"),
    ("top", "VX_p2_clean_paired_permission_guarded_rs_soc_top", "VX_p2_clean_paired_release_guarded_rs_soc_top"),
):
    STAGES.append(staged("p135_clean_paired_release_mount", new, (old,), role=selector, result="named"))
for suffix in ("core_guard", "mesh_channel", "guarded_rs_soc_top"):
    old = "VX_p2_clean_paired_release_" + suffix
    new = "VX_p2_clean_paired_buffer_" + suffix
    STAGES.append(staged("p137_same_home_ingress_mount", new, (old,),
                         role=old, named_blob=True, result="named"))
    # This historic API alone takes (source-like, role), not (role, source).
    step = STAGES[-1]
    STAGES[-1] = Stage(step.recipe, step.output, step.args[::-1], step.result, step.entry)


@dataclass(frozen=True)
class Source:
    role: str
    data: bytes

    @property
    def name(self) -> str:
        return Path(self.role).name

    @property
    def stem(self) -> str:
        return Path(self.role).stem

    def read_bytes(self) -> bytes:
        # Existing projector APIs that take a Path use only stem, name and
        # read_bytes. Passing the validated in-memory role avoids intermediates.
        return self.data


def require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def git_blob(raw: bytes) -> str:
    return sha1(f"blob {len(raw)}\0".encode("ascii") + raw).hexdigest()


def is_apache(raw: bytes) -> bool:
    head = raw[:1600]
    return b"SPDX-License-Identifier: Apache-2.0" in head or b"Apache License" in head


def directory(path: Path) -> Path:
    absolute = path.absolute()
    require(bool(SAFE_ABS.fullmatch(str(absolute))) and absolute.resolve(strict=True) == absolute
            and absolute.is_dir(), f"expected canonical directory with a safe file-list path: {path}")
    return absolute


def regular(path: Path) -> bytes:
    require(path.resolve(strict=True) == path and stat.S_ISREG(path.lstat().st_mode),
            f"expected a regular in-root source: {path}")
    return path.read_bytes()


def corpus_hash(data: dict[str, bytes]) -> str:
    return digest("".join(f"{name}\t{digest(raw)}\n" for name, raw in sorted(data.items())).encode("ascii"))


def json_bytes(obj: object) -> bytes:
    return (json.dumps(obj, sort_keys=True, indent=2) + "\n").encode("ascii")


def text_list(entries: list[str] | tuple[str, ...]) -> bytes:
    return ("\n".join(entries) + "\n").encode("ascii")


def stamp(role: str, path: Path, raw: bytes, kind: str) -> dict:
    return {
        "role": role, "path": str(path), "sha256": digest(raw), "git_blob": git_blob(raw),
        "kind": kind, "license": LICENSE,
    }


def load_corpus(source_root: Path) -> tuple[dict[str, bytes], tuple[str, ...]]:
    actual_derived = tuple(r[1:] for r in ORDER if r.startswith("@"))
    actual_tracked = tuple(r for r in ORDER if not r.startswith("@"))
    recipes = tuple(sorted({step.recipe for step in STAGES}))
    require(len(ORDER) == len(set(ORDER)) == 71 and len(actual_tracked) == 59 and
            len(actual_derived) == len(set(actual_derived)) == 12 and set(actual_derived) == set(DERIVED) and
            actual_derived[-1] == sv(TOP) and len(IMPLICIT) == 12 and len(recipes) == 16 and
            len({step.output for step in STAGES}) == len(STAGES) == 33,
            "unexpected production BOM/derivation shape")
    groups = dict(explicit=actual_tracked, implicit=IMPLICIT, project=PROJECT_INPUTS, recipes=recipes)
    all_bytes = {}
    for key, roles in groups.items():
        loaded = {}
        for role in roles:
            require(role == "LICENSE" or role.startswith(("hw/rtl/", "hw/scripts/")),
                    "nonproduction source role")
            require(role not in all_bytes and role not in loaded, f"duplicate production input: {role}")
            raw = regular(source_root / role)
            require(is_apache(raw), f"unsupported license header: {role}")
            loaded[role] = raw
        require(corpus_hash(loaded) == GROUP_SHA[key], f"drifted exact licensed production input group: {key}")
        all_bytes.update(loaded)
    require(len(all_bytes) == 100 and corpus_hash(all_bytes) == CORPUS_SHA,
            "drifted complete licensed production corpus")
    return all_bytes, recipes


def derived_sources(corpus: dict[str, bytes]) -> tuple[dict[str, bytes], list[dict]]:
    items = [Source(role, raw) for role, raw in corpus.items() if role.endswith(".sv")]
    assets = {item.name: item for item in items}
    require(len(assets) == len(items), "aliased tracked basenames")
    namespaces = {}
    records = []
    generated = {}
    for stage in STAGES:
        if stage.recipe not in namespaces:
            # The complete fixed corpus was validated before executing any
            # recipe. Compile the already checked bytes, not a reopened path.
            env = {"__name__": "_p139_sealed_production_recipe"}
            exec(compile(corpus[stage.recipe], stage.recipe, "exec", dont_inherit=True), env)
            namespaces[stage.recipe] = env
        args = []
        used = []
        for kind, value in stage.args:
            if kind == "literal":
                args.append(value)
                continue
            require(value in assets, f"unresolved ordered production recipe role: {value}")
            asset = assets[value]
            if kind == "blob":
                args.append(asset)
            elif kind == "bytes":
                args.append(asset.data)
            else:
                require(kind == "text", "unsupported stage argument")
                args.append(asset.data.decode("ascii"))
            used.append({"role": asset.role, "sha256": digest(asset.data)})
        method = namespaces[stage.recipe].get(stage.entry)
        require(callable(method), f"missing exact production entry: {stage.recipe}:{stage.entry}")
        result = method(*args)
        if stage.result == "bytes":
            raw = result
        elif stage.result == "edit-count":
            require(isinstance(result, tuple) and len(result) == 2 and
                    type(result[1]) is int and result[1] > 0, "wrong inverse recipe operand/receipt")
            raw = result[0]
        else:
            require(stage.result == "named" and isinstance(result, tuple) and len(result) == 3 and
                    result[0] in (stage.output, Path(stage.output).stem),
                    f"unexpected emitted product role: {stage.output}")
            raw = result[1]
            if isinstance(result[2], dict):
                require(result[2].get("inverse") is True, f"unverified inverse: {stage.output}")
            else:
                require(type(result[2]) is int and result[2] > 0, "wrong inverse edit receipt")
        require(isinstance(raw, bytes) and is_apache(raw) and stage.output not in assets and
                bool(re.search(rb"(?m)^module\s+" + re.escape(Path(stage.output).stem.encode("ascii")) + rb"\b", raw)),
                f"aliased, unlicensed, or misnamed product role: {stage.output}")
        active = stage.output in DERIVED
        role = ("rtl/" if active else "intermediate/") + stage.output
        assets[stage.output] = Source(role, raw)
        if active:
            require(digest(raw) == DERIVED[stage.output], f"drifted active production module: {stage.output}")
            generated[stage.output] = raw
        records.append({
            "recipe": stage.recipe, "entry": stage.entry, "inputs": used, "output": role,
            "output_sha256": digest(raw), "inverse_verified": True, "materialized": active,
        })
    require(set(generated) == set(DERIVED), "unresolved exact active derived roles")
    return generated, records


def plan(source: Path, build: Path, out: Path) -> tuple[dict[str, bytes], dict]:
    corpus, recipes = load_corpus(source)
    configured = {}
    for role, expected in CONFIGURED.items():
        raw = regular(build / role)
        require(digest(raw) == expected, f"wrong qualified configured header: {role}; use the exact configured RV64 aigpu-b2-tile profile")
        configured[role] = raw
    generated, derivations = derived_sources(corpus)
    rows = []
    for role in ORDER:
        if role.startswith("@"):
            name = role[1:]
            rows.append(stamp("rtl/" + name, out / "rtl" / name, generated[name], "derived"))
        else:
            rows.append(stamp(role, source / role, corpus[role], "tracked"))
    implicit = [stamp(role, build / role, configured[role], "configured") for role in CONFIGURED]
    implicit.extend(stamp(role, source / role, corpus[role], "tracked") for role in IMPLICIT)
    inc_dirs = (build / "hw", source / "hw/rtl", source / "hw/rtl/libs", source / "hw/rtl/coherence/dir")
    includes = ["+incdir+" + str(directory(p)) for p in inc_dirs]
    filelists = {
        "sources.f": text_list([row["path"] for row in rows]),
        "includes.f": text_list(includes),
        "defines.f": text_list(FLAGS),
    }
    manifest = {
        "schema_version": SCHEMA, "profile": PROFILE, "top": TOP,
        "source_root": str(source), "build_root": str(build), "bundle_root": str(out),
        "scope": "production RTL source assembly for asserted Verilator elaboration; modeled P2/RS only",
        "sources": rows, "implicit_sources": implicit,
        "includes": includes, "defines": list(FLAGS),
        "filelists": {name: {"path": str(out / name), "sha256": digest(raw)} for name, raw in filelists.items()},
        "project_inputs": [stamp(role, source / role, corpus[role], "tracked") for role in PROJECT_INPUTS],
        "recipes": [stamp(role, source / role, corpus[role], "tracked") for role in recipes],
        "derivations": derivations,
    }
    output = {"rtl/" + name: raw for name, raw in generated.items()}
    output.update(filelists)
    output["manifest.json"] = json_bytes(manifest)
    receipt = {
        "bundle_root": str(out), "manifest_sha256": digest(output["manifest.json"]),
        "profile": PROFILE, "top": TOP,
        "explicit_sources": len(rows), "implicit_sources": len(implicit), "derived_sources": len(generated),
    }
    return output, receipt


def emit(out: Path, output: dict[str, bytes], check: bool) -> None:
    if not check:
        # Exclusive directory and file creation; write manifest last. A
        # partial write never looks like a complete bundle to the consumer.
        out.mkdir()
        (out / "rtl").mkdir()
        for role, raw in output.items():
            with (out / role).open("xb") as fp:
                fp.write(raw)
    require(directory(out / "rtl") == out / "rtl", "missing canonical derived directory")
    expected_root = {"rtl", "sources.f", "includes.f", "defines.f", "manifest.json"}
    require({p.name for p in out.iterdir()} == expected_root and
            {"rtl/" + p.name for p in (out / "rtl").iterdir()} == {r for r in output if r.startswith("rtl/")},
            "unexpected generated production bundle role")
    for role, raw in output.items():
        require(regular(out / role) == raw, f"production bundle readback differs: {role}")


def main() -> None:
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--build-root", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        require(sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode,
                "invoke with python3 -I -S -B")
        source = directory(args.source_root)
        build = directory(args.build_root)
        out = args.out_dir.absolute()
        require(not build.is_relative_to(source) and out != build and out.is_relative_to(build)
                and not out.is_relative_to(source) and bool(SAFE_ABS.fullmatch(str(out)))
                and directory(out.parent) == out.parent,
                "require a new or checked out-of-tree bundle below the canonical configured build root")
        if args.check:
            directory(out)
        else:
            require(not out.exists() and not out.is_symlink(), "production bundle output already exists")
        output, receipt = plan(source, build, out)
        emit(out, output, args.check)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
