#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Score actual two-generation debt against the unchanged P188 actor and RTL."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="768694013145396a09b65a673e541c1c44c87d5537eecb0876363114c1ecfe9f"

def one(s,a,b):
    if s.count(a)!=1:raise ValueError(f"unbound driver role {a!r}")
    z=s.replace(a,b,1)
    if z.count(b)!=1 or z.replace(b,a,1)!=s:raise ValueError("non-reversible driver splice")
    return z

def project(s):
    s=one(s,"    unsigned typed_offers=0, typed_stage=0, typed_jobs=0, typed_retired=0;",
"""    unsigned typed_offers=0, typed_stage=0, typed_jobs=0, typed_retired=0;
    unsigned ledger_arms=0, ledger_drains=0, ledger_previous_seal_held=0;
    bool ledger_drain_last=false;
    bool lost_retire_control=false;
    unsigned injected_retire_controls=0;""")
    s=one(s,'            if(m=="warm-cmp-error") warm_cmp_error=true;',
          '''            if(m=="warm-cmp-error") warm_cmp_error=true;
            if(m=="lost-retire-control") lost_retire_control=true;''')
    s=one(s,'        d.warm_post_allow_lo_b=0;d.warm_post_allow_hi_b=0;',
          '''        d.warm_post_allow_lo_b=0;d.warm_post_allow_hi_b=0;
        d.fixture_hide_ledger_retire=0;''')
    s=one(s,'''            d.rsp_ready=1;
            wait([&] { return p.outer==1; },"first new original host report never paid");
            d.rsp_ready=0;''','''            if(lost_retire_control) {
                d.fixture_hide_ledger_retire=1;
                ++injected_retire_controls;
            }
            d.rsp_ready=1;
            wait([&] { return p.outer==1; },"first new original host report never paid");
            d.rsp_ready=0;
            d.fixture_hide_ledger_retire=0;''')
    s=one(s,"    void tick() {","""    void observe_ledger() {
        if(!(lost_retire_control&&injected_retire_controls))
            check(!d.ledger_protocol_fault,"passive generation ledger invented a protocol fault");
        if(d.ledger_generation_fire) {
            check(ledger_arms<2,"unowned third generation");
            if(ledger_arms==1)
                check(d.ledger_booked&&d.ledger_drained&&d.ledger_sealed&&
                      d.ledger_sealed_epoch==provisioning_epoch&&d.ledger_sealed_end_ticket==128&&
                      d.retired_tail==128&&!d.slot_live&&!d.dispatch_owed,
                      "paid successor opened without retaining the actual previous clean frontier");
            else
                check(!d.ledger_booked&&!d.ledger_sealed&&!d.staged_tail&&!d.slot_live,
                      "booked ledger during cold provisioning before actual activation");
            ++ledger_arms;
        } else if(ledger_arms) {
            check(d.ledger_booked&&d.ledger_booked_epoch==(ledger_arms==1?provisioning_epoch:warm_epoch)&&
                  d.ledger_booked_base==128*(ledger_arms-1)&&d.ledger_first_ticket==128*(ledger_arms-1)+64&&
                  d.ledger_last_ticket==128*ledger_arms,
                  "booked scope drifted with offered page or job identity");
        }
        if(d.ledger_drained) {
            check(d.ledger_ingress_seen==3&&d.ledger_stage_seen==3&&d.ledger_ingest_paid==3&&
                  d.ledger_dispatched==3&&d.ledger_host_paid==3&&d.ledger_retire_seen==3&&
                  d.ledger_metadata_paid==10&&!d.ledger_terminal_failed&&!d.slot_live&&!d.dispatch_owed&&
                  d.staged_tail==d.ledger_last_ticket&&d.qualified_tail==d.ledger_last_ticket&&
                  d.retired_tail==d.ledger_last_ticket,
                  "drain was asserted without every genuine acceptance and actual empty frontier");
            if(!ledger_drain_last)++ledger_drains;
        }
        if(ledger_arms==2&&d.ledger_booked_epoch==warm_epoch&&!d.ledger_drained&&
           d.ledger_sealed&&d.ledger_sealed_epoch==provisioning_epoch) {
            check(d.ledger_sealed_end_ticket==128,
                  "historical predecessor certificate drifted during genuine warm work");
            ++ledger_previous_seal_held;
        }
        ledger_drain_last=d.ledger_drained;
    }
    void tick() {""")
    s=one(s,"        observe_post();\n        observe_outer();","        observe_ledger();\n        observe_post();\n        observe_outer();")
    s=one(s,'    void report_p187() {\n        std::cout<<"PASS p188_warm_host',
"""    void report_p187() {
        if(warm_error) {
            check(ledger_arms==1&&ledger_drains==1&&d.ledger_drained&&d.ledger_sealed&&
                  d.ledger_sealed_epoch==provisioning_epoch&&d.ledger_sealed_end_ticket==128&&
                  !d.ledger_terminal_failed,
                  "failed replacement attempted to arm a new ledger and erased older seal");
        } else if(warm_cmp_error) {
            check(ledger_arms==2&&ledger_drains==1&&!d.ledger_drained&&
                  d.ledger_sealed&&d.ledger_sealed_epoch==provisioning_epoch&&d.ledger_sealed_end_ticket==128&&
                  d.ledger_host_paid==1&&!d.ledger_retire_seen&&d.ledger_dispatched==1&&
                  d.ledger_terminal_failed&&ledger_previous_seal_held>=8,
                  "actual attributed failed completion was hidden or granted a new drain");
        } else if(lost_retire_control) {
            check(injected_retire_controls==1&&d.ledger_protocol_fault&&ledger_arms==2&&ledger_drains==1&&
                  !d.ledger_drained&&d.ledger_sealed&&d.ledger_sealed_epoch==provisioning_epoch&&
                  d.ledger_sealed_end_ticket==128&&d.retired_tail==256&&typed_retired==2,
                  "actual stock retire without its observed acceptance incorrectly earned warm seal");
        } else {
            check(ledger_arms==2&&ledger_drains==2&&d.ledger_drained&&d.ledger_sealed&&
                  d.ledger_sealed_epoch==warm_epoch&&d.ledger_sealed_end_ticket==256&&
                  ledger_previous_seal_held>=8&&!d.ledger_terminal_failed,
                  "second modeled generation lacked independent exact drain and historical seal evidence");
        }
        std::cout<<"PASS p189_drain_ledger""")
    s=one(s,r'''<<" typed_jobs="<<typed_jobs<<" typed_retired="<<typed_retired<<'\n';''',
r'''<<" typed_jobs="<<typed_jobs<<" typed_retired="<<typed_retired
                 <<" ledger_arms="<<ledger_arms<<" ledger_drains="<<ledger_drains
                 <<" ledger_historical_cycles="<<ledger_previous_seal_held
                 <<" ledger_sealed_end="<<d.ledger_sealed_end_ticket
                 <<" ledger_attributed_failure="<<unsigned(d.ledger_terminal_failed)<<'\n';''')
    s=one(s,'mode="<<(warm_error?"warm-media":warm_cmp_error?"warm-cmp-error":"warm-ok")',
            'mode="<<(warm_error?"warm-media":warm_cmp_error?"warm-cmp-error":lost_retire_control?"lost-retire-control":"warm-ok")')
    return s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P188 actor driver")
    result=project(raw.decode())
    with a.out.open("x") as f:f.write(result)

if __name__=="__main__":
    main()
