#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Optional selected audit-eligibility revocation over exact P122."""
import argparse
from hashlib import sha256
from pathlib import Path
import json

OLD='VX_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard_abort_tombstone_snapshot_disposal'
NEW='VX_dxa_stock_failed_source_audit_revoke'
SHA='3d641b799658f2252c1294e1b0a579c9456c1026c2c64c532cee9cef529203ac'
PUBLIC="""    output wire p123_result_valid,
    input wire p123_result_ready,
    output wire p123_result_slot,
    output wire [31:0] p123_result_source_epoch,
    output wire [31:0] p123_result_group_epoch,
    output wire [31:0] p123_result_source_base,
    output wire [31:0] p123_result_source_end,
    output wire [1:0] p123_result_before_mask,
    output wire [1:0] p123_result_after_mask,
    output wire [1:0] p123_result_status,
    output wire [1:0] p123_revoked_source,
    output wire [1:0] p123_audit_record_live,
    output wire [1:0][31:0] p123_audit_record_epoch,
    output wire p123_revoke_taken,
    output wire p123_ack_fire,
    output wire p123_fault,
"""
MOUNT="""
    wire p123_revoke_valid, p123_revoke_ready, p123_revoke_permit, p123_revoke_slot;
    wire [31:0] p123_revoke_source_epoch, p123_revoke_group_epoch;
    wire [31:0] p123_revoke_source_base, p123_revoke_source_end;
    wire p123_ack_valid, p123_ack_ready, p123_ack_slot;
    wire [31:0] p123_ack_source_epoch, p123_ack_group_epoch, p123_ack_source_base, p123_ack_source_end;
    wire [1:0] p123_ack_before_mask, p123_ack_after_mask, p123_ack_status;
    wire p123_owner_busy, p123_owner_parked, p123_owner_fault, p123_lower_integrity_fault;
    `UNUSED_VAR (p123_owner_busy)
    // Expected historical B audit park is not a waiver for new hard faults.
    // Require separate actual old selected scope, current sealed owner,
    // and quiet c7 in addition to the frozen P122 c4-c6/physical predicates.
    wire p123_transport_fault = p122_hard_fault || p122_fault || audit_common_fault
                              || fill_common_protocol_fault || (|fill_protocol_fault)
                              || router_protocol_fault[AUDIT_CLIENT]
                              || audit_slot_transport_fault[!selected_slot] || p123_lower_integrity_fault;
    wire p123_checked_live = p122_checked_live && p122_disposed && snapshot_valid_mask == 0
                           && !p123_transport_fault && !audit_active && !audit_guard_owed
                           && !audit_cmd_valid && !audit_rsp_valid
                           && !req_valid[AUDIT_CLIENT] && !guard_rsp_valid[AUDIT_CLIENT]
                           && !bulk_aw_active && !(s_awvalid && s_awready)
                           && !(s_wvalid && s_wready) && !s_bvalid
                           && !(|(fill_arm_valid & fill_arm_ready))
                           && !req_valid[WRITE_CLIENT] && !guard_rsp_valid[WRITE_CLIENT]
                           && !p121_legacy_effect;
    assign p123_fault = p123_owner_parked || p123_owner_fault || p123_lower_integrity_fault;
    assign p123_ack_fire = p123_ack_valid && p123_ack_ready;

    VX_dxa_failed_source_audit_revoke_owner u_failed_source_revoke (
        .clk, .reset, .busy(p123_owner_busy), .parked(p123_owner_parked), .protocol_fault(p123_owner_fault),
        .disposal_result_paid(p122_result_valid && p122_result_ready),
        .disposal_result_slot(p122_result_slot), .disposal_result_source_epoch(p122_result_source_epoch),
        .disposal_result_group_epoch(p122_result_group_epoch), .disposal_result_source_base(p122_result_source_base),
        .disposal_result_source_end(p122_result_source_end), .disposal_result_before_mask(p122_result_before_mask),
        .disposal_result_after_mask(p122_result_after_mask), .disposal_result_status(p122_result_status),
        .scope_live, .scope_slot(selected_slot), .scope_source_epoch(selected_source_epoch),
        .scope_group_epoch(selected_group_epoch), .scope_source_base(selected_source_base),
        .scope_source_end(selected_source_end), .snapshot_disposed(p122_disposed), .snapshot_valid_mask,
        .scope_revoke_safe(p123_checked_live), .transport_fault(p123_transport_fault),
        .audit_record_live(p123_audit_record_live), .audit_record_epoch(p123_audit_record_epoch),
        .audit_qualified(qualified_source), .audit_revoked(p123_revoked_source),
        .revoke_valid(p123_revoke_valid), .revoke_ready(p123_revoke_ready && p123_revoke_permit),
        .revoke_permit(p123_revoke_permit), .revoke_slot(p123_revoke_slot),
        .revoke_source_epoch(p123_revoke_source_epoch), .revoke_group_epoch(p123_revoke_group_epoch),
        .revoke_source_base(p123_revoke_source_base), .revoke_source_end(p123_revoke_source_end),
        .revoke_ack_valid(p123_ack_valid), .revoke_ack_ready(p123_ack_ready), .revoke_ack_slot(p123_ack_slot),
        .revoke_ack_source_epoch(p123_ack_source_epoch), .revoke_ack_group_epoch(p123_ack_group_epoch),
        .revoke_ack_source_base(p123_ack_source_base), .revoke_ack_source_end(p123_ack_source_end),
        .revoke_ack_before_mask(p123_ack_before_mask), .revoke_ack_after_mask(p123_ack_after_mask),
        .revoke_ack_status(p123_ack_status),
        .result_valid(p123_result_valid), .result_ready(p123_result_ready), .result_slot(p123_result_slot),
        .result_source_epoch(p123_result_source_epoch), .result_group_epoch(p123_result_group_epoch),
        .result_source_base(p123_result_source_base), .result_source_end(p123_result_source_end),
        .result_before_mask(p123_result_before_mask), .result_after_mask(p123_result_after_mask),
        .result_status(p123_result_status)
    );
`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        p123_revoke_taken == (p123_revoke_valid && p123_revoke_ready && p123_revoke_permit));
    assert property (@(posedge clk) disable iff (reset)
        p123_revoke_taken |-> p123_checked_live && p123_revoke_slot == selected_slot
        && !scope_clear_fire && !group_retire_fire && !loan_release_valid && fill_release_fire == 0);
    assert property (@(posedge clk) disable iff (reset)
        p123_revoke_taken |=> scope_live && lease_active && snapshot_scope_active
        && snapshot_media_error && p122_disposed && snapshot_valid_mask == 0
        && $stable({selected_slot,selected_source_epoch,selected_group_epoch,fill_lease_active}));
`endif
"""
LOWER="""        .revoke_valid(p123_revoke_valid && p123_revoke_permit), .revoke_ready(p123_revoke_ready),
        .revoke_slot(p123_revoke_slot), .revoke_source_epoch(p123_revoke_source_epoch),
        .revoke_group_epoch(p123_revoke_group_epoch), .revoke_source_base(p123_revoke_source_base),
        .revoke_source_end(p123_revoke_source_end), .revoke_scope_live(p123_checked_live),
        .revoke_hard_fault(p123_transport_fault), .revoke_scope_slot(selected_slot),
        .revoke_scope_group_epoch(selected_group_epoch),
        .revoke_ack_valid(p123_ack_valid), .revoke_ack_ready(p123_ack_ready), .revoke_ack_slot(p123_ack_slot),
        .revoke_ack_source_epoch(p123_ack_source_epoch), .revoke_ack_group_epoch(p123_ack_group_epoch),
        .revoke_ack_source_base(p123_ack_source_base), .revoke_ack_source_end(p123_ack_source_end),
        .revoke_ack_before_mask(p123_ack_before_mask), .revoke_ack_after_mask(p123_ack_after_mask),
        .revoke_ack_status(p123_ack_status), .revoke_taken(p123_revoke_taken),
        .revoked_source(p123_revoked_source), .revoke_record_live(p123_audit_record_live),
        .revoke_record_epoch(p123_audit_record_epoch), .revoke_integrity_fault(p123_lower_integrity_fault),
"""

