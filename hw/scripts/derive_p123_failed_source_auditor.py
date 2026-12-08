#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Draft exact P111 selected failed-audit eligibility revocation."""
import argparse
from hashlib import sha256
from pathlib import Path
import json

OLD='VX_dxa_v2_guarded_resident_upload_verify'
NEW=OLD+'_failed_revoke'
SHA='a23b567e3d9933a0e4bc7f3a4dfc7488bf648a2c5ed951decbb1163d0e6c0c92'
PORTS="""    input wire revoke_valid,
    output wire revoke_ready,
    input wire revoke_slot,
    input wire [31:0] revoke_source_epoch,
    input wire [31:0] revoke_group_epoch,
    input wire [31:0] revoke_source_base,
    input wire [31:0] revoke_source_end,
    input wire revoke_scope_live,
    input wire revoke_hard_fault,
    input wire revoke_scope_slot,
    input wire [31:0] revoke_scope_group_epoch,
    output wire revoke_ack_valid,
    input wire revoke_ack_ready,
    output wire revoke_ack_slot,
    output wire [31:0] revoke_ack_source_epoch,
    output wire [31:0] revoke_ack_group_epoch,
    output wire [31:0] revoke_ack_source_base,
    output wire [31:0] revoke_ack_source_end,
    output wire [1:0] revoke_ack_before_mask,
    output wire [1:0] revoke_ack_after_mask,
    output wire [1:0] revoke_ack_status,
    output wire revoke_taken,
    output wire [1:0] revoked_source,
    output wire [1:0] revoke_record_live,
    output wire [1:0][31:0] revoke_record_epoch,
    output logic revoke_integrity_fault,
"""

