#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reversible opt-in mount of actual selected lender failed custody."""
import argparse
from hashlib import sha256
from pathlib import Path
import json

PIN='d5a0ae5ef1f2a304bb5462d88e8cbc1cd7847e10374a78251a17a50266d856c7'
OLD='VX_dxa_stock_failed_source_window_maintenance'
NEW='VX_dxa_stock_failed_source_lender_custody'
PORTS="""    input wire p125_cmd_valid,
    output wire p125_cmd_ready,
    input wire [31:0] p125_cmd_tag,
    input wire [31:0] p125_cmd_maintenance_tag,
    input wire p125_cmd_slot,
    input wire [31:0] p125_cmd_source_epoch,
    input wire [31:0] p125_cmd_group_epoch,
    input wire [31:0] p125_cmd_source_base,
    input wire [31:0] p125_cmd_source_end,
    output wire p125_result_valid,
    input wire p125_result_ready,
    output wire [31:0] p125_result_tag,
    output wire [31:0] p125_result_maintenance_tag,
    output wire p125_result_slot,
    output wire [31:0] p125_result_source_epoch,
    output wire [31:0] p125_result_group_epoch,
    output wire [31:0] p125_result_source_base,
    output wire [31:0] p125_result_source_end,
    output wire [1:0] p125_result_status,
    output wire [1:0] p125_result_before_prepared,
    output wire [1:0] p125_result_after_prepared,
    output wire [1:0] p125_result_failed_held,
    output wire [1:0] p125_lender_loaned,
    output wire [1:0] p125_lender_failed_held,
    output wire p125_lender_taken,
    output wire p125_lower_ack_fire,
    output wire p125_current_safe,
    output wire p125_busy,
    output wire p125_parked,
    output wire p125_fault,
"""
PAIR="""        .failed_hold_valid(p125_apply), .failed_hold_ready(p125_apply_ready), .failed_hold_permit(p125_current_safe),
        .failed_hold_slot(p125_apply_slot), .failed_hold_source_epoch(p125_apply_source_epoch),
        .failed_hold_group_epoch(p125_apply_group_epoch), .failed_hold_source_base(p125_apply_source_base),
        .failed_hold_source_end(p125_apply_source_end),
        .failed_scope_live(p125_source_fence), .failed_scope_slot(selected_slot),
        .failed_scope_source_epoch(selected_source_epoch), .failed_scope_group_epoch(selected_group_epoch),
        .failed_scope_source_base(selected_source_base), .failed_scope_source_end(selected_source_end),
        .failed_expected_quarantine(p125_expected_quarantine), .failed_hard_fault(p125_current_hard_fault),
        .source_loaned(p125_lender_loaned), .source_failed_held(p125_lender_failed_held),
        .failed_hold_taken(p125_lender_taken), .failed_hold_integrity_fault(p125_lower_integrity_fault),
        .failed_hold_ack_valid(p125_ack_valid), .failed_hold_ack_ready(p125_ack_ready),
        .failed_hold_ack_slot(p125_ack_slot), .failed_hold_ack_source_epoch(p125_ack_source_epoch),
        .failed_hold_ack_group_epoch(p125_ack_group_epoch), .failed_hold_ack_source_base(p125_ack_source_base),
        .failed_hold_ack_source_end(p125_ack_source_end), .failed_hold_ack_before_prepared(p125_ack_before),
        .failed_hold_ack_after_prepared(p125_ack_after), .failed_hold_ack_status(p125_ack_status),
"""
MOUNT="""
    wire p125_apply, p125_apply_ready, p125_apply_slot;
    wire [31:0] p125_apply_source_epoch, p125_apply_group_epoch, p125_apply_source_base, p125_apply_source_end;
    wire p125_ack_valid, p125_ack_ready, p125_ack_slot, p125_lower_integrity_fault, p125_owner_fault;
    wire [31:0] p125_ack_source_epoch, p125_ack_group_epoch, p125_ack_source_base, p125_ack_source_end;
    wire [1:0] p125_ack_before, p125_ack_after, p125_ack_status;
    // This is the real old binder's exact expected selected contribution,
    // not the lender's merged sticky transport-fault bit.
    wire [1:0] p125_expected_quarantine = scope_live && loan_adapter_active && loan_adapter_quarantined
                                        && loan_adapter_transport_fault
                                        ? (slot_transport_fault & (2'b01 << selected_slot)) : 2'b00;
    wire p125_source_fence = p124_bound && p125_expected_quarantine == (2'b01 << selected_slot)
                           && p123_audit_record_live[selected_slot]
                           && p123_audit_record_epoch[selected_slot] == selected_source_epoch
                           && p123_revoked_source[selected_slot] && !qualified_source[selected_slot];
    wire p125_current_hard_fault = p124_hard_fault || p124_fault || fill_common_protocol_fault
                                || (|fill_protocol_fault) || (|exchange_filter_protocol_fault);
    // Do not use all-arbiter emptiness or claim global reader isolation.
    // This cut owns the selected lender and observes its current protected
    // old c0/c4–c7 predicates and already completed c8 activity independently.
    assign p125_current_safe = p125_source_fence && p124_execution_safe && !p125_current_hard_fault
                             && !p124_busy && !p124_result_valid && !req_valid[MAINTENANCE_CLIENT]
                             && !guard_rsp_valid[MAINTENANCE_CLIENT] && !(|phy_cpl_valid)
                             && (&exchange_filter_idle) && !p125_lower_integrity_fault;
    assign p125_lower_ack_fire = p125_ack_valid && p125_ack_ready;
    assign p125_fault = p125_owner_fault || p125_lower_integrity_fault;

    VX_dxa_failed_source_lender_custody_owner u_lender_custody (
        .clk, .reset, .maintenance_paid(p124_result_valid && p124_result_ready),
        .maintenance_tag(p124_result_tag), .maintenance_slot(p124_result_slot),
        .maintenance_source_epoch(p124_result_source_epoch), .maintenance_group_epoch(p124_result_group_epoch),
        .maintenance_source_base(p124_result_source_base), .maintenance_source_end(p124_result_source_end),
        .maintenance_status(p124_result_status), .maintenance_progress({
            p124_result_write_issued_mask, p124_result_write_paid_mask, p124_result_write_confirmed_mask,
            p124_result_read_issued_mask, p124_result_read_paid_mask, p124_result_verified_mask
        }),
        .bound_scope_live(p125_source_fence), .bound_slot(selected_slot),
        .bound_source_epoch(selected_source_epoch), .bound_group_epoch(selected_group_epoch),
        .bound_source_base(selected_source_base), .bound_source_end(selected_source_end),
        .scope_current_safe(p125_current_safe), .transport_hard_fault(p125_current_hard_fault || p125_lower_integrity_fault),
        .lender_live(fill_lease_active), .lender_epoch(fill_lease_epoch),
        .lender_prepared(fill_source_prepared), .lender_loaned(p125_lender_loaned),
        .lender_failed_held(p125_lender_failed_held), .lender_write_paid(fill_source_write_paid_mask), .lender_b_paid(fill_source_b_paid),
        .cmd_valid(p125_cmd_valid), .cmd_ready(p125_cmd_ready), .cmd_tag(p125_cmd_tag),
        .cmd_maintenance_tag(p125_cmd_maintenance_tag), .cmd_slot(p125_cmd_slot),
        .cmd_source_epoch(p125_cmd_source_epoch), .cmd_group_epoch(p125_cmd_group_epoch),
        .cmd_source_base(p125_cmd_source_base), .cmd_source_end(p125_cmd_source_end),
        .lower_apply_allowed(p125_apply_ready), .lower_apply(p125_apply), .lower_slot(p125_apply_slot),
        .lower_source_epoch(p125_apply_source_epoch), .lower_group_epoch(p125_apply_group_epoch),
        .lower_source_base(p125_apply_source_base), .lower_source_end(p125_apply_source_end),
        .lower_result_valid(p125_ack_valid), .lower_result_ready(p125_ack_ready), .lower_result_slot(p125_ack_slot),
        .lower_result_source_epoch(p125_ack_source_epoch), .lower_result_group_epoch(p125_ack_group_epoch),
        .lower_result_source_base(p125_ack_source_base), .lower_result_source_end(p125_ack_source_end),
        .lower_result_before_prepared(p125_ack_before), .lower_result_after_prepared(p125_ack_after),
        .lower_result_status(p125_ack_status),
        .result_valid(p125_result_valid), .result_ready(p125_result_ready), .result_tag(p125_result_tag),
        .result_maintenance_tag(p125_result_maintenance_tag), .result_slot(p125_result_slot),
        .result_source_epoch(p125_result_source_epoch), .result_group_epoch(p125_result_group_epoch),
        .result_source_base(p125_result_source_base), .result_source_end(p125_result_source_end),
        .result_status(p125_result_status), .result_before_prepared(p125_result_before_prepared),
        .result_after_prepared(p125_result_after_prepared), .result_failed_held(p125_result_failed_held),
        .busy(p125_busy), .parked(p125_parked), .protocol_fault(p125_owner_fault)
    );
`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        p125_apply == p125_lender_taken);
    assert property (@(posedge clk) disable iff (reset)
        p125_lender_taken |-> p125_current_safe && !scope_clear_fire
        && !loan_release_valid && !group_retire_fire && fill_release_fire == 0);
    assert property (@(posedge clk) disable iff (reset)
        p125_lender_taken |=> scope_live && lease_active && p125_lender_failed_held[selected_slot]
        && !fill_source_prepared[selected_slot] && !p125_lender_loaned[selected_slot]
        && $stable({selected_slot,selected_source_epoch,selected_group_epoch,fill_lease_active,fill_lease_epoch,
                    fill_source_write_paid_mask,fill_source_b_paid}));
`endif

"""

