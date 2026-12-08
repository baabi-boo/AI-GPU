#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive one stock-pair/RS composition from immutable P95 and P66.

The input stock veneer is independently derived by P65. This projector
does not modify the old host fill, stock tile, veneer or storage engine.
Emit checked bytes to stdout; the configured caller owns the build path.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys


SOURCE = (
    "VX_hbm3e_axi_banked_guarded_rs_span_u64_fill_top.sv",
    "eee00c7f26632120ede127ba6e49490a53c2e6a332732bfd584693c76b7a4675",
)
RS_SPAN = (
    "VX_hbm3e_banked_guarded_rs_span_service.sv",
    "374f1286db5e3ad4781e1307fbaa042c05be9ea11012ea7f44b73a8c30c88095",
)
TILE = (
    "VX_dxa_v2_rv64_guarded_role_pair_tile.sv",
    "570e426f347a65f425d1554c875a786254a523ee40e69e21a8529f9c1616ed2c",
)
STOCK_CORE = (
    "VX_core_guarded_role.sv",
    "9559ab33fc39c0bebd18784a05cc86b4ae32be1207afdc351428315253aafb3a",
)
LOAN_BIND = (
    "VX_dxa_v2_guarded_host_loan_pair_bind.sv",
    "ebb6d9c749ee7dd2e8e3791af440c5a569f5db0b452c06f2a8e66ee0e00e35cc",
)
OUTPUT = (
    "VX_dxa_v2_rv64_guarded_role_pair_rs_host_tile.sv",
    "714f63a2451e90f344f727e0eec833b37ee3a67b0d9c439b15950c6ed5792730",
)

_HEADER = b"""\x60include "VX_define.vh"

// One actual mounted RS host-fill domain and two private stock RV64 roles.
// c0..3 retain the protected bulk/scalar pool, c4 writes metadata, c5
// fetches it, c6 reads the paid payload. Stock I/D and tagged transport
// proofs are board-owned. No global fence, default route, or physical claim.
module VX_dxa_v2_rv64_guarded_role_pair_rs_host_tile import VX_gpu_pkg::*, VX_dxa_pkg::*;"""

_FIXED_BIND = (
    (b"bind_desc_addr", b"METADATA_BASE"),
    (b"bind_desc_window_base", b"METADATA_BASE"),
    (b"bind_desc_window_end", b"METADATA_END[31:0]"),
    (b"bind_payload_window_base", b"SOURCE_BASE"),
    (b"bind_payload_window_end", b"SOURCE_END[31:0]"),
)
_BIND_FIELD = re.compile(rb"^    input wire\s+((?:\[[^]\n]+\]\s*)*)(bind_[a-z0-9_]+),\n?$")
_BOARD_PORT = re.compile(
    rb"^    (?:(?:input|output) .+|VX_(?:mem_bus_if\.master|dcr_bus_if\.slave)\s+)"
    rb"\b([a-z][a-z0-9_]*)(?:\s*\[[^]\n]+\])?,?$",
)
_ORIGINAL_REPLY = re.compile(rb"(?<![\w.])rsp_(valid|ready)\b")
_GUARD_REPLY = re.compile(rb"(?<![\w.])guard_rsp_(valid|ready)\b")

_DIAGNOSTICS = b"""    output wire bind_profile_ok,
    output wire loan_adapter_active,
    output wire [31:0] loan_adapter_epoch,
    output wire loan_adapter_quarantined,
    output wire loan_adapter_protocol_fault,

"""

_PRIVATE_LOAN = b"""    wire p95_bind_valid, p95_bind_ready;
    wire [31:0] p95_bind_epoch;
    wire loan_valid, loan_ready, loan_release_valid, loan_release_ready;
    wire [31:0] loan_epoch, loan_source_base, loan_source_end, loan_release_epoch;
    wire tile_bind_valid, tile_bind_ready;
    wire [31:0] tile_bind_epoch;
    wire loan_adapter_transport_fault;

"""

