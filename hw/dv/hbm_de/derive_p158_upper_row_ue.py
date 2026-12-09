#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive one verification-only upper-row decoder operand change."""
import argparse
from hashlib import sha256
from pathlib import Path

NAME="VX_tmem_sram_bank.sv"
INPUT="c9258611d58374d72e0e37102601379254dd60c3fee3550c5dae5b03b5f6728f"
ANCHOR=b"    assign dec_a_codeword_in   = rd_a_bypass_q ? rd_a_bypass_cw_q : ram_a_rd_codeword;\n"
EDIT=b"""    // P158 verification only: one original Port A RAM sample in bank 2.
    // Change exactly two distinct bits in the decoder input; no SRAM write.
    logic p158_upper_word_q;
    if (BANK_ID == 2) begin : g_p158_selected_bank
        always_ff @(posedge clk) begin
            if (reset) p158_upper_word_q <= 1'b0;
            else p158_upper_word_q <= ram_a_rd_en && (ram_a_rd_addr == TMEM_BANK_ADDR_W'(48));
        end
    end else begin : g_p158_other_banks
        assign p158_upper_word_q = 1'b0;
    end
    assign dec_a_codeword_in   = (rd_a_bypass_q ? rd_a_bypass_cw_q : ram_a_rd_codeword)
                              ^ ((p158_upper_word_q && rd_a_valid_q && !rd_a_bypass_q)
                                  ? 72'd3 : 72'd0);
"""


def project(raw):
    if sha256(raw).hexdigest()!=INPUT or raw.count(ANCHOR)!=1 or EDIT in raw:
        raise ValueError("unexpected exact stock bank or decoder anchor")
    variant=raw.replace(ANCHOR,EDIT,1)
    if variant.count(EDIT)!=1 or variant.replace(EDIT,ANCHOR,1)!=raw:
        raise ValueError("read-sample control lost byte-exact inverse")
    return variant


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out-dir",type=Path,required=True)
    a=p.parse_args()
    raw=project(a.source.read_bytes())
    a.out_dir.mkdir(exist_ok=False)
    f=a.out_dir/NAME
    with f.open("xb") as stream:
        stream.write(raw)
    print(sha256(raw).hexdigest(),f.name)


if __name__=="__main__":
    main()
