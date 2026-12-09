#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Observe the existing P141 board plus a four-way clean-set query and stock touches."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

BASE = "tb_p2_clean_paired_sram_empty_way_top"
TOP = "tb_p2_clean_paired_sram_full_set_plru_top"
PIN = "14bc8cd1bcfa04e3a23173f606981b54fb7d612cdf36fddb4d78c01061e9fcb2"
LEAF = "u_dut.u_coherent_slices.u_storage.g_slice[0].u_lane.u_endpoint.u_residency"
POLICY = LEAF + ".u_clean_full_set_plru.u_policy"
STORAGE = (
    ("h0_set0_lower_codeword", 576, LEAF + ".u_data_bank.g_banks[0].u_bank_sram.ram[w*2]"),
    ("h0_set0_meta_tag", 39, LEAF + ".meta_q[0][w].tag"),
    ("h0_set0_meta_partition", 3, LEAF + ".meta_q[0][w].partition"),
    ("h0_set0_meta_valid", 2, LEAF + ".meta_q[0][w].valid_mask"),
    ("h0_set0_meta_dirty", 2, LEAF + ".meta_q[0][w].dirty_mask"),
    ("h0_set0_meta_parity", 2, LEAF + ".meta_q[0][w].parity"),
)
EVENTS = (
    ("h0_plru_touch", 1, POLICY + ".upd_en"),
    ("h0_plru_touch_is_hit", 1, POLICY + ".upd_is_hit"),
    ("h0_plru_touch_set", 2, POLICY + ".upd_set"),
    ("h0_plru_touch_way", 2, POLICY + ".upd_way"),
    ("h0_plru_query_set", 2, POLICY + ".query_set"),
    ("h0_plru_victim_way", 2, POLICY + ".victim_way_out"),
    ("h0_plru_ways_valid", 4, POLICY + ".ways_valid"),
    ("h0_leaf_rsp_pay", 1, LEAF + ".rsp_fire"),
    ("h0_leaf_rsp_status", 4, LEAF + ".rsp_status"),
    ("h0_leaf_rsp_id", 8, LEAF + ".rsp_id"),
    ("h0_leaf_rsp_addr", 48, LEAF + ".rsp_addr"),
    ("h0_leaf_rsp_partition", 3, LEAF + ".rsp_partition"),
    ("h0_leaf_rsp_way", 2, LEAF + ".rsp_way"),
)


def project(source):
    raw = source.read_bytes()
    if source.name != BASE + ".sv" or sha256(raw).hexdigest() != PIN:
        raise ValueError("wrong frozen P141 passive board")
    port = "    output wire [575:0] h0_empty_way_codeword,\n"
    more = "".join(f"    output wire [{w-1}:0] {name} [4],\n" for name, w, _ in STORAGE)
    for name, width, _ in EVENTS:
        vector = f" [{width-1}:0]" if width > 1 else ""
        more += f"    output wire{vector} {name},\n"
    ties = "    for (genvar w = 0; w < 4; ++w) begin : h0_set0_way_observation\n"
    ties += "".join(f"        assign {name}[w] = {node};\n" for name, _, node in STORAGE)
    ties += "    end\n"
    ties += "".join(f"    assign {name} = {node};\n" for name, _, node in EVENTS)
    edits = (
        (f"module {BASE} (\n", f"module {TOP} (\n"),
        (".WINDOW_END ({48'h0001_0000_0000, 48'h0000_0000_2280})",
         ".WINDOW_END ({48'h0001_0000_0000, 48'h0000_0000_2880})"),
        (port, port + more),
        ("endmodule\n", ties + "endmodule\n"),
    )
    text = raw.decode("utf-8")
    for a, b in edits:
        if text.count(a) != 1 or b in text:
            raise ValueError("unbound full-set observation anchor")
        text = text.replace(a, b, 1)
    inverse = text
    for a, b in reversed(edits):
        if inverse.count(b) != 1:
            raise ValueError("ambiguous passive inverse")
        inverse = inverse.replace(b, a, 1)
    if inverse.encode() != raw:
        raise ValueError("passive board inverse changed")
    return text.encode()


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        if args.out.name != TOP + ".sv":
            raise ValueError("wrong full-set board basename")
        wanted = project(args.source)
        if args.check:
            if args.out.is_symlink() or args.out.read_bytes() != wanted:
                raise ValueError("changed passive board")
        else:
            with args.out.open("xb") as f:
                f.write(wanted)
        print(sha256(wanted).hexdigest())
    except (OSError, ValueError) as error:
        parser.exit(1, f"full set PLRU board: {error}\n")


if __name__ == "__main__":
    main()
