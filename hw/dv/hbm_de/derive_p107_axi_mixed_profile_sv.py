#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Passive profile observations on the exact unchanged P94 board path."""
from hashlib import sha256
from pathlib import Path
import argparse,json,sys
parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
parser.add_argument("source",type=Path)
parser.add_argument("output",type=Path)
parser.add_argument("--check",action="store_true")
args=parser.parse_args()
if not __debug__:
    raise RuntimeError("exact board projection requires assertions")
b=args.source.read_bytes()
if sha256(b).hexdigest()!="ba4caa5c7a848668918e89ecbe892c63912de18dad9f3db92eea5145840bb113":
    raise ValueError("exact P94 board changed")
raw=b.decode(); s=raw; edits=[]
def edit(a,b):
    global s
    if s.count(a)!=1 or not b:raise ValueError(f"nonunique exact direction: {a[:60]!r}")
    edits.append((a,b));s=s.replace(a,b,1)
def section(a,b):
    assert s.count(a)==s.count(b)==1 and s.index(a)<s.index(b)
    return s[s.index(a):s.index(b)]
oldstem="hbm3e_axi_banked_guarded_rs_span_u64_top"
newstem="hbm3e_axi_banked_guarded_rs_span_mixed_top"
edit("module tb_"+oldstem+" (","module tb_"+newstem+" (")
edit("VX_"+oldstem+" #(","VX_"+newstem+" #(")
signals=("awvalid","awready","wvalid","wready","bvalid","bready",
         "arvalid","arready","rvalid","rready")
packed=[("bid","[7:0]"),("rid","[7:0]"),("bresp","[1:0]"),("rresp","[1:0]"),("rlast","")]
status="    output wire write_owned, write_profile, dispatch_protocol_fault,\n    output wire [2:0] read_owned,\n"
decls=status
for signal in signals:
    decls+=f"    output wire [1:0] profile_{signal},\n"
for signal in ("aw","w","b","ar","r"):
    decls+=f"    output wire [1:0] profile_{signal}_fire,\n"
for signal,width in packed:
    decls+=f"    output wire [1:0]{width} profile_{signal},\n"
decls+="    output wire [511:0] profile_rdata[2],\n"
decls+="    output wire [47:0] observed_awaddr, observed_araddr,\n    output wire [7:0] observed_awid, observed_arid,\n"
scalar_begin=s.index("    input  wire                     s64_awvalid,")
scalar_end=s.index("    output wire [1:0]               s64_rresp,",scalar_begin)
scalar_end=s.index("\n",scalar_end)+1
old_scalar=s[scalar_begin:scalar_end]
assert len([line for line in old_scalar.splitlines() if line.strip()])==31
assert all(" s64_" in line for line in old_scalar.splitlines() if line.strip())
edit(old_scalar,decls)
old_pins=section("        .s64_awvalid, .s64_awready, .s64_awaddr, .s64_awid,"," .scalar_protocol_fault,")
edit(old_pins+" ","        .write_owned, .write_profile, .read_owned, .dispatch_protocol_fault, ")
start="    assign bridge_req_valid ="
after=s.index(start)
first=s[:after]; body=s[after:]
assert "u_dut.u_split." not in body and "u_dut." in body
observed=""
for signal in signals:
    observed+=f"    assign profile_{signal} = u_dut.m_{signal};\n"
for signal,width in packed:
    observed+=f"    assign profile_{signal} = u_dut.m_{signal};\n"
for signal in ("aw","w","b","ar","r"):
    observed+=f"    assign profile_{signal}_fire = profile_{signal}valid & profile_{signal}ready;\n"
for i in range(2):
    observed+=f"    assign profile_rdata[{i}] = u_dut.m_rdata[{i}];\n"
for signal in ("awaddr","araddr","awid","arid"):
    observed+=f"    assign observed_{signal} = u_dut.m_{signal};\n"
edit(body,observed+"\n"+body.replace("u_dut.","u_dut.u_split."))
restored=s
for a,b in reversed(edits):
    assert restored.count(b)==1
    restored=restored.replace(b,a,1)
assert restored==raw
destination=args.output/("tb_"+newstem+".sv")
if args.check:
    if destination.read_bytes()!=s.encode(): raise ValueError("projected board failed byte check")
else:
    args.output.mkdir(parents=True,exist_ok=False)
    with destination.open("xb") as f:f.write(s.encode())
print(json.dumps({"source_sha256":sha256(raw.encode()).hexdigest(),"output_sha256":sha256(s.encode()).hexdigest(),
                  "inverse_verified":True,"edit_count":len(edits)},sort_keys=True))
