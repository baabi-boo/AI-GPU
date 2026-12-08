#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the mounted, protected host-fill top without editing P94 or P91.

P95 exposes one genuinely accepted loan/release stream, not a stock DXA
completion. The real host writer, scalar engine and span backend remain.
Emit byte-checked RTL or its manifest to stdout.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys


SOURCE = (
    "VX_hbm3e_axi_banked_guarded_rs_span_u64_top.sv",
    "a021a6d8350e6ae627c89c1e20472fdaa4c9a4279ece14c4e4a5e40d5e4d9eb1",
)
RS_SPAN = (
    "VX_hbm3e_banked_guarded_rs_span_service.sv",
    "374f1286db5e3ad4781e1307fbaa042c05be9ea11012ea7f44b73a8c30c88095",
)
LEASE = (
    "VX_dxa_v2_guarded_host_fill_lease.sv",
    "34424e2f1bd3a274f2770e1b7822931ca8f80936cb622871f85e08bc09be86b8",
)
FILTER = (
    "VX_hbm3e_guarded_exchange_write_filter.sv",
    "3b6bd0ca16cfbf79285029c7fa60c2a08e7a94e64b1c20a8d4424d46c7a1697c",
)
OUTPUT = (
    "VX_hbm3e_axi_banked_guarded_rs_span_u64_fill_top.sv",
    "eee00c7f26632120ede127ba6e49490a53c2e6a332732bfd584693c76b7a4675",
)

_HEADER = b"""// One mounted RS domain with a protected full-beat host upload slot.
// The original P94 bulk and scalar ports share the actual lane guards.
// A paid host write can authorize one real downstream loan; the two
// reserved metadata beats are not written by this integration. No stock
// accelerator, system fence, rollback, or physical qualification.
module VX_hbm3e_axi_banked_guarded_rs_span_u64_fill_top"""

_FILL_PORTS = b"""    input  wire                    fill_arm_valid,
    output wire                    fill_arm_ready,
    input  wire [31:0]             fill_arm_epoch,
    input  wire [AXI_ID_BITS-1:0]   fill_arm_awid,
    input  wire                    fill_bind_valid,
    output wire                    fill_bind_ready,
    input  wire [31:0]             fill_bind_epoch,
    output wire                    loan_valid,
    input  wire                    loan_ready,
    output wire [31:0]             loan_epoch,
    output wire [31:0]             loan_source_base,
    output wire [31:0]             loan_source_end,
    input  wire                    loan_release_valid,
    output wire                    loan_release_ready,
    input  wire [31:0]             loan_release_epoch,
    output wire                    fill_source_write_paid,
    output wire                    fill_source_b_paid,
    output wire                    fill_source_prepared,
    output wire [3:0]              fill_status,
    output wire                    fill_lease_active,
    output wire [31:0]             fill_lease_epoch,
    output wire                    fill_release_fire,
    output wire                    fill_quarantined,
    output wire                    fill_protocol_fault,
    output wire                    span_pool_disjoint,
    output wire [1:0]              exchange_filter_protocol_fault,

"""

_POOL = b"""    localparam logic [32:0] SOURCE_END = {1'b0, SOURCE_BASE} + 33'd64;
    localparam logic [32:0] METADATA_END = {1'b0, METADATA_BASE} + 33'd128;
    localparam logic [25:0] SOURCE_BEAT = SOURCE_BASE[31:6];
    localparam logic [25:0] METADATA_BEAT = METADATA_BASE[31:6];
    localparam logic [1:0] SOURCE_LANE = SOURCE_BEAT[1:0];
    localparam bit POOL_OK = SOURCE_BASE[5:0] == 0 && METADATA_BASE[5:0] == 0
        && SOURCE_END <= 33'h08000_0000 && METADATA_END <= 33'h08000_0000
        && (SOURCE_END <= {1'b0, METADATA_BASE} || METADATA_END <= {1'b0, SOURCE_BASE});
    if (!POOL_OK) begin : g_bad_exchange_pool
        initial $fatal(1, "guarded host fill: source and metadata grants must be disjoint and low-half");
    end

"""

_LINK_FIELDS = b"""
req_valid req_ready req_op req_beat req_tag req_data req_strobe
rsp_valid rsp_ready rsp_op rsp_tag rsp_data rsp_corrected rsp_error
""".split()

