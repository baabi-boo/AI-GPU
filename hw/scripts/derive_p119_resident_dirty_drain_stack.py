#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the optional P119 directory frontend for a paid resident dirty drain.

Use the exact P118 projector and stock inputs, then apply narrow reversible
edits to its two in-memory projections and the tracked P118 wrapper. The
original queue, snoop filter, SRAM and sharer tracker remain authoritative.
No output is written to a checkout and no old or default route is selected.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys


RECIPE = "p119-local-no-owner-gets-resident-dirty-drain-v1"
MANIFEST_NAME = "resident-dirty-drain-stack.json"

# Direct tracked inputs bound before projection or execution.
_INPUT = {
    "fsm": ("VX_l2_moesi_fsm.sv",
     "ac64cce1eca02fa5d4d05a111b14654185fde8facd24f5b330a7e0c229a2925d"),
    "slice": ("VX_l2_coh_slice_top.sv",
     "99b2f44281de486903c0e8a2fa83d89e2ab5b47d686a7f4d53a1a90115370892"),
    "top": ("VX_p2_typed_coherent_rs_slice_top.sv",
     "9f438bc9caa0491af1248deff781aecc99d3e19a2e1e9e96cc0c4144a5e5573a"),
    "projector": ("derive_l2_paired_sector_typed_slice.py",
     "492eaaed4d23c942e409c2b097f67dec0f6b77edd7852adb754bd2abbf75d64b"),
}
# (pinned previous presentation, independently sealed output).
_SPEC = {
    "fsm": (
        ("VX_l2_moesi_paired_sector_typed_fsm.sv",
         "ab0a53f2dc8158042ac2e64ca3685ce49ab5ef82192c913da8b89df3017b1482"),
        ("VX_l2_moesi_paired_sector_typed_drain_fsm.sv",
         "e55b871b663fe89da543c1e253f7370c78935c092a9737a7e1bea208139cbf34"),
    ),
    "slice": (
        ("VX_l2_coh_paired_sector_typed_slice_top.sv",
         "6d59ec987c971f9f2f8e940dbb5918aed569322f93b3268a51646c9c8d6ea093"),
        ("VX_l2_coh_paired_sector_typed_drain_slice_top.sv",
         "3b1f5343f414687558d1ce488acffb64ea0f1e39ead7c2035e04e04588785c45"),
    ),
    "top": (
        ("VX_p2_typed_coherent_rs_slice_top.sv",
         "9f438bc9caa0491af1248deff781aecc99d3e19a2e1e9e96cc0c4144a5e5573a"),
        ("VX_p2_typed_coherent_rs_resident_drain_top.sv",
         "142e799818a052a27229eca18edf3a72937eb0fa7c28ae68caaa2ae873369444"),
    ),
}

