#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Extend the exact passive paired-fill board by one real READ-audit route."""
from hashlib import sha256
from pathlib import Path
import argparse,json,re
if not __debug__:raise RuntimeError("exact inverse required")
OLD="hbm3e_axi_banked_guarded_rs_span_u64_fill_pair_top"
NEW="hbm3e_axi_banked_guarded_rs_span_u64_audited_fill_pair_top"
B="b30bc4b41616b0f471ceaeeab190045b4efe3de22a451a4d2cd90532638268ea"
A="a23b567e3d9933a0e4bc7f3a4dfc7488bf648a2c5ed951decbb1163d0e6c0c92"
PORT=re.compile(r"\s*(input|output)\s+(?:wire|logic)\s*((?:\[[^\]\n]+\]\s*)*)(\w+)\s*((?:\[[^\]\n]+\]\s*)*),?")
def project(old,leaf):
    s=old;edits=[]
    def put(a,b):
        nonlocal s
        if not a or not b or s.count(a)!=1:raise ValueError(a)
        edits.append((a,b));s=s.replace(a,b,1)
    h=leaf[leaf.index(") (\n")+4:leaf.index("\n);")]
    new={}
    for line in h.splitlines():
        if not line.strip():continue
        m=PORT.fullmatch(line)
        if not m:raise ValueError(line)
        direction,width,n,arr=m.groups()
        if n.startswith(("audit_cmd_","audit_rsp_")) or n in {
                "qualified_source","qualified_epoch","audit_slot_parked","audit_slot_transport_fault",
                "audit_active","audit_guard_owed","audit_common_fault"}:
            assert n not in new and not arr
            new[n]=(direction,width.strip())
    assert len(new)==22
    put("module tb_"+OLD+" (","module tb_"+NEW+" (")
    put("VX_"+OLD+" #(.GUARD_DEPTH(4)) u_dut (","VX_"+NEW+" #(.GUARD_DEPTH(4)) u_dut (")
    anchor="    input  wire [1:0] fill_bind_valid,"
    d="".join(f"    {di} wire "+(wi+" " if wi else "")+k+",\n" for k,(di,wi) in new.items())
    put(anchor,d+anchor)
    h2="        .fill_bind_valid, .fill_bind_ready, .fill_bind_epoch, .loan_valid,"
    put(h2,"".join("        ."+k+",\n" for k in new)+h2)
    p="    output wire [7:0]           router_protocol_fault,"
    put(p,"    output wire [8:0]           router_protocol_fault,")
    decls=(
      ("    output wire [3:0] bridge_req_valid, bridge_req_fire, bridge_rsp_valid, bridge_rsp_fire,","[3:0]","[4:0]"),
      ("    output wire [3:0] bridge_rsp_error, bridge_rsp_corrected,","[3:0]","[4:0]"),
      ("    output wire [1:0] bridge_req_op [4], bridge_rsp_op [4],","[4]","[5]"),
      ("    output wire [25:0] bridge_req_beat [4],","[4]","[5]"),
      ("    output wire [7:0] bridge_req_tag [4], bridge_rsp_tag [4],","[4]","[5]"),
      ("    output wire [511:0] bridge_req_data [4], bridge_rsp_data [4],","[4]","[5]"),
      ("    output wire [63:0] bridge_req_strobe [4],","[4]","[5]"),
      ("    output wire [7:0] lane_guard_valid [4], lane_guard_ready [4], lane_guard_fire [4],","[7:0]","[8:0]"),
      ("    output wire [1:0] lane_guard_op [4][8],","[8]","[9]"),
      ("    output wire [23:0] lane_guard_beat [4][8],","[8]","[9]"),
      ("    output wire [7:0] lane_guard_tag [4][8],","[8]","[9]"),
    )
    for a,x,y in decls:put(a,a.replace(x,y))
    put("for (genvar c = 0; c < 8; ++c) begin : g_guard","for (genvar c = 0; c < 9; ++c) begin : g_guard")
    old_index,=re.findall(r"(?m)^\s*localparam integer SCRUB_CLIENT = 4 \+ l;",s)
    put(old_index,old_index.replace("= 4 + l;","= 5 + l;"))
    loop,=re.findall(r"(?m)^\s*for \(genvar c = 0; c < 4; \+\+c\) begin : g_bridge",s)
    put(loop,loop.replace("c < 4","c < 5"))
    inverse=s
    for a,b in reversed(edits):
        assert inverse.count(b)==1;inverse=inverse.replace(b,a,1)
    assert inverse==old
    return s,{"old_board_sha256":B,"audit_leaf_sha256":A,
              "projected_board_sha256":sha256(s.encode()).hexdigest(),"inverse":True,
              "edits":len(edits),"new_audit_pins":len(new)}
if __name__=="__main__":
    a=argparse.ArgumentParser(allow_abbrev=False)
    a.add_argument("old",type=Path);a.add_argument("leaf",type=Path);a.add_argument("output",type=Path)
    a.add_argument("--check",action="store_true");x=a.parse_args()
    b=x.old.read_bytes();l=x.leaf.read_bytes()
    if (sha256(b).hexdigest(),sha256(l).hexdigest())!=(B,A):raise ValueError("frozen board or auditor changed")
    text,m=project(b.decode(),l.decode())
    if x.check:
        if x.output.read_bytes()!=text.encode():raise ValueError("board output drifted")
    else:
        with x.output.open("xb") as f:f.write(text.encode())
    print(json.dumps(m,sort_keys=True))
