#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Measure the real dispatch seam with a symmetric test-only stall."""
import argparse
from hashlib import sha256
from pathlib import Path

ROLES={
    "guard":"1177e6621e700e3a75475d7aae813cc5a47f12f39367552baa19c2acf7c3d62e",
    "bank":"370edeed2aae22f9f63fa5f1580382c85fd84aa7b4bc0ddbd22281ee11b557c0",
    "board":"31c6b73be50dd07a2e087a15c7037c209a3a9e35c6fd98d7310792a0beb928e7",
    "driver":"d2f5a9c668462b551b9487f661fea01351a7e22597dee44bb8e967338fbf040a",
}

def apply(text,pairs):
    for old,new in pairs:
        if text.count(old)!=1: raise ValueError(f"unknown exact dispatch role {old!r}")
        changed=text.replace(old,new,1)
        if changed.count(new)!=1 or changed.replace(new,old,1)!=text:
            raise ValueError("non-reversible dispatch observation projection")
        text=changed
    return text

def guard(text):
    # Proof-only variant: both genuine endpoints can accept or neither can.
    # The tracked implementation itself has no injected gates or state.
    return apply(text,(
        ("    assign dispatch_ready = child_publish_ready;",
         """    logic p205_dv_enabled;
    logic [3:0] p205_dv_count;
    initial p205_dv_enabled = ($test$plusargs("p205-real-dispatch-hold") != 0);
    wire p205_dv_selected = p205_dv_enabled && (dispatch_ticket === 64'd576);
    wire p205_dv_permit = !p205_dv_selected || (p205_dv_count >= 4'd8);
    wire p205_dv_held = (dispatch_valid === 1'b1) && !p205_dv_permit;
    always_ff @(posedge clk) begin
        if (reset === 1'b1) p205_dv_count <= '0;
        else if ((reset === 1'b0) && p205_dv_held) p205_dv_count <= p205_dv_count + 4'd1;
    end
    assign dispatch_ready = child_publish_ready && p205_dv_permit;"""),
        (".publish_valid(dispatch_valid), .publish_ready(child_publish_ready),",
         ".publish_valid(dispatch_valid && p205_dv_permit), .publish_ready(child_publish_ready),"),
    ))

def bank(text):
    return apply(text,(
        ("    parameter bit EXPORT_RETIRE_OBSERVATION = 1'b0\n) (",
         "    parameter bit EXPORT_RETIRE_OBSERVATION = 1'b0,\n    parameter bit EXPORT_DISPATCH_OBSERVATION = 1'b0\n) ("),
        ("    output wire [31:0] retire_obs_epoch\n);",
         """    output wire [31:0] retire_obs_epoch,
    output wire dispatch_obs_valid,
    output wire dispatch_obs_ready,
    output wire [63:0] dispatch_obs_ticket,
    output wire [31:0] dispatch_obs_epoch,
    output wire [7:0] dispatch_obs_tag
);"""),
        ("        .EXPORT_RETIRE_OBSERVATION(EXPORT_RETIRE_OBSERVATION)\n    ) host (",
         """        .EXPORT_RETIRE_OBSERVATION(EXPORT_RETIRE_OBSERVATION),
        .EXPORT_DISPATCH_OBSERVATION(EXPORT_DISPATCH_OBSERVATION)
    ) host ("""),
        ("        .retire_obs_fire, .retire_obs_nonreusable, .retire_obs_ticket, .retire_obs_epoch\n",
         """        .retire_obs_fire, .retire_obs_nonreusable, .retire_obs_ticket, .retire_obs_epoch,
        .dispatch_obs_valid, .dispatch_obs_ready, .dispatch_obs_ticket, .dispatch_obs_epoch, .dispatch_obs_tag
"""),
    ))

def board(text):
    return apply(text,(
        ("    output wire p204_retire_obs_fire, p204_retire_obs_nonreusable,",
         """    output wire p205_dispatch_obs_valid, p205_dispatch_obs_ready, p205_dv_held,
    output wire [63:0] p205_dispatch_obs_ticket,
    output wire [31:0] p205_dispatch_obs_epoch,
    output wire [7:0] p205_dispatch_obs_tag,
    output wire p204_retire_obs_fire, p204_retire_obs_nonreusable,"""),
        ("        .EXPORT_RETIRE_OBSERVATION(1'b1)\n    ) u_banked (",
         "        .EXPORT_RETIRE_OBSERVATION(1'b1), .EXPORT_DISPATCH_OBSERVATION(1'b1)\n    ) u_banked ("),
        ("        .retire_obs_ticket(p204_retire_obs_ticket), .retire_obs_epoch(p204_retire_obs_epoch),",
         """        .retire_obs_ticket(p204_retire_obs_ticket), .retire_obs_epoch(p204_retire_obs_epoch),
        .dispatch_obs_valid(p205_dispatch_valid_from_queue), .dispatch_obs_ready(p205_dispatch_obs_ready),
        .dispatch_obs_ticket(p205_dispatch_obs_ticket), .dispatch_obs_epoch(p205_dispatch_obs_epoch),
        .dispatch_obs_tag(p205_dispatch_obs_tag),"""),
        ("    wire old_routes_quiet = (warm_post_route === 1'b1)",
         """    wire p205_dispatch_valid_from_queue;
    assign p205_dispatch_obs_valid = p205_dispatch_valid_from_queue;
    assign p205_dv_held = u_banked.host.queue.p205_dv_held;
    wire old_routes_quiet = (warm_post_route === 1'b1)"""),
        ("        && !p203_stage_obs_valid && !u_banked.host.queue.dispatch_valid && !raw_host_valid",
         "        && !p203_stage_obs_valid && !p205_dispatch_obs_valid && !raw_host_valid"),
        ('''        .dispatch_valid(u_banked.host.queue.dispatch_valid), .dispatch_ready(u_banked.host.queue.dispatch_ready),
        .dispatch_ticket(u_banked.host.queue.dispatch_ticket), .dispatch_epoch(u_banked.host.queue.dispatch_epoch),
        .dispatch_tag(u_banked.host.queue.desc.tag),''',
         '''        .dispatch_valid(p205_dispatch_obs_valid), .dispatch_ready(p205_dispatch_obs_ready),
        .dispatch_ticket(p205_dispatch_obs_ticket), .dispatch_epoch(p205_dispatch_obs_epoch),
        .dispatch_tag(p205_dispatch_obs_tag),'''),
        ('''    assign actual_dispatch_ticket = u_banked.host.queue.dispatch_ticket;
    assign actual_dispatch_epoch = u_banked.host.queue.dispatch_epoch;''',
         '''    assign actual_dispatch_ticket = p205_dispatch_obs_ticket;
    assign actual_dispatch_epoch = p205_dispatch_obs_epoch;'''),
    ))