def project(raw):
    if sha256(raw).hexdigest()!=PIN:
        raise ValueError('only the exact qualified P124 mount is accepted')
    s=raw.decode()
    edits=[]
    def put(k,v):
        nonlocal s
        if s.count(k)!=1:
            raise ValueError('P124 mount anchor drift: '+k)
        s=s.replace(k,v,1);edits.append((k,v))
    put('module '+OLD+' import','module '+NEW+' import')
    a='    input wire p124_cmd_valid,\n'
    put(a,PORTS+a)
    put('    VX_dxa_v2_guarded_host_fill_pair #(\n','    VX_dxa_fill_pair_failed_hold #(\n')
    a='    ) u_fill_pair (\n'
    put(a,a+PAIR)
    a='    VX_hbm3e_banked_guarded_rs_span_service #(\n'
    put(a,MOUNT+a)
    inverse=s
    for k,v in reversed(edits):
        if inverse.count(v)!=1:
            raise ValueError('unbound inverse edit')
        inverse=inverse.replace(v,k,1)
    if inverse.encode()!=raw:
        raise ValueError('P125 mount inverse changed the source')
    return s.encode(),len(edits)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path);p.add_argument('out',type=Path)
    a=p.parse_args();out,n=project(a.source.read_bytes())
    with a.out.open('xb') as f:f.write(out)
    print(json.dumps({'input':PIN,'output':sha256(out).hexdigest(),'edits':n,'inverse':True},sort_keys=True))

if __name__=='__main__':
    main()
