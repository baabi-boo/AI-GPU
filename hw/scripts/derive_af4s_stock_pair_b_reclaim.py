#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Produce the optional nine-client AF4S stock-pair reclaim top out of tree.

The original eight-client top remains the source of stock, board and
publication behavior. Only the exact frozen parent body and exact two
seam leaves may be assembled by this recipe. No generated RTL is a
tracked source; native acceptance is a separate configured gate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys


SOURCE_NAME = "VX_dxa_v2_af4s_stock_pair_b_load.sv"
SOURCE_SHA256 = "1294c745c9d5a7b280d303d9e3b58189c55f73095988962b5adec9ce2d93c760"
WITNESS_NAME = "VX_dxa_v2_af4s_mx_write_fault_witness.sv"
WITNESS_SHA256 = "a3a3f3018df53deb7613fbafbb9edbfb2c4686e2a77ff27c8394afe8d5242831"
WRITER_NAME = "VX_dxa_v2_af4s_reclaim_writer.sv"
WRITER_SHA256 = "3c0cbcf0fbe1e2c29977b1d5ce0969de8efa8f36a7058c009f8fe6c87a22313d"
OUTPUT_NAME = "VX_dxa_v2_af4s_stock_pair_b_reclaim.sv"
OUTPUT_SHA256 = "0c7e72a4fd1e9e6449e5c3e5b23ded5ae30d86e0ac073a3d69310c40f6d61717"
MANIFEST_NAME = "af4s-stock-pair-b-reclaim.json"
RECIPE = "af4s-n8-k32-reclaim-v1"

