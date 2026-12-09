#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Select original reusable/nonreusable stock retire observations."""
import argparse
from hashlib import sha256
from pathlib import Path

ROLES={
    "bank":"1a397677c0074bad6eb3ebd7908a96c51f897f5310e7031ec0781afd1a5134f2",
    "board":"95dce2b1bba083ed6d3337a9242fd11f5354d037a49fd81fefb3aa4c2e04d28d",
    "driver":"0ad2a413ebc21f660309a36d13e7551ad17f479db015f0f91373ca314a763bff",
}

def apply(text,pairs):
    for old,new in pairs:
        if text.count(old)!=1: raise ValueError(f"unknown exact retirement role {old!r}")
        changed=text.replace(old,new,1)
        if changed.count(new)!=1 or changed.replace(new,old,1)!=text:
            raise ValueError("non-reversible original retirement observation")
        text=changed
    return text

def bank(text):
    return apply(text,(
        ("    parameter bit EXPORT_STAGE_OBSERVATION = 1'b0\n) (",
         "    parameter bit EXPORT_STAGE_OBSERVATION = 1'b0,\n    parameter bit EXPORT_RETIRE_OBSERVATION = 1'b0\n) ("),
        ("    output wire [7:0] stage_obs_tag\n);",
         """    output wire [7:0] stage_obs_tag,
    output wire retire_obs_fire,
    output wire retire_obs_nonreusable,
    output wire [63:0] retire_obs_ticket,
    output wire [31:0] retire_obs_epoch
);"""),
        ("        .WIDE_LMEM_WINDOW(WIDE_LMEM_WINDOW), .EXPORT_STAGE_OBSERVATION(EXPORT_STAGE_OBSERVATION)\n    ) host (",
         """        .WIDE_LMEM_WINDOW(WIDE_LMEM_WINDOW), .EXPORT_STAGE_OBSERVATION(EXPORT_STAGE_OBSERVATION),
        .EXPORT_RETIRE_OBSERVATION(EXPORT_RETIRE_OBSERVATION)
    ) host ("""),
        ("        .protocol_fault, .stage_obs_valid, .stage_obs_ready, .stage_obs_ticket, .stage_obs_epoch, .stage_obs_tag\n",
         """        .protocol_fault, .stage_obs_valid, .stage_obs_ready, .stage_obs_ticket, .stage_obs_epoch, .stage_obs_tag,
        .retire_obs_fire, .retire_obs_nonreusable, .retire_obs_ticket, .retire_obs_epoch
"""),
    ))

def board(text):
    return apply(text,(
        ("    output wire p203_stage_obs_valid, p203_stage_obs_ready,",
         """    output wire p204_retire_obs_fire, p204_retire_obs_nonreusable,
    output wire [63:0] p204_retire_obs_ticket,
    output wire [31:0] p204_retire_obs_epoch,
    output wire p203_stage_obs_valid, p203_stage_obs_ready,"""),
        ('''    assign fourth_original_retire_fire = fourth_route && u_banked.host.queue.retire_valid &&
        u_banked.host.queue.retire_ready;
    assign fourth_original_retire_ticket = fourth_original_retire_fire ? u_banked.host.queue.retire_ticket : '0;
    assign fourth_original_retire_epoch = fourth_original_retire_fire ? u_banked.host.queue.retire_epoch : '0;''',
         '''    wire p204_fire_from_queue;
    assign p204_retire_obs_fire = p204_fire_from_queue;
    assign fourth_original_retire_fire = fourth_route && p204_retire_obs_fire;
    assign fourth_original_retire_ticket = fourth_original_retire_fire ? p204_retire_obs_ticket : '0;
    assign fourth_original_retire_epoch = fourth_original_retire_fire ? p204_retire_obs_epoch : '0;'''),
        ("        .DE_HISTORY_BYTES(512), .HOST_ID(6'h19), .EXPORT_STAGE_OBSERVATION(1'b1)\n    ) u_banked (",
         """        .DE_HISTORY_BYTES(512), .HOST_ID(6'h19), .EXPORT_STAGE_OBSERVATION(1'b1),
        .EXPORT_RETIRE_OBSERVATION(1'b1)
    ) u_banked ("""),
        ("        .stage_obs_ticket(p203_stage_obs_ticket), .stage_obs_epoch(p203_stage_obs_epoch), .stage_obs_tag(p203_stage_obs_tag),",
         """        .stage_obs_ticket(p203_stage_obs_ticket), .stage_obs_epoch(p203_stage_obs_epoch), .stage_obs_tag(p203_stage_obs_tag),
        .retire_obs_fire(p204_fire_from_queue), .retire_obs_nonreusable(p204_retire_obs_nonreusable),
        .retire_obs_ticket(p204_retire_obs_ticket), .retire_obs_epoch(p204_retire_obs_epoch),"""),
        ('''    assign scoped_actual_original_nonreusable = fourth_route &&
        (u_banked.host.queue.retire_valid === 1'b1) &&
        (u_banked.host.queue.retire_reusable === 1'b0) &&
        (u_banked.host.queue.retire_ticket === host_ticket) &&
        (u_banked.host.queue.retire_epoch === host_epoch);''',
         '''    assign scoped_actual_original_nonreusable = fourth_route && p204_retire_obs_nonreusable &&
        (p204_retire_obs_ticket === host_ticket) && (p204_retire_obs_epoch === host_epoch);'''),
        ('''        .retire_fire(!fixture_hide_ledger_retire && u_banked.host.queue.retire_valid
                      && u_banked.host.queue.retire_ready),
        .retire_ticket(u_banked.host.queue.retire_ticket), .retire_epoch(u_banked.host.queue.retire_epoch),''',
         '''        .retire_fire(!fixture_hide_ledger_retire && p204_retire_obs_fire),
        .retire_ticket(p204_retire_obs_ticket), .retire_epoch(p204_retire_obs_epoch),'''),
    ))

