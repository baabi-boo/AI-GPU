#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Draft exact P122 source-snapshot disposal mount above verified P121."""
import argparse
from hashlib import sha256
from pathlib import Path
import json

OLD='VX_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard_abort_tombstone'
NEW=OLD+'_snapshot_disposal'
SHA='3b2d88ab1a2197f3c0e1b23a153dd36fe05fb790183d4b4ecaacb3a379192dc3'
PUBLIC="""    output wire p122_result_valid,
    input wire p122_result_ready,
    output wire p122_result_slot,
    output wire [31:0] p122_result_source_epoch,
    output wire [31:0] p122_result_group_epoch,
    output wire [31:0] p122_result_source_base,
    output wire [31:0] p122_result_source_end,
    output wire [1:0] p122_result_before_mask,
    output wire [1:0] p122_result_after_mask,
    output wire [1:0] p122_result_status,
    output wire p122_media_error_paid,
    output wire [25:0] p122_media_error_beat,
    output wire p122_dispose_taken,
    output wire p122_disposed,
    output wire p122_dispose_ack_fire,
    output wire p122_fault,
"""
DECL="""
    wire p122_request_valid, p122_request_ready, p122_request_permit, p122_request_slot;
    wire [31:0] p122_request_source_epoch, p122_request_group_epoch;
    wire [31:0] p122_request_source_base, p122_request_source_end;
    wire p122_lower_ack_valid, p122_lower_ack_ready, p122_lower_ack_slot;
    wire [31:0] p122_lower_ack_source_epoch, p122_lower_ack_group_epoch;
    wire [31:0] p122_lower_ack_source_base, p122_lower_ack_source_end;
    wire [1:0] p122_lower_ack_before_mask, p122_lower_ack_after_mask, p122_lower_ack_status;
    wire p122_checked_live, p122_hard_fault;

"""
LOWER="""
                .dispose_valid(p122_request_valid && p122_request_permit),
                .dispose_ready(p122_request_ready), .dispose_slot(p122_request_slot),
                .dispose_source_epoch(p122_request_source_epoch),
                .dispose_group_epoch(p122_request_group_epoch),
                .dispose_base(p122_request_source_base), .dispose_end(p122_request_source_end),
                .dispose_live(p122_checked_live), .dispose_hard_fault(p122_hard_fault),
                .dispose_media_error_paid(p122_media_error_paid),
                .dispose_media_error_beat(p122_media_error_beat),
                .dispose_ack_valid(p122_lower_ack_valid), .dispose_ack_ready(p122_lower_ack_ready),
                .dispose_ack_slot(p122_lower_ack_slot),
                .dispose_ack_source_epoch(p122_lower_ack_source_epoch),
                .dispose_ack_group_epoch(p122_lower_ack_group_epoch),
                .dispose_ack_base(p122_lower_ack_source_base), .dispose_ack_end(p122_lower_ack_source_end),
                .dispose_ack_prior_mask(p122_lower_ack_before_mask),
                .dispose_ack_current_mask(p122_lower_ack_after_mask), .dispose_ack_status(p122_lower_ack_status),
                .dispose_taken(p122_dispose_taken), .disposed(p122_disposed),"""
