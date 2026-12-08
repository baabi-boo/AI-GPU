#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the exact optional P127 mount to the real P64 receipt owner."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from derive_p128_detach_tile import OLD as TILE_OLD, NEW as TILE_NEW, PORTS as TILE_PORTS, IDENTITY

OLD = "VX_dxa_stock_failed_source_route_custody"
NEW = "VX_dxa_stock_failed_pair_receipt_detachment"
PIN = "5967db41e5916e2d3a352023c3f7302643a88ca5e69ec2651e93315d4fd8a5e4"
SCOPE = {
    "slot": "", "source_epoch": "[31:0]", "group_epoch": "[31:0]",
    "source_base": "[31:0]", "source_end": "[31:0]", "member_seq": "[1:0][31:0]",
    "metadata_base": "[31:0]", "metadata_end": "[31:0]",
}
TAGS = dict.fromkeys(("tag","prior_tag","binder_tag","lender_tag","maintenance_tag"), "[31:0]")
OBSERVE = dict.fromkeys(("taken","detached","source_collected","raw_withdrawn","host_paid",
                         "inner_rsp_pending","physical_scope_safe","ack_fire","current_safe",
                         "fault","busy","stopped"), "") | {"capture_mask": "[2:0]"}
PORTS = (
    ("input","","cmd_valid"),("output","","cmd_ready"),
    *(("input",width,"cmd_"+key) for key,width in (TAGS|SCOPE).items()),
    ("output","","result_valid"),("input","","result_ready"),
    *(("output",width,"result_"+key) for key,width in (TAGS|SCOPE).items()),
    ("output","[1:0]","result_status"),
    ("output","[2:0]","result_before_mask"),("output","[2:0]","result_after_mask"),
    *(("output",width,key) for key,width in OBSERVE.items()),
)
ACTUAL_SCOPE = {
    "slot":"selected_slot","source_epoch":"selected_source_epoch","group_epoch":"selected_group_epoch",
    "source_base":"selected_source_base","source_end":"selected_source_end","member_seq":"selected_seq",
    "metadata_base":"selected_metadata_base","metadata_end":"selected_metadata_end",
}
OTHER_TILE = {
    "take":"p128_taken", "pair_rsp_pending":"p128_inner_rsp_pending",
    "permit":"p128_current_safe","hard_fault":"p128_predecessor_fault",
    "integrity_fault":"p128_lower_fault",
}
def pack(prefix, names):
    return "{"+", ".join(prefix+k for k in names)+"}"

def decl(direction,width,key):
    return f"    {direction}{' ' if direction else ''}wire {width+' ' if width else ''}p128_{key}"

TILE_MAP = {name:OTHER_TILE.get(name,"p128_"+name) for _,_,name in TILE_PORTS}
TILE_VARS = [("","apply"),("","ready"),("","ack_valid"),("","ack_ready"),
             ("[2:0]","ack_before_mask"),("[2:0]","ack_after_mask"),("[1:0]","ack_status"),
             ("","owner_fault"),("","lower_fault"),
             *((width,name) for name,width in IDENTITY.items()),
             *((width,"ack_"+name) for name,width in IDENTITY.items())]
