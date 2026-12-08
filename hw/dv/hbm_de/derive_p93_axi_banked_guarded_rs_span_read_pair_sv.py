#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project passive dual-reader observations from the byte-pinned P92 board."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

SOURCE_SHA256 = "d1d44cb2af55de689fd60742cf9f397e48a0423b75b5005d7c1985290ed8ffea"
OUTPUT_NAME = "tb_hbm3e_axi_banked_guarded_rs_span_read_pair_top.sv"
OUTPUT_SHA256 = "44d9edb36bb64b7d60a7c99626649e60bef9e9b9b10f58a897de4846277e3c03"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def project(source: bytes) -> bytes:
    if sha(source) != SOURCE_SHA256:
        raise ValueError("expected the exact P92 passive board")
    text = source.decode("utf-8", errors="strict")

    def edit(old: str, new: str, count: int = 1) -> None:
        nonlocal text
        if text.count(old) != count:
            raise ValueError(f"unbound P93 board projection at {old.splitlines()[0]!r}")
        text = text.replace(old, new, count)

    edit("// Passive exact-source board: authentic AXI, one mounted RS1 span and four physical lanes.",
         "// Passive board: two independent AXI read owners and one modeled RS1 span.")
    edit("hbm3e_axi_banked_guarded_rs_span_top",
         "hbm3e_axi_banked_guarded_rs_span_read_pair_top", 2)
    edit("output wire [5:0]           router_protocol_fault,",
         "output wire [6:0]           router_protocol_fault,")
    edit("output wire axi_read_protocol_fault,", "output wire [1:0] axi_read_protocol_fault,")
    edit("output wire axi_read_corrected_pulse,", "output wire [1:0] axi_read_corrected_pulse,")
    edit("output wire [1:0] bridge_req_valid", "output wire [2:0] bridge_req_valid")
    edit("output wire [1:0] bridge_rsp_error", "output wire [2:0] bridge_rsp_error")
    for old, new in (
        ("bridge_req_op [2], bridge_rsp_op [2]", "bridge_req_op [3], bridge_rsp_op [3]"),
        ("bridge_req_beat [2]", "bridge_req_beat [3]"),
        ("bridge_req_tag [2], bridge_rsp_tag [2]", "bridge_req_tag [3], bridge_rsp_tag [3]"),
        ("bridge_req_data [2], bridge_rsp_data [2]", "bridge_req_data [3], bridge_rsp_data [3]"),
        ("bridge_req_strobe [2]", "bridge_req_strobe [3]"),
        ("output wire [5:0] lane_guard_valid", "output wire [6:0] lane_guard_valid"),
        ("lane_guard_op [4][6]", "lane_guard_op [4][7]"),
        ("lane_guard_beat [4][6]", "lane_guard_beat [4][7]"),
        ("lane_guard_tag [4][6]", "lane_guard_tag [4][7]"),
        ("c < 2; ++c) begin : g_bridge", "c < 3; ++c) begin : g_bridge"),
        ("c < 6; ++c) begin : g_guard", "c < 7; ++c) begin : g_guard"),
        ("SCRUB_CLIENT = 2 + l", "SCRUB_CLIENT = 3 + l"),
    ):
        edit(old, new)
    edit(
        "    output wire reader_ar_offer, reader_ar_take, reader_r_take,\n",
        "    output wire [1:0] reader_ar_offer, reader_ar_ready, reader_ar_take,\n"
        "    output wire [1:0] reader_r_offer, reader_r_ready, reader_r_take, reader_rlast,\n"
        "    output wire [1:0] reader_owned, reader_owner_acquire, reader_owner_release, reader_r_eligible,\n"
        "    output wire pair_ar_offer, pair_ar_take, reader_ar_sel, reader_r_sel,\n"
        "    output wire reader_r_hold, reader_r_held_sel, reader_r_prefer,\n"
        "    output wire [7:0] reader_owner_id [2], reader_rid [2],\n"
        "    output wire [1:0] reader_rresp [2],\n"
        "    output wire [511:0] reader_rdata [2],\n",
    )
    edit(
        "    assign reader_ar_offer = u_dut.u_read.s_arvalid;\n"
        "    assign reader_ar_take = u_dut.u_read.ar_take;\n"
        "    assign reader_r_take = u_dut.u_read.r_take;\n",
        "    assign pair_ar_offer = u_dut.u_read_pair.s_arvalid;\n"
        "    assign pair_ar_take = u_dut.u_read_pair.ar_fire;\n"
        "    assign reader_ar_offer = u_dut.u_read_pair.leaf_arvalid;\n"
        "    assign reader_ar_ready = u_dut.u_read_pair.leaf_arready;\n"
        "    assign reader_r_offer = u_dut.u_read_pair.leaf_rvalid;\n"
        "    assign reader_r_ready = u_dut.u_read_pair.leaf_rready;\n"
        "    assign reader_rlast = u_dut.u_read_pair.leaf_rlast;\n"
        "    assign reader_owned = u_dut.u_read_pair.owner_q;\n"
        "    assign reader_owner_acquire = u_dut.u_read_pair.owner_acquire;\n"
        "    assign reader_owner_release = u_dut.u_read_pair.owner_release;\n"
        "    assign reader_r_eligible = u_dut.u_read_pair.r_eligible;\n"
        "    assign reader_owner_id = u_dut.u_read_pair.owner_id_q;\n"
        "    assign reader_rid = u_dut.u_read_pair.leaf_rid;\n"
        "    assign reader_rresp = u_dut.u_read_pair.leaf_rresp;\n"
        "    assign reader_rdata = u_dut.u_read_pair.leaf_rdata;\n"
        "    assign reader_ar_sel = u_dut.u_read_pair.ar_sel;\n"
        "    assign reader_r_sel = u_dut.u_read_pair.r_sel;\n"
        "    assign reader_r_hold = u_dut.u_read_pair.r_hold_q;\n"
        "    assign reader_r_held_sel = u_dut.u_read_pair.r_held_sel_q;\n"
        "    assign reader_r_prefer = u_dut.u_read_pair.r_prefer_q;\n"
        "    for (genvar c = 0; c < 2; ++c) begin : g_reader_taps\n"
        "        assign reader_ar_take[c] = u_dut.u_read_pair.g_read[c].u_read.ar_take;\n"
        "        assign reader_r_take[c] = u_dut.u_read_pair.g_read[c].u_read.r_take;\n"
        "    end\n",
    )
    return text.encode("utf-8")


def passively_derive(source: bytes) -> bytes:
    result = project(source)
    if sha(result) != OUTPUT_SHA256:
        raise ValueError("unexpected projected P93 board bytes")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p92_board", type=Path)
    parser.add_argument("out_dir", nargs="?", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("set exactly one of a fresh output directory or --check")
    result = passively_derive(args.p92_board.read_bytes())
    if not args.check:
        args.out_dir.mkdir(exist_ok=False)
        with (args.out_dir / OUTPUT_NAME).open("xb") as out:
            out.write(result)
    print(f"{OUTPUT_SHA256} {len(result)} {OUTPUT_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
