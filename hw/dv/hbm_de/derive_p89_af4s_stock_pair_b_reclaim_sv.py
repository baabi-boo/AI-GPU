#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the actual P87 board probes onto the optional P89 reclaim top.

This is only a testboard source projection. It keeps the real board and PHY
wiring, replaces the DUT type, and exposes the ninth guard client and existing
reclaim/freshness signals. No stock or recovery response is generated here.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

SOURCE_NAME = "tb_dxa_v2_af4s_stock_pair_b_load_top.sv"
SOURCE_SHA256 = "945a8bc8b0e82b9685c0bdd6677a3940dcff4481ea3fb6f50a7a469c58026179"
OUTPUT_NAME = "tb_dxa_v2_af4s_stock_pair_b_reclaim_top.sv"
OUTPUT_SHA256 = "a67913831c45c30b657727f8d220263fce25a7a274ac90e27f8f55517c48b7c8"
OUTPUT_BYTES = 57574

HUNKS: tuple[tuple[bytes, bytes], ...] = (
    (b"""// Board and PHY boundary for the open AF4S N8/K32 stock B-image fixture.
""",
     b"""// Exact derived P87 board and PHY boundary for the AF4S reclaim fixture.
"""),
    (b"module tb_dxa_v2_af4s_stock_pair_b_load_top import",
     b"module tb_dxa_v2_af4s_stock_pair_b_reclaim_top import"),
    (b"""    output wire [31:0] rsp_prep_b_bytes, rsp_prep_mx_b_bytes,

    output wire prep_cmd_valid, prep_cmd_ready, prep_cmd_fire,""",
     b"""    output wire [31:0] rsp_prep_b_bytes, rsp_prep_mx_b_bytes,

    // Reclaim is an independent trusted request and held result. The
    // freshness taps below are passive; cmd_ready is still the real DUT pin.
    input wire reclaim_valid, reclaim_exclusive, reclaim_rsp_ready,
    input wire [31:0] reclaim_epoch,
    output wire reclaim_ready, reclaim_eligible, reclaim_rsp_valid,
    output wire [31:0] reclaim_rsp_epoch,
    output wire [1:0] reclaim_rsp_status,
    output wire [3:0] reclaim_rsp_attempted_mask, reclaim_rsp_paid_mask, reclaim_rsp_corrected_mask,
    output wire reclaim_release_fire, reclaim_protocol_fault, reclaim_guard_owed,
    output wire reclaim_cmd_fire, reclaim_rsp_fire, normal_release_fire,
    output wire mx_write_fault_fire, mx_witness_ambiguous,
    output wire outer_fresh,
    output wire [31:0] outer_epoch_floor, outer_seq_floor[2],

    output wire prep_cmd_valid, prep_cmd_ready, prep_cmd_fire,"""),
    (b"""    output wire [7:0]  guard_req_valid,
    output wire [7:0]  guard_req_ready,
    output wire [7:0]  guard_rsp_valid,
    output wire [7:0]  guard_rsp_ready,
    output wire [1:0]  guard_op[8],
    output wire [1:0]  guard_rsp_op[8],
    output wire [24:0]  guard_beat[8],
    output wire [7:0]  guard_tag[8],
    output wire [7:0]  guard_rsp_tag[8],
    output wire [63:0]  guard_strobe[8],
    output wire [511:0]  guard_data[8],
    output wire [511:0]  guard_rsp_data[8],
    output wire [7:0]  guard_rsp_corrected,
    output wire [7:0]  guard_rsp_error,
    output wire [7:0] guard_req_fire, guard_rsp_fire,""",
     b"""    output wire [8:0]  guard_req_valid,
    output wire [8:0]  guard_req_ready,
    output wire [8:0]  guard_rsp_valid,
    output wire [8:0]  guard_rsp_ready,
    output wire [1:0]  guard_op[9],
    output wire [1:0]  guard_rsp_op[9],
    output wire [24:0]  guard_beat[9],
    output wire [7:0]  guard_tag[9],
    output wire [7:0]  guard_rsp_tag[9],
    output wire [63:0]  guard_strobe[9],
    output wire [511:0]  guard_data[9],
    output wire [511:0]  guard_rsp_data[9],
    output wire [8:0]  guard_rsp_corrected,
    output wire [8:0]  guard_rsp_error,
    output wire [8:0] guard_req_fire, guard_rsp_fire,"""),
    (b"P87 fixture requires pinned P66 stock I/D/LMEM dimensions",
     b"P89 fixture requires pinned P66 stock I/D/LMEM dimensions"),
    (b"""    assign cmd_fire = u_dut.cmd_fire;
    assign host_bind_fire = tile_bind_valid && tile_bind_ready;""",
     b"""    assign cmd_fire = u_dut.cmd_fire;
    assign outer_fresh = u_dut.outer_fresh;
    assign outer_epoch_floor = u_dut.outer_epoch_q;
    assign outer_seq_floor[0] = u_dut.outer_seq_q[0];
    assign outer_seq_floor[1] = u_dut.outer_seq_q[1];
    assign mx_write_fault_fire = u_dut.mx_write_fault_fire;
    assign mx_witness_ambiguous = u_dut.mx_witness_ambiguous;
    assign reclaim_cmd_fire = u_dut.reclaim_cmd_fire;
    assign reclaim_rsp_fire = u_dut.reclaim_rsp_fire;
    assign normal_release_fire = u_dut.normal_release_fire;
    assign host_bind_fire = tile_bind_valid && tile_bind_ready;"""),
    (b"    // 4 packed MX_B put, 5 descriptor put, 6 descriptor READ, 7 image READ.",
     b"""    // 4 packed MX_B put, 5 descriptor put, 6 descriptor READ,
    // 7 image READ, 8 trusted reclaim WRITE on the same real guard."""),
    (b"    for (genvar c = 0; c < 8; ++c) begin : g_guard_audit",
     b"    for (genvar c = 0; c < 9; ++c) begin : g_guard_audit"),
    (b"""    VX_dxa_v2_af4s_stock_pair_b_load #(
        .INSTANCE_ID("native-p87-af4s-stock-pair"),""",
     b"""    VX_dxa_v2_af4s_stock_pair_b_reclaim #(
        .INSTANCE_ID("native-p89-af4s-stock-pair-reclaim"),"""),
    (b"""        .cmd_source_addr, .cmd_source_bytes,
        .icache_bus_if(i_bus),""",
     b"""        .cmd_source_addr, .cmd_source_bytes,
        .reclaim_valid, .reclaim_ready, .reclaim_epoch, .reclaim_exclusive, .reclaim_eligible,
        .reclaim_rsp_valid, .reclaim_rsp_ready, .reclaim_rsp_epoch, .reclaim_rsp_status,
        .reclaim_rsp_attempted_mask, .reclaim_rsp_paid_mask, .reclaim_rsp_corrected_mask,
        .reclaim_release_fire, .reclaim_protocol_fault, .reclaim_guard_owed,
        .icache_bus_if(i_bus),"""),
)


