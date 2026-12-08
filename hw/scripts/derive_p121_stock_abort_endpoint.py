#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Draft exact private P63 endpoint with a separately fenced abort tombstone."""
import argparse
from hashlib import sha256
from pathlib import Path
import json

OLD = 'VX_dxa_v2_rv64_guarded_role_txbar_endpoint'
NEW = OLD + '_abort_tombstone'
SHA = '59101d7b0acbaf913480d657ed7aac7f554d1834a5d440052ec92aedb7d8b71b'

def project(raw):
    if sha256(raw).hexdigest() != SHA:
        raise ValueError('frozen P63 endpoint no longer matches')
    source = raw.decode('utf-8')
    edits = []
    def put(old, new):
        nonlocal source
        if source.count(old)!=1:
            raise ValueError(f'missing or ambiguous exact anchor: {old}')
        source=source.replace(old,new,1)
        edits.append((old,new))

    put(f'module {OLD} import',f'module {NEW} import')
    a='    parameter integer BYTE_ADDR_WIDTH = `VX_CFG_MEM_ADDR_WIDTH,\n'
    put(a,"    parameter logic [1:0] ABORT_ROLE = 2'd0,\n"+a)
    a='    output wire member_done_valid,\n'
    put(a,"""    // Only the optional common abort fence may present this private edge.
    input wire abort_apply_valid,
    output wire abort_apply_ready,
    input wire [TAG_WIDTH-1:0] abort_apply_epoch,
    input wire [31:0] abort_apply_seq,
    input wire [1:0] abort_apply_role,
    input wire [BAR_ADDR_W-1:0] abort_apply_slot,
    input wire abort_apply_phase,
    output wire abort_execution_quiesced,

"""+a)
    put(' S_HOLD, S_FAILED, S_BROKEN }',' S_HOLD, S_FAILED, S_BROKEN, S_ABORTED }')
    a='    always_ff @(posedge clk) begin\n        if (reset || bind_fire) begin\n            expect_pipe_q'
    put(a,"""    wire abort_identity_exact = abort_apply_epoch == epoch_q && abort_apply_seq == seq_q
                             && abort_apply_role == ABORT_ROLE && abort_apply_slot == BAR_SLOT
                             && abort_apply_phase == phase_q && slot_phase_q == phase_q;
    // S_FAILED is reached only when the original member_done transferred.
    // Quarantine remains asserted: this accepts no new lease and publishes
    // neither an ordinary TXBAR nor a group/source release.
    wire abort_paid_member = result_seen_q && result_paid_q && result_projected_q
                          && kind_q == ROLE_TRANSFER && status_q == 8'h03
                          && admitted_q && claimed_q && published_q && event_seen_q
                          && mailbox_retired && expect_paid_q && arrive_paid_q;
    wire abort_no_pending = !publish_offer_q && !expect_pipe_q && !arrive_pipe_q
                         && !wait_pipe_q && !wait_paid_q && !txbar_offer_q && !txbar_pipe_q
                         && !txbar_paid_q && !(wctl_if.req_valid && reserved_request);
    assign abort_apply_ready = !reset && state_q == S_FAILED && abort_identity_exact
                            && abort_paid_member && abort_no_pending
                            && !attempt_fault_q && !local_fault && !protocol_fault && !mailbox_protocol_fault;
    wire abort_take = abort_apply_valid && abort_apply_ready;
    assign abort_execution_quiesced = !reset && state_q == S_ABORTED;
    if (ABORT_ROLE != 2'd0 && ABORT_ROLE != 2'd2) begin : g_abort_role_invalid
        initial $fatal(1, "unsupported physical role for reserved abort");
    end

"""+a)
    put("            if (local_fault)\n                protocol_fault <= 1'b1;\n",
        "            if (local_fault || (abort_apply_valid && !abort_apply_ready))\n"
        "                protocol_fault <= 1'b1;\n")
    put('                S_FAILED, S_BROKEN: begin end\n',
        '''                S_FAILED: if (abort_take)
                    state_q <= S_ABORTED;
                S_ABORTED, S_BROKEN: begin end
''')
    a="`ifdef ASSERTIONS\n    assert property"
    put(a,"""`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        abort_take |-> state_q == S_FAILED && abort_paid_member && abort_no_pending
        && !group_retire_valid && !txbar_if.valid && quarantine_q);
    assert property (@(posedge clk) disable iff (reset)
        abort_take |=> abort_execution_quiesced && lease_active
        && $stable({epoch_q, seq_q, phase_q, slot_phase_q}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(abort_execution_quiesced) |-> $past(abort_take));
    assert property (@(posedge clk) disable iff (reset)
        abort_execution_quiesced |-> quarantined && lease_active && !bind_ready
        && !abort_apply_ready && !group_retire_ready && !txbar_if.valid);
    assert property""")
    inverse=source
    for before,after in reversed(edits):
        if inverse.count(after)!=1:
            raise ValueError('abort endpoint inverse anchor drift')
        inverse=inverse.replace(after,before,1)
    if inverse.encode('utf-8')!=raw:
        raise ValueError('abort endpoint inverse byte mismatch')
    return source.encode('utf-8'),len(edits)

def main():
    parser=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    body,count=project(args.source.read_bytes())
    with args.out.open('xb') as f:
        f.write(body)
    print(json.dumps({'input':SHA,'output':sha256(body).hexdigest(),'edits':count,'inverse_verified':True},
                     sort_keys=True))

if __name__=='__main__':
    main()
