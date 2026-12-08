#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reversible optional selected failed-binder custody mount."""
import argparse
from hashlib import sha256
from pathlib import Path
import json

PIN='9422f58634cdf0d4419d86439b2a3eddcf75df628850dec65de248f1d6d4eddc'
OLD='VX_dxa_stock_failed_source_lender_custody'
NEW='VX_dxa_stock_failed_source_binder_custody'
PORTS="""    input wire p126_cmd_valid,
    output wire p126_cmd_ready,
    input wire [31:0] p126_cmd_tag,
    input wire [31:0] p126_cmd_prior_tag,
    input wire [31:0] p126_cmd_maintenance_tag,
    input wire p126_cmd_slot,
    input wire [31:0] p126_cmd_source_epoch,
    input wire [31:0] p126_cmd_group_epoch,
    input wire [31:0] p126_cmd_source_base,
    input wire [31:0] p126_cmd_source_end,
    input wire [1:0][31:0] p126_cmd_member_seq,
    output wire p126_result_valid,
    input wire p126_result_ready,
    output wire [31:0] p126_result_tag,
    output wire [31:0] p126_result_prior_tag,
    output wire [31:0] p126_result_maintenance_tag,
    output wire p126_result_slot,
    output wire [31:0] p126_result_source_epoch,
    output wire [31:0] p126_result_group_epoch,
    output wire [31:0] p126_result_source_base,
    output wire [31:0] p126_result_source_end,
    output wire [1:0][31:0] p126_result_member_seq,
    output wire [1:0] p126_result_status,
    output wire p126_result_before_parked,
    output wire p126_result_after_failed_custody,
    output wire p126_binder_parked,
    output wire p126_binder_failed_custody,
    output wire p126_binder_owned_failed,
    output wire p126_taken,
    output wire p126_ack_fire,
    output wire p126_current_safe,
    output wire p126_busy,
    output wire p126_stopped,
    output wire p126_fault,
"""
BINDER="""        .selected_slot, .custody_scope_live(p126_bound), .custody_route_mask(route_mask),
        .custody_expected_quarantine(p125_expected_quarantine),
        .custody_lender_failed_held(p125_lender_failed_held[selected_slot]), .custody_hard_fault(p126_lower_current_hard),
        .custody_apply(p126_apply), .custody_permit(p126_current_safe), .custody_ready(p126_lower_ready),
        .custody_take(p126_taken), .custody_slot(p126_apply_slot), .custody_source_epoch(p126_apply_source_epoch),
        .custody_group_epoch(p126_apply_group_epoch), .custody_source_base(p126_apply_source_base),
        .custody_source_end(p126_apply_source_end), .custody_member_seq(p126_apply_member_seq),
        .custody_parked(p126_binder_parked), .custody_failed_held(p126_binder_failed_custody),
        .custody_owned_failed_receipt(p126_binder_owned_failed), .custody_integrity_fault(p126_lower_fault),
        .custody_ack_valid(p126_ack_valid), .custody_ack_ready(p126_ack_ready), .custody_ack_slot(p126_ack_slot),
        .custody_ack_source_epoch(p126_ack_source_epoch), .custody_ack_group_epoch(p126_ack_group_epoch),
        .custody_ack_source_base(p126_ack_source_base), .custody_ack_source_end(p126_ack_source_end),
        .custody_ack_member_seq(p126_ack_member_seq), .custody_ack_before_parked(p126_ack_before),
        .custody_ack_after_failed_held(p126_ack_after), .custody_ack_status(p126_ack_status),
"""
MOUNT="""
    wire p126_apply, p126_lower_ready, p126_apply_slot;
    wire [31:0] p126_apply_source_epoch, p126_apply_group_epoch, p126_apply_source_base, p126_apply_source_end;
    wire [1:0][31:0] p126_apply_member_seq, p126_ack_member_seq;
    wire p126_ack_valid, p126_ack_ready, p126_ack_slot, p126_ack_before, p126_ack_after;
    wire [31:0] p126_ack_source_epoch, p126_ack_group_epoch, p126_ack_source_base, p126_ack_source_end;
    wire [1:0] p126_ack_status;
    wire p126_owner_fault, p126_lower_fault;
    wire p126_bound = p125_source_fence && scope_valid && route_mask == (2'b01 << selected_slot)
                    && p125_lender_failed_held[selected_slot] && !p125_lender_loaned[selected_slot]
                    && !fill_source_prepared[selected_slot] && lease_member_seq == selected_seq;
    wire p126_hard_fault = p125_current_hard_fault || p125_fault;
    wire p126_lower_current_hard = p126_hard_fault || (p126_bound && !p125_current_safe);
    assign p126_current_safe = p126_bound && p125_current_safe && !p126_hard_fault && !p126_lower_fault
                             && !p125_busy && !p125_result_valid && !p125_apply && !p125_ack_valid;
    assign p126_ack_fire = p126_ack_valid && p126_ack_ready;
    assign p126_fault = p126_owner_fault || p126_lower_fault;

    VX_dxa_failed_source_binder_custody_owner u_binder_custody (
        .clk, .reset, .prior_paid(p125_result_valid && p125_result_ready), .prior_tag(p125_result_tag),
        .prior_maintenance_tag(p125_result_maintenance_tag), .prior_slot(p125_result_slot),
        .prior_source_epoch(p125_result_source_epoch), .prior_group_epoch(p125_result_group_epoch),
        .prior_source_base(p125_result_source_base), .prior_source_end(p125_result_source_end),
        .prior_status(p125_result_status), .prior_before_prepared(p125_result_before_prepared),
        .prior_after_prepared(p125_result_after_prepared), .prior_failed_held(p125_result_failed_held),
        .scope_live(p126_bound), .scope_slot(selected_slot), .scope_source_epoch(selected_source_epoch),
        .scope_group_epoch(selected_group_epoch), .scope_source_base(selected_source_base),
        .scope_source_end(selected_source_end), .scope_member_seq(selected_seq), .scope_current_safe(p126_current_safe),
        .hard_fault(p126_hard_fault || p126_lower_fault), .lender_live(fill_lease_active), .lender_epoch(fill_lease_epoch),
        .lender_prepared(fill_source_prepared), .lender_loaned(p125_lender_loaned), .lender_failed_held(p125_lender_failed_held),
        .lender_write_paid(fill_source_write_paid_mask), .lender_b_paid(fill_source_b_paid),
        .binder_active(loan_adapter_active), .binder_epoch(loan_adapter_epoch), .binder_owned_failed(p126_binder_owned_failed),
        .binder_parked(p126_binder_parked), .binder_failed_custody(p126_binder_failed_custody),
        .cmd_valid(p126_cmd_valid), .cmd_ready(p126_cmd_ready), .cmd_tag(p126_cmd_tag), .cmd_prior_tag(p126_cmd_prior_tag),
        .cmd_maintenance_tag(p126_cmd_maintenance_tag), .cmd_slot(p126_cmd_slot), .cmd_source_epoch(p126_cmd_source_epoch),
        .cmd_group_epoch(p126_cmd_group_epoch), .cmd_source_base(p126_cmd_source_base), .cmd_source_end(p126_cmd_source_end),
        .cmd_member_seq(p126_cmd_member_seq), .lower_ready(p126_lower_ready), .lower_apply(p126_apply),
        .lower_slot(p126_apply_slot), .lower_source_epoch(p126_apply_source_epoch), .lower_group_epoch(p126_apply_group_epoch),
        .lower_source_base(p126_apply_source_base), .lower_source_end(p126_apply_source_end), .lower_member_seq(p126_apply_member_seq),
        .ack_valid(p126_ack_valid), .ack_ready(p126_ack_ready), .ack_slot(p126_ack_slot), .ack_source_epoch(p126_ack_source_epoch),
        .ack_group_epoch(p126_ack_group_epoch), .ack_source_base(p126_ack_source_base), .ack_source_end(p126_ack_source_end),
        .ack_member_seq(p126_ack_member_seq), .ack_before_parked(p126_ack_before), .ack_after_failed_custody(p126_ack_after),
        .ack_status(p126_ack_status), .result_valid(p126_result_valid), .result_ready(p126_result_ready), .result_tag(p126_result_tag),
        .result_prior_tag(p126_result_prior_tag), .result_maintenance_tag(p126_result_maintenance_tag), .result_slot(p126_result_slot),
        .result_source_epoch(p126_result_source_epoch), .result_group_epoch(p126_result_group_epoch),
        .result_source_base(p126_result_source_base), .result_source_end(p126_result_source_end),
        .result_member_seq(p126_result_member_seq), .result_status(p126_result_status),
        .result_before_parked(p126_result_before_parked), .result_after_failed_custody(p126_result_after_failed_custody),
        .fault(p126_owner_fault), .busy(p126_busy), .stopped(p126_stopped)
    );
`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset) p126_taken == p126_apply);
    assert property (@(posedge clk) disable iff (reset)
        p126_taken |-> p126_current_safe && !loan_release_valid && !scope_clear_fire
        && !group_retire_fire && fill_release_fire == 0 && !route_joint_fire);
    assert property (@(posedge clk) disable iff (reset)
        p126_taken |=> p126_binder_failed_custody && !p126_binder_parked && p126_binder_owned_failed
        && loan_adapter_active && loan_adapter_quarantined && loan_adapter_transport_fault
        && scope_live && lease_active
        && $stable({selected_slot,selected_source_epoch,selected_group_epoch,selected_seq,route_mask,
                    fill_lease_epoch,fill_lease_active,fill_source_write_paid_mask,fill_source_b_paid}));
`endif

"""