MAP = {
    "clk":"clk","reset":"reset","prior_paid":"p127_result_valid && p127_result_ready",
    "prior_status":"p127_result_status","prior_before_live":"p127_result_before_live",
    "prior_after_failed":"p127_result_after_failed",
    "prior_tags":pack("p127_result_",("tag","prior_tag","lender_tag","maintenance_tag")),
    "prior_scope":pack("p127_result_",SCOPE),"actual_scope":"{"+", ".join(ACTUAL_SCOPE.values())+"}",
    "actual_lenders":"{fill_lease_active, fill_lease_epoch, fill_source_prepared, p125_lender_loaned, "
                     "p125_lender_failed_held, fill_source_write_paid_mask, fill_source_b_paid}",
    "endpoint_tombstones":"p121_abort_quiesced","host_paid":"p128_host_paid",
    "inner_response_pending":"p128_inner_rsp_pending","native_and_members_withdrawn":"p128_raw_withdrawn",
    "source_collected":"p128_source_collected","route_and_group_retained":"p128_group_retained",
    "collector_mask":"p128_capture_mask","collector_detached":"p128_detached","current_safe":"p128_current_safe",
    "hard_fault":"p128_predecessor_fault || p128_lower_fault",
    "cmd_valid":"p128_cmd_valid","cmd_ready":"p128_cmd_ready","cmd_tag":"p128_cmd_tag",
    "cmd_prior_tags":pack("p128_cmd_",list(TAGS)[1:]),"cmd_scope":pack("p128_cmd_",SCOPE),
    "pair_ready":"p128_ready","pair_apply":"p128_apply","pair_scope":pack("p128_",IDENTITY),
    "ack_valid":"p128_ack_valid","ack_ready":"p128_ack_ready","ack_pair_scope":pack("p128_ack_",IDENTITY),
    "ack_before_mask":"p128_ack_before_mask","ack_after_mask":"p128_ack_after_mask","ack_status":"p128_ack_status",
    "result_valid":"p128_result_valid","result_ready":"p128_result_ready","result_tag":"p128_result_tag",
    "result_prior_tags":pack("p128_result_",list(TAGS)[1:]),"result_scope":pack("p128_result_",SCOPE),
    "result_status":"p128_result_status","result_before_mask":"p128_result_before_mask",
    "result_after_mask":"p128_result_after_mask","fault":"p128_owner_fault","busy":"p128_busy","stopped":"p128_stopped",
}
CREATE_OWNER = """
    // New authorization consumes an earlier completed route custody receipt,
    // not its held offer; actual local response debt and physical tile gates
    // are separate from the original expected selected quarantine.
    wire p128_predecessor_fault = p127_predecessor_fault || p127_fault;
    wire p128_group_retained = p127_binder_held && p127_selector_failed && group_quarantined
        && lease_active && lease_epoch == selected_group_epoch && lease_member_seq == selected_seq
        && (&member_owner_drained) && (&p121_abort_quiesced);
    assign p128_current_safe = p128_group_retained && p127_current_safe && !p128_predecessor_fault
        && !p128_lower_fault && !p127_busy && !p127_result_valid && !p127_apply && !p127_ack_valid
        && p128_host_paid && p128_physical_scope_safe && !p128_inner_rsp_pending
        && p128_raw_withdrawn && p128_source_collected;
    assign p128_ack_fire = p128_ack_valid && p128_ack_ready;
    assign p128_fault = p128_owner_fault || p128_lower_fault;

    VX_dxa_failed_pair_receipt_detach_owner u_receipt_detach (
""" + ",\n".join(f"        .{k}({v})" for k,v in MAP.items()) + """
    );
`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset) p128_apply == p128_taken);
    assert property (@(posedge clk) disable iff (reset)
        p128_taken |-> p128_current_safe && p128_capture_mask == 3'b111 && !p128_detached
        && !p121_legacy_effect && !scope_reserve_fire && !route_joint_fire);
    assert property (@(posedge clk) disable iff (reset)
        p128_taken |=> p128_detached && p128_capture_mask == 0 && member_settled == 0
        && p128_group_retained && $stable({selected_slot, selected_source_epoch, selected_group_epoch,
                    selected_seq, route_mask, fill_lease_active, fill_lease_epoch, fill_source_b_paid}));
`endif

"""

def exact(s, old, new):
    if s.count(old)!=1:
        raise ValueError(f"nonunique P128 top anchor: {old!r}")
    return s.replace(old,new,1)

def project(raw):
    if sha256(raw).hexdigest()!=PIN:
        raise ValueError("not the exact published P127 optional top")
    head="    input wire p127_cmd_valid,\n"
    tile="    "+TILE_OLD+" #("
    conn="        .abort_exec_current_scope_ok(p121_actual_scope),\n"
    owner="    VX_hbm3e_banked_guarded_rs_span_service #(\n"
    edits=[
        ("module "+OLD+" ","module "+NEW+" "),
        (head,"".join(decl(d,w,n)+",\n" for d,w,n in PORTS)+head),
        (tile,"".join(decl("",w,n)+";\n" for w,n in TILE_VARS)+"\n    "+TILE_NEW+" #("),
        (conn,conn+"".join(f"        .detach_exec_{k}({v}),\n" for k,v in TILE_MAP.items())),
        (owner,CREATE_OWNER+owner),
    ]
    source=raw.decode("utf-8")
    right=source
    for x,y in edits:
        right=exact(right,x,y)
    reverse=right
    for x,y in reversed(edits):
        reverse=exact(reverse,y,x)
    if reverse!=source:
        raise ValueError("the exact P127 top is not restored")
    return right.encode("utf-8"),len(edits)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument("source",type=Path)
    p.add_argument("output",type=Path)
    a=p.parse_args()
    if a.source.name!=OLD+".sv" or a.output.name!=NEW+".sv":
        raise ValueError("incorrect mount roles")
    data,edits=project(a.source.read_bytes())
    with a.output.open("xb") as f:
        f.write(data)
    print(json.dumps({"input":PIN,"output":sha256(data).hexdigest(),"edits":edits,"ports":len(PORTS),"inverse":True}))

if __name__=="__main__":
    main()