_PROFILE = b"""    // This entry point accepts one paid source beat and the rank-one raw
    // LZ4 descriptor profile. The native P32 decoder still validates the
    // descriptor it actually re-reads; a host-ready flag never replaces it.
    localparam integer BYTE_BOUND_WIDTH = ADDR_WIDTH + 1;
    localparam logic [COUNT_WIDTH:0] LMEM_LIMIT = (COUNT_WIDTH+1)'(1) << LMEM_ADDR_WIDTH;
    wire [BYTE_BOUND_WIDTH-1:0] frame_end =
        BYTE_BOUND_WIDTH'(bind_source_base) + BYTE_BOUND_WIDTH'(bind_input_bytes);
    wire [COUNT_WIDTH:0] destination_end =
        (COUNT_WIDTH+1)'(bind_lmem_base) + (COUNT_WIDTH+1)'(bind_expected_bytes);
    assign bind_profile_ok = bind_rank == 3'd1 && bind_elem_log2 == 2'd3
        && bind_decompress && bind_codec == 0 && !bind_im2col && bind_swizzle == 0
        && bind_input_bytes != 0 && bind_source_base >= ADDR_WIDTH'(SOURCE_BASE)
        && frame_end <= BYTE_BOUND_WIDTH'(SOURCE_END)
        && bind_expected_bytes != 0 && (32'(bind_extent[0]) << 3) == 32'(bind_expected_bytes)
        && bind_extent[4:1] == '0 && bind_shape == '0 && bind_origin == '0 && bind_strides == '0
        && bind_oob_fill == 0 && bind_batch == 0 && bind_step == '0
        && bind_dilation == '0 && bind_pad == '0
        && bind_lmem_base[2:0] == 0 && COUNT_WIDTH'(bind_lmem_base) >= bind_lmem_window_base
        && destination_end <= (COUNT_WIDTH+1)'(bind_lmem_window_end)
        && (COUNT_WIDTH+1)'(bind_lmem_window_end) <= LMEM_LIMIT;

"""

_DXA_LINK = b"""    // Every beat is checked in its original frozen 25-bit geometry.
    // Leading zero is an injection into the 26-bit physical RS domain.
    wire [2:0] dxa_req_valid, dxa_req_ready, dxa_rsp_valid, dxa_rsp_ready;
    wire [2:0][1:0] dxa_req_op, dxa_rsp_op;
    wire [2:0][24:0] dxa_req_beat;
    wire [2:0][GUARD_TAG_BITS-1:0] dxa_req_tag, dxa_rsp_tag;
    wire [2:0][511:0] dxa_req_data, dxa_rsp_data;
    wire [2:0][63:0] dxa_req_strobe;
    wire [2:0] dxa_rsp_corrected, dxa_rsp_error, dxa_route_fault, dxa_req_write;
    for (genvar d = 0; d < 3; ++d) begin : g_dxa_link
        localparam integer CLIENT = 4 + d;
        wire [25:0] key = {1'b0, dxa_req_beat[d]};
        wire in_metadata = key >= METADATA_BEAT && {1'b0, key} < {1'b0, METADATA_BEAT} + 27'd2;
        wire full_meta_write = in_metadata && dxa_req_op[d] == 2'd1 && (&dxa_req_strobe[d]);
        wire read_shape = dxa_req_op[d] == 2'd0 && dxa_req_data[d] == '0 && dxa_req_strobe[d] == '0;
        wire bound_scope = d == 0 ? full_meta_write
                        : (read_shape && (d == 1 ? in_metadata : key == SOURCE_BEAT));
        // A bad new tuple has no downstream acceptance or fake result.
        // The legal shape is static for the held request; runtime faults
        // do not revoke any already offered, correctly scoped transport.
        assign dxa_route_fault[d] = dxa_req_valid[d] && !bound_scope;
        assign req_valid[CLIENT] = dxa_req_valid[d] && bound_scope;
        assign dxa_req_ready[d] = req_ready[CLIENT] && bound_scope;
        assign req_op[CLIENT] = dxa_req_op[d];
        assign req_beat[CLIENT] = key;
        assign req_tag[CLIENT] = dxa_req_tag[d];
        assign req_data[CLIENT] = dxa_req_data[d];
        assign req_strobe[CLIENT] = dxa_req_strobe[d];
        assign dxa_req_write[d] = dxa_req_op[d] == 2'd1;

        assign dxa_rsp_valid[d] = guard_rsp_valid[CLIENT];
        assign guard_rsp_ready[CLIENT] = dxa_rsp_ready[d];
        assign rsp_op[CLIENT] = {1'b0, fg_rsp_write[CLIENT]};
        assign dxa_rsp_op[d] = rsp_op[CLIENT];
        assign dxa_rsp_tag[d] = rsp_tag[CLIENT];
        assign dxa_rsp_data[d] = rsp_data[CLIENT];
        assign dxa_rsp_corrected[d] = rsp_corrected[CLIENT];
        assign dxa_rsp_error[d] = rsp_error[CLIENT];
    end

    // These are the actual private stock/guard scope faults, not a
    // prediction of external P95 READY, global quiescence or a response.
    wire dxa_scope_fault = tile_protocol_fault || group_protocol_fault || group_quarantined
                         || (|member_protocol_fault) || (|mailbox_protocol_fault)
                         || projector_protocol_fault || service_lease_protocol_fault
                         || publish_protocol_fault || fetch_protocol_fault || payload_guard_protocol_fault
                         || receiver_protocol_fault || dispatch_protocol_fault
                         || (|aperture_protocol_fault) || (|island_protocol_fault)
                         || (|control_protocol_fault) || (|drain_protocol_fault) || (|dxa_route_fault)
                         || (|router_protocol_fault[6:4]);

"""

