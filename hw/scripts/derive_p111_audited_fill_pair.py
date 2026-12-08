#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Insert an independent accepted-data audit into the anchored paired fill path."""
from hashlib import sha256
from pathlib import Path
import argparse,json,re
if not __debug__:raise RuntimeError("exact inverse checks are required")
OLD="VX_hbm3e_axi_banked_guarded_rs_span_u64_fill_pair_top"
TOP="VX_hbm3e_axi_banked_guarded_rs_span_u64_audited_fill_pair_top"
LEAF="VX_dxa_v2_guarded_resident_upload_verify"
PRE="81944bdecaca2aeeaad3c461fa7acc82011a308795c13f6be6907e5f73b6c24d"
AUD="a23b567e3d9933a0e4bc7f3a4dfc7488bf648a2c5ed951decbb1163d0e6c0c92"
PORT=re.compile(r"\s*(input|output)\s+(?:wire|logic)\s+((?:\[[^\]\n]+\]\s*)*)\s*(\w+)\s*((?:\[[^\]\n]+\]\s*)*),?")
def declarations(src):
    a=src.index(") (\n")+4;b=src.index("\n);",a)
    found={}
    for line in src[a:b].splitlines():
        if not line.strip() or line.lstrip().startswith("//"):continue
        m=PORT.fullmatch(line)
        if not m:raise ValueError("unknown declaration: "+line)
        d,w,k,arr=m.groups()
        assert k not in found
        found[k]=(d,w.strip(),arr.strip())
    return found