_LEASE_BINDING = b"""    wire permit_source_fill, bulk_fill_capture;
    // Only the mounted exchange's applicable transport faults close its
    // proof. No observed fault gates any accepted AXI/guard response.
    wire fill_transport_fault = axi_write_protocol_fault || (|exchange_filter_protocol_fault)
                             || router_protocol_fault[WRITE_CLIENT] || router_protocol_fault[SCALAR_CLIENT]
                             || lane_guard_protocol_fault[SOURCE_LANE]
                             || phy_protocol_fault[SOURCE_LANE] || refresh_overdue[SOURCE_LANE];
    VX_dxa_v2_guarded_host_fill_lease #(
        .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS),
        .GUARD_TAG_BITS(GUARD_TAG_BITS), .SOURCE_BASE(SOURCE_BASE)
    ) u_fill (
        .clk, .reset, .media_open, .transport_fault(fill_transport_fault),
        .arm_valid(fill_arm_valid), .arm_ready(fill_arm_ready),
        .arm_epoch(fill_arm_epoch), .arm_awid(fill_arm_awid),
        .aw_fire(s_awvalid && s_awready), .aw_addr(s_awaddr), .aw_id(s_awid),
        .aw_len(s_awlen), .aw_size(s_awsize), .aw_burst(s_awburst), .aw_lock(s_awlock),
        .b_fire(s_bvalid && s_bready), .b_id(s_bid), .b_status(s_bresp),
        .permit_source_fill, .fill_capture_fire(bulk_fill_capture),
        .fill_req_fire(req_valid[WRITE_CLIENT] && req_ready[WRITE_CLIENT]),
        .fill_req_op(req_op[WRITE_CLIENT]), .fill_req_beat(req_beat[WRITE_CLIENT]),
        .fill_req_tag(req_tag[WRITE_CLIENT]), .fill_req_strobe(req_strobe[WRITE_CLIENT]),
        .fill_rsp_fire(rsp_valid[WRITE_CLIENT] && rsp_ready[WRITE_CLIENT]),
        .fill_rsp_op(rsp_op[WRITE_CLIENT]), .fill_rsp_tag(rsp_tag[WRITE_CLIENT]),
        .fill_rsp_data(rsp_data[WRITE_CLIENT]), .fill_rsp_corrected(rsp_corrected[WRITE_CLIENT]),
        .fill_rsp_error(rsp_error[WRITE_CLIENT]),
        .bind_valid(fill_bind_valid), .bind_ready(fill_bind_ready), .bind_epoch(fill_bind_epoch),
        .loan_valid, .loan_ready, .loan_epoch, .loan_source_base, .loan_source_end,
        .loan_release_valid, .loan_release_ready, .loan_release_epoch,
        .source_write_paid(fill_source_write_paid), .source_b_paid(fill_source_b_paid),
        .source_prepared(fill_source_prepared), .fill_status,
        .lease_active(fill_lease_active), .lease_epoch(fill_lease_epoch),
        .release_fire(fill_release_fire), .quarantined(fill_quarantined),
        .protocol_fault(fill_protocol_fault)
    );

"""

_SPAN_FENCE = b"""    // No new span can write either reserved window. Compare the full
    // offered span (not its budget-clipped span) before P91 acceptance.
    // An overlapping trusted offer is unaccepted, not a forged result.
    wire span_backend_ready;
    assign span_pool_disjoint =
        !(span_run_start_addr < SOURCE_END && {1'b0, SOURCE_BASE} < span_run_end_addr)
        && !(span_run_start_addr < METADATA_END && {1'b0, METADATA_BASE} < span_run_end_addr);
    assign span_run_ready = span_pool_disjoint && span_backend_ready;

"""


class ProjectionError(ValueError):
    """Bytes are not the pinned composition or a patch anchor is ambiguous."""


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


def _client_wire(prefix: bytes, field: bytes) -> bytes:
    if prefix == b"bulk" and field == b"rsp_corrected":
        return b"unused_bulk_rsp_corrected"
    return prefix + b"_" + field


def _scope_wires(prefix: bytes) -> bytes:
    groups = (
        (b"", b"req_valid req_ready rsp_valid rsp_ready rsp_error"),
        (b"[1:0] ", b"req_op rsp_op"),
        (b"[ADDR_BITS-1:0] ", b"req_beat"),
        (b"[GUARD_TAG_BITS-1:0] ", b"req_tag rsp_tag"),
        (b"[DATA_BITS-1:0] ", b"req_data rsp_data"),
        (b"[BEAT_BYTES-1:0] ", b"req_strobe"),
        (b"", b"rsp_corrected"),
    )
    return b"".join(b"    wire " + width + b", ".join(
        _client_wire(prefix, field) for field in names.split()
    ) + b";\n" for width, names in groups)


def _rewire_front(block: bytes, prefix: bytes, slot: bytes) -> bytes:
    for field in _LINK_FIELDS:
        if prefix == b"bulk" and field == b"rsp_corrected":
            continue
        port = b".guard_" + field + b"("
        block = _replace(block, port + field + b"[" + slot + b"])",
                         port + _client_wire(prefix, field) + b")")
    return block


def _filter_binding(prefix: bytes, slot: bytes, index: bytes, permit: bytes, capture: bytes) -> bytes:
    wires = b"".join(
        b"        .client_" + f + b"(" + _client_wire(prefix, f) + b"), "
        b".guard_" + f + b"(" + f + b"[" + slot + b"]),\n"
        for f in _LINK_FIELDS
    )
    return (
        b"    wire unused_" + prefix + b"_denied, unused_" + prefix + b"_idle;\n"
        + (b"    wire " + capture + b";\n" if prefix == b"scalar" else b"")
        + b"    VX_hbm3e_guarded_exchange_write_filter #(\n"
        b"        .GUARD_TAG_BITS(GUARD_TAG_BITS), .SOURCE_BEAT(SOURCE_BEAT), .METADATA_BEAT(METADATA_BEAT)\n"
        b"    ) u_" + prefix + b"_filter (\n"
        b"        .clk, .reset, .permit_source_fill(" + permit + b"),\n" + wires
        + b"        .fill_capture_fire(" + capture + b"), .deny_capture_fire(unused_" + prefix + b"_denied),\n"
        b"        .filter_idle(unused_" + prefix + b"_idle), .protocol_fault(exchange_filter_protocol_fault["
        + index + b"])\n"
        b"    );\n\n"
    )


