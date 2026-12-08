#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the P108 writer ownership pins into the prior passive board."""
from hashlib import sha256
from pathlib import Path
import argparse,json,sys

P107="hbm3e_axi_banked_guarded_rs_span_mixed_top"
P108="hbm3e_axi_banked_guarded_rs_span_mixed_write_pair_top"
EXPECTED="126101837461e02456fd487e9f7e82142f50d5ec9678bfc51bb6adbc7cff1c01"
parser=argparse.ArgumentParser(allow_abbrev=False)
parser.add_argument("source",type=Path)
parser.add_argument("output",type=Path)
parser.add_argument("--check",action="store_true")
args=parser.parse_args()
raw=args.source.read_bytes()
if sha256(raw).hexdigest()!=EXPECTED:raise ValueError("the exact P107 mounted board changed")
orig=raw.decode()
edits=[("module tb_"+P107+" (","module tb_"+P108+" ("),
       ("    VX_"+P107+" #(","    VX_"+P108+" #("),
       ("    output wire write_owned, write_profile, dispatch_protocol_fault,\n",
        "    output wire [1:0] write_owned,\n    output wire w_head_valid, w_head_profile, dispatch_protocol_fault,\n"),
       (".write_owned, .write_profile, .read_owned,", ".write_owned, .w_head_valid, .w_head_profile, .read_owned,")]
t=orig
for x,y in edits:
    if t.count(x)!=1:raise ValueError("missing exact P107 projection anchor: "+x)
    t=t.replace(x,y,1)
inverse=t
for x,y in reversed(edits):
    if inverse.count(y)!=1:raise ValueError("P108 projection changed more than the scoped observations")
    inverse=inverse.replace(y,x,1)
if inverse!=orig:raise ValueError("P107 inverse exact check failed")
if args.check:
    if args.output.read_bytes()!=t.encode():raise ValueError("actual board differs")
else:
    with args.output.open("xb") as f:f.write(t.encode())
print(json.dumps({"old_board":EXPECTED,"board":sha256(t.encode()).hexdigest(),"inverse":True,"edits":len(edits)},sort_keys=True))
