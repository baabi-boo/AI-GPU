#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Observe real pair/collector edges on the optional P128 board only."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from derive_p128_stock_receipt_detachment_top import OLD, NEW, PORTS, decl, exact

PIN = "8d40522ecfd16cdd3bd0328b921d14e8dcaf8ba5d31aa125a0653b899510cc64"
OLD_BOARD = "tb_" + OLD.removeprefix("VX_") + "_top"
NEW_BOARD = "tb_" + NEW.removeprefix("VX_") + "_top"
TAPS = {
    "actual_prior_book": ("","u_dut.u_receipt_detach.prior_book"),
    "actual_inner_rsp_fire": ("","u_dut.u_tile.pair_rsp_valid && u_dut.u_tile.pair_rsp_ready"),
    "actual_raw_capture": ("","u_dut.u_tile.u_pair.raw_fire"),
    "actual_member_capture": ("[1:0]","u_dut.u_tile.u_pair.member_fire"),
    "actual_member_settled": ("[1:0]","settled_p"),
}

def project(raw):
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("not exact P127 optional board")
    anchor = "    assign p127_actual_prior_book = u_dut.u_route_custody.prior_book;\n"
    old_pin = "    input wire p127_cmd_valid,\n"
    link = "        .p127_cmd_valid,\n"
    edits = [
        ("module "+OLD_BOARD+" import","module "+NEW_BOARD+" import"),
        (OLD+" #(\n",NEW+" #(\n"),
        (old_pin, "".join(decl(d,w,n)+",\n" for d,w,n in PORTS) +
                   "".join(decl("output",w,n)+",\n" for n,(w,_) in TAPS.items())+old_pin),
        (link, "".join(f"        .p128_{n},\n" for _,_,n in PORTS)+link),
        (anchor, anchor+"".join(f"    assign p128_{n} = {expr};\n" for n,(_,expr) in TAPS.items())),
        ("    `UNUSED_VAR (settled_p)\n",""),
    ]
    # Removing the now-used signal's artificial sink is inverse-safe by
    # using its existing adjacent comment-free anchor, not empty matching.
    i=len(edits)-1
    unused=edits[i][0]
    s=raw.decode("utf-8")
    if s.count(unused)!=1:
        raise ValueError("nonunique old settled sink")
    begin=s.index(unused)
    next_line=s[begin+len(unused):].splitlines(keepends=True)[0]
    if s.count(next_line)!=1:
        raise ValueError("nonunique adjacent old settled observation")
    edits[i]=(unused+next_line,next_line)
    out=s
    for before,after in edits:
        out=exact(out,before,after)
    back=out
    for before,after in reversed(edits):
        back=exact(back,after,before)
    if back!=s:
        raise ValueError("could not restore exact ancestor")
    return out.encode("utf-8"),len(edits)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument("source",type=Path);p.add_argument("output",type=Path)
    a=p.parse_args()
    if a.source.name!=OLD_BOARD+".sv" or a.output.name!=NEW_BOARD+".sv":
        raise ValueError("incorrect fixed board role")
    raw,n=project(a.source.read_bytes())
    with a.output.open("xb") as f:f.write(raw)
    print(json.dumps({"input":PIN,"output":sha256(raw).hexdigest(),"edits":n,
                      "ports":len(PORTS),"passive_taps":len(TAPS),"inverse":True}))
if __name__=="__main__":
    main()