_ADAPTER = b"""    VX_dxa_v2_guarded_host_loan_pair_bind #(
        .JOB_BITS($bits(stock_job_t)), .COUNT_WIDTH(COUNT_WIDTH), .SOURCE_BASE(SOURCE_BASE)
    ) u_loan_bind (
        .clk, .reset,
        .bind_valid(fill_bind_valid), .bind_ready(fill_bind_ready), .bind_context_ok(bind_profile_ok),
        .bind_epoch(fill_bind_epoch), .bind_seq, .bind_expected_bytes, .bind_job(submit_job),
        .fill_bind_valid(p95_bind_valid), .fill_bind_ready(p95_bind_ready), .fill_bind_epoch(p95_bind_epoch),
        .fill_source_prepared, .fill_lease_active, .fill_lease_epoch, .fill_quarantined, .fill_release_fire,
        .loan_valid, .loan_ready, .loan_epoch, .loan_source_base, .loan_source_end,
        .loan_release_valid, .loan_release_ready, .loan_release_epoch,
        .tile_bind_valid, .tile_bind_ready, .tile_bind_epoch, .tile_bind_job(stock_job),
        .tile_lease_active(lease_active), .tile_lease_epoch(lease_epoch), .tile_lease_seq(lease_member_seq),
        .tile_fault(dxa_scope_fault), .tile_program_acked(member_program_acked),
        .tile_owner_drained(member_owner_drained), .tile_lane_sealed(lane_sealed),
        .tile_group_retire_fire(group_retire_fire),
        .tile_rsp_fire(rsp_valid && rsp_ready), .tile_rsp_epoch(rsp_epoch), .tile_rsp_success(rsp_success),
        .tile_rsp_member_seq(rsp_member_seq), .tile_rsp_member_kind(rsp_member_kind),
        .tile_rsp_member_status(rsp_member_status), .tile_rsp_member_bytes(rsp_member_bytes),
        .tile_rsp_member_projected(rsp_member_projected), .tile_rsp_raw_tag(rsp_raw_tag),
        .tile_rsp_raw_publish_status(rsp_raw_publish_status),
        .tile_rsp_raw_publish_committed_bytes(rsp_raw_publish_committed_bytes),
        .tile_rsp_raw_fetch_valid(rsp_raw_fetch_valid), .tile_rsp_raw_fetch_status(rsp_raw_fetch_status),
        .tile_rsp_raw_fetch_meta_beats(rsp_raw_fetch_meta_beats), .tile_rsp_raw_child_valid(rsp_raw_child_valid),
        .tile_rsp_raw_agg_cta_mask(rsp_raw_agg_cta_mask), .tile_rsp_raw_agg_notified_mask(rsp_raw_agg_notified_mask),
        .tile_rsp_raw_agg_outcome(rsp_raw_agg_outcome), .tile_rsp_raw_agg_status(rsp_raw_agg_status),
        .tile_rsp_raw_agg_codec_status(rsp_raw_agg_codec_status), .tile_rsp_raw_agg_bytes(rsp_raw_agg_bytes),
        .tile_rsp_raw_lease_protocol_fault(rsp_raw_lease_protocol_fault),
        .adapter_active(loan_adapter_active), .adapter_epoch(loan_adapter_epoch),
        .adapter_quarantined(loan_adapter_quarantined), .adapter_protocol_fault(loan_adapter_protocol_fault),
        .adapter_transport_fault(loan_adapter_transport_fault)
    );

"""

