#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Join the exact passive P90 AXI board and P91 span observation surfaces."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

P90_SHA256 = "4fc3a723d983d5a17a2797ab97f8f722cc8b42d56d010b28712e618c55e5b5de"
P91_SHA256 = "57ec5e6388698eba4b65b6cfdf65c9e5776ba6ab13174461cefbae21e83b16e9"
OUTPUT_NAME = "tb_hbm3e_axi_banked_guarded_rs_span_top.sv"
OUTPUT_SHA256 = "d1d44cb2af55de689fd60742cf9f397e48a0423b75b5005d7c1985290ed8ffea"


def exact(source: bytes, sha: str, role: str) -> str:
    if hashlib.sha256(source).hexdigest() != sha:
        raise ValueError(f"expected exact {role} board bytes")
    return source.decode("utf-8", errors="strict")


def swap(t: str, old: str, new: str, count: int = 1) -> str:
    if t.count(old) != count:
        raise ValueError(f"unexpected P92 board splice: {old.splitlines()[0]!r}")
    return t.replace(old, new, count)


def between(t: str, start: str, end: str) -> str:
    if t.count(start) != 1 or t.count(end) != 1:
        raise ValueError(f"unexpected P92 board range {start!r}, {end!r}")
    first, last = t.index(start), t.index(end)
    if first >= last:
        raise ValueError(f"reversed P92 board range {start!r}, {end!r}")
    return t[first:last]


def project(axi: bytes, span: bytes) -> bytes:
    t = exact(axi, P90_SHA256, "P90")
    p = exact(span, P91_SHA256, "P91")
    t = swap(t, "// Passive exact-source harness for opt-in mounted AXI and four RS1 patrol lanes.",
             "// Passive exact-source board: authentic AXI, one mounted RS1 span and four physical lanes.")
    t = swap(t, "hbm3e_axi_banked_guarded_rs_patrol_top",
             "hbm3e_axi_banked_guarded_rs_span_top", 2)
    t = swap(t, between(t, "    // Lane-local byte interval,",
                        "    // Unchanged native PHY ABI."),
             between(p, "    input  wire [3:0]                       foreground_busy_hint,",
                     "    output wire [3:0]                       phy_cmd_valid,"))
    t = swap(t, "    output wire axi_write_protocol_fault,",
             "    output wire [3:0] patrol_protocol_fault,\n"
             "    output wire axi_write_protocol_fault,")
    t = swap(t, between(t, "    output wire [3:0] patrol_run_fire,",
                        ");\n    VX_hbm3e_axi_banked_guarded_rs_span_top"),
             "    output wire [3:0] patrol_reserve_fire,\n"
             + between(p, "    output wire                             format_take, span_take,",
                       "    output wire [ALL_CLIENTS-1:0]        lane_req_valid").rstrip(",\n\t ")
             + "\n")
    t = swap(t, between(t, ".s_rresp, .foreground_busy_hint,", "        .phy_cmd_op,"),
             ".s_rresp, " + between(p, ".foreground_busy_hint, .span_run_valid,",
                                    " .phy_cmd_op,") + "\n")
    t = swap(t, "        .axi_write_protocol_fault,",
             "        .patrol_protocol_fault,\n        .axi_write_protocol_fault,")
    span_taps = between(p, "    assign format_take =", "    for (genvar l = 0; l < 4; ++l) begin : g_observe")
    span_taps = span_taps.replace("u_dut.", "u_dut.u_memory.")
    t = swap(t, "    for (genvar l = 0; l < 4; ++l) begin : g_lane",
             span_taps + "    for (genvar l = 0; l < 4; ++l) begin : g_lane")
    scrub_taps = between(p, "        assign scrub_req_valid[l]", "        assign lane_req_valid[l]")
    scrub_taps = scrub_taps.replace("u_dut.", "u_dut.u_memory.").replace("[C]", "[SCRUB_CLIENT]")
    t = swap(t, between(t, "        assign patrol_run_fire[l]", "        assign lane_guard_valid[l]"),
             "        assign patrol_reserve_fire[l] = u_dut.u_memory.u_patrol_service.g_patrol[l].u_patrol.reserve_fire;\n"
             + scrub_taps)
    t = swap(t, "u_dut.u_memory.u_banked.", "u_dut.u_memory.u_patrol_service.u_banked.", 18)
    return t.encode("utf-8")


def derive(axi: bytes, span: bytes) -> bytes:
    b = project(axi, span)
    if hashlib.sha256(b).hexdigest() != OUTPUT_SHA256:
        raise ValueError("P92 projected board differs from its sealed receipt")
    return b


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p90_board", type=Path)
    parser.add_argument("p91_board", type=Path)
    parser.add_argument("out_dir", nargs="?", type=Path, help="fresh directory for one board")
    parser.add_argument("--check", action="store_true", help="validate without writing")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("set exactly one of a fresh output directory or --check")
    b = derive(args.p90_board.read_bytes(), args.p91_board.read_bytes())
    if not args.check:
        args.out_dir.mkdir(exist_ok=False)
        with (args.out_dir / OUTPUT_NAME).open("xb") as f:
            f.write(b)
    print(f"{OUTPUT_SHA256} {len(b)} {OUTPUT_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