def project(old,leaf):
    s=old;edits=[]
    def put(a,b):
        nonlocal s
        if not a or not b or s.count(a)!=1:raise ValueError("P104 missing unique anchor: "+a[:110])
        edits.append((a,b));s=s.replace(a,b,1)
    m=declarations(old);q=declarations(leaf)
    outputs={"qualified_source","qualified_epoch","audit_slot_parked","audit_slot_transport_fault",
             "audit_active","audit_guard_owed","audit_common_fault"}
    new={k for k in q if k.startswith(("audit_cmd_","audit_rsp_"))}|outputs
    assert not set(m)&new
    hub={n for n in q if n.startswith("guard_")}
    assert len(hub)==14
    def declare(k,d,w,arr):
        assert not arr
        return "    "+d+" wire "+(w+" " if w else "")+k+",\n"
    def prod_field(k):
        d,w,a=q[k];return declare(k,d,w,a)
    added="".join(prod_field(k) for k in q if k in new)
    put("module "+OLD,"module "+TOP)
    put("    localparam integer FOREGROUND_CLIENTS = 4,","    localparam integer FOREGROUND_CLIENTS = 5,")
    put("    input  wire [1:0] fill_bind_valid,",
        "\n    // Dedicated, still-exclusive private READ audit. The old fill observer is unchanged.\n"
        +added+"\n    input  wire [1:0] fill_bind_valid,")
    oldclient="    localparam integer WRITE_CLIENT = 0, FIRST_READ_CLIENT = 1;"
    anchor={"fill_arm_fire":"fill_arm_valid & fill_arm_ready",
            "fill_checked_release_fire":"fill_release_fire",
            "common_transport_fault":"common_transport_fault || router_protocol_fault[AUDIT_CLIENT]",
            "c0_write_fire":"req_valid[WRITE_CLIENT] && req_ready[WRITE_CLIENT]",
            "c0_write_op":"req_op[WRITE_CLIENT]","c0_write_beat":"req_beat[WRITE_CLIENT]",
            "c0_write_data":"req_data[WRITE_CLIENT]","c0_write_strobe":"req_strobe[WRITE_CLIENT]"}
    wires={"guard_req_valid":"req_valid","guard_req_ready":"req_ready","guard_req_op":"req_op",
           "guard_req_beat":"req_beat","guard_req_tag":"req_tag","guard_req_data":"req_data","guard_req_strobe":"req_strobe",
           "guard_rsp_valid":"rsp_valid","guard_rsp_ready":"rsp_ready","guard_rsp_op":"rsp_op",
           "guard_rsp_tag":"rsp_tag","guard_rsp_data":"rsp_data","guard_rsp_corrected":"rsp_corrected","guard_rsp_error":"rsp_error"}
    assert set(wires)==hub
    connect=[]
    for k in q:
        if k in anchor:connect.append(f"        .{k}({anchor[k]})")
        elif k in wires:connect.append(f"        .{k}({wires[k]}[AUDIT_CLIENT])")
        else:
            assert k in m or k in new or k=="source_transport_fault"
            connect.append("        ."+k)
    params="        .GUARD_TAG_WIDTH(GUARD_TAG_BITS), .SOURCE_BASE(SOURCE_BASE)"
    access="""
    localparam integer AUDIT_CLIENT = 4;
    wire [1:0] verified_bind_epoch, raw_fill_bind_ready;
    // Qualification is an immutable retained proof until the actual old
    // checked release. A later diagnostic cannot withdraw a forwarded bind.
    for (genvar u = 0; u < 2; ++u) begin : g_verified_bind
        assign verified_bind_epoch[u] = qualified_source[u] && qualified_epoch[u] == fill_bind_epoch[u];
        assign fill_bind_ready[u] = verified_bind_epoch[u] && raw_fill_bind_ready[u];
    end
"""
    put(oldclient,oldclient+access)
    hold=".bind_valid(fill_bind_valid), .bind_ready(fill_bind_ready), .bind_epoch(fill_bind_epoch),"
    put(hold,".bind_valid(fill_bind_valid & verified_bind_epoch), .bind_ready(raw_fill_bind_ready), .bind_epoch(fill_bind_epoch),")
    orig="    assign rsp_op[WRITE_CLIENT] = {1'b0, fg_rsp_write[WRITE_CLIENT]};"
    put(orig,orig+"\n    assign rsp_op[AUDIT_CLIENT] = {1'b0, fg_rsp_write[AUDIT_CLIENT]};")
    c="        .fg_req_valid(req_valid), .fg_req_ready(req_ready), .fg_req_write({req_op[SCALAR_CLIENT] == 2'd1, 3'b001}),"
    put(c,"        .fg_req_valid(req_valid), .fg_req_ready(req_ready),\n"
          "        .fg_req_write({req_op[AUDIT_CLIENT] == 2'd1, req_op[SCALAR_CLIENT] == 2'd1, 3'b001}),")
    place="    // Compare the complete offered span"
    if place not in s:
        place="    "+MC_MARKER
    instance=("\n    "+LEAF+" #(\n"+params+"\n    ) u_audit (\n"
           +",\n".join(connect)+"\n    );\n\n")
    put(place,instance+place)
    rev=s
    for a,b in reversed(edits):
        assert rev.count(b)==1;rev=rev.replace(b,a,1)
    assert rev==old
    assert set(declarations(s))==set(m)|new
    return s,{"p104_source_sha256":PRE,"audit_leaf_sha256":AUD,
            "board_product_sha256":sha256(s.encode()).hexdigest(),"inverse_verified":True,
            "scoped_edits":len(edits),"new_ports":len(new),"new_audit_connections":len(connect)}
MC_MARKER="VX_hbm3e_banked_guarded_rs_span_service #("
if __name__=="__main__":
    a=argparse.ArgumentParser(allow_abbrev=False)
    a.add_argument("--p104",type=Path,required=True);a.add_argument("--auditor",type=Path,required=True)
    a.add_argument("--emit",choices=("top","manifest"),required=True)
    v=a.parse_args();p=v.p104.read_bytes();q=v.auditor.read_bytes()
    if sha256(p).hexdigest()!=PRE or sha256(q).hexdigest()!=AUD:
        raise ValueError("exact old fill top or audit leaf changed")
    s,j=project(p.decode(),q.decode())
    if v.emit=="top":print(s,end="")
    else:print(json.dumps(j,sort_keys=True))
