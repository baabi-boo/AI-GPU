#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the passive nine-interface (AXI, format, patrol, four PHY) RS board.

The exact P83 AXI/guard probe harness is the byte-bound source. Only the
optional DUT, scoped RS pins, and actual observation paths change.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

SOURCE_NAME = "tb_hbm3e_axi_banked_guarded_secded_patrol_top.sv"
SOURCE_SHA256 = "a3f0fd9dc784172b19e56d2959b6ed8b8372622f0dee71389b09e9c165256cfd"
OUTPUT_NAME = "tb_hbm3e_axi_banked_guarded_rs_patrol_top.sv"
OUTPUT_SHA256 = "4fc3a723d983d5a17a2797ab97f8f722cc8b42d56d010b28712e618c55e5b5de"
OUTPUT_BYTES = 12612


def swap(t: str, old: str, new: str, count: int = 1) -> str:
    if t.count(old) != count:
        raise ValueError(f"unexpected exact P83 board anchor: {old.splitlines()[0]!r}")
    return t.replace(old, new, count)


def project(source: bytes) -> bytes:
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise ValueError("expected exact P83 passive board source")
    t = source.decode("utf-8", errors="strict")
    t = swap(t, "// Passive exact-source harness for the integrated AXI and patrol path.",
             "// Passive exact-source harness for opt-in mounted AXI and four RS1 patrol lanes.")
    t = swap(t, "module tb_hbm3e_axi_banked_guarded_secded_patrol_top (",
             "module tb_hbm3e_axi_banked_guarded_rs_patrol_top (")
    t = swap(t, "    input wire reset,\n", """    input wire reset,
    input wire media_format_valid,
    output wire media_format_ready,
    input wire [1:0] media_format,
    output wire [1:0] storage_format,
    output wire media_open, media_format_fault,
""")
    t = swap(t, "    output wire [3:0]            phy_cmd_token [4],",
             "    output wire [7:0]                       phy_cmd_token [4],")
    t = swap(t, "    input  wire [3:0]            phy_cpl_token [4],", """    input  wire [3:0]                       phy_cpl_write,
    input  wire [7:0]                       phy_cpl_token [4],""")
    t = swap(t, "    output wire axi_read_corrected_pulse,", """    output wire axi_read_corrected_pulse,
    output wire axi_rmw_corrected_pulse,""")
    t = swap(t, "    output wire [1:0] bridge_req_valid, bridge_req_fire, bridge_rsp_fire,",
             "    output wire [1:0] bridge_req_valid, bridge_req_fire, bridge_rsp_valid, bridge_rsp_fire,")
    t = swap(t, "    output wire [5:0] lane_guard_fire [4],",
             "    output wire [5:0] lane_guard_valid [4], lane_guard_ready [4], lane_guard_fire [4],")
    t = swap(t, """    output wire patrol_guard_return,
    output wire [1:0] patrol_guard_op,
    output wire [7:0] patrol_guard_tag,
    output wire patrol_guard_zero, patrol_guard_corrected, patrol_guard_error""", """    output wire writer_aw_offer, writer_aw_take, writer_w_offer, writer_w_take,
    output wire reader_ar_offer, reader_ar_take, reader_r_take,
    output wire [3:0] patrol_run_fire, patrol_reserve_fire,
    output wire [3:0] patrol_guard_return,
    output wire [1:0] patrol_guard_op [4],
    output wire [7:0] patrol_guard_tag [4],
    output wire [3:0] patrol_guard_zero, patrol_guard_corrected, patrol_guard_error""")
    t = swap(t, """    VX_hbm3e_axi_banked_guarded_secded_patrol_top #(.CHANNEL_SLOTS(1), .PHY_GENERATION_BITS(3)) u_dut (
        .clk, .reset, .s_awvalid, .s_awready,""", """    VX_hbm3e_axi_banked_guarded_rs_patrol_top #(.GUARD_DEPTH(4)) u_dut (
        .clk, .reset, .media_format_valid, .media_format_ready,
        .media_format, .storage_format, .media_open, .media_format_fault,
        .s_awvalid, .s_awready,""")
    t = swap(t, "        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready,",
             "        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write,")
    t = swap(t, "        .axi_write_protocol_fault, .axi_read_protocol_fault, .axi_read_drained, .axi_read_corrected_pulse",
             "        .axi_write_protocol_fault, .axi_read_protocol_fault, .axi_read_drained,\n"
             "        .axi_read_corrected_pulse, .axi_rmw_corrected_pulse")
    t = swap(t, "    assign bridge_rsp_fire = u_dut.rsp_valid & u_dut.rsp_ready;",
             "    assign bridge_rsp_valid = u_dut.rsp_valid;\n    assign bridge_rsp_fire = u_dut.rsp_valid & u_dut.rsp_ready;")
    t = swap(t, """    assign patrol_guard_return = u_dut.u_memory.guard_rsp_valid[2] && u_dut.u_memory.guard_rsp_ready[2];
    assign patrol_guard_op = u_dut.u_memory.guard_rsp_op[2];
    assign patrol_guard_tag = u_dut.u_memory.guard_rsp_tag[2];
    assign patrol_guard_zero = u_dut.u_memory.guard_rsp_data[2] == '0;
    assign patrol_guard_corrected = u_dut.u_memory.guard_rsp_corrected[2];
    assign patrol_guard_error = u_dut.u_memory.guard_rsp_error[2];

    for (genvar l = 0; l < 4; ++l) begin : g_lane
        assign lane_guard_fire[l] = u_dut.u_memory.u_banked.lane_req_valid[l]
                                   & u_dut.u_memory.u_banked.lane_req_ready[l];""", """    assign writer_aw_offer = u_dut.u_write.s_awvalid;
    assign writer_aw_take = u_dut.u_write.s_awvalid && u_dut.u_write.s_awready;
    assign writer_w_offer = u_dut.u_write.s_wvalid;
    assign writer_w_take = u_dut.u_write.s_wvalid && u_dut.u_write.s_wready;
    assign reader_ar_offer = u_dut.u_read.s_arvalid;
    assign reader_ar_take = u_dut.u_read.ar_take;
    assign reader_r_take = u_dut.u_read.r_take;

    for (genvar l = 0; l < 4; ++l) begin : g_lane
        localparam integer SCRUB_CLIENT = 2 + l;
        assign patrol_run_fire[l] = u_dut.u_memory.g_patrol[l].u_patrol.run_fire;
        assign patrol_reserve_fire[l] = u_dut.u_memory.g_patrol[l].u_patrol.reserve_fire;
        assign patrol_guard_return[l] = u_dut.u_memory.guard_rsp_valid[SCRUB_CLIENT]
                                     && u_dut.u_memory.guard_rsp_ready[SCRUB_CLIENT];
        assign patrol_guard_op[l] = u_dut.u_memory.guard_rsp_op[SCRUB_CLIENT];
        assign patrol_guard_tag[l] = u_dut.u_memory.guard_rsp_tag[SCRUB_CLIENT];
        assign patrol_guard_zero[l] = u_dut.u_memory.guard_rsp_data[SCRUB_CLIENT] == '0;
        assign patrol_guard_corrected[l] = u_dut.u_memory.guard_rsp_corrected[SCRUB_CLIENT];
        assign patrol_guard_error[l] = u_dut.u_memory.guard_rsp_error[SCRUB_CLIENT];
        assign lane_guard_valid[l] = u_dut.u_memory.u_banked.lane_req_valid[l];
        assign lane_guard_ready[l] = u_dut.u_memory.u_banked.lane_req_ready[l];
        assign lane_guard_fire[l] = lane_guard_valid[l] & lane_guard_ready[l];""")
    t = swap(t, "u_dut.u_memory.u_banked.g_lane[l].u_guarded.native_",
             "u_dut.u_memory.u_banked.g_lane[l].native_", 13)
    return t.encode("utf-8")


def derive(source: bytes) -> bytes:
    result = project(source)
    if len(result) != OUTPUT_BYTES or hashlib.sha256(result).hexdigest() != OUTPUT_SHA256:
        raise ValueError("projected P90 board differs from its sealed receipt")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p83_top", type=Path, help=f"exact {SOURCE_NAME}")
    parser.add_argument("out_dir", nargs="?", type=Path, help="new directory for one SV top")
    parser.add_argument("--check", action="store_true", help="validate without writing")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("set exactly one of a new output directory or --check")
    result = derive(args.p83_top.read_bytes())
    if not args.check:
        args.out_dir.mkdir(exist_ok=False)
        with (args.out_dir / OUTPUT_NAME).open("xb") as output:
            output.write(result)
    print(f"{OUTPUT_SHA256} {OUTPUT_BYTES} {OUTPUT_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