def _edits(
    source: bytes, rs_span: bytes, lease: bytes, write_filter: bytes,
) -> tuple[tuple[bytes, bytes], ...]:
    for data, pin in ((source, SOURCE), (rs_span, RS_SPAN), (lease, LEASE), (write_filter, FILTER)):
        _verify(data, pin)
    header = _between(source, b"// One trusted RS mount and four guarded foreground positions: bulk\n",
                      b" #(\n    parameter integer AXI_ADDR_BITS = 48,\n")
    insert_ports = b"    // One trusted span; no competing lane-local RUN or control.\n"
    insert_wires = b"    localparam integer SCALAR_CLIENT = 3;\n"
    writer = _between(source, b"    VX_hbm3e_axi_guarded #(\n",
                      b"    // One dedicated foreground client per reader")
    scalar = _between(source, b"    VX_hbm3e_axi_mounted_u64_guarded #(\n",
                      b"    VX_hbm3e_banked_guarded_rs_span_service #(\n")
    memory = b"    VX_hbm3e_banked_guarded_rs_span_service #(\n"
    return (
        (header, _HEADER),
        (b"    parameter integer GUARD_DEPTH = 4,\n",
         b"    parameter integer GUARD_DEPTH = 4,\n"
         b"    parameter logic [31:0] SOURCE_BASE = 32'h0000_3000,\n"
         b"    parameter logic [31:0] METADATA_BASE = 32'h0000_3180,\n"),
        (insert_ports, _FILL_PORTS + insert_ports),
        (b"VX_hbm3e_axi_banked_guarded_rs_span_u64_top: unsupported AXI geometry",
         b"VX_hbm3e_axi_banked_guarded_rs_span_u64_fill_top: unsupported AXI geometry"),
        (insert_wires, insert_wires + _POOL + _scope_wires(b"bulk") + _scope_wires(b"scalar") + b"\n"),
        (writer, _rewire_front(writer, b"bulk", b"WRITE_CLIENT")),
        (scalar, _rewire_front(scalar, b"scalar", b"SCALAR_CLIENT")),
        (memory, _LEASE_BINDING
         + _filter_binding(b"bulk", b"WRITE_CLIENT", b"0", b"permit_source_fill", b"bulk_fill_capture")
         + _filter_binding(b"scalar", b"SCALAR_CLIENT", b"1", b"1'b0", b"unused_scalar_fill_capture")
         + _SPAN_FENCE + memory),
        (b"        .span_run_valid,\n        .span_run_ready,\n",
         b"        .span_run_valid(span_run_valid && span_pool_disjoint),\n"
         b"        .span_run_ready(span_backend_ready),\n"),
    )


def _apply(data: bytes, edits: tuple[tuple[bytes, bytes], ...], *, reverse: bool = False) -> bytes:
    order = reversed(edits) if reverse else iter(edits)
    for old, new in order:
        search, replacement = (new, old) if reverse else (old, new)
        data = _replace(data, search, replacement)
    return data


def derive(source: bytes, rs_span: bytes, lease: bytes, write_filter: bytes) -> bytes:
    edits = _edits(source, rs_span, lease, write_filter)
    result = _apply(source, edits)
    _verify(result, OUTPUT)
    if _apply(result, edits, reverse=True) != source:
        raise ProjectionError("inverse did not restore the exact P94 top")
    return result


def restore(result: bytes, source: bytes, rs_span: bytes, lease: bytes, write_filter: bytes) -> bytes:
    _verify(result, OUTPUT)
    original = _apply(result, _edits(source, rs_span, lease, write_filter), reverse=True)
    _verify(original, SOURCE)
    return original


def manifest() -> bytes:
    receipt = {
        "artifact": {"filename": OUTPUT[0], "sha256": OUTPUT[1]},
        "format_version": 1,
        "inverse_verified": True,
        "recipe": "axi-banked-rs-span-host-fill-v1",
        "sources": dict((SOURCE, RS_SPAN, LEASE, FILTER)),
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
    parser.add_argument("--fill-lease", type=Path, required=True, help=LEASE[0])
    parser.add_argument("--write-filter", type=Path, required=True, help=FILTER[0])
    parser.add_argument("--manifest", action="store_true", help="emit validated manifest instead of RTL")
    args = parser.parse_args()
    try:
        result = derive(
            _load(args.source, SOURCE), _load(args.rs_span, RS_SPAN),
            _load(args.fill_lease, LEASE), _load(args.write_filter, FILTER),
        )
    except (OSError, ProjectionError) as error:
        print(f"RS AXI host fill projection: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(manifest() if args.manifest else result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