def driver(text):
    return apply(text,(
        ("    unsigned stage_hold_samples=0, observed_resumed_stage=0;",
         """    unsigned stage_hold_samples=0, observed_resumed_stage=0;
    bool retire_observation_probe=false, retire_nonreusable_probe=false;
    unsigned retire_probe_fire=0, retire_probe_nonreusable=0;"""),
        ('''            if(m=="stage-observation-hold") stage_hold_probe=true;
            if(m=="fifth-post-ok"||m=="fifth-post-host-error"||m=="post-debt-route-probe"||
               m=="checked-witness-veto"||m=="stage-observation-hold") {''',
         '''            if(m=="stage-observation-hold") stage_hold_probe=true;
            if(m=="stock-retire-observed") retire_observation_probe=true;
            if(m=="stock-nonreusable-observed") {
                retire_observation_probe=true;retire_nonreusable_probe=true;
            }
            if(m=="fifth-post-ok"||m=="fifth-post-host-error"||m=="post-debt-route-probe"||
               m=="checked-witness-veto"||m=="stage-observation-hold"||m=="stock-retire-observed"||
               m=="stock-nonreusable-observed") {'''),
        ('''                fifth_host_error=m=="fifth-post-host-error";''',
         '''                fifth_host_error=m=="fifth-post-host-error"||retire_nonreusable_probe;'''),
        ('''        d.rsp_ready=1;
        wait([&] { return p.outer==1; },"real fifth first outward result never paid");
        d.rsp_ready=0;''',
         '''        if(retire_observation_probe)
            check(!d.p204_retire_obs_fire&&!d.p204_retire_obs_nonreusable&&
                  !d.p204_retire_obs_ticket&&!d.p204_retire_obs_epoch&&d.rsp_valid&&!d.rsp_ready,
                  "held genuine original host report cannot produce either retirement observation");
        d.rsp_ready=1;
        if(retire_observation_probe) {
            d.clk=0;d.eval();
            if(retire_nonreusable_probe)
                check(!d.p204_retire_obs_fire&&d.p204_retire_obs_nonreusable,
                      "paid nonreusable original result must never expose physical retirement");
            else
                check(d.p204_retire_obs_fire&&!d.p204_retire_obs_nonreusable,
                      "matching reusable original result did not expose true physical retirement");
            check(d.rsp_valid&&d.rsp_ready&&d.p204_retire_obs_ticket==pair[0].ticket()&&
                  d.p204_retire_obs_epoch==pair[0].epoch()&&d.retired_tail==512,
                  "original paid observation has wrong tuple or already-moved tail");
            retire_probe_fire+=unsigned(d.p204_retire_obs_fire);
            retire_probe_nonreusable+=unsigned(d.p204_retire_obs_nonreusable);
        }
        wait([&] { return p.outer==1; },"real fifth first outward result never paid");
        d.rsp_ready=0;
        if(retire_observation_probe) {
            d.clk=0;d.eval();
            check(!d.p204_retire_obs_fire&&!d.p204_retire_obs_nonreusable&&
                  !d.p204_retire_obs_ticket&&!d.p204_retire_obs_epoch,
                  "passive original event incorrectly repeated or retained stale payload");
        }'''),
        ('''                     <<" resumed_stage="<<observed_resumed_stage<<" original_retires="<<fifth_host_retires<<'\\n';
        d.final();''',
         '''                     <<" resumed_stage="<<observed_resumed_stage<<" original_retires="<<fifth_host_retires<<'\\n';
        if(retire_observation_probe)
            std::cout<<"P204_RETIRE_OBSERVATION_PASS first_fire="<<retire_probe_fire
                     <<" first_nonreusable="<<retire_probe_nonreusable<<" original_retires="<<fifth_host_retires<<'\\n';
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
        raise ValueError(f"unknown measured retire role: {args.role}")
    selected={"bank":bank,"board":board,"driver":driver}[args.role](raw.decode())
    with args.out.open("xb") as out:
        out.write(selected.encode())

if __name__=="__main__":
    main()
