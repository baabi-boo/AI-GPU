#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Observe real mixed public/profile handshakes over the unchanged stock board."""
from hashlib import sha256
from pathlib import Path
import argparse,json,re
OLD="dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile"
NEW="dxa_v2_rv64_guarded_role_pair_rs_resident_mixed_buffered_snappy_tile"
PIN="c26b3f5421f0a5df386f2aef916becd0a1c40ee03ee07539a7174fffa026ee8d"
a=argparse.ArgumentParser(allow_abbrev=False)
a.add_argument("source",type=Path);a.add_argument("output",type=Path);a.add_argument("--check",action="store_true")
v=a.parse_args();b=v.source.read_bytes()
if sha256(b).hexdigest()!=PIN:raise ValueError("expected exact original stock passive board")
raw=b.decode();s=raw;edits=[]
def edit(old,new):
    global s
    if not (old and new) or s.count(old)!=1:raise ValueError("missing old or nonunique: "+old[:80])
    edits.append((old,new));s=s.replace(old,new,1)
def band(a,z):
    if not (s.count(a)==s.count(z)==1 and s.index(a)<s.index(z)):raise ValueError(a)
    return s[s.index(a):s.index(z)]
edit("module tb_"+OLD+"_top ","module tb_"+NEW+"_top ")
edit("\nVX_"+OLD+" #(\n","\nVX_"+NEW+" #(\n")
scalar=band("    input  wire                     s64_awvalid,","    input wire [1:0] fill_arm_valid,")
assert len([l for l in scalar.splitlines() if l.strip()])==31
profiles=("awvalid","awready","wvalid","wready","bvalid","bready","arvalid","arready","rvalid","rready")
decl=("    output wire host_write_owned, host_write_profile, host_dispatch_protocol_fault,\n"
      "    output wire [2:0] host_read_owned,\n"
      + "".join(f"    output wire [1:0] host_{name},\n" for name in profiles)
      + "    output wire [1:0][7:0] host_bid, host_rid,\n"
      + "    output wire [1:0][1:0] host_bresp, host_rresp,\n"
      + "    output wire [1:0] host_rlast,\n\n")
edit(scalar,decl)
m0=re.search(r"(?m)^        \.s64_awvalid,\n",s)
m1=re.search(r"(?m)^        \.s64_rresp,\n",s)
assert m0 and m1 and m0.start()<m1.end()
c=s[m0.start():m1.end()]
assert len(c.splitlines())==31 and all(l.strip().startswith(".s64_") for l in c.splitlines())
edit(c,"        .write_owned(host_write_owned),\n        .write_profile(host_write_profile),\n"
       "        .read_owned(host_read_owned),\n        .host_dispatch_protocol_fault,\n")
# The added outer hierarchy does not alter any existing passive stock tap.
assert "u_dut.u_split." not in s and s.count("u_dut.")>=100
base=s;s=s.replace("u_dut.","u_dut.u_split.");edits.append((base,s))
# All new wires are observations, never forces or DUT feedback.
anchor="    assign boot_write = u_dut.u_split.u_tile.kmu_dcr_write;"
more="".join(f"    assign host_{k} = u_dut.m_{k};\n" for k in (*profiles,"bid","rid","bresp","rresp","rlast"))
edit(anchor,more+"\n"+anchor)
rev=s
for old,new in reversed(edits):
    if rev.count(new)!=1:raise ValueError("projection cannot be inverted")
    rev=rev.replace(new,old,1)
assert rev==raw and not re.search(r"\bs64_\w+",s)
if v.check:
    if v.output.read_bytes()!=s.encode():raise ValueError("nonexact passive stock board")
else:
    with v.output.open("xb") as out:out.write(s.encode())
print(json.dumps({"old":PIN,"board":sha256(s.encode()).hexdigest(),"inverse":True,
                  "profile_observers":len(profiles)+5},sort_keys=True))