# Each change is independently anchored and undone in reverse order.
# Source/result digests and inverse equality are mandatory.
HUNKS: tuple[tuple[bytes, bytes], ...] = (
    (b"""module VX_dxa_v2_af4s_stock_pair_b_load import""",
     b"""// This projection adds separately authorized reclaim, never a stock launch
// on failed preparation. It does not modify the source P87 top or guard.
module VX_dxa_v2_af4s_stock_pair_b_reclaim import"""),
    (b"""    input wire [31:0] cmd_source_bytes,

    VX_mem_bus_if.master icache_bus_if""",
     b"""    input wire [31:0] cmd_source_bytes,

    // The old owner certifies exclusive access to the four masked ranges.
    // Both producers hold a stalled VALID and its complete tuple through
    // acceptance (or a coordinated reset). READY-low is not cancellation.
    input wire reclaim_valid,
    output wire reclaim_ready,
    input wire [31:0] reclaim_epoch,
    input wire reclaim_exclusive,
    output wire reclaim_eligible,
    output wire reclaim_rsp_valid,
    input wire reclaim_rsp_ready,
    output wire [31:0] reclaim_rsp_epoch,
    output wire [1:0] reclaim_rsp_status,
    output wire [3:0] reclaim_rsp_attempted_mask,
    output wire [3:0] reclaim_rsp_paid_mask,
    output wire [3:0] reclaim_rsp_corrected_mask,
    output wire reclaim_release_fire,
    output wire reclaim_protocol_fault,
    output wire reclaim_guard_owed,

    VX_mem_bus_if.master icache_bus_if"""),
    (b"""                     GROUP_FAIL = 3'd3, SERVICE_PROTOCOL = 3'd4;

    function""",
     b"""                     GROUP_FAIL = 3'd3, SERVICE_PROTOCOL = 3'd4;
    localparam [3:0] PREP_MX_WRITE_ERROR = 4'd13;
    localparam [1:0] RECLAIM_OK = 2'd0;

    function"""),
    (b"""        S_GROUP, S_RETIRE, S_RETIRE_CHECK, S_PREP_RESULT, S_PARKED
    } state_t;""",
     b"""        S_GROUP, S_RETIRE, S_RETIRE_CHECK, S_PREP_RESULT, S_PARKED,
        S_RECLAIM_WAIT, S_RECLAIM_RUN, S_RECLAIM_CHECK
    } state_t;"""),
    (b"""    logic [2:0] prep_status_q;
    wire fault_now;""",
     b"""    logic [2:0] prep_status_q;
    logic [31:0] outer_epoch_q;
    logic [1:0][31:0] outer_seq_q;
    logic recoverable_q, stock_bound_q;
    wire mx_write_fault_fire, mx_witness_ambiguous;
    wire owner_fault_now, fault_now;
    wire old_guard_active, any_guard_active, c8_request_active;
    wire writer_cmd_ready, writer_rsp_valid, writer_rsp_ready, writer_busy, writer_quarantined;"""),
    (b"""                   && cmd_epoch != 0 && cmd_seq[0] != 0 && cmd_seq[1] != 0 && cmd_seq[0] != cmd_seq[1];

    wire prep_cmd_ready""",
     b"""                   && cmd_epoch != 0 && cmd_seq[0] != 0 && cmd_seq[1] != 0 && cmd_seq[0] != cmd_seq[1];
    // A failed preparation never reaches P66, so it cannot advance that
    // child's counters. Record the outer allocation too, with no wrap.
    wire outer_fresh = cmd_epoch > outer_epoch_q
                    && cmd_seq[0] > outer_seq_q[0] && cmd_seq[1] > outer_seq_q[1];

    wire prep_cmd_ready"""),
    (b"""    wire retire_owned = state_q == S_RETIRE && scratch_q && group_identity
                     && (&lane_sealed) && (&member_owner_drained);
""",
     b"""    wire retire_owned = state_q == S_RETIRE && scratch_q && group_identity
                     && (&lane_sealed) && (&member_owner_drained);
    wire reclaim_phase = state_q == S_RECLAIM_WAIT || state_q == S_RECLAIM_RUN
                      || state_q == S_RECLAIM_CHECK;
    wire reclaim_owner_ok = scratch_q && recoverable_q && !lease_active && !stock_bound_q
                         && prep_seen_q && prep_status_q == PREP_FAIL && !prep_q.published
                         && prep_q.error_code == PREP_MX_WRITE_ERROR && prep_q.epoch == job_q.pair.epoch;
    // Quiet pins only supplement the paid c4/typed prep lifecycle; by
    // themselves they do not demonstrate an older allocation drained.
    wire reclaim_idle = !any_guard_active && !reclaim_guard_owed && !writer_busy && !writer_quarantined;
    assign reclaim_eligible = !reset && state_q == S_RECLAIM_WAIT && reclaim_owner_ok
                           && reclaim_idle && new_offer_ok && !mx_witness_ambiguous && writer_cmd_ready;
    assign reclaim_ready = reclaim_eligible && reclaim_exclusive && reclaim_epoch == job_q.pair.epoch;
    // Writer READY does not depend on its VALID. This is the common
    // authorization/admission edge, not a retractable private offer.
    wire reclaim_cmd_fire = reclaim_valid && reclaim_ready;
    wire writer_rsp_owned = state_q == S_RECLAIM_RUN && scratch_q
                         && reclaim_rsp_epoch == job_q.pair.epoch;
    assign reclaim_rsp_valid = !reset && writer_rsp_valid && writer_rsp_owned;
    assign writer_rsp_ready = reclaim_rsp_valid && reclaim_rsp_ready;
    wire reclaim_rsp_fire = reclaim_rsp_valid && reclaim_rsp_ready;
    wire reclaim_result_ok = reclaim_rsp_status == RECLAIM_OK && reclaim_rsp_attempted_mask == 4'b1111
                          && reclaim_rsp_paid_mask == 4'b1111 && reclaim_rsp_corrected_mask[1:0] == '0;
    wire writer_boundary_fault = (writer_rsp_valid && !writer_rsp_owned)
                              || (c8_request_active && state_q != S_RECLAIM_RUN);
"""),
    (b"""    wire no_phy_debt = state_q == S_IDLE || state_q == S_PUBLISH_OFFER || state_q == S_PUBLISH_CHECK
                    || state_q == S_BIND_OFFER || state_q == S_PREP_RESULT || state_q == S_RETIRE_CHECK;
    wire unexpected_idle_completion = no_phy_debt && (|(phy_cpl_valid & phy_cpl_ready));
    wire unexpected_unowned_drain = no_phy_debt && !lease_active && (|owner_drain_valid);
    assign fault_now = unexpected_idle_completion || unexpected_unowned_drain || guard_protocol_fault""",
     b"""    wire no_phy_debt = state_q == S_IDLE || state_q == S_PUBLISH_OFFER || state_q == S_PUBLISH_CHECK
                    || state_q == S_BIND_OFFER || state_q == S_PREP_RESULT || state_q == S_RETIRE_CHECK
                    || state_q == S_RECLAIM_WAIT || state_q == S_RECLAIM_CHECK
                    || (state_q == S_RECLAIM_RUN && !reclaim_guard_owed);
    wire unexpected_idle_completion = no_phy_debt && (|(phy_cpl_valid & phy_cpl_ready));
    wire unexpected_unowned_drain = (no_phy_debt || reclaim_phase) && !lease_active && (|owner_drain_valid);
    // Neither the writer's own current sideband nor live witness output
    // feeds the scope input. The passive witness observes actual fires
    // and is sampled separately, not used to gate those handshakes.
    assign owner_fault_now = unexpected_idle_completion || unexpected_unowned_drain || guard_protocol_fault
                          || (reclaim_phase && (!reclaim_owner_ok || old_guard_active))"""),
    (b"""                   || (state_q == S_RETIRE_CHECK && lease_active);
    assign cmd_ready = !reset && CONFIG_OK && state_q == S_IDLE && new_offer_ok
                    && (!context_ok || tile_bind_ready);""",
     b"""                   || (state_q == S_RETIRE_CHECK && lease_active);
    assign fault_now = owner_fault_now || writer_boundary_fault || reclaim_protocol_fault;
    assign cmd_ready = !reset && CONFIG_OK && state_q == S_IDLE && new_offer_ok
                    && (!context_ok || (outer_fresh && tile_bind_ready));"""),
    (b"""    assign scratch_release_fire = !reset && state_q == S_RETIRE_CHECK && scratch_q
                               && !lease_active && new_offer_ok;
    assign busy = !reset && state_q != S_IDLE;
    assign quarantined = !reset && (service_protocol_fault || group_quarantined || state_q == S_PARKED
                                  || (state_q == S_PREP_RESULT && scratch_q));""",
     b"""    wire normal_release_fire = !reset && state_q == S_RETIRE_CHECK && scratch_q
                            && !lease_active && new_offer_ok;
    // A successful cleanup receipt is historical. Only this separate
    // checked edge transfers the previously allocated scratch.
    assign reclaim_release_fire = !reset && state_q == S_RECLAIM_CHECK && reclaim_owner_ok
                               && reclaim_idle && new_offer_ok && !mx_witness_ambiguous;
    assign scratch_release_fire = normal_release_fire || reclaim_release_fire;
    assign busy = !reset && state_q != S_IDLE;
    assign quarantined = !reset && (service_protocol_fault || group_quarantined || state_q == S_PARKED
                                  || reclaim_phase || (state_q == S_PREP_RESULT && scratch_q));"""),
    (b"""            prep_status_q <= BAD_SCOPE;
            service_protocol_fault <= 1'b0;
        end else begin
            if (fault_now)
                service_protocol_fault <= 1'b1;
            case (state_q)""",
     b"""            prep_status_q <= BAD_SCOPE;
            outer_epoch_q <= '0;
            outer_seq_q <= '0;
            recoverable_q <= 1'b0;
            stock_bound_q <= 1'b0;
            service_protocol_fault <= 1'b0;
        end else begin
            if (fault_now || mx_witness_ambiguous)
                service_protocol_fault <= 1'b1;
            if (tile_bind_valid && tile_bind_ready)
                stock_bound_q <= 1'b1;
            case (state_q)"""),
    (b"""                    prep_status_q <= BAD_SCOPE;
                    state_q <= context_ok ? S_PUBLISH_OFFER : S_PREP_RESULT;""",
     b"""                    prep_status_q <= BAD_SCOPE;
                    recoverable_q <= 1'b0;
                    stock_bound_q <= 1'b0;
                    if (context_ok) begin
                        outer_epoch_q <= cmd_epoch;
                        outer_seq_q <= cmd_seq;
                    end
                    state_q <= context_ok ? S_PUBLISH_OFFER : S_PREP_RESULT;"""),
    (b"""                    prep_seen_q <= 1'b1;
                    state_q <= S_PUBLISH_CHECK;""",
     b"""                    prep_seen_q <= 1'b1;
                    recoverable_q <= mx_write_fault_fire && failed_shape
                                  && prep_live.error_code == PREP_MX_WRITE_ERROR;
                    state_q <= S_PUBLISH_CHECK;"""),
    (b"""                S_RETIRE_CHECK: if (scratch_release_fire) begin""",
     b"""                S_RETIRE_CHECK: if (normal_release_fire) begin"""),
    (b"""                S_PREP_RESULT: if (rsp_ready)
                    state_q <= (scratch_q || !new_offer_ok) ? S_PARKED : S_IDLE;
                S_PARKED: begin end""",
     b"""                S_PREP_RESULT: if (rsp_ready) begin
                    if (reclaim_owner_ok && reclaim_idle && new_offer_ok && !mx_witness_ambiguous)
                        state_q <= S_RECLAIM_WAIT;
                    else
                        state_q <= (scratch_q || !new_offer_ok) ? S_PARKED : S_IDLE;
                end
                S_RECLAIM_WAIT: if (!new_offer_ok || mx_witness_ambiguous) begin
                    state_q <= S_PARKED;
                end else if (reclaim_cmd_fire) begin
                    state_q <= S_RECLAIM_RUN;
                end
                S_RECLAIM_RUN: if (reclaim_rsp_fire)
                    state_q <= reclaim_result_ok && new_offer_ok && !mx_witness_ambiguous
                             ? S_RECLAIM_CHECK : S_PARKED;
                S_RECLAIM_CHECK: if (reclaim_release_fire) begin
                    scratch_q <= 1'b0;
                    recoverable_q <= 1'b0;
                    state_q <= S_IDLE;
                end else begin
                    state_q <= S_PARKED;
                end
                S_PARKED: begin end"""),
    (b"""    // 5..7 are stock pair write/fetch/payload. The guard owns arbitration,
    // same-beat ordering, masked RMW, corrected reads and matching returns.
    wire [7:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready;
    wire [7:0] guard_rsp_corrected, guard_rsp_error;
    wire [1:0] guard_req_op [8], guard_rsp_op [8];
    wire [24:0] guard_req_beat [8];
    wire [7:0] guard_req_tag [8], guard_rsp_tag [8];
    wire [511:0] guard_req_data [8], guard_rsp_data [8];
    wire [63:0] guard_req_strobe [8];""",
     b"""    // 5..7 are stock pair write/fetch/payload; 8 is the dedicated writer.
    // The one common guard still owns same-beat ordering, RMW and returns.
    wire [8:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready;
    wire [8:0] guard_rsp_corrected, guard_rsp_error;
    wire [1:0] guard_req_op [9], guard_rsp_op [9];
    wire [24:0] guard_req_beat [9];
    wire [7:0] guard_req_tag [9], guard_rsp_tag [9];
    wire [511:0] guard_req_data [9], guard_rsp_data [9];
    wire [63:0] guard_req_strobe [9];
    assign old_guard_active = |(guard_req_valid[7:0] | guard_rsp_valid[7:0]);
    assign any_guard_active = old_guard_active || guard_req_valid[8] || guard_rsp_valid[8];
    assign c8_request_active = guard_req_valid[8];
    `UNUSED_VAR (guard_rsp_data[8])"""),
    (b"""    VX_hbm3e_guarded_top #(
        .CLIENTS(8), .CHANNELS(2),""",
     b"""    VX_dxa_v2_af4s_mx_write_fault_witness #(.MX_BEAT(MX_B_BASE[30:6])) u_mx_witness (
        .clk, .reset,
        .prep_begin_fire(prep_cmd_valid && prep_cmd_ready), .prep_begin_epoch(job_q.pair.epoch),
        .prep_end_fire(prep_rsp_fire), .prep_end_epoch(prep_live.epoch),
        .c4_req_fire(guard_req_valid[4] && guard_req_ready[4]), .c4_req_op(guard_req_op[4]),
        .c4_req_beat(guard_req_beat[4]), .c4_req_tag(guard_req_tag[4]), .c4_req_strobe(guard_req_strobe[4]),
        .c4_rsp_fire(guard_rsp_valid[4] && guard_rsp_ready[4]), .c4_rsp_op(guard_rsp_op[4]),
        .c4_rsp_tag(guard_rsp_tag[4]), .c4_rsp_error(guard_rsp_error[4]),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_error,
        .write_fault_fire(mx_write_fault_fire), .ambiguous(mx_witness_ambiguous)
    );

    VX_dxa_v2_af4s_reclaim_writer #(
        .IMAGE_FIRST_BEAT(IMAGE_BASE[30:6]), .RAW_SCALE_BEAT(SCALE_SCRATCH_BASE[30:6])
    ) u_reclaim_writer (
        .clk, .reset, .cmd_valid(reclaim_cmd_fire), .cmd_ready(writer_cmd_ready), .cmd_epoch(job_q.pair.epoch),
        .scope_fault(service_protocol_fault || owner_fault_now),
        .rsp_valid(writer_rsp_valid), .rsp_ready(writer_rsp_ready), .rsp_epoch(reclaim_rsp_epoch),
        .rsp_status(reclaim_rsp_status), .rsp_attempted_mask(reclaim_rsp_attempted_mask),
        .rsp_paid_mask(reclaim_rsp_paid_mask), .rsp_corrected_mask(reclaim_rsp_corrected_mask),
        .busy(writer_busy), .quarantined(writer_quarantined),
        .protocol_fault(reclaim_protocol_fault), .guard_owed(reclaim_guard_owed),
        .guard_req_valid(guard_req_valid[8]), .guard_req_ready(guard_req_ready[8]),
        .guard_req_op(guard_req_op[8]), .guard_req_beat(guard_req_beat[8]), .guard_req_tag(guard_req_tag[8]),
        .guard_req_data(guard_req_data[8]), .guard_req_strobe(guard_req_strobe[8]),
        .guard_rsp_valid(guard_rsp_valid[8]), .guard_rsp_ready(guard_rsp_ready[8]),
        .guard_rsp_op(guard_rsp_op[8]), .guard_rsp_tag(guard_rsp_tag[8]),
        .guard_rsp_error(guard_rsp_error[8]), .guard_rsp_corrected(guard_rsp_corrected[8])
    );

    VX_hbm3e_guarded_top #(
        .CLIENTS(9), .CHANNELS(2),"""),
    (b"""        scratch_release_fire |-> !cmd_ready && $past(group_retire_fire && retire_owned));""",
     b"""        normal_release_fire |-> !cmd_ready && $past(group_retire_fire && retire_owned));
    assert property (@(posedge clk) disable iff (reset)
        reclaim_release_fire |-> !cmd_ready && !normal_release_fire
            && $past(reclaim_rsp_fire && reclaim_result_ok));"""),
    (b"""            && guard_req_beat[7] >= IMAGE_BASE[30:6] && guard_req_beat[7] <= IMAGE_BASE[30:6] + 25'd2);
`endif""",
     b"""            && guard_req_beat[7] >= IMAGE_BASE[30:6] && guard_req_beat[7] <= IMAGE_BASE[30:6] + 25'd2);
    assert property (@(posedge clk) disable iff (reset)
        cmd_valid && !cmd_ready |=> cmd_valid &&
        $stable({cmd_epoch, cmd_seq, cmd_phase, cmd_pc, cmd_entry, cmd_source_addr, cmd_source_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        reclaim_valid && !reclaim_ready |=> reclaim_valid && $stable({reclaim_epoch, reclaim_exclusive}));
    assert property (@(posedge clk) disable iff (reset)
        cmd_fire && context_ok |-> outer_fresh);
    assert property (@(posedge clk) disable iff (reset)
        $rose(state_q == S_RECLAIM_WAIT) |-> $past(state_q == S_PREP_RESULT && rsp_valid && rsp_ready
            && reclaim_owner_ok && reclaim_idle && new_offer_ok && !mx_witness_ambiguous));
    assert property (@(posedge clk) disable iff (reset)
        reclaim_phase |-> scratch_q && !lease_active && !tile_bind_valid && !cmd_ready);
    assert property (@(posedge clk) disable iff (reset)
        reclaim_cmd_fire |-> state_q == S_RECLAIM_WAIT && reclaim_eligible
            && reclaim_exclusive && reclaim_epoch == job_q.pair.epoch);
    assert property (@(posedge clk) disable iff (reset)
        reclaim_rsp_valid && !reclaim_rsp_ready |=> reclaim_rsp_valid &&
        $stable({reclaim_rsp_epoch, reclaim_rsp_status, reclaim_rsp_attempted_mask,
                 reclaim_rsp_paid_mask, reclaim_rsp_corrected_mask}));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid[8] |-> state_q == S_RECLAIM_RUN && scratch_q && !lease_active);
    assert property (@(posedge clk) disable iff (reset)
        state_q == S_PARKED |=> state_q == S_PARKED && !cmd_ready && !reclaim_ready && !scratch_release_fire);
`endif"""),
)


