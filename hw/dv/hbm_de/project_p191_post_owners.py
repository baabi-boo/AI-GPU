#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reuse the exact split writer and POST FSM for bounded third-page work."""
import argparse
from hashlib import sha256
from pathlib import Path

POST_SHA = "bb2a542e98bfdf06a0b5ade52ab1d52bc9e6652525a73a900fd9c2925d4f954c"
WRITER_SHA = "df45af1c96926665c3bc69d9841cfc4d0dd2e65b9aaeadcc9035df46178f62c3"

def one(s, a, b):
    if s.count(a) != 1:
        raise ValueError(f"unbound POST role {a!r}")
    z = s.replace(a,b,1)
    if z.count(b) != 1 or z.replace(b,a,1) != s:
        raise ValueError("non-reversible POST replacement")
    return z

def owner(s):
    s = one(s, "module VX_dxa_v2_b2_warm_post_owner (\n",
               """module VX_dxa_v2_b2_warm_post_owner #(
    parameter logic [63:0] OLD_TAIL = 64'd128,
    parameter logic [63:0] WARM_TAIL = 64'd256,
    parameter logic [2:0] POST_LO = 3'd6
) (
""")
    return one(s, """    localparam logic [63:0] OLD_TAIL = 64'd128, WARM_TAIL = 64'd256;
    localparam logic [2:0] POST_LO = 3'd6, POST_HI = 3'd5;
""", """    // Only the two explicitly mounted warm episodes share this controller.
    localparam bit POST_GEOMETRY =
        ((OLD_TAIL === 64'd128) && (WARM_TAIL === 64'd256) && (POST_LO === 3'd6)) ||
        ((OLD_TAIL === 64'd256) && (WARM_TAIL === 64'd384) && (POST_LO === 3'd7));
    if (!POST_GEOMETRY) begin : g_bad_episode
        initial $fatal(1, "unsupported protected POST geometry");
    end
    localparam logic [2:0] POST_HI = 3'd5;
""")

def writer(s):
    anchor = "            3'd6: return {1'b1, 16'h0120, 32'd256};        // Fixed warm-page tail LO\n"
    return one(s, anchor, anchor + "            3'd7: return {1'b1, 16'h0120, 32'd384};        // Fixed third-page tail LO\n")

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("owner","writer","out"):
        p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args()
    for f,h,action in ((a.owner,POST_SHA,owner),(a.writer,WRITER_SHA,writer)):
        raw=f.read_bytes()
        if sha256(raw).hexdigest()!=h:
            raise ValueError(f"changed exact previous role {f.name}")
        text=action(raw.decode())
        with (a.out/f.name).open("x") as out:
            out.write(text)

if __name__=="__main__":
    main()