_TILE_PARAMS = b"""    VX_dxa_v2_rv64_guarded_role_pair_tile #(
        .INSTANCE_ID(INSTANCE_ID), .MMIO_BASE(MMIO_BASE), .BAR_SLOT(BAR_SLOT), .RESIDENT_WID(RESIDENT_WID),
        .ADDR_WIDTH(ADDR_WIDTH), .LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH), .DIM_WIDTH(DIM_WIDTH),
        .GUARD_TAG_WIDTH(GUARD_TAG_BITS), .LMEM_ENDPOINT_ROWS(LMEM_ENDPOINT_ROWS),
        .DE_HISTORY_BYTES(DE_HISTORY_BYTES), .PAYLOAD_READ_TAG(PAYLOAD_READ_TAG),
        .ORDINARY_READ_SLOTS(ORDINARY_READ_SLOTS), .IFETCH_MAX_PENDING(IFETCH_MAX_PENDING),
        .DMA_MAX_PENDING(DMA_MAX_PENDING)
    ) u_tile (
        \x60SCOPE_IO_BIND(0)
        .clk, .reset,
\x60ifdef PERF_ENABLE
        .sysmem_perf,
\x60endif
        .bind_valid(tile_bind_valid), .bind_ready(tile_bind_ready), .bind_epoch(tile_bind_epoch),
"""
_DXA_PORTS = b"""
req_valid req_ready req_op req_beat req_tag req_data req_strobe
rsp_valid rsp_ready rsp_op rsp_tag rsp_data rsp_corrected rsp_error
""".split()


class ProjectionError(ValueError):
    """A composition input is not exact or an anchor is ambiguous."""


def _verify(data: bytes, pin: tuple[str, str]) -> None:
    if hashlib.sha256(data).hexdigest() != pin[1]:
        raise ProjectionError(f"{pin[0]}: byte digest does not match exact source")


def _one(data: bytes, anchor: bytes) -> int:
    if data.count(anchor) != 1:
        raise ProjectionError("missing or ambiguous exact projection context")
    return data.index(anchor)


def _between(data: bytes, first: bytes, after: bytes) -> bytes:
    start, end = _one(data, first), _one(data, after)
    if end <= start:
        raise ProjectionError("unexpected exact projection context order")
    return data[start:end]


def _replace(data: bytes, old: bytes, new: bytes) -> bytes:
    _one(data, old)
    return data.replace(old, new, 1)


def _rename(source: bytes) -> bytes:
    if _GUARD_REPLY.search(source):
        raise ProjectionError("original P95 lower reply names collide")
    return _ORIGINAL_REPLY.sub(rb"guard_rsp_\1", source)


def _port_names(block: bytes) -> list[bytes]:
    return [m[1] for line in block.splitlines() if (m := _BOARD_PORT.fullmatch(line))]


