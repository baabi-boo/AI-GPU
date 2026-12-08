#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Draft reversible private failed-source snapshot authority disposal."""
import argparse
from hashlib import sha256
from pathlib import Path
import json

OLD='VX_dxa_v2_guarded_source_read_buffer'
NEW=OLD+'_abort_disposal'
SHA='001b68ed4cf746e6c07d33c4906acc805fd486cd428928f5bd5b2c53f17f3ce2'
PORTS="""
    input wire dispose_valid,
    output wire dispose_ready,
    input wire dispose_slot,
    input wire [31:0] dispose_source_epoch,
    input wire [31:0] dispose_group_epoch,
    input wire [31:0] dispose_base,
    input wire [31:0] dispose_end,
    input wire dispose_live,
    input wire dispose_hard_fault,
    output wire dispose_media_error_paid,
    output wire [25:0] dispose_media_error_beat,
    output wire dispose_ack_valid,
    input wire dispose_ack_ready,
    output wire dispose_ack_slot,
    output wire [31:0] dispose_ack_source_epoch,
    output wire [31:0] dispose_ack_group_epoch,
    output wire [31:0] dispose_ack_base,
    output wire [31:0] dispose_ack_end,
    output wire [1:0] dispose_ack_prior_mask,
    output wire [1:0] dispose_ack_current_mask,
    output wire [1:0] dispose_ack_status,
    output wire dispose_taken,
    output wire disposed,
"""

def project(raw):
    if sha256(raw).hexdigest()!=SHA:
        raise ValueError('frozen source-read buffer changed')
    text=raw.decode('utf-8')
    edits=[]
    def put(a,b):
        nonlocal text
        if text.count(a)!=1:
            raise ValueError('bad source anchor '+a)
        text=text.replace(a,b,1)
        edits.append((a,b))
    put('module '+OLD+' #(', 'module '+NEW+' #(')
    a='    output wire scope_active,\n'
    put(a,PORTS+'\n'+a)
    a='    assign client_req_ready = idle && owned_scope && scope_lease_active && request_shape\n'
    put(a,'''
    // This cut removes cached authority only. The retained source lease
    // and actual media-error quarantine are independent and stay in place.
    logic disposed_q, dispose_ack_q;
    logic [1:0] dispose_prior_mask_q;
    wire dispose_exact = owned_scope && dispose_slot == slot_q
                      && dispose_source_epoch == source_epoch_q && dispose_group_epoch == group_epoch_q
                      && dispose_base == held_base && dispose_end == held_end;
    assign dispose_ready = !reset && idle && active_q && scope_lease_active
                         && media_error_q && snapshot_valid_q == 2'b01
                         && !disposed_q && !dispose_ack_q && dispose_exact
                         && dispose_live && !dispose_hard_fault && !protocol_fault && !fault_now
                         && !scope_open_fire && !scope_close_fire
                         && !client_req_valid && !guard_rsp_valid;
    assign dispose_taken = dispose_valid && dispose_ready;
    assign disposed = !reset && active_q && disposed_q;
    assign dispose_ack_valid = !reset && dispose_ack_q;
    assign dispose_ack_status = 2'd0; // The private ACK becomes valid only on actual disposal.
    assign dispose_media_error_paid = guard_pay_fire && upper_q && guard_rsp_error
                                    && !malformed_reply && !protocol_fault && !fault_now;
    assign dispose_media_error_beat = dispose_media_error_paid ? {1'b0, upper_beat} : '0;
    assign dispose_ack_slot = dispose_ack_valid && slot_q;
    assign dispose_ack_source_epoch = dispose_ack_valid ? source_epoch_q : '0;
    assign dispose_ack_group_epoch = dispose_ack_valid ? group_epoch_q : '0;
    assign dispose_ack_base = dispose_ack_valid ? held_base : '0;
    assign dispose_ack_end = dispose_ack_valid ? held_end : '0;
    assign dispose_ack_prior_mask = dispose_ack_valid ? dispose_prior_mask_q : '0;
    assign dispose_ack_current_mask = dispose_ack_valid ? snapshot_valid_q : '0;
    always_ff @(posedge clk) begin
        if (reset) begin
            disposed_q <= 1'b0;
            dispose_ack_q <= 1'b0;
            dispose_prior_mask_q <= '0;
        end else if (dispose_taken) begin
            disposed_q <= 1'b1;
            dispose_ack_q <= 1'b1;
            dispose_prior_mask_q <= snapshot_valid_q;
        end else if (dispose_ack_valid && dispose_ack_ready) begin
            dispose_ack_q <= 1'b0;
        end
    end

'''+a)
    a='''            end else if (snapshot_fill_fire) begin
                snapshot_valid_q[upper_q] <= 1'b1;'''
    put(a,'''            end else if (dispose_taken) begin
                snapshot_valid_q <= '0;
'''+a)
    a='''    assert property (@(posedge clk) disable iff (reset)
        scope_read_error |-> !demand_fire);'''
    put(a,'''    assert property (@(posedge clk) disable iff (reset)
        dispose_media_error_paid |-> guard_pay_fire && guard_rsp_valid && guard_rsp_ready
        && guard_rsp_op == READ && guard_rsp_tag == tag_q && guard_rsp_error
        && !guard_rsp_corrected && guard_rsp_data == 0 && owned_scope);
    assert property (@(posedge clk) disable iff (reset)
        dispose_taken |-> idle && owned_scope && media_error_q && !client_req_valid
        && !guard_rsp_valid && !open_take && !close_take && !snapshot_fill_fire);
    assert property (@(posedge clk) disable iff (reset)
        dispose_taken |=> dispose_ack_valid && disposed && scope_active && scope_read_error
        && dispose_ack_prior_mask == 2'b01 && dispose_ack_current_mask == 0);
    assert property (@(posedge clk) disable iff (reset)
        dispose_ack_valid && !dispose_ack_ready |=> dispose_ack_valid
        && $stable({dispose_ack_slot,dispose_ack_source_epoch,dispose_ack_group_epoch,
                    dispose_ack_base,dispose_ack_end,dispose_ack_prior_mask,dispose_ack_current_mask}));
    assert property (@(posedge clk) disable iff (reset)
        disposed |-> scope_active && scope_read_error && !close_take && !open_take
        && !demand_fire && !dispose_taken && snapshot_valid_mask == 0);
'''+a)
    inverse=text
    for a,b in reversed(edits):
        if inverse.count(b)!=1:
            raise ValueError('nonunique inverse disposal')
        inverse=inverse.replace(b,a,1)
    if inverse.encode('utf-8')!=raw:
        raise ValueError('source inverse failure')
    return text.encode('utf-8'),len(edits)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('out',type=Path)
    a=p.parse_args()
    data,n=project(a.source.read_bytes())
    with a.out.open('xb') as f:
        f.write(data)
    print(json.dumps({'input':SHA,'output':sha256(data).hexdigest(),'edits':n,'inverse':True},sort_keys=True))

if __name__=='__main__':
    main()
