#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exact passive P105 board derived from the reviewed P103 fixture."""
import argparse
import json
from hashlib import sha256
from pathlib import Path
import re

# Exact source/inverse checks are part of the projector contract.
if not __debug__:
    raise RuntimeError("source-bound projection requires Python assertions enabled")

OLD="dxa_v2_rv64_guarded_role_pair_rs_host_burst_snappy_tile"
NEW="dxa_v2_rv64_guarded_role_pair_rs_resident_snappy_tile"
def derive(raw):
    old,new=OLD,NEW
    assert sha256(raw).hexdigest()=="26e66f1f4203bf301ddf709d245a52c66fd7bcbb085175a532af9a4836e24942"
    s=raw.decode(); ed=[]
    def edit(a,b):
        nonlocal s
        assert s.count(a)==1,a
        ed.append((a,b));s=s.replace(a,b,1)
    def sli(a,b):
        assert s.count(a)==s.count(b)==1
        return s[s.index(a):s.index(b)]
    edit("module tb_"+old+"_top import","module tb_"+new+"_top import")
    edit("VX_"+old+" #(","VX_"+new+" #(")
    edit("    .GUARD_DEPTH(4), .INSTANCE_ID(\"native-p96-rs-host-tile\"),",
         "    .GUARD_DEPTH(4), .INSTANCE_ID(\"native-p105-rs-resident-stock\"),")
    edit("    input wire [31:0]  submit_epoch,",
         "    input wire [31:0] submit_group_epoch, submit_source_epoch, submit_source_base,\n    input wire submit_slot,")
    for name,oldw,neww in (
        ("fill_arm_valid","","[1:0] "),("fill_arm_ready","","[1:0] "),
        ("fill_arm_epoch","[31:0] ","[1:0][31:0] "),("fill_arm_awid","[7:0] ","[1:0][7:0] "),
        ("fill_source_write_paid","","[1:0] "),("fill_source_write_paid_mask","[1:0] ","[1:0][1:0] "),
        ("fill_source_paid_prefix_bytes","[7:0] ","[1:0][7:0] "),("fill_source_b_paid","","[1:0] "),
        ("fill_source_prepared","","[1:0] "),("fill_status","[3:0] ","[1:0][3:0] "),
        ("fill_lease_active","","[1:0] "),("fill_lease_epoch","[31:0] ","[1:0][31:0] "),
        ("fill_release_fire","","[1:0] "),("fill_quarantined","","[1:0] "),("fill_protocol_fault","","[1:0] "),
        ("lease_permit_source_beat","[25:0] ","[1:0][25:0] "),("lease_permit_source_fill","","[1:0] "),
        ("bulk_filter_fill_capture","","[1:0] "),("bulk_filter_deny_capture","","[1:0] "),("bulk_filter_idle","","[1:0] "),
        ("scalar_filter_deny_capture","","[1:0] "),("scalar_filter_idle","","[1:0] "),
        ("exchange_filter_protocol_fault","[1:0] ","[1:0][1:0] "),
    ):
        k="input" if name in ("fill_arm_valid","fill_arm_epoch","fill_arm_awid") else "output"
        edit(f"    {k} wire {oldw}{name},",f"    {k} wire {neww}{name},")
    edit("    output wire span_pool_disjoint,",'''    output wire span_pool_disjoint,
    output wire bulk_aw_active,
    output wire [1:0] bulk_aw_window,
    output wire fill_pair_configuration_ok, fill_common_protocol_fault,
    output wire selector_configuration_ok, selector_protocol_fault,
    output wire scope_valid, scope_live, selected_slot,
    output wire [31:0] selected_source_epoch, selected_group_epoch,
    output wire [1:0][31:0] selected_seq,
    output wire [31:0] selected_source_base, selected_source_end, selected_metadata_base, selected_metadata_end,
    output wire scope_reserve_fire, route_joint_fire, scope_clear_fire,
    output wire [1:0] slot_aw_fire, slot_w_fire, slot_b_fire, slot_guard_req_fire, slot_guard_rsp_fire,
    output wire [1:0][1:0] exchange_filter_idle, exchange_fill_capture, exchange_deny_capture,
    output wire [25:0] exchange_stage_beat[2][2],
    output wire [7:0] exchange_stage_tag[2][2],
    output wire [63:0] exchange_stage_strobe[2][2],''')
    edit("    wire [31:0] source_base = 32'h3018;", "    wire [31:0] source_base = submit_source_base;")
    edit("        .fill_bind_epoch(submit_epoch),",'''        .fill_bind_epoch(submit_group_epoch),
        .bind_slot(submit_slot), .bind_source_epoch(submit_source_epoch),''')
    edit("    assign fill_bind_epoch = submit_epoch;","    assign fill_bind_epoch = submit_group_epoch;")
    edit("        .exchange_filter_protocol_fault,",'''        .exchange_filter_protocol_fault,
        .bulk_aw_active, .bulk_aw_window, .fill_pair_configuration_ok, .fill_common_protocol_fault,
        .selector_configuration_ok, .selector_protocol_fault,
        .scope_valid, .scope_live, .selected_slot, .selected_seq, .selected_source_epoch, .selected_group_epoch,
        .selected_source_base, .selected_source_end, .selected_metadata_base, .selected_metadata_end,
        .scope_reserve_fire, .route_joint_fire, .scope_clear_fire,
        .exchange_filter_idle, .exchange_fill_capture, .exchange_deny_capture,''')
    a=sli("    assign lease_aw_fire =", "    assign exchange_req_valid[0] =")
    b=a.replace("u_dut.u_fill.","u_dut.u_fill_pair.")
    for pre,row in (("bulk",0),("scalar",1)):
        for kind,field in (("fill_capture","fill_capture_fire"),("deny_capture","deny_capture_fire"),("idle","filter_idle")):
            name=f"{pre}_filter_{kind}"
            if name not in b: continue
            arr={"fill_capture":"exchange_fill_capture","deny_capture":"exchange_deny_capture","idle":"exchange_filter_idle"}[kind]
            b=b.replace(f"u_dut.u_{pre}_filter.{field}",f"{arr}[{row}]")
    b+='''    for (genvar s = 0; s < 2; ++s) begin : g_actual_slot_observer
        assign slot_aw_fire[s] = u_dut.u_fill_pair.g_slot[s].u_fill.aw_fire;
        assign slot_w_fire[s] = u_dut.u_fill_pair.g_slot[s].u_fill.w_fire;
        assign slot_b_fire[s] = u_dut.u_fill_pair.g_slot[s].u_fill.b_fire;
        assign slot_guard_req_fire[s] = u_dut.u_fill_pair.g_slot[s].u_fill.fill_req_fire;
        assign slot_guard_rsp_fire[s] = u_dut.u_fill_pair.g_slot[s].u_fill.fill_rsp_fire;
    end
'''
    for i,pre in enumerate(("bulk","scalar")):
        for j,stage in enumerate(("","_stage")):
            for field in ("beat","tag","strobe"):
                b+=f"    assign exchange_stage_{field}[{i}][{j}] = u_dut.{pre}{stage}_req_{field};\n"
    edit(a,b)
    # These inherited observers see the original client side, now of stage 0.
    for pre in ("bulk","scalar"):
        for m in list(re.finditer(fr"u_dut\.u_{pre}_filter\.client_[a-z_]+",s)):
            oldref=m.group();newref=oldref.replace(f"u_{pre}_filter.",f"u_{pre}_filter_0.")
            if s.count(oldref): edit(oldref,newref)
    r=s
    for a,b in reversed(ed):
        assert r.count(b)==1,b[:80]
        r=r.replace(b,a,1)
    assert r.encode()==raw and "submit_epoch" not in s

    return s.encode(),len(ed)

def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("source",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--check",action="store_true")
    a=p.parse_args()
    before=a.source.read_bytes()
    data,edits=derive(before)
    target=a.out/("tb_"+NEW+"_top.sv")
    if a.check:
        if target.read_bytes()!=data: raise SystemExit("derived board does not match")
    else:
        a.out.mkdir(parents=True,exist_ok=False)
        with target.open("xb") as f: f.write(data)
    print(json.dumps({"input_sha256":sha256(before).hexdigest(),"output_sha256":sha256(data).hexdigest(),
                      "inverse_verified":True,"edit_count":edits},sort_keys=True))

if __name__=="__main__":
    main()
