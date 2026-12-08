#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the exact P130 passive board for the optional disjoint-home test."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

SOURCE = "tb_p2_upper_clean_release_guarded_rs_soc_top.sv"
TARGET = "tb_p2_disjoint_clean_guarded_rs_soc_top.sv"
SOURCE_SHA256 = "2c482457e38d4fba65f2a3382d06e10c885462d3571ac3e296c21a5da6d38750"

SOURCE_MOUNT = """    VX_p2_upper_clean_release_guarded_rs_soc_top u_dut (
"""
DISJOINT_MOUNT = """    // The normal image uses the exact two canonical grants. The alternate
    // elaboration changes only grant 1 to overlap grant 0 by one 128B line.
    VX_p2_disjoint_clean_guarded_rs_soc_top #(
        .WINDOW_BASE({(INJECT_OVERLAP ? 48'h0000_0000_2080 : 48'h0000_ffff_ff00), 48'h0000_0000_2000}),
        .WINDOW_END ({(INJECT_OVERLAP ? 48'h0000_0000_2180 : 48'h0001_0000_0000), 48'h0000_0000_2100})
    ) u_dut (
"""

SOURCE_DIR = """    // Real stock metadata and encoded SRAM at A(set0), B(set4), F(set1).
    for (genvar site = 0; site < 3; ++site) begin : g_site
        localparam integer SET = site == 0 ? 0 : (site == 1 ? 4 : 1);
        for (genvar way = 0; way < 4; ++way) begin : g_way
            assign dir_site_valid[site][way] = u_dut.u_coherent_slices.g_slice[0].u_slice.u_snoop_filter.u_dir_sram.way_valid_r[SET][way];
            assign dir_site_state[site][way] = u_dut.u_coherent_slices.g_slice[0].u_slice.u_snoop_filter.u_dir_sram.way_state_r[SET][way];
            assign dir_site_poison[site][way] = u_dut.u_coherent_slices.g_slice[0].u_slice.u_snoop_filter.u_dir_sram.way_poison_r[SET][way];
            assign dir_site_codeword[site][way] = u_dut.u_coherent_slices.g_slice[0].u_slice.u_snoop_filter.u_dir_sram
                .g_way_ram[way].u_dir_way_ram.ram[SET];
        end
    end
"""
DISJOINT_DIR = """    // Passive stock directory rows, independent of the paired data bank:
    // A: home 0/set 0, B: home 1/set 7, F: home 1/set 6.
    for (genvar site = 0; site < 3; ++site) begin : g_site
        localparam integer HOME = site == 0 ? 0 : 1;
        localparam integer SET = site == 0 ? 0 : (site == 1 ? 7 : 6);
        for (genvar way = 0; way < 4; ++way) begin : g_way
            assign dir_site_valid[site][way] = u_dut.u_coherent_slices.g_slice[HOME].u_slice.u_snoop_filter.u_dir_sram.way_valid_r[SET][way];
            assign dir_site_state[site][way] = u_dut.u_coherent_slices.g_slice[HOME].u_slice.u_snoop_filter.u_dir_sram.way_state_r[SET][way];
            assign dir_site_poison[site][way] = u_dut.u_coherent_slices.g_slice[HOME].u_slice.u_snoop_filter.u_dir_sram.way_poison_r[SET][way];
            assign dir_site_codeword[site][way] = u_dut.u_coherent_slices.g_slice[HOME].u_slice.u_snoop_filter.u_dir_sram
                .g_way_ram[way].u_dir_way_ram.ram[SET];
        end
    end
"""

EDITS = (
    (f"module {SOURCE[:-3]} (",
     f"module {TARGET[:-3]} #(\n    parameter bit INJECT_OVERLAP = 1'b0\n) ("),
    (SOURCE_MOUNT, DISJOINT_MOUNT),
    ("    output wire media_format_fault,\n",
     "    output wire media_format_fault,\n"
     "    output wire mounted_media_format_valid,\n"
     "    output wire mounted_media_format_ready,\n"),
    ("    for (genvar s = 0; s < 2; ++s) begin : g_observe\n",
     "    // Passive actual format seam; inner READY is not itself a grant.\n"
     "    assign mounted_media_format_valid = u_dut.mounted_media_format_valid;\n"
     "    assign mounted_media_format_ready = u_dut.mounted_media_format_ready;\n\n"
     "    for (genvar s = 0; s < 2; ++s) begin : g_observe\n"),
    (SOURCE_DIR, DISJOINT_DIR),
)


def replace_unique(contents, before, after):
    if contents.count(before) != 1:
        raise ValueError(f"not exactly one passive anchor: {before.splitlines()[0]!r}")
    return contents.replace(before, after, 1)


def project(original):
    if sha256(original).hexdigest() != SOURCE_SHA256:
        raise ValueError("not the exact P130 passive board")
    source = original.decode("utf-8")
    derived = source
    for before, after in EDITS:
        derived = replace_unique(derived, before, after)
    inverted = derived
    for before, after in reversed(EDITS):
        inverted = replace_unique(inverted, after, before)
    if inverted.encode("utf-8") != original:
        raise ValueError("failed byte-exact P130 passive-board inverse")
    return derived.encode("utf-8")


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--board", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="compare existing output without writing")
    args = parser.parse_args()
    if args.board.name != SOURCE:
        raise ValueError("wrong P130 passive-board basename")
    result = project(args.board.read_bytes())
    target = args.out_dir / TARGET
    if args.check:
        if target.read_bytes() != result:
            raise ValueError("existing disjoint board does not match the exact projection")
    else:
        args.out_dir.mkdir()
        with target.open("xb") as output:
            output.write(result)
    print(json.dumps({
        "bytes": len(result), "edits": len(EDITS), "filename": TARGET,
        "input_sha256": SOURCE_SHA256, "inverse_verified": True,
        "sha256": sha256(result).hexdigest(),
    }, sort_keys=True))


if __name__ == "__main__":
    main()
