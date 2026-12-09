#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verification-only valid-codeword discrepancy on one actual row-4 read."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="c9258611d58374d72e0e37102601379254dd60c3fee3550c5dae5b03b5f6728f"
ORIGINAL="    assign dec_a_codeword_in   = rd_a_bypass_q ? rd_a_bypass_cw_q : ram_a_rd_codeword;"
CONTROL="""    logic p160_selected_read_q;
    always_ff @(posedge clk) begin
        if (reset) p160_selected_read_q <= 1'b0;
        else p160_selected_read_q <= (BANK_ID == 2) && ram_a_rd_en
            && (ram_a_rd_addr == TMEM_BANK_ADDR_W'(32));
    end
    // Corrupt only the original selected read decoder operand, and encode
    // it as another valid protected word. Never change SRAM or force flags.
    assign dec_a_codeword_in = rd_a_bypass_q ? rd_a_bypass_cw_q
        : ((p160_selected_read_q && rd_a_valid_q)
            ? tmem_ecc_encode(ram_a_rd_codeword[63:0] ^ 64'd1) : ram_a_rd_codeword);"""

def project(raw):
    need=(sha256(raw).hexdigest()==PIN and raw.count(ORIGINAL.encode())==1 and CONTROL.encode() not in raw)
    if not need: raise ValueError("not exact stock bank source")
    out=raw.replace(ORIGINAL.encode(),CONTROL.encode(),1)
    if out.count(CONTROL.encode())!=1 or out.replace(CONTROL.encode(),ORIGINAL.encode(),1)!=raw:
        raise ValueError("verification-only difference did not invert exactly")
    return out

if __name__=="__main__":
    t=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    t.add_argument("--source",type=Path,required=True)
    t.add_argument("--out",type=Path,required=True)
    a=t.parse_args()
    got=project(a.source.read_bytes())
    a.out.parent.mkdir(exist_ok=True)
    with a.out.open("xb") as f: f.write(got)
    print(sha256(got).hexdigest())