def project(raw):
    if sha256(raw).hexdigest()!=SHA:
        raise ValueError('exact P122 ancestor changed')
    text=raw.decode('utf-8')
    edits=[]
    def put(a,b):
        nonlocal text
        if text.count(a)!=1:
            raise ValueError('nonunique observed top anchor '+a)
        text=text.replace(a,b,1)
        edits.append((a,b))
    put(f'module {OLD} import',f'module {NEW} import')
    a='    output wire p122_result_valid,\n'
    put(a,PUBLIC+a)
    a='    VX_dxa_v2_guarded_resident_upload_verify #(\n'
    put(a,MOUNT+'\n    VX_dxa_v2_guarded_resident_upload_verify_failed_revoke #(\n')
    a='    ) u_audit (\n'
    put(a,a+LOWER)
    inverse=text
    for a,b in reversed(edits):
        if inverse.count(b)!=1:
            raise ValueError('nonunique inverse audit route')
        inverse=inverse.replace(b,a,1)
    if inverse.encode('utf-8')!=raw:
        raise ValueError('audit route inverse mismatch')
    return text.encode('utf-8'),len(edits)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('out',type=Path)
    a=p.parse_args()
    body,n=project(a.source.read_bytes())
    with a.out.open('xb') as f:
        f.write(body)
    print(json.dumps({'input':SHA,'output':sha256(body).hexdigest(),'edits':n,'inverse':True},sort_keys=True))

if __name__=='__main__':
    main()