def project(raw):
    if sha256(raw).hexdigest()!=PIN:
        raise ValueError('only the exact verified P125 stock mount is accepted')
    s=raw.decode(); edits=[]
    def put(k,v):
        nonlocal s
        if s.count(k)!=1:
            raise ValueError('P125 stock anchor drift: '+k)
        s=s.replace(k,v,1);edits.append((k,v))
    put('module '+OLD+' import','module '+NEW+' import')
    a='    input wire p125_cmd_valid,\n';put(a,PORTS+a)
    put('    VX_dxa_v2_guarded_host_loan_pair_bind_resident128 #(\n','    VX_dxa_host_loan_pair_bind_failed_custody #(\n')
    a='    ) u_loan_bind (\n';put(a,a+BINDER)
    a='    VX_hbm3e_banked_guarded_rs_span_service #(\n';put(a,MOUNT+a)
    inv=s
    for k,v in reversed(edits):
        if inv.count(v)!=1:raise ValueError('nonunique P126 mount inverse')
        inv=inv.replace(v,k,1)
    if inv.encode()!=raw:raise ValueError('P126 inverse drift')
    return s.encode(),len(edits)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path);p.add_argument('out',type=Path)
    a=p.parse_args();out,n=project(a.source.read_bytes())
    with a.out.open('xb') as f:f.write(out)
    print(json.dumps({'input':PIN,'output':sha256(out).hexdigest(),'edits':n,'inverse':True},sort_keys=True))

if __name__=='__main__':
    main()