# Unique intentional source sites, with a checked inverse on the complete
# result rather than a global text substitution or a duplicated source body.
_EDITS = {
    "fsm": (
        (
            (b"module VX_l2_moesi_paired_sector_typed_fsm #(\n"),
            (b"module VX_l2_moesi_paired_sector_typed_drain_fsm #(\n"),
        ),
        (
            (b"    output logic                                   storage_cmd_putm_authorized,\n"
             b"    output logic                                   profile_protocol_fault,\n"),
            (b"    output logic                                   storage_cmd_putm_authorized,\n"
             b"    output logic                                   storage_cmd_resident_drain_authorized,\n"
             b"    output logic                                   profile_protocol_fault,\n"),
        ),
        (
            (b"    // Exact terminal-kind ABI of VX_l2_coherent_typed_storage_lane.\n"
             b"    localparam logic [3:0] READ_HIT = 4'd0, READ_FILLED = 4'd1, DIRTY_RESIDENT = 4'd2,\n"
             b"        DIRECT_WRITE_COMMITTED = 4'd3, PROTOCOL_ERROR = 4'd13;\n"),
            (b"    // Exact terminal-kind ABI of VX_l2_coherent_typed_resident_drain_lane.\n"
             b"    localparam logic [3:0] READ_HIT = 4'd0, READ_FILLED = 4'd1, DIRTY_RESIDENT = 4'd2,\n"
             b"        DIRECT_WRITE_COMMITTED = 4'd3, PROTOCOL_ERROR = 4'd13,\n"
             b"        READ_CLEANED = 4'd14, RESIDENT_DRAIN_FAILED = 4'd15;\n"),
        ),
        (
            (b"    logic profile_status_valid_r, profile_putm_authorized_r, profile_refused_r;\n"
             b"    logic [3:0] profile_status_r;\n"),
            (b"    logic profile_status_valid_r, profile_putm_authorized_r, profile_refused_r;\n"
             b"    logic profile_resident_drain_authorized_r;\n"
             b"    logic [3:0] profile_status_r;\n"),
        ),
        (
            (b"    wire profile_req_read = req_r.op == COH_REQ_GETS || req_r.op == COH_REQ_GETM;\n"
             b"    wire profile_read_kind = storage_rsp_status == READ_HIT || storage_rsp_status == READ_FILLED;\n"
             b"    wire profile_write_kind = storage_rsp_status == DIRTY_RESIDENT || storage_rsp_status == DIRECT_WRITE_COMMITTED;\n"
             b"    wire profile_error_kind = storage_rsp_status > DIRECT_WRITE_COMMITTED && storage_rsp_status <= PROTOCOL_ERROR;\n"
             b"    wire profile_result_shape = ((profile_req_read && profile_read_kind)\n"
             b"            || (req_r.op == COH_REQ_PUTM && profile_write_kind) || profile_error_kind)\n"
             b"        && (profile_read_kind || (slc_rsp_rdata == '0 && slc_rsp_dirty == (storage_rsp_status == DIRTY_RESIDENT)));\n"),
            (b"    // Use the saved accepted snoop-filter evaluation, not the live\n"
             b"    // directory row (which may now be IS_D). An ordinary GETM or a live\n"
             b"    // shared/exclusive/owned row must never request resident dirty drain.\n"
             b"    wire profile_drain_origin = ord_active_r && req_r.op == COH_REQ_GETS\n"
             b"        && !dir_hit_r && !dir_ent_r.valid && dir_ent_r.state == DIR_ST_I\n"
             b"        && dir_ent_r.owner_node == '0 && dir_ent_r.sharer_vec == '0;\n"
             b"    wire profile_drain_enrolled = profile_resident_drain_authorized_r && profile_drain_origin;\n"
             b"    wire profile_req_read = req_r.op == COH_REQ_GETS || req_r.op == COH_REQ_GETM;\n"
             b"    wire profile_cleaned_kind = storage_rsp_status == READ_CLEANED && profile_drain_enrolled;\n"
             b"    wire profile_drain_failed_kind = storage_rsp_status == RESIDENT_DRAIN_FAILED && profile_drain_enrolled;\n"
             b"    wire profile_read_hit_kind = storage_rsp_status == READ_HIT || profile_cleaned_kind;\n"
             b"    wire profile_read_kind = profile_read_hit_kind || storage_rsp_status == READ_FILLED;\n"
             b"    wire profile_write_kind = storage_rsp_status == DIRTY_RESIDENT || storage_rsp_status == DIRECT_WRITE_COMMITTED;\n"
             b"    wire profile_error_kind = storage_rsp_status > DIRECT_WRITE_COMMITTED && storage_rsp_status <= PROTOCOL_ERROR;\n"
             b"    wire profile_result_shape = ((profile_req_read && profile_read_kind)\n"
             b"            || (req_r.op == COH_REQ_PUTM && profile_write_kind) || profile_error_kind || profile_drain_failed_kind)\n"
             b"        && (!(profile_cleaned_kind || profile_drain_failed_kind) || !slc_rsp_ecc_ue)\n"
             b"        && (!profile_cleaned_kind || !slc_rsp_dirty)\n"
             b"        && (profile_read_kind || (slc_rsp_rdata == '0 && slc_rsp_dirty == (storage_rsp_status == DIRTY_RESIDENT)));\n"),
        ),
        (
            (b"    assign storage_cmd_putm_authorized = profile_putm_authorized_r;\n"
             b"    assign profile_protocol_fault"),
            (b"    assign storage_cmd_putm_authorized = profile_putm_authorized_r;\n"
             b"    assign storage_cmd_resident_drain_authorized = profile_resident_drain_authorized_r;\n"
             b"    assign profile_protocol_fault"),
        ),
        (
            (b"            profile_putm_authorized_r <= 1'b0;\n"
             b"            profile_refused_r"),
            (b"            profile_putm_authorized_r <= 1'b0;\n"
             b"            profile_resident_drain_authorized_r <= 1'b0;\n"
             b"            profile_refused_r"),
        ),
        (
            (b"            if (coh_rsp_out_r.valid && coh_rsp_out_ready) begin\n"
             b"                coh_rsp_out_r.valid <= 1'b0;\n"),
            (b"            if (coh_rsp_out_r.valid && coh_rsp_out_ready) begin\n"
             b"                coh_rsp_out_r.valid <= 1'b0;\n"
             b"                profile_resident_drain_authorized_r <= 1'b0;\n"),
        ),
        (
            (b"                        profile_putm_authorized_r <= preflight == PROFILE_OK && eval_req.op == COH_REQ_PUTM\n"
             b"                                                  && profile_eval_owned;\n"),
            (b"                        profile_putm_authorized_r <= preflight == PROFILE_OK && eval_req.op == COH_REQ_PUTM\n"
             b"                                                  && profile_eval_owned;\n"
             b"                        profile_resident_drain_authorized_r <= 1'b0;\n"),
        ),
        (
            (b"                    blocked = PROFILE_OK;\n"
             b"                    if (storage_parked)\n"
             b"                        blocked = PROFILE_STORAGE;\n"),
            (b"                    blocked = PROFILE_OK;\n"
             b"                    if (storage_parked\n"
             b"                            || (profile_drain_origin && (profile_refused_r || profile_refuse_now)))\n"
             b"                        blocked = PROFILE_STORAGE;\n"),
        ),
        (
            (b"                        is_cur_own = profile_putm_authorized_r;\n"
             b"                        // GETS(I) is intentionally Shared"),
            (b"                        is_cur_own = profile_putm_authorized_r;\n"
             b"                        // The old evaluation was accepted and its actual\n"
             b"                        // order allocation is paid at this PLAN edge.\n"
             b"                        profile_resident_drain_authorized_r <= profile_drain_origin && ord_alloc_valid_r;\n"
             b"                        // GETS(I) is intentionally Shared"),
        ),
        (
            (b"                    if (!slc_cmd_valid_r && !dir_upd_valid_r) begin\n"
             b"                        if (storage_parked) begin\n"
             b"                            // No storage offer has escaped yet."),
            (b"                    if (!slc_cmd_valid_r && !dir_upd_valid_r) begin\n"
             b"                        if (storage_parked || (profile_resident_drain_authorized_r\n"
             b"                                && (profile_refused_r || profile_refuse_now))) begin\n"
             b"                            // No storage offer has escaped yet."),
        ),
        (
            (b"                        if (slc_rsp_ecc_ue || profile_error_kind) begin\n"
             b"                            profile_reason_r <= PROFILE_STORAGE;\n"
             b"                        end else if (profile_req_read && profile_read_kind) begin\n"
             b"                            l2_hit_r       <= storage_rsp_status == READ_HIT;\n"
             b"                            perf_l2_hit_r  <= storage_rsp_status == READ_HIT;\n"
             b"                            perf_l2_miss_r <= storage_rsp_status == READ_FILLED;\n"),
            (b"                        if (slc_rsp_ecc_ue || profile_error_kind || profile_drain_failed_kind) begin\n"
             b"                            profile_reason_r <= PROFILE_STORAGE;\n"
             b"                        end else if (profile_req_read && profile_read_kind) begin\n"
             b"                            l2_hit_r       <= profile_read_hit_kind;\n"
             b"                            perf_l2_hit_r  <= profile_read_hit_kind;\n"
             b"                            perf_l2_miss_r <= storage_rsp_status == READ_FILLED;\n"
             b"                            // A cleaned hit is backed by a paid WRITE, not\n"
             b"                            // a direct PUTM or a second backing READ/fill.\n"
             b"                            perf_wb_commit_r <= profile_cleaned_kind;\n"),
        ),
        (
            (b"    logic profile_check_hold_q, profile_check_take_q;\n"),
            (b"    logic profile_check_hold_q, profile_check_take_q;\n"
             b"    logic profile_check_cmd_hold_q, profile_check_drain_auth_q;\n"),
        ),
        (
            (b"            profile_check_hold_q <= 1'b0;\n"
             b"            profile_check_take_q <= 1'b0;\n"),
            (b"            profile_check_hold_q <= 1'b0;\n"
             b"            profile_check_take_q <= 1'b0;\n"
             b"            profile_check_cmd_hold_q <= 1'b0;\n"
             b"            profile_check_drain_auth_q <= 1'b0;\n"),
        ),
        (
            (b"            if (slc_rsp_valid && slc_rsp_ready)\n"
             b"                assert (!slc_cmd_valid_r && profile_match);\n"
             b"            profile_check_hold_q"),
            (b"            if (slc_rsp_valid && slc_rsp_ready)\n"
             b"                assert (!slc_cmd_valid_r && profile_match);\n"
             b"            if (storage_cmd_resident_drain_authorized)\n"
             b"                assert (profile_drain_origin && !storage_cmd_putm_authorized);\n"
             b"            if (profile_check_cmd_hold_q)\n"
             b"                assert (slc_cmd_valid_r && storage_cmd_resident_drain_authorized == profile_check_drain_auth_q);\n"
             b"            profile_check_cmd_hold_q <= slc_cmd_valid_r && !slc_cmd_ready;\n"
             b"            profile_check_drain_auth_q <= storage_cmd_resident_drain_authorized;\n"
             b"            profile_check_hold_q"),
        ),
    ),
    "slice": (
        (
            (b"module VX_l2_coh_paired_sector_typed_slice_top #(\n"),
            (b"module VX_l2_coh_paired_sector_typed_drain_slice_top #(\n"),
        ),
        (
            (b"    output logic                                   storage_cmd_putm_authorized,\n"
             b"\n"
             b"    input  logic"),
            (b"    output logic                                   storage_cmd_putm_authorized,\n"
             b"    output logic                                   storage_cmd_resident_drain_authorized,\n"
             b"\n"
             b"    input  logic"),
        ),
        (
            (b"    VX_l2_moesi_paired_sector_typed_fsm #(\n"),
            (b"    VX_l2_moesi_paired_sector_typed_drain_fsm #(\n"),
        ),
        (
            (b"        .storage_cmd_putm_authorized (storage_cmd_putm_authorized),\n"
             b"        .profile_protocol_fault"),
            (b"        .storage_cmd_putm_authorized (storage_cmd_putm_authorized),\n"
             b"        .storage_cmd_resident_drain_authorized (storage_cmd_resident_drain_authorized),\n"
             b"        .profile_protocol_fault"),
        ),
        (
            (b"                assert (storage_cmd_putm_authorized == (storage_cmd_op == COH_REQ_PUTM));\n"),
            (b"                assert (storage_cmd_putm_authorized == (storage_cmd_op == COH_REQ_PUTM));\n"
             b"                if (storage_cmd_resident_drain_authorized)\n"
             b"                    assert (storage_cmd_op == COH_REQ_GETS && !storage_cmd_putm_authorized);\n"),
        ),
    ),
    "top": (
        (
            (b"// Opt-in local two-slice coherent interface to the typed RS storage backend.\n"
             b"// No mesh, dual-die, snoop service, upper coherent requests, or default P2\n"
             b"// routing is selected here. The projected slice keeps stock directory,\n"
             b"// order and sharer authority; the backend keeps the actual data and media\n"
             b"// ownership behind its typed storage settlement channel.\n"
             b"module VX_p2_typed_coherent_rs_slice_top import VX_l2_moesi_pkg::*; (\n"),
            (b"// Opt-in local two-slice interface with a paid resident drain for an\n"
             b"// ordered, directory-vacant lower-sector GETS. Directory, order and\n"
             b"// sharer authority remain in the projected stock slice. The backend\n"
             b"// owns the real SRAM and modeled RS media through typed settlement.\n"
             b"// No mesh, dual-die, snoop service, upper coherent access or default route.\n"
             b"module VX_p2_typed_coherent_rs_resident_drain_top import VX_l2_moesi_pkg::*; (\n"),
        ),
        (
            (b"    wire [1:0] storage_cmd_putm_authorized;\n"
             b"    wire [1:0] storage_rsp_valid;\n"),
            (b"    wire [1:0] storage_cmd_putm_authorized;\n"
             b"    wire [1:0] storage_cmd_resident_drain_authorized;\n"
             b"    wire [1:0] storage_rsp_valid;\n"),
        ),
        (
            (b"        VX_l2_coh_paired_sector_typed_slice_top #(\n"),
            (b"        VX_l2_coh_paired_sector_typed_drain_slice_top #(\n"),
        ),
        (
            (b"            .storage_cmd_putm_authorized(storage_cmd_putm_authorized[s]),\n"
             b"            .storage_rsp_valid"),
            (b"            .storage_cmd_putm_authorized(storage_cmd_putm_authorized[s]),\n"
             b"            .storage_cmd_resident_drain_authorized(storage_cmd_resident_drain_authorized[s]),\n"
             b"            .storage_rsp_valid"),
        ),
        (
            (b"    // Parameter/ownership/window policy in this backend is unchanged from\n"
             b"    // the mounted typed-storage profile. Directory proof supplies PUTM\n"
             b"    // authority, and only that per-slice wire feeds the backend command.\n"
             b"    VX_p2_typed_rs_storage_backend_top u_storage (\n"),
            (b"    // The original PUTM and new resident-drain permissions are independent.\n"
             b"    // Only each real directory slice can supply either; no public override.\n"
             b"    VX_p2_typed_rs_resident_drain_backend_top u_storage (\n"),
        ),
        (
            (b"        .cmd_putm_authorized(storage_cmd_putm_authorized),\n"
             b"        .rsp_valid"),
            (b"        .cmd_putm_authorized(storage_cmd_putm_authorized),\n"
             b"        .cmd_resident_drain_authorized(storage_cmd_resident_drain_authorized),\n"
             b"        .rsp_valid"),
        ),
    ),
}