def project(data: bytes, *, inverse: bool = False) -> bytes:
    hunks = reversed(HUNKS) if inverse else HUNKS
    for original, replacement in hunks:
        before, after = (replacement, original) if inverse else (original, replacement)
        if data.count(before) != 1:
            first = before.splitlines()[0].decode("ascii")
            raise ValueError(f"nonunique exact board anchor: {first!r}")
        data = data.replace(before, after, 1)
    return data


def derive(source: bytes) -> bytes:
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise ValueError("expected exact P87 native board source bytes")
    result = project(source)
    if len(result) != OUTPUT_BYTES or hashlib.sha256(result).hexdigest() != OUTPUT_SHA256:
        raise ValueError("projected P89 native board does not match its exact source receipt")
    if project(result, inverse=True) != source:
        raise ValueError("inverse board projection did not restore the original bytes")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p87_top", type=Path, help=f"path to the exact {SOURCE_NAME}")
    parser.add_argument("out_dir", type=Path, nargs="?", help="fresh directory for the single generated SV top")
    parser.add_argument("--check", action="store_true", help="validate deterministic projection without writing")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("set exactly one of a new output directory or --check")
    result = derive(args.p87_top.read_bytes())
    if not args.check:
        args.out_dir.mkdir(exist_ok=False)
        with (args.out_dir / OUTPUT_NAME).open("xb") as generated:
            generated.write(result)
    print(f"{OUTPUT_SHA256} {OUTPUT_BYTES} {OUTPUT_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
