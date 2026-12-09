#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind only the additional real way-zero passive observations for P141."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

BASE = "tb_p2_clean_paired_buffer_guarded_rs_soc_top"
TOP = "tb_p2_clean_paired_sram_empty_way_top"
BASE_SHA256 = "497fd543dac389b9f68cda7f04b1ad6667214407bb7932b25a65efa45bd02d71"
OLD_MODULE = f"module {BASE} #(\n    parameter bit INJECT_OVERLAP = 1'b0\n) (\n"
NEW_MODULE = f"module {TOP} (\n"
OLD_BASE = ".WINDOW_BASE({(INJECT_OVERLAP ? 48'h0000_0000_2080 : 48'h0000_ffff_ff00), 48'h0000_0000_2000})"
NEW_BASE = ".WINDOW_BASE({48'h0000_ffff_ff00, 48'h0000_0000_2000})"
OLD_END = ".WINDOW_END ({(INJECT_OVERLAP ? 48'h0000_0000_2180 : 48'h0001_0000_0000), 48'h0000_0000_2100})"
NEW_END = ".WINDOW_END ({48'h0001_0000_0000, 48'h0000_0000_2280})"
OBS = "u_dut.u_coherent_slices.u_storage.g_slice[0].u_lane.u_endpoint.u_residency"
PORTS = (
    ("h0_empty_way_codeword", 576, f"{OBS}.u_data_bank.g_banks[0].u_bank_sram.ram[0]"),
    ("h0_empty_way_meta_tag", 39, f"{OBS}.meta_q[0][0].tag"),
    ("h0_empty_way_meta_partition", 3, f"{OBS}.meta_q[0][0].partition"),
    ("h0_empty_way_meta_valid", 2, f"{OBS}.meta_q[0][0].valid_mask"),
    ("h0_empty_way_meta_dirty", 2, f"{OBS}.meta_q[0][0].dirty_mask"),
    ("h0_empty_way_meta_parity", 2, f"{OBS}.meta_q[0][0].parity"),
)


def derived(source):
    before = source.read_bytes()
    if source.name != BASE + ".sv" or sha256(before).hexdigest() != BASE_SHA256:
        raise ValueError("expected the pinned P137 passive board")
    declared = "    output wire [575:0] h0_other_line_codeword,\n"
    wired = f"    assign h0_other_meta_parity = {OBS}.meta_q[1][2].parity;\n"
    edits = (
        (OLD_MODULE, NEW_MODULE), (OLD_BASE, NEW_BASE), (OLD_END, NEW_END),
        (declared, declared + "".join(f"    output wire [{w-1}:0] {name},\n" for name, w, _ in PORTS)),
        (wired, wired + "".join(f"    assign {name} = {path};\n" for name, _, path in PORTS)),
    )
    text = before.decode("utf-8")
    for old, new in edits:
        if text.count(old) != 1 or new in text:
            raise ValueError("unbound P141 passive board edit")
        text = text.replace(old, new, 1)
    inverse = text
    for old, new in reversed(edits):
        if inverse.count(new) != 1:
            raise ValueError("ambiguous P141 passive board inverse")
        inverse = inverse.replace(new, old, 1)
    if inverse.encode("utf-8") != before or "INJECT_OVERLAP" in text:
        raise ValueError("expected strictly passive reversible board and fixed good windows")
    return text.encode("utf-8")


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        if args.out.name != TOP + ".sv":
            raise ValueError("wrong P141 passive board output name")
        expected = derived(args.source)
        if args.check:
            if args.out.is_symlink() or args.out.read_bytes() != expected:
                raise ValueError("changed projected P141 board")
        else:
            with args.out.open("xb") as stream:
                stream.write(expected)
        print(f"{sha256(expected).hexdigest()}  {args.out.name}")
    except (OSError, ValueError) as error:
        parser.exit(1, f"clean SRAM empty-way board: {error}\n")


if __name__ == "__main__":
    main()