def project(raw):
    if sha256(raw).hexdigest()!=SHA:
        raise ValueError('original auditor changed')
    text=raw.decode('utf-8')
    edits=[]
    def put(a,b):
        nonlocal text
        if text.count(a)!=1:
            raise ValueError('frozen audit anchor drift '+a)
        text=text.replace(a,b,1)
        edits.append((a,b))
    put(f'module {OLD} #(',f'module {NEW} #(')
    a='    output wire [1:0]                    qualified_source,\n'
    put(a,PORTS+'\n'+a)
    a='    for (genvar s = 0; s < 2; ++s) begin : g_source\n'
    put(a,'''
    // The outer opt-in owner proves earlier paid snapshot disposal and
    // checks live selected hard-fault conditions. This lower owns only
    // the real audit-eligibility bit, not the lender or the source bytes.
    logic [1:0] revoked_q;
    logic revoke_ack_q, revoke_ack_slot_q, revoke_check_q;
    logic [1:0] revoke_before_mask_q, revoke_after_mask_q;
    logic [31:0] revoke_ack_source_epoch_q, revoke_ack_group_epoch_q;
    logic [31:0] revoke_ack_source_base_q, revoke_ack_source_end_q;
    wire [31:0] revoke_expected_base = {BASE_BEAT[revoke_slot], 6'b0};
    wire revoke_exact = revoke_slot == revoke_scope_slot
                     && revoke_group_epoch != 0 && revoke_group_epoch == revoke_scope_group_epoch
                     && revoke_source_epoch != 0 && revoke_source_epoch == record_epoch_q[revoke_slot]
                     && revoke_source_base == revoke_expected_base
                     && revoke_source_end == revoke_expected_base + 32'd128;
    assign revoke_ready = !reset && revoke_scope_live && !revoke_hard_fault
                       && !revoke_ack_q && !revoke_check_q && !revoke_integrity_fault
                       && revoke_exact && owned_source[revoke_slot] && qualified_q[revoke_slot]
                       && !revoked_q[revoke_slot] && fill_quarantined[revoke_slot]
                       && !(|fill_arm_fire) && !(|fill_checked_release_fire)
                       && !audit_active && !audit_cmd_valid && !guard_rsp_valid
                       && !c0_write_fire && !audit_common_fault;
    assign revoke_taken = revoke_valid && revoke_ready;
    assign revoked_source = reset ? '0 : revoked_q;
    assign revoke_record_live = reset ? '0 : record_live_q;
    assign revoke_record_epoch = reset ? '0 : record_epoch_q;
    assign revoke_ack_valid = !reset && revoke_ack_q;
    assign revoke_ack_slot = revoke_ack_valid && revoke_ack_slot_q;
    assign revoke_ack_source_epoch = revoke_ack_valid ? revoke_ack_source_epoch_q : '0;
    assign revoke_ack_group_epoch = revoke_ack_valid ? revoke_ack_group_epoch_q : '0;
    assign revoke_ack_source_base = revoke_ack_valid ? revoke_ack_source_base_q : '0;
    assign revoke_ack_source_end = revoke_ack_valid ? revoke_ack_source_end_q : '0;
    assign revoke_ack_before_mask = revoke_ack_valid ? revoke_before_mask_q : '0;
    assign revoke_ack_after_mask = revoke_ack_valid ? revoke_after_mask_q : '0;
    assign revoke_ack_status = 2'd0; // Only an observed qualified→revoked update earns this ACK.
    wire [1:0] revoke_selected_mask = 2'b01 << revoke_ack_slot_q;
    wire revoke_transition_exact = qualified_q == (revoke_before_mask_q & ~revoke_selected_mask)
                                && revoked_q[revoke_ack_slot_q] && record_live_q[revoke_ack_slot_q]
                                && record_epoch_q[revoke_ack_slot_q] == revoke_ack_source_epoch_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            revoked_q <= '0;
            revoke_ack_q <= 1'b0;
            revoke_check_q <= 1'b0;
            revoke_before_mask_q <= '0;
            revoke_after_mask_q <= '0;
            revoke_integrity_fault <= 1'b0;
            revoke_ack_slot_q <= 1'b0;
            revoke_ack_source_epoch_q <= '0;
            revoke_ack_group_epoch_q <= '0;
            revoke_ack_source_base_q <= '0;
            revoke_ack_source_end_q <= '0;
        end else if (revoke_taken) begin
            revoked_q[revoke_slot] <= 1'b1;
            revoke_check_q <= 1'b1;
            revoke_before_mask_q <= qualified_q;
            revoke_ack_slot_q <= revoke_slot;
            revoke_ack_source_epoch_q <= revoke_source_epoch;
            revoke_ack_group_epoch_q <= revoke_group_epoch;
            revoke_ack_source_base_q <= revoke_source_base;
            revoke_ack_source_end_q <= revoke_source_end;
        end else if (revoke_check_q) begin
            revoke_check_q <= 1'b0;
            if (revoke_transition_exact) begin
                revoke_after_mask_q <= qualified_q;
                revoke_ack_q <= 1'b1;
            end else begin
                revoke_integrity_fault <= 1'b1;
            end
        end else if (revoke_ack_valid && revoke_ack_ready) begin
            revoke_ack_q <= 1'b0;
        end
    end

'''+a)
    put('&& !audit_slot_parked[s] && !fill_checked_release_fire[s];',
        '&& !audit_slot_parked[s] && !revoked_q[s] && !fill_checked_release_fire[s];')
    a="""                if (accept_good && slot_q == SLOT)
                    qualified_q[s] <= 1'b1;
"""
    put(a,"""                if (revoke_taken && revoke_slot == SLOT)
                    qualified_q[s] <= 1'b0;
                else if (accept_good && slot_q == SLOT)
                    qualified_q[s] <= 1'b1;
""")
    a='''    assert property (@(posedge clk) disable iff (reset)
        accept_good |->'''
    put(a,'''    assert property (@(posedge clk) disable iff (reset)
        revoke_taken |-> revoke_exact && owned_source[revoke_slot] && qualified_q[revoke_slot]
        && !audit_active && !take_cmd && !accept_good && !(|fill_arm_fire) && !(|fill_checked_release_fire));
    assert property (@(posedge clk) disable iff (reset)
        revoke_taken |=> revoke_check_q && !revoke_ack_valid && |revoked_source);
    assert property (@(posedge clk) disable iff (reset)
        $rose(revoke_ack_valid) |-> $past(revoke_check_q && revoke_transition_exact));
    assert property (@(posedge clk) disable iff (reset)
        revoke_ack_valid |-> revoke_ack_after_mask == (revoke_ack_before_mask & ~revoke_selected_mask));
    assert property (@(posedge clk) disable iff (reset)
        revoke_ack_valid && !revoke_ack_ready |=> revoke_ack_valid
        && $stable({revoke_ack_slot,revoke_ack_source_epoch,revoke_ack_group_epoch,
                    revoke_ack_source_base,revoke_ack_source_end,revoke_ack_before_mask,
                    revoke_ack_after_mask,revoke_ack_status}));
'''+a)
    inverse=text
    for a,b in reversed(edits):
        if inverse.count(b)!=1:
            raise ValueError('nonunique auditor inverse')
        inverse=inverse.replace(b,a,1)
    if inverse.encode('utf-8')!=raw:
        raise ValueError('auditor inverse failed')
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