def driver(text):
    return apply(text,(
        ("    unsigned retire_probe_fire=0, retire_probe_nonreusable=0;",
         """    unsigned retire_probe_fire=0, retire_probe_nonreusable=0;
    bool dispatch_observation_probe=false;
    unsigned dispatch_held_samples=0, dispatch_observed_take=0;"""),
        ('''            if(m=="stock-retire-observed") retire_observation_probe=true;''',
         '''            if(m=="dispatch-observation-hold") dispatch_observation_probe=true;
            if(m=="stock-retire-observed") retire_observation_probe=true;'''),
        ('''               m=="stock-nonreusable-observed") {''',
         '''               m=="stock-nonreusable-observed"||m=="dispatch-observation-hold") {'''),
        ('''    void observe_fifth_post() {
        if(d.fourth_post_valid&&d.fourth_post_ready) {''',
         '''    void observe_fifth_post() {
        if(dispatch_observation_probe&&d.p205_dv_held) {
            check(current&&current->ticket()==576&&d.p205_dispatch_obs_valid&&
                  !d.p205_dispatch_obs_ready&&d.p205_dispatch_obs_ticket==current->ticket()&&
                  d.p205_dispatch_obs_epoch==current->epoch()&&d.p205_dispatch_obs_tag==current->tag,
                  "held genuine dispatch VALID or its immutable tuple was lost on public observation");
            check(!(d.ledger_dispatched&1u)&&!d.dispatch_owed&&!d.lease_valid&&!p.launch,
                  "held original dispatch granted ledger credit or a service lease before actual acceptance");
            ++dispatch_held_samples;
        }
        if(dispatch_observation_probe&&d.p205_dispatch_obs_valid&&d.p205_dispatch_obs_ready&&
           d.p205_dispatch_obs_ticket==576) {
            check(dispatch_held_samples==8&&!dispatch_observed_take&&current&&
                  d.p205_dispatch_obs_epoch==current->epoch()&&d.p205_dispatch_obs_tag==current->tag&&
                  !(d.ledger_dispatched&1u)&&!d.dispatch_owed,
                  "resumed raw dispatch did not pay the exact held first original instance");
            ++dispatch_observed_take;
        }
        if(d.fourth_post_valid&&d.fourth_post_ready) {'''),
        ('        std::cout<<"PASS p198_rearmed_scoped_post checks="<<checks<<" cycles="<<cycles',
         '''        if(dispatch_observation_probe)
            check(dispatch_held_samples==8&&dispatch_observed_take==1&&fifth_host_retires==2,
                  "real dispatch proof did not execute hold, one take, and both original retirements");
        std::cout<<"PASS p198_rearmed_scoped_post checks="<<checks<<" cycles="<<cycles'''),
        ('''                     <<" first_nonreusable="<<retire_probe_nonreusable<<" original_retires="<<fifth_host_retires<<'\\n';
        d.final();''',
         '''                     <<" first_nonreusable="<<retire_probe_nonreusable<<" original_retires="<<fifth_host_retires<<'\\n';
        if(dispatch_observation_probe) {
            std::cout<<"P205_DISPATCH_OBSERVATION_PASS held_samples="<<dispatch_held_samples
                     <<" accepted="<<dispatch_observed_take<<" original_retires="<<fifth_host_retires<<'\\n';
        }
        d.final();'''),
    ))

def main():
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument("--role",required=True,choices=ROLES)
    parser.add_argument("--source",required=True,type=Path)
    parser.add_argument("--out",required=True,type=Path)
    args=parser.parse_args()
    raw=args.source.read_bytes()
    if sha256(raw).hexdigest()!=ROLES[args.role]:
        raise ValueError(f"unknown measured dispatch role: {args.role}")
    selected={"guard":guard,"bank":bank,"board":board,"driver":driver}[args.role](raw.decode())
    with args.out.open("xb") as out:
        out.write(selected.encode())

if __name__=="__main__":
    main()