def _tile_parts(tile: bytes) -> tuple[bytes, bytes, bytes, bytes]:
    parameters = _between(tile, b"    parameter \x60STRING INSTANCE_ID = \"\",\n",
                          b"    localparam integer TAG_WIDTH = 32,\n")
    parameters = _replace(parameters, b"    parameter integer GUARD_TAG_WIDTH = 8,\n", b"")
    parameters = _replace(
        parameters,
        b"    parameter logic [GUARD_TAG_WIDTH-1:0] PAYLOAD_READ_TAG = GUARD_TAG_WIDTH'(8'hd0),\n",
        b"    parameter logic [7:0] PAYLOAD_READ_TAG = 8'hd0,\n",
    )
    perf = _between(tile, b"\x60ifdef PERF_ENABLE\n    input sysmem_perf_t sysmem_perf [2],\n",
                    b"    input wire bind_valid,\n")
    bind_fields = _between(tile, b"    input wire [1:0][31:0] bind_seq,\n", b"\n    VX_mem_bus_if.master icache_bus_if")
    fixed = dict(_FIXED_BIND)
    job = []
    forwarded = []
    for line in bind_fields.splitlines(keepends=True):
        m = _BIND_FIELD.fullmatch(line)
        if m is None:
            raise ProjectionError("unexpected frozen typed bind field")
        if m[2] in fixed:
            continue
        job.append((m[1].strip(), m[2]))
        forwarded.append(line)
    if len(job) != 25:
        raise ProjectionError("incomplete frozen stock job")
    early_board = _between(tile, b"    VX_mem_bus_if.master icache_bus_if",
                           b"    output wire [2:0] guard_req_valid,\n")
    late_board = _between(tile, b"    input wire [1:0] program_ack_allow,\n",
                          b"\n);\n\n    localparam integer MAILBOX_TAG_WIDTH")
    board_ports = early_board + late_board + b",\n\n"
    board_names = _port_names(board_ports)
    if len(board_names) != len(set(board_names)) or len(board_names) != 87:
        raise ProjectionError("incomplete frozen stock board boundary")
    pass_ports = b"".join(b"        ." + name + b",\n" for name in board_names[:-1])
    pass_ports += b"        ." + board_names[-1] + b"\n    );\n\n"
    job_decl = b"    typedef struct packed {\n" + b"".join(
        b"        logic " + (width + b" " if width else b"") + name + b";\n"
        for width, name in job
    ) + b"    } stock_job_t;\n    stock_job_t submit_job, stock_job;\n"
    job_decl += b"    assign submit_job = '{" + b", ".join(name for _, name in job) + b"};\n\n"
    bindings = b"".join(b"        ." + name + b"(stock_job." + name + b"),\n" for _, name in job)
    bindings += b"".join(b"        ." + name + b"(" + val + b"),\n" for name, val in _FIXED_BIND)
    bindings += b"".join(b"        .guard_" + name + b"(dxa_" + name + b"),\n" for name in _DXA_PORTS)
    return parameters, perf, b"".join(forwarded) + b"\n" + board_ports, job_decl + _PROFILE + _DXA_LINK + _ADAPTER + _TILE_PARAMS + bindings + pass_ports


def _edits(source: bytes, tile: bytes) -> tuple[tuple[bytes, bytes], ...]:
    parameters, perf, public, private = _tile_parts(tile)
    header = _between(source, b"// One mounted RS domain with a protected full-beat host upload slot.\n",
                      b" #(\n    parameter integer AXI_ADDR_BITS = 48,\n")
    loan_ports = _between(source, b"    output wire                    loan_valid,\n",
                          b"    output wire                    fill_source_write_paid,\n")
    memory = b"    VX_hbm3e_banked_guarded_rs_span_service #(\n"
    return (
        (header, _HEADER),
        (b"    parameter logic [31:0] METADATA_BASE = 32'h0000_3180,\n",
         b"    parameter logic [31:0] METADATA_BASE = 32'h0000_3180,\n" + parameters),
        (b"    localparam integer FOREGROUND_CLIENTS = 4,\n"
         b"    localparam integer ALL_CLIENTS = FOREGROUND_CLIENTS + 4\n",
         b"    localparam integer FOREGROUND_CLIENTS = 7,\n"
         b"    localparam integer ALL_CLIENTS = FOREGROUND_CLIENTS + 4,\n"
         b"    localparam integer TAG_WIDTH = 32,\n"
         b"    localparam integer COUNT_WIDTH = LMEM_ADDR_WIDTH + 1\n"),
        (b") (\n    input wire clk,\n    input wire reset,\n\n",
         b") (\n    \x60SCOPE_IO_DECL\n\n    input wire clk,\n    input wire reset,\n\n" + perf),
        (loan_ports, public + _DIAGNOSTICS),
        (b"    wire permit_source_fill, bulk_fill_capture;\n",
         _PRIVATE_LOAN + b"    wire permit_source_fill, bulk_fill_capture;\n"),
        (b"    wire fill_transport_fault = axi_write_protocol_fault || (|exchange_filter_protocol_fault)\n",
         b"    wire fill_transport_fault = loan_adapter_transport_fault\n"
         b"                             || axi_write_protocol_fault || (|exchange_filter_protocol_fault)\n"),
        (b"        .bind_valid(fill_bind_valid), .bind_ready(fill_bind_ready), .bind_epoch(fill_bind_epoch),\n",
         b"        .bind_valid(p95_bind_valid), .bind_ready(p95_bind_ready), .bind_epoch(p95_bind_epoch),\n"),
        (memory, private + memory),
        (b".fg_req_write({req_op[SCALAR_CLIENT] == 2'd1, 3'b001})",
         b".fg_req_write({dxa_req_write, req_op[SCALAR_CLIENT] == 2'd1, 3'b001})"),
    )


