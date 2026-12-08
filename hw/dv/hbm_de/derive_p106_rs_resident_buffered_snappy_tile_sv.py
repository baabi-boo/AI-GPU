#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Add passive logical/physical snapshot observers to the exact P105 board."""
from hashlib import sha256
from pathlib import Path
import argparse
import json
import sys
parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
parser.add_argument("source",type=Path)
parser.add_argument("output",type=Path)
parser.add_argument("--check",action="store_true")
args=parser.parse_args()
raw=args.source.read_bytes()
if sha256(raw).hexdigest()!="faa65c2208f431c236c93de7b09b0b64212e2cbcd122def304d9709189e8b64b":
    raise ValueError("exact P105 board changed")
a=raw.decode()
old="dxa_v2_rv64_guarded_role_pair_rs_resident_snappy_tile"
new="dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile"
ports="    output wire scope_reserve_fire, route_joint_fire, scope_clear_fire,\n"
pins="        .scope_reserve_fire, .route_joint_fire, .scope_clear_fire,\n"
patches=(
 ("module tb_"+old+"_top import","module tb_"+new+"_top import"),
 ("VX_"+old+" #(","VX_"+new+" #("),
 (".INSTANCE_ID(\"native-p105-rs-resident-stock\")",".INSTANCE_ID(\"native-p106-rs-resident-buffered-stock\")"),
 (ports,ports+"""    output wire payload_corrected_pulse,
    output wire snapshot_scope_active, snapshot_idle, snapshot_media_error, snapshot_protocol_fault,
    output wire [1:0] snapshot_valid_mask,
    output wire snapshot_demand_fire, snapshot_hit_fire, snapshot_miss_fire,
    output wire snapshot_guard_pay_fire, snapshot_fill_fire,
"""),
 ("|| diag_dispatch_protocol_fault || diag_payload_hbm_corrected_pulse;",
  "|| diag_dispatch_protocol_fault;\n    assign payload_corrected_pulse = diag_payload_hbm_corrected_pulse;"),
 (pins,pins+"""        .snapshot_scope_active, .snapshot_idle, .snapshot_media_error, .snapshot_protocol_fault,
        .snapshot_valid_mask, .snapshot_demand_fire, .snapshot_hit_fire, .snapshot_miss_fire,
        .snapshot_guard_pay_fire, .snapshot_fill_fire,
"""),
)
def apply(a,rev=False):
    for old,new in reversed(patches) if rev else patches:
        key,value=(new,old) if rev else (old,new)
        if a.count(key)!=1: raise ValueError(f"nonunique board context for {key[:64]!r}")
        a=a.replace(key,value,1)
    return a
s=apply(a)
if apply(s,True).encode()!=raw:
    raise ValueError("exact P105 board inverse failed")
target=args.output/("tb_"+new+"_top.sv")
if args.check:
    if target.read_bytes()!=s.encode(): raise ValueError("regenerated board bytes differ")
else:
    args.output.mkdir(parents=True,exist_ok=False)
    with target.open("xb") as f:f.write(s.encode())
print(json.dumps({"source_sha256":sha256(raw).hexdigest(),"projected_sha256":sha256(s.encode()).hexdigest(),
                  "inverse_verified":True,"artifact":target.name,"edit_count":len(patches)},
                 sort_keys=True,separators=(",",":")))
