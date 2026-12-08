#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Connect the separate 2x64B protected upload owner to the exact P95 mount."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

ORIGINAL = "VX_hbm3e_axi_banked_guarded_rs_span_u64_fill_top"
TOP = "VX_hbm3e_axi_banked_guarded_rs_span_u64_fill_burst_top"
ORIGINAL_FILTER = b"VX_hbm3e_guarded_exchange_write_filter"
FILTER = b"VX_hbm3e_guarded_exchange_burst_write_filter"
ORIGINAL_SHA256 = "eee00c7f26632120ede127ba6e49490a53c2e6a332732bfd584693c76b7a4675"
TOP_SHA256 = "f4b7291be214cb20f39907d1d0bbf8c50079ad35ac102d08c2fbad3404184454"
EDITS = (
    (b"""// One mounted RS domain with a protected full-beat host upload slot.
// The original P94 bulk and scalar ports share the actual lane guards.
// A paid host write can authorize one real downstream loan; the two
// reserved metadata beats are not written by this integration. No stock
// accelerator, system fence, rollback, or physical qualification.""",
     b"""// One mounted RS domain with a protected two-beat host upload slot.
// The original bulk/scalar ports share the unchanged actual lane guards.
// Two matching full-beat credits plus the original B permit one loan.
// The reserved metadata is not written by this integration. No stock
// accelerator, system fence, rollback, or physical qualification.""", 1),
    (ORIGINAL.encode(), TOP.encode(), 2),
    (b"""    output wire                    fill_source_write_paid,""",
     b"""    output wire                    fill_source_write_paid,
    output wire [1:0]              fill_source_write_paid_mask,
    output wire [7:0]              fill_source_paid_prefix_bytes,""", 1),
    (b"""    localparam logic [32:0] SOURCE_END = {1'b0, SOURCE_BASE} + 33'd64;""",
     b"""    localparam logic [32:0] SOURCE_END = {1'b0, SOURCE_BASE} + 33'd128;""", 1),
    (b"""    localparam bit POOL_OK = SOURCE_BASE[5:0] == 0 && METADATA_BASE[5:0] == 0""",
     b"""    localparam logic [1:0] SOURCE_TAIL_LANE = SOURCE_LANE + 2'd1;
    localparam bit POOL_OK = SOURCE_BASE[6:0] == 0 && METADATA_BASE[5:0] == 0""", 1),
    (b"""    wire permit_source_fill, bulk_fill_capture;""",
     b"""    wire permit_source_fill, bulk_fill_capture;
    wire [25:0] permit_source_beat;""", 1),
    (b"""                             || lane_guard_protocol_fault[SOURCE_LANE]
                             || phy_protocol_fault[SOURCE_LANE] || refresh_overdue[SOURCE_LANE];
    VX_dxa_v2_guarded_host_fill_lease #(""",
     b"""                             || lane_guard_protocol_fault[SOURCE_LANE]
                             || lane_guard_protocol_fault[SOURCE_TAIL_LANE]
                             || phy_protocol_fault[SOURCE_LANE] || refresh_overdue[SOURCE_LANE]
                             || phy_protocol_fault[SOURCE_TAIL_LANE] || refresh_overdue[SOURCE_TAIL_LANE];
    VX_dxa_v2_guarded_host_fill_burst_owner #(""", 1),
    (b"""        .b_fire(s_bvalid && s_bready), .b_id(s_bid), .b_status(s_bresp),
        .permit_source_fill, .fill_capture_fire(bulk_fill_capture),""",
     b"""        .w_fire(s_wvalid && s_wready), .w_strobe(s_wstrb), .w_last(s_wlast),
        .b_fire(s_bvalid && s_bready), .b_id(s_bid), .b_status(s_bresp),
        .permit_source_fill, .permit_source_beat, .fill_capture_fire(bulk_fill_capture),
        .fill_capture_beat(bulk_req_beat), .fill_capture_tag(bulk_req_tag),""", 1),
    (b"""        .source_write_paid(fill_source_write_paid), .source_b_paid(fill_source_b_paid),""",
     b"""        .source_write_paid(fill_source_write_paid), .source_b_paid(fill_source_b_paid),
        .source_write_paid_mask(fill_source_write_paid_mask),
        .source_paid_prefix_bytes(fill_source_paid_prefix_bytes),""", 1),
    (ORIGINAL_FILTER, FILTER, 2),
    (b"""        .clk, .reset, .permit_source_fill(permit_source_fill),""",
     b"""        .clk, .reset, .permit_source_fill(permit_source_fill), .permit_source_beat(permit_source_beat),""", 1),
    (b"""        .clk, .reset, .permit_source_fill(1'b0),""",
     b"""        .clk, .reset, .permit_source_fill(1'b0), .permit_source_beat(26'b0),""", 1),
)

def apply(raw: bytes, *, reverse: bool = False) -> bytes:
    for before, after, repeats in (reversed(EDITS) if reverse else EDITS):
        old, new = (after, before) if reverse else (before, after)
        if raw.count(old) != repeats:
            raise ValueError(f"wrong projection anchor count for {old[:56]!r}")
        raw = raw.replace(old, new)
    return raw

def derive(raw: bytes) -> bytes:
    if sha256(raw).hexdigest() != ORIGINAL_SHA256:
        raise ValueError("host mount does not match the pinned P95 source")
    result = apply(raw)
    if sha256(result).hexdigest() != TOP_SHA256 or apply(result, reverse=True) != raw:
        raise ValueError("projected host mount digest or inverse mismatch")
    return result

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--manifest", action="store_true")
    args = parser.parse_args()
    try:
        if args.source.name != ORIGINAL + ".sv" or args.source.is_symlink() or not args.source.is_file():
            raise ValueError("explicit regular P95 top input required")
        output = derive(args.source.read_bytes())
    except (OSError, ValueError) as e:
        print(f"burst host mount projection: {e}", file=sys.stderr)
        return 2
    if args.manifest:
        receipt = {"format_version": 1, "recipe": "guarded-axi-rs-span-u64-host-burst-v1",
                   "source": {"filename": ORIGINAL + ".sv", "sha256": ORIGINAL_SHA256},
                   "output": {"filename": TOP + ".sv", "sha256": TOP_SHA256},
                   "inverse_verified": True}
        output = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("ascii")
    sys.stdout.buffer.write(output)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