def _apply(data: bytes, edits: tuple[tuple[bytes, bytes], ...], *, reverse: bool = False) -> bytes:
    order = reversed(edits) if reverse else iter(edits)
    for old, new in order:
        anchor, replacement = (new, old) if reverse else (old, new)
        data = _replace(data, anchor, replacement)
    return data


def _pinned(source: bytes, rs_span: bytes, tile: bytes, stock_core: bytes, loan_bind: bytes) -> None:
    for data, pin in ((source, SOURCE), (rs_span, RS_SPAN), (tile, TILE), (stock_core, STOCK_CORE),
                      (loan_bind, LOAN_BIND)):
        _verify(data, pin)


def derive(source: bytes, rs_span: bytes, tile: bytes, stock_core: bytes, loan_bind: bytes) -> bytes:
    _pinned(source, rs_span, tile, stock_core, loan_bind)
    renamed = _rename(source)
    edits = _edits(renamed, tile)
    result = _apply(renamed, edits)
    _verify(result, OUTPUT)
    recovered = _GUARD_REPLY.sub(rb"rsp_\1", _apply(result, edits, reverse=True))
    if recovered != source:
        raise ProjectionError("inverse did not restore the exact P95 top")
    return result


def restore(result: bytes, source: bytes, rs_span: bytes, tile: bytes, stock_core: bytes, loan_bind: bytes) -> bytes:
    _pinned(source, rs_span, tile, stock_core, loan_bind)
    _verify(result, OUTPUT)
    original = _GUARD_REPLY.sub(rb"rsp_\1", _apply(result, _edits(_rename(source), tile), reverse=True))
    _verify(original, SOURCE)
    return original


def manifest() -> bytes:
    receipt = {
        "artifact": {"filename": OUTPUT[0], "sha256": OUTPUT[1]},
        "format_version": 1,
        "inverse_verified": True,
        "recipe": "stock-pair-rs-host-loan-v1",
        "sources": dict((SOURCE, RS_SPAN, TILE, STOCK_CORE, LOAN_BIND)),
    }
    return (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("ascii")


def _load(path: Path, pin: tuple[str, str]) -> bytes:
    if path.name != pin[0] or path.is_symlink() or not path.is_file():
        raise ProjectionError(f"explicit regular input required: {pin[0]}")
    return path.read_bytes()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help=SOURCE[0])
    parser.add_argument("--rs-span", type=Path, required=True, help=RS_SPAN[0])
    parser.add_argument("--tile", type=Path, required=True, help=TILE[0])
    parser.add_argument("--stock-core", type=Path, required=True, help=STOCK_CORE[0])
    parser.add_argument("--loan-bind", type=Path, required=True, help=LOAN_BIND[0])
    parser.add_argument("--manifest", action="store_true", help="emit validated manifest instead of RTL")
    args = parser.parse_args()
    try:
        result = derive(
            _load(args.source, SOURCE), _load(args.rs_span, RS_SPAN), _load(args.tile, TILE),
            _load(args.stock_core, STOCK_CORE), _load(args.loan_bind, LOAN_BIND),
        )
    except (OSError, ProjectionError) as error:
        print(f"stock pair RS host-loan projection: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(manifest() if args.manifest else result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