MOUNT="""
    // This retains the old selected P121 group/source fence. The old
    // merged group quarantine is an expected outcome, not a hard fault.
    // The separate real transport/physical diagnostics still deny apply.
    assign p122_hard_fault = p121_transport_fault || p121_fault;
    assign p122_checked_live = p121_actual_scope && p121_source_fenced && (&p121_abort_quiesced)
                             && !p121_legacy_effect && !p122_hard_fault;
    assign p122_dispose_ack_fire = p122_lower_ack_valid && p122_lower_ack_ready;
    wire p122_owner_busy, p122_owner_parked, p122_owner_fault;
    `UNUSED_VAR (p122_owner_busy)
    assign p122_fault = p122_owner_parked || p122_owner_fault;
    VX_dxa_source_snapshot_disposal_owner u_snapshot_disposal (
        .clk, .reset, .busy(p122_owner_busy),
        .parked(p122_owner_parked), .protocol_fault(p122_owner_fault),
        .media_error_paid(p122_media_error_paid), .media_error_beat(p122_media_error_beat),
        .abort_result_paid(p121_result_valid && p121_result_ready),
        .abort_result_group_epoch(p121_result_group_epoch), .abort_result_member_seq(p121_result_seq),
        .abort_result_status(p121_result_status),
        .scope_live, .scope_slot(selected_slot), .scope_source_epoch(selected_source_epoch),
        .scope_group_epoch(selected_group_epoch), .scope_source_base(selected_source_base),
        .scope_source_end(selected_source_end), .scope_member_seq(lease_member_seq),
        .snapshot_valid_mask, .scope_disposal_safe(p122_checked_live),
        .transport_fault(p122_hard_fault),
        .dispose_valid(p122_request_valid), .dispose_ready(p122_request_ready && p122_request_permit),
        .dispose_permit(p122_request_permit), .dispose_slot(p122_request_slot),
        .dispose_source_epoch(p122_request_source_epoch), .dispose_group_epoch(p122_request_group_epoch),
        .dispose_source_base(p122_request_source_base), .dispose_source_end(p122_request_source_end),
        .dispose_ack_valid(p122_lower_ack_valid), .dispose_ack_ready(p122_lower_ack_ready),
        .dispose_ack_slot(p122_lower_ack_slot), .dispose_ack_source_epoch(p122_lower_ack_source_epoch),
        .dispose_ack_group_epoch(p122_lower_ack_group_epoch), .dispose_ack_source_base(p122_lower_ack_source_base),
        .dispose_ack_source_end(p122_lower_ack_source_end), .dispose_ack_before_mask(p122_lower_ack_before_mask),
        .dispose_ack_after_mask(p122_lower_ack_after_mask), .dispose_ack_status(p122_lower_ack_status),
        .result_valid(p122_result_valid), .result_ready(p122_result_ready),
        .result_slot(p122_result_slot), .result_source_epoch(p122_result_source_epoch),
        .result_group_epoch(p122_result_group_epoch), .result_source_base(p122_result_source_base),
        .result_source_end(p122_result_source_end), .result_before_mask(p122_result_before_mask),
        .result_after_mask(p122_result_after_mask), .result_status(p122_result_status)
    );
`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        p122_dispose_taken == (p122_request_valid && p122_request_ready && p122_request_permit));
    assert property (@(posedge clk) disable iff (reset)
        p122_dispose_taken |-> p122_checked_live && snapshot_valid_mask == 2'b01
        && !p121_legacy_effect && !route_joint_fire && !scope_reserve_fire);
    assert property (@(posedge clk) disable iff (reset)
        p122_dispose_taken |=> p122_disposed && snapshot_valid_mask == 0 && snapshot_scope_active
        && snapshot_media_error && scope_live && lease_active && loan_adapter_active
        && loan_adapter_quarantined);
    assert property (@(posedge clk) disable iff (reset)
        p122_disposed |-> !p121_legacy_effect && !route_joint_fire && !scope_reserve_fire
        && !snapshot_demand_fire && !snapshot_hit_fire && !snapshot_fill_fire);
`endif
"""

def project(raw):
    if sha256(raw).hexdigest()!=SHA:
        raise ValueError('exact P121 stock top changed')
    text=raw.decode('utf-8')
    edits=[]
    def put(before,after):
        nonlocal text
        if text.count(before)!=1:
            raise ValueError('wrong top anchor '+before)
        text=text.replace(before,after,1)
        edits.append((before,after))
    put(f'module {OLD} import',f'module {NEW} import')
    a='    output wire p121_result_valid,\n'
    put(a,PUBLIC+a)
    a='    wire dxa_underlying_scope_fault;\n'
    put(a,a+DECL)
    put('            VX_dxa_v2_guarded_source_read_buffer #(\n',
        '            VX_dxa_v2_guarded_source_read_buffer_abort_disposal #(\n')
    a='                .snapshot_fill_fire\n'
    put(a,LOWER+'\n'+a)
    a='    VX_dxa_v2_rv64_guarded_role_pair_tile_failure_discard_abort_tombstone #(\n'
    put(a,MOUNT+'\n'+a)
    inverse=text
    for a,b in reversed(edits):
        if inverse.count(b)!=1:
            raise ValueError('wrong inverse top anchor')
        inverse=inverse.replace(b,a,1)
    if inverse.encode('utf-8')!=raw:
        raise ValueError('exact top inverse mismatch')
    return text.encode('utf-8'),len(edits)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('out',type=Path)
    a=p.parse_args()
    result,n=project(a.source.read_bytes())
    with a.out.open('xb') as f:
        f.write(result)
    print(json.dumps({'input':SHA,'output':sha256(result).hexdigest(),'edits':n,'inverse':True},sort_keys=True))

if __name__=='__main__':
    main()
