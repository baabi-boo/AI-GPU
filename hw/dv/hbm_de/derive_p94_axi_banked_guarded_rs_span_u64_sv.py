#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Add passive scalar AXI ownership observations to the pinned P93 RS board."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import re

SOURCE_SHA256 = "44d9edb36bb64b7d60a7c99626649e60bef9e9b9b10f58a897de4846277e3c03"
OUTPUT_NAME = "tb_hbm3e_axi_banked_guarded_rs_span_u64_top.sv"
OUTPUT_SHA256 = "ba4caa5c7a848668918e89ecbe892c63912de18dad9f3db92eea5145840bb113"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def project(source: bytes) -> bytes:
    if sha(source) != SOURCE_SHA256:
        raise ValueError("expected the exact P93 passive board bytes")
    text = source.decode("utf-8", errors="strict")

    def edit(old: str, new: str, count: int = 1) -> None:
        nonlocal text
        if text.count(old) != count:
            raise ValueError(f"unbound P94 board projection at {old.splitlines()[0]!r}")
        text = text.replace(old, new, count)

    edit("// Passive board: two independent AXI read owners and one modeled RS1 span.",
         "// Passive board: separate bulk and scalar AXI ports on one modeled RS1 span fabric.")
    edit("hbm3e_axi_banked_guarded_rs_span_read_pair_top",
         "hbm3e_axi_banked_guarded_rs_span_u64_top", 2)
    anchor = "    input  wire [3:0]                       foreground_busy_hint,"
    assert text.count(anchor) == 1
    start = "    input  wire                     s_awvalid,"
    assert text.count(start) == 1
    bulk = text[text.index(start):text.index(anchor)]
    scalar = re.sub(r"\bs_(aw|ar|w|b|r)", r"s64_\1", bulk)
    assert scalar.count("s64_") == 31 and "s_awvalid" not in scalar
    edit(anchor, scalar + anchor)

    scalar_pins = re.findall(r"\b(s64_[a-z0-9]+),", scalar)
    assert len(scalar_pins) == len(set(scalar_pins)) == 31
    scalar_pins += ["scalar_protocol_fault", "scalar_guard_read_corrected_pulse",
                    "scalar_guard_write_corrected_pulse"]
    row = "".join("        " + ", ".join("." + k for k in scalar_pins[i:i + 4]) + ",\n"
                  for i in range(0, len(scalar_pins), 4))
    edit("        .s_rresp, .foreground_busy_hint, .span_run_valid, .span_run_ready, .span_run_tag,",
         "        .s_rresp,\n" + row +
         "        .foreground_busy_hint, .span_run_valid, .span_run_ready, .span_run_tag,")
    edit("    output wire axi_rmw_corrected_pulse,\n",
         "    output wire axi_rmw_corrected_pulse,\n"
         "    output wire scalar_protocol_fault,\n"
         "    output wire scalar_guard_read_corrected_pulse, scalar_guard_write_corrected_pulse,\n")
    for old, new in (
        ("output wire [6:0]           router_protocol_fault", "output wire [7:0]           router_protocol_fault"),
        ("output wire [2:0] bridge_req_valid", "output wire [3:0] bridge_req_valid"),
        ("output wire [2:0] bridge_rsp_error", "output wire [3:0] bridge_rsp_error"),
        ("bridge_req_op [3], bridge_rsp_op [3]", "bridge_req_op [4], bridge_rsp_op [4]"),
        ("bridge_req_beat [3]", "bridge_req_beat [4]"),
        ("bridge_req_tag [3], bridge_rsp_tag [3]", "bridge_req_tag [4], bridge_rsp_tag [4]"),
        ("bridge_req_data [3], bridge_rsp_data [3]", "bridge_req_data [4], bridge_rsp_data [4]"),
        ("bridge_req_strobe [3]", "bridge_req_strobe [4]"),
        ("output wire [6:0] lane_guard_valid", "output wire [7:0] lane_guard_valid"),
        ("lane_guard_op [4][7]", "lane_guard_op [4][8]"),
        ("lane_guard_beat [4][7]", "lane_guard_beat [4][8]"),
        ("lane_guard_tag [4][7]", "lane_guard_tag [4][8]"),
        ("c < 3; ++c) begin : g_bridge", "c < 4; ++c) begin : g_bridge"),
        ("c < 7; ++c) begin : g_guard", "c < 8; ++c) begin : g_guard"),
        ("SCRUB_CLIENT = 3 + l", "SCRUB_CLIENT = 4 + l"),
    ):
        edit(old, new)
    edit("    output wire writer_aw_offer, writer_aw_take, writer_w_offer, writer_w_take,\n",
         """    output wire writer_aw_offer, writer_aw_take, writer_w_offer, writer_w_take,
    output wire scalar_aw_offer, scalar_aw_take, scalar_w_offer, scalar_w_take,
    output wire scalar_ar_offer, scalar_ar_take, scalar_w_buffer_valid,
    output wire scalar_guard_owed, scalar_guard_terminal,
""")
    scalar_taps = {
        "aw_offer": "s_awvalid", "aw_take": "aw_fire",
        "w_offer": "s_wvalid", "w_take": "w_fire",
        "ar_offer": "s_arvalid", "ar_take": "ar_fire",
        "w_buffer_valid": "w_buffer_valid_q", "guard_owed": "guard_owed_q",
        "guard_terminal": "guard_terminal",
    }
    additions = "".join(f"    assign scalar_{name} = u_dut.u_scalar.u_engine.{sig};\n"
                        for name, sig in scalar_taps.items())
    tap_anchor = "    assign pair_ar_offer = u_dut.u_read_pair.s_arvalid;\n"
    edit(tap_anchor, additions + tap_anchor)
    return text.encode("utf-8")


def derive(source: bytes) -> bytes:
    result = project(source)
    if sha(result) != OUTPUT_SHA256:
        raise ValueError("unexpected projected P94 passive board")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p93_board", type=Path)
    parser.add_argument("out_dir", nargs="?", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("set exactly one of a fresh output directory or --check")
    result = derive(args.p93_board.read_bytes())
    if not args.check:
        args.out_dir.mkdir(exist_ok=False)
        with (args.out_dir / OUTPUT_NAME).open("xb") as out:
            out.write(result)
    print(f"{OUTPUT_SHA256} {len(result)} {OUTPUT_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
