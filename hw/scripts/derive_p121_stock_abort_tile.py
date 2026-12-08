#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Draft opted-in P66 execution tombstone; preserve externally fenced lease."""
import argparse
from hashlib import sha256
from pathlib import Path
import json

OLD = 'VX_dxa_v2_rv64_guarded_role_pair_tile_failure_discard'
NEW = OLD + '_abort_tombstone'
SHA = 'e29bc565a36b8fc255bffbaf03aedc6feae2719c8a3935fd6c33070a014fa10a'
PAIR = 'VX_dxa_v2_rv64_guarded_role_pair_service'

def project(body):
    if sha256(body).hexdigest()!=SHA:
        raise ValueError('exact optional P120 tile source changed')
    text=body.decode('utf-8')
    edits=[]
    def put(before,after):
        nonlocal text
        if text.count(before)!=1:
            raise ValueError('wrong source anchor: '+before)
        text=text.replace(before,after,1)
        edits.append((before,after))
    put(f'module {OLD} import',f'module {NEW} import')
    a='    output wire [1:0] p120_lower_control_ok,\n'
    put(a,a+'''    input wire abort_exec_valid,
    output wire abort_exec_ready,
    input wire abort_exec_permit,
    input wire [TAG_WIDTH-1:0] abort_exec_epoch,
    input wire [1:0][31:0] abort_exec_seq,
    input wire [1:0][BAR_ADDR_W-1:0] abort_exec_slot,
    input wire [1:0] abort_exec_phase,
    input wire [2:0] abort_exec_role_mask,
    output wire abort_exec_commit,
    output wire [1:0] abort_exec_quiesced,
    output wire abort_exec_current_scope_ok,
''')
    a='    assign group_retire_fire = pair_retire_fire && release_window;\n'
    put(a,a+'''
    // Failure quarantine intentionally stays asserted for this optional scope.
    // In contrast to success retirement, only the original exact paid failure
    // and real independently sealed, idle physical execution can commit.
    wire abort_pair_ready;
    assign abort_exec_current_scope_ok = !reset && lease_active && identity_exact
                                       && (&sealed_q) && physical_paths_idle
                                       && command_debt_empty && !boot_pending
                                       && host_paid_q && !rsp_success && !rsp_valid
                                       && !tile_protocol_fault && !hard_fault_now
                                       && !(|control_offer) && !(|owner_drain_valid) && !(|member_protocol_fault)
                                       && !(|mailbox_protocol_fault)
                                       && !(|control_protocol_fault) && !(|drain_protocol_fault);
    assign abort_exec_ready = abort_exec_current_scope_ok && abort_pair_ready;
''')
    put(f'    {PAIR} #(\n',f'    {PAIR}_abort_tombstone #(\n')
    a='        .group_retire_fire(pair_retire_fire),\n'
    put(a,a+'''        .abort_pair_valid(abort_exec_valid),
        .abort_pair_ready(abort_pair_ready),
        .abort_pair_permit(abort_exec_permit && abort_exec_current_scope_ok),
        .abort_pair_epoch(abort_exec_epoch),
        .abort_pair_seq(abort_exec_seq),
        .abort_pair_slot(abort_exec_slot),
        .abort_pair_phase(abort_exec_phase),
        .abort_pair_role_mask(abort_exec_role_mask),
        .abort_pair_commit(abort_exec_commit),
        .abort_pair_execution_quiesced(abort_exec_quiesced),
''')
    a='    assert property (@(posedge clk) disable iff (reset)\n        group_retire_fire |->'
    put(a,'''    assert property (@(posedge clk) disable iff (reset)
        abort_exec_commit == (abort_exec_valid && abort_exec_ready && abort_exec_permit));
    assert property (@(posedge clk) disable iff (reset)
        abort_exec_commit |-> abort_exec_current_scope_ok && !group_retire_fire && group_quarantined);
    assert property (@(posedge clk) disable iff (reset)
        abort_exec_commit |=> (&abort_exec_quiesced) && group_quarantined && lease_active
        && $stable({lease_epoch, lease_member_seq}) && !group_retire_fire);
'''+a)
    inverse=text
    for before,after in reversed(edits):
        if inverse.count(after)!=1:
            raise ValueError('wrong inverse tile anchor')
        inverse=inverse.replace(after,before,1)
    if inverse.encode('utf-8')!=body:
        raise ValueError('inverse failed byte comparison')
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
