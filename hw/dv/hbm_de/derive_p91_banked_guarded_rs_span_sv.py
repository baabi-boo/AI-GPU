#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the passive P91 RS1 mounted span board from the exact P80 board."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

SOURCE_NAME = "tb_hbm3e_banked_guarded_secded_span_service_top.sv"
SOURCE_SHA256 = "49e3284864a87ebd16bd5eaf0eb2f818b11197dbeb5eacb89017dd2e51ff1cc0"
OUTPUT_NAME = "tb_hbm3e_banked_guarded_rs_span_service_top.sv"
OUTPUT_SHA256 = "57ec5e6388698eba4b65b6cfdf65c9e5776ba6ab13174461cefbae21e83b16e9"
OUTPUT_BYTES = 14424


def swap(t: str, old: str, new: str, count: int = 1) -> str:
    if t.count(old) != count:
        raise ValueError(f"unexpected exact P80 board anchor: {old.splitlines()[0]!r}")
    return t.replace(old, new, count)


def project(source: bytes) -> bytes:
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise ValueError("expected exact P80 passive board bytes")
    t = source.decode("utf-8", errors="strict")
    t = swap(t, "// Public span, foreground and PHY signals are direct, with no forced fabric",
             "// Public format, span, foreground and PHY pins are direct, with no forced fabric")
    t = swap(t, "module tb_hbm3e_banked_guarded_secded_span_service_top #(",
             "module tb_hbm3e_banked_guarded_rs_span_service_top #(")
    t = swap(t, "    localparam integer TOKEN_BITS = 6", "    localparam integer TOKEN_BITS = 8")
    t = swap(t, """    input  wire                             reset,

    input  wire [FOREGROUND_CLIENTS-1:0]    fg_req_valid,""", """    input  wire                             reset,

    input  wire                             media_format_valid,
    output wire                             media_format_ready,
    input  wire [1:0]                       media_format,
    output wire [1:0]                       storage_format,
    output wire                             media_open, media_format_fault,

    input  wire [FOREGROUND_CLIENTS-1:0]    fg_req_valid,""")
    t = swap(t, "    input  wire [TOKEN_BITS-1:0]            phy_cpl_token [4],",
             "    input  wire [3:0]                       phy_cpl_write,\n"
             "    input  wire [TOKEN_BITS-1:0]            phy_cpl_token [4],")
    t = swap(t, """    output wire [3:0]                    child_run_valid,""", """    output wire                             format_take, span_take,
    output wire [3:0]                    child_run_valid,""")
    t = swap(t, "    output wire [3:0]                    scrub_req_zero,",
             """    output wire [3:0]                    scrub_req_zero,
    output wire [3:0]                    scrub_rsp_valid, scrub_rsp_fire,
    output wire [3:0]                    scrub_rsp_zero, scrub_rsp_corrected, scrub_rsp_error,
    output wire [1:0]                    scrub_rsp_op [4],
    output wire [7:0]                    scrub_rsp_tag [4],""")
    t = swap(t, """    VX_hbm3e_banked_guarded_secded_span_service #(
        .FOREGROUND_CLIENTS(FOREGROUND_CLIENTS), .GUARD_DEPTH(8),
        .CHANNEL_SLOTS(8), .PHY_GENERATION_BITS(3)
    ) u_dut (
        .clk, .reset, .fg_req_valid, .fg_req_ready,""", """    VX_hbm3e_banked_guarded_rs_span_service #(
        .FOREGROUND_CLIENTS(FOREGROUND_CLIENTS), .GUARD_DEPTH(4)
    ) u_dut (
        .clk, .reset, .media_format_valid, .media_format_ready,
        .media_format, .storage_format, .media_open, .media_format_fault,
        .fg_req_valid, .fg_req_ready,""")
    t = swap(t, "        .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,",
             "        .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_write, .phy_cpl_token,")
    t = swap(t, "    assign child_run_valid = u_dut.patrol_run_valid;", """    assign format_take = u_dut.u_patrol_service.u_banked.format_fire;
    assign span_take = u_dut.span_fire;
    assign child_run_valid = u_dut.patrol_run_valid;""")
    t = swap(t, "        assign lane_req_valid[l] = u_dut.u_patrol_service.u_banked.lane_req_valid[l];",
             """        assign scrub_rsp_valid[l] = u_dut.u_patrol_service.guard_rsp_valid[C];
        assign scrub_rsp_fire[l] = u_dut.u_patrol_service.guard_rsp_valid[C]
                                 && u_dut.u_patrol_service.guard_rsp_ready[C];
        assign scrub_rsp_zero[l] = u_dut.u_patrol_service.guard_rsp_data[C] == '0;
        assign scrub_rsp_corrected[l] = u_dut.u_patrol_service.guard_rsp_corrected[C];
        assign scrub_rsp_error[l] = u_dut.u_patrol_service.guard_rsp_error[C];
        assign scrub_rsp_op[l] = u_dut.u_patrol_service.guard_rsp_op[C];
        assign scrub_rsp_tag[l] = u_dut.u_patrol_service.guard_rsp_tag[C];
        assign lane_req_valid[l] = u_dut.u_patrol_service.u_banked.lane_req_valid[l];""")
    t = swap(t, "u_dut.u_patrol_service.u_banked.g_lane[l].u_guarded.native_",
             "u_dut.u_patrol_service.u_banked.g_lane[l].native_", 13)
    return t.encode("utf-8")


def derive(source: bytes) -> bytes:
    result = project(source)
    if len(result) != OUTPUT_BYTES or hashlib.sha256(result).hexdigest() != OUTPUT_SHA256:
        raise ValueError("projected P91 board differs from its sealed receipt")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p80_top", type=Path, help=f"exact {SOURCE_NAME}")
    parser.add_argument("out_dir", nargs="?", type=Path, help="new directory for one SV top")
    parser.add_argument("--check", action="store_true", help="validate without writing")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("set exactly one of a new output directory or --check")
    result = derive(args.p80_top.read_bytes())
    if not args.check:
        args.out_dir.mkdir(exist_ok=False)
        with (args.out_dir / OUTPUT_NAME).open("xb") as output:
            output.write(result)
    print(f"{OUTPUT_SHA256} {OUTPUT_BYTES} {OUTPUT_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
