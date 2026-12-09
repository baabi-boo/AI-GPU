#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Add passive decoder observations to the mounted P141 board."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

BASE = "tb_p2_clean_paired_sram_empty_way_top"
TOP = "tb_p2_clean_paired_sram_demand_repair_top"
PIN = "14bc8cd1bcfa04e3a23173f606981b54fb7d612cdf36fddb4d78c01061e9fcb2"
ROOT = "u_dut.u_coherent_slices.u_storage.g_slice[n].u_lane.u_endpoint.u_residency"


def project(source):
    original = source.read_bytes()
    if source.name != BASE + ".sv" or sha256(original).hexdigest() != PIN:
        raise ValueError("wrong frozen P141 passive board")
    port = "    output wire [575:0] h0_empty_way_codeword,\n"
    tail = "endmodule\n"
    edits = (
        ("module " + BASE + " (\n", "module " + TOP + " (\n"),
        (port, port + """    output wire [1:0] data_decode_valid,
    output wire [7:0] data_decode_ce_mask [2],
    output wire [7:0] data_decode_ue_mask [2],
"""),
        (tail, f"""    for (genvar n = 0; n < 2; ++n) begin : data_decode_observed
        assign data_decode_valid[n] = {ROOT}.dec_valid;
        assign data_decode_ce_mask[n] = {ROOT}.u_ecc_dec.ce_vec_out;
        assign data_decode_ue_mask[n] = {ROOT}.u_ecc_dec.ue_vec_out;
    end
""" + tail),
    )
    text = original.decode("utf-8")
    for a, b in edits:
        if text.count(a) != 1 or b in text:
            raise ValueError("missing unique decoder observer anchor")
        text = text.replace(a, b, 1)
    inverse = text
    for a, b in reversed(edits):
        if inverse.count(b) != 1:
            raise ValueError("ambiguous decoder observer inverse")
        inverse = inverse.replace(b, a, 1)
    if inverse.encode() != original:
        raise ValueError("passive projection inverse did not match")
    return text.encode()


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        if args.out.name != TOP + ".sv":
            raise ValueError("wrong passive board basename")
        body = project(args.source)
        if args.check:
            if args.out.is_symlink() or args.out.read_bytes() != body:
                raise ValueError("altered passive board")
        else:
            with args.out.open("xb") as stream:
                stream.write(body)
        print(sha256(body).hexdigest())
    except (OSError, ValueError) as error:
        parser.exit(1, f"demand repair board: {error}\n")


if __name__ == "__main__":
    main()