class ProjectionError(ValueError):
    """An exact input, splice, or its reversal did not match the recipe."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _verify(data: bytes, pin: tuple[str, str]) -> None:
    if _sha(data) != pin[1]:
        raise ProjectionError(f"{pin[0]}: exact byte digest mismatch")


def _rewrite(data: bytes, role: str, *, inverse: bool) -> bytes:
    for index, (old, new) in (reversed(tuple(enumerate(_EDITS[role]))) if inverse
                              else enumerate(_EDITS[role])):
        anchor, replacement = (new, old) if inverse else (old, new)
        if anchor == replacement or data.count(anchor) != 1:
            direction = "inverse" if inverse else "forward"
            raise ProjectionError(f"{role}: nonunique {direction} context at site {index + 1}")
        data = data.replace(anchor, replacement, 1)
    return data


def restore(output: bytes, role: str) -> bytes:
    """Recover and verify the exact P118 projection or tracked wrapper."""
    before, after = _SPEC[role]
    _verify(output, after)
    restored = _rewrite(output, role, inverse=True)
    _verify(restored, before)
    return restored


def derive(previous: bytes, role: str) -> bytes:
    before, after = _SPEC[role]
    _verify(previous, before)
    result = _rewrite(previous, role, inverse=False)
    _verify(result, after)
    if restore(result, role) != previous:
        raise ProjectionError(f"{role}: inverse did not restore prior input")
    return result


def _predecessor(source: bytes) -> dict:
    # Already-published P118 tooling supplies the first exact derivation and
    # the fresh-dir no-follow output policy. Execute only its pinned bytes
    # in a local namespace, with no sys.modules mutation or bytecode cache.
    _verify(source, _INPUT["projector"])
    local = {"__name__": "_p119_exact_p118_projector"}
    exec(compile(source, _INPUT["projector"][0], "exec", dont_inherit=True), local)
    return local


def _compose(predecessor: dict, inputs: dict[str, bytes]) -> dict[str, bytes]:
    result = {}
    for role in ("fsm", "slice", "top"):
        pin = _INPUT[role]
        original = inputs[role]
        _verify(original, pin)
        old = predecessor["derive"](original, pin[0]) if role != "top" else original
        new = derive(old, role)
        previous = restore(new, role)
        recovered = (predecessor["restore"](original, previous, pin[0])
                     if role != "top" else previous)
        if recovered != original:
            raise ProjectionError(f"{role}: composed inverse changed tracked input")
        result[_SPEC[role][1][0]] = new
    return result


def manifest() -> bytes:
    receipt = {
        "format_version": 1,
        "recipe": RECIPE,
        "inverse_verified": True,
        "sources": dict(_INPUT.values()),
        "predecessor_projections": dict(_SPEC[role][0] for role in ("fsm", "slice")),
        "artifacts": dict(pair[1] for pair in _SPEC.values()),
        "edit_sites": {role: len(sites) for role, sites in _EDITS.items()},
    }
    return (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("ascii")


def _read_projector(path: Path) -> bytes:
    basename = _INPUT["projector"][0]
    if path.name != basename or path.resolve(strict=True) != path.absolute() or not path.is_file():
        raise ProjectionError(f"{basename}: expected a canonical regular file")
    with path.open("rb") as stream:
        return stream.read(1 << 20)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--p118-projector", type=Path, required=True, help=_INPUT["projector"][0])
    parser.add_argument("--fsm-source", type=Path, required=True, help=_INPUT["fsm"][0])
    parser.add_argument("--slice-source", type=Path, required=True, help=_INPUT["slice"][0])
    parser.add_argument("--top-source", type=Path, required=True, help=_INPUT["top"][0])
    parser.add_argument("--out-dir", type=Path, required=True, help="fresh out-of-checkout directory")
    args = parser.parse_args(argv)
    try:
        predecessor = _predecessor(_read_projector(args.p118_projector))
        inputs = {
            role: predecessor["load_exact"](path, _INPUT[role][0])
            for role, path in (("fsm", args.fsm_source), ("slice", args.slice_source), ("top", args.top_source))
        }
        artifacts = _compose(predecessor, inputs)
        receipt = manifest()
        predecessor["write_fresh"](args.out_dir, {**artifacts, MANIFEST_NAME: receipt})
    except (OSError, ValueError) as error:
        print(f"P119 resident dirty drain frontend: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(receipt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
