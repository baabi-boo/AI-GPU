#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Draft exact private P64 paired endpoint abort commit, not source release."""
import argparse
from hashlib import sha256
from pathlib import Path
import json

OLD = 'VX_dxa_v2_rv64_guarded_role_pair_service'
NEW = OLD + '_abort_tombstone'
OLD_ENDPOINT = 'VX_dxa_v2_rv64_guarded_role_txbar_endpoint'
SHA = '3acc071a940e7bad36867882b358870dccbd44510dbe17af71c7d0dac5acbaef'

def project(body):
    if sha256(body).hexdigest()!=SHA:
        raise ValueError('frozen original paired stock source changed')
    text=body.decode('utf-8')
    edits=[]
    def put(before,after):
        nonlocal text
        if text.count(before)!=1:
            raise ValueError('wrong source route anchor: '+before)
        text=text.replace(before,after,1)
        edits.append((before,after))
    put(f'module {OLD} import',f'module {NEW} import')
    a='    output wire group_retire_fire,\n'
    put(a,"""    // Private typed path; no normal or source lifetime signal is reused.
    input wire abort_pair_valid,
    output wire abort_pair_ready,
    input wire abort_pair_permit,
    input wire [TAG_WIDTH-1:0] abort_pair_epoch,
    input wire [1:0][31:0] abort_pair_seq,
    input wire [1:0][BAR_ADDR_W-1:0] abort_pair_slot,
    input wire [1:0] abort_pair_phase,
    input wire [2:0] abort_pair_role_mask,
    output wire abort_pair_commit,
    output wire [1:0] abort_pair_execution_quiesced,

"""+a)
    put('S_RESPONSE, S_RETIRE, S_FAILED, S_BLOCKED\n',
        'S_RESPONSE, S_RETIRE, S_FAILED, S_BLOCKED, S_ABORTED\n')
    put('|| state_q == S_BLOCKED || state_q == S_FAILED\n',
        '|| state_q == S_BLOCKED || state_q == S_FAILED || state_q == S_ABORTED\n')
    a="    wire [1:0] member_owned;\n"
    put(a,a+"    wire [1:0] abort_member_ready;\n")
    a='    assign rsp_raw_tag = raw_q.tag;\n'
    put(a,"""    wire paid_abort_scope = state_q == S_FAILED && !rsp_success_q && !rsp_valid
                         && captured_raw_q && (&captured_members_q) && source_collected
                         && raw_q.tag == epoch_q && raw_q.publish_status == 0
                         && raw_q.publish_committed_bytes == 8'd128
                         && raw_q.fetch_valid && raw_q.fetch_status == 0 && raw_q.fetch_meta_beats == 2
                         && raw_q.child_valid && raw_q.agg_cta_mask == SELECTED
                         && raw_q.agg_notified_mask == SELECTED && raw_q.agg_outcome == CTA_TRANSFER
                         && raw_q.agg_status == 4'd3 && raw_q.agg_codec_status == 0
                         && !raw_q.lease_protocol_fault
                         && member_q[0].projected && member_q[1].projected
                         && member_q[0].kind == ROLE_TRANSFER && member_q[1].kind == ROLE_TRANSFER
                         && member_q[0].status == 8'd3 && member_q[1].status == 8'd3
                         && member_q[0].seq == seq_q[0] && member_q[1].seq == seq_q[1];
    wire abort_pair_exact = abort_pair_epoch == epoch_q && abort_pair_seq == seq_q
                         && abort_pair_slot == BAR_SLOT && abort_pair_role_mask == SELECTED;
    assign abort_pair_ready = !reset && paid_abort_scope && abort_pair_exact
                           && !private_fault_now && !active_fault_q && !group_protocol_fault
                           && (&member_owned) && (&member_owner_drained)
                           && (&abort_member_ready);
    // The selected endpoints see VALID only when both independently satisfy
    // their true selected debt predicates. Do not fan raw owner offers out.
    assign abort_pair_commit = abort_pair_valid && abort_pair_ready && abort_pair_permit;

"""+a)
    a=f'        {OLD_ENDPOINT} #(\n'
    put(a,f'        {OLD_ENDPOINT}_abort_tombstone #(\n            .ABORT_ROLE(2\'(2*r)),\n')
    a='            .member_done_valid(member_done_valid[r]),\n'
    put(a,"""            .abort_apply_valid(abort_pair_commit),
            .abort_apply_ready(abort_member_ready[r]),
            .abort_apply_epoch(abort_pair_epoch),
            .abort_apply_seq(abort_pair_seq[r]),
            .abort_apply_role(2'(2*r)),
            .abort_apply_slot(abort_pair_slot[r]),
            .abort_apply_phase(abort_pair_phase[r]),
            .abort_execution_quiesced(abort_pair_execution_quiesced[r]),
"""+a)
    a='                S_FAILED, S_BLOCKED: begin end\n'
    put(a,"""                S_FAILED: if (abort_pair_commit)
                    state_q <= S_ABORTED;
                S_BLOCKED, S_ABORTED: begin end
""")
    a='    assert property (@(posedge clk) disable iff (reset)\n        $fell(lease_active)'
    put(a,"""    assert property (@(posedge clk) disable iff (reset)
        abort_pair_commit |-> (&abort_member_ready) && paid_abort_scope
        && abort_pair_exact && abort_pair_permit && !group_retire_fire);
    assert property (@(posedge clk) disable iff (reset)
        abort_pair_commit |=> state_q == S_ABORTED && (&abort_pair_execution_quiesced)
        && lease_active && group_quarantined);
    assert property (@(posedge clk) disable iff (reset)
        (|abort_pair_execution_quiesced) |-> state_q == S_ABORTED
        && (&abort_pair_execution_quiesced) && lease_active && !bind_ready && !group_retire_fire);
"""+a)
    inverse=text
    for before,after in reversed(edits):
        if inverse.count(after)!=1:
            raise ValueError('ambiguous inverse paired route')
        inverse=inverse.replace(after,before,1)
    if inverse.encode('utf-8')!=body:
        raise ValueError('inverse paired route changed original bytes')
    return text.encode('utf-8'),len(edits)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('out',type=Path)
    a=p.parse_args()
    body,n=project(a.source.read_bytes())
    with a.out.open('xb') as f:
        f.write(body)
    print(json.dumps({'input':SHA,'output':sha256(body).hexdigest(),'edits':n,'inverse_verified':True},
                     sort_keys=True))

if __name__=='__main__':
    main()