class ProjectionError(ValueError):
    """Refuse incompatible inputs or an ambiguous/out-of-scope projection."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _verify(data: bytes, expected: str, label: str) -> None:
    if _sha256(data) != expected:
        raise ProjectionError(f"{label}: byte digest does not match exact release source")


def _project(data: bytes, *, inverse: bool) -> bytes:
    order = range(len(HUNKS) - 1, -1, -1) if inverse else range(len(HUNKS))
    for index in order:
        original, projected = HUNKS[index]
        search, replace = (projected, original) if inverse else (original, projected)
        if data.count(search) != 1:
            raise ProjectionError(f"hunk {index + 1}: missing or ambiguous exact context")
        data = data.replace(search, replace, 1)
    return data


def derive(source: bytes, witness: bytes, writer: bytes) -> bytes:
    """Return a verified body; dependency files are never rewritten."""
    _verify(source, SOURCE_SHA256, SOURCE_NAME)
    _verify(witness, WITNESS_SHA256, WITNESS_NAME)
    _verify(writer, WRITER_SHA256, WRITER_NAME)
    result = _project(source, inverse=False)
    _verify(result, OUTPUT_SHA256, OUTPUT_NAME)
    if _project(result, inverse=True) != source:
        raise ProjectionError("inverse projection did not restore exact source bytes")
    return result


def restore(generated: bytes) -> bytes:
    """Invert only the exact authorized derivative."""
    _verify(generated, OUTPUT_SHA256, OUTPUT_NAME)
    source = _project(generated, inverse=True)
    _verify(source, SOURCE_SHA256, SOURCE_NAME)
    return source


def manifest() -> bytes:
    record = {
        "artifact": {"filename": OUTPUT_NAME, "sha256": OUTPUT_SHA256},
        "format_version": 1,
        "inverse_verified": True,
        "recipe": RECIPE,
        "sources": {
            SOURCE_NAME: SOURCE_SHA256,
            WITNESS_NAME: WITNESS_SHA256,
            WRITER_NAME: WRITER_SHA256,
        },
    }
    return (json.dumps(record, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")


def _load(path: Path, name: str) -> bytes:
    if path.name != name or path.is_symlink() or not path.is_file():
        raise ProjectionError(f"explicit regular input required: {name}")
    return path.read_bytes()


def _check_no_checkout(directory_fd: int) -> None:
    try:
        marker = os.stat(".git", dir_fd=directory_fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    rejection = "output must be outside Git checkouts and worktrees"
    # Never follow a symlink or a gitdir file. Some sandbox roots carry
    # inert .git directories, but a directory with any Git identity
    # metadata is treated conservatively as a checkout marker.
    if not stat.S_ISDIR(marker.st_mode):
        raise ProjectionError(rejection)
    marker_fd = os.open(".git", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory_fd)
    try:
        opened = os.fstat(marker_fd)
        if (opened.st_dev, opened.st_ino) != (marker.st_dev, marker.st_ino):
            raise ProjectionError(rejection)
        for name in ("HEAD", "objects", "refs", "commondir", "gitdir", "config", "index"):
            try:
                os.stat(name, dir_fd=marker_fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise ProjectionError(rejection)
    finally:
        os.close(marker_fd)


def _write_new_output(out_dir: Path, result: bytes, receipt: bytes) -> None:
    # Create only a fresh sibling directory in an already existing, real
    # directory. Opening every ancestor by descriptor rejects symlinks and
    # makes writes independent of changes to path spelling after validation.
    destination = out_dir if out_dir.is_absolute() else Path.cwd() / out_dir
    if destination.anchor != "/" or not destination.name or ".." in destination.parts:
        raise ProjectionError("output must name a new directory with no parent traversals")
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open("/", directory_flags)
    try:
        _check_no_checkout(parent)
        for part in destination.parts[1:-1]:
            child = os.open(part, directory_flags, dir_fd=parent)
            os.close(parent)
            parent = child
            _check_no_checkout(parent)
        os.mkdir(destination.name, mode=0o700, dir_fd=parent)
        output = os.open(destination.name, directory_flags, dir_fd=parent)
        try:
            for name, payload in ((OUTPUT_NAME, result), (MANIFEST_NAME, receipt)):
                fd = os.open(
                    name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o644, dir_fd=output,
                )
                with os.fdopen(fd, "wb") as stream:
                    stream.write(payload)
        finally:
            os.close(output)
    finally:
        os.close(parent)


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", type=Path, required=True, help=SOURCE_NAME)
    cli.add_argument("--witness", type=Path, required=True, help=WITNESS_NAME)
    cli.add_argument("--writer", type=Path, required=True, help=WRITER_NAME)
    cli.add_argument("--out-dir", type=Path, required=True, help="fresh out-of-tree directory")
    args = cli.parse_args()
    try:
        result = derive(
            _load(args.source, SOURCE_NAME), _load(args.witness, WITNESS_NAME),
            _load(args.writer, WRITER_NAME),
        )
        receipt = manifest()
        _write_new_output(args.out_dir, result, receipt)
    except (OSError, ProjectionError) as error:
        print(f"AF4S reclaim projection: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(receipt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
