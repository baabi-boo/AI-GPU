#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Distinguish prospective capture, original rotate take and real activation."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="8f259202c8cd5bc9d3e3de9f405453c21f4dc852b49fcd6dfd5191fc8e2494c8"

class Projection:
    def __init__(self,s):self.s=s
    def one(self,a,b):
        if self.s.count(a)!=1:raise ValueError(f"unbound allocator driver role {a!r}")
        self.s=self.s.replace(a,b,1)
    def many(self,a,b,n):
        if self.s.count(a)!=n:raise ValueError(f"unbound repeated role {a!r}")
        self.s=self.s.replace(a,b)

def project(s):
    p=Projection(s);r=p.one
    r('    unsigned typed_third_retired=0,typed_third_hosts=0,typed_third_post=0,typed_third_allow=0;',
      '''    unsigned typed_third_retired=0,typed_third_hosts=0,typed_third_post=0,typed_third_allow=0;
    unsigned alloc_requests=0,alloc_lowers=0,alloc_denials=0,alloc_generations_seen=0;
    unsigned alloc_prior_b_held=0;
    static constexpr std::uint64_t alloc_meta_start=0x8000,alloc_meta_end=0x8100;''')
    r('    void ax_write(unsigned addr, unsigned data, unsigned mask=15) {',
      '    void ax_write(unsigned addr, unsigned data, unsigned mask=15, bool pay=true) {')
    r('        d.ax_bready=1; tick(); d.ax_bready=0; d.ax_wstrb=15;',
      '''        if(pay) { d.ax_bready=1; tick(); d.ax_bready=0; }
        d.ax_wstrb=15;''')
    r('        ax_write(0x124,0);',
      '        ax_write(0x124,0,15,false);  // Real stock HI0 B can outlive both original jobs.')
    r('        const auto start=present_warm<warm_api::Rotate>();',
      '''        const auto start=present_warm<warm_api::Rotate>();
        wait([&] { return d.ledger_drained; },"cold original jobs did not drain with stock HI0 B held");
        d.rotate_from_epoch=start.from_epoch;d.rotate_to_epoch=start.to_epoch;
        d.alloc_request_prior_end=128;d.alloc_request_meta_base=alloc_meta_start;
        d.alloc_request_meta_end=alloc_meta_end;d.rotate_valid=1;
        for(unsigned i=0;i<hold_edges;++i) {
            tick();
            check(!d.rotate_ready&&!d.alloc_lower_valid&&!alloc_requests&&!alloc_lowers&&
                  d.ax_bvalid&&!d.ax_bready&&!d.ax_bresp&&!d.warm_post_route&&
                  d.ledger_drained&&d.ledger_sealed&&d.retired_tail==128&&!revoke_offers,
                  "new generation escaped before matching cold HI0 B payment");
            ++alloc_prior_b_held;
        }
        d.rotate_valid=0;
        d.ax_bready=1;tick();d.ax_bready=0;hold(2);
        check(!d.ax_bvalid&&d.warm_post_route&&!alloc_lowers&&!revoke_offers,
              "old cold response or handoff did not settle after actual B pay");''')
    r('    void tick() {',
      '''    void watch_allocator() {
        check(!d.alloc_protocol_fault,"allocator falsely diagnosed a true stock receipt");
        if(d.rotate_valid&&d.rotate_ready) {
            check(!d.alloc_lower_valid&&!d.alloc_prospective_valid&&d.alloc_current_live&&
                  d.alloc_request_prior_end==d.alloc_current_last&&
                  d.rotate_from_epoch==d.alloc_current_epoch&&d.rotate_to_epoch>d.rotate_from_epoch&&
                  d.alloc_request_meta_base==alloc_meta_start&&d.alloc_request_meta_end==alloc_meta_end,
                  "upper capture bypassed the registered lower offer or exact relative window");
            ++alloc_requests;
        }
        if(d.alloc_lower_fire) {
            check(alloc_lowers+1==alloc_requests&&d.alloc_prospective_valid&&
                  d.alloc_lower_from_epoch==d.alloc_prospective_from_epoch&&
                  d.alloc_lower_to_epoch==d.alloc_prospective_to_epoch&&
                  d.alloc_prospective_base==d.alloc_current_last&&
                  d.alloc_prospective_first==d.alloc_prospective_base+64&&
                  d.alloc_prospective_last==d.alloc_prospective_base+128,
                  "real lower owner did not forward exactly the previously captured candidate");
            ++alloc_lowers;
        }
        if(d.alloc_current_valid) {
            const unsigned count=d.alloc_generation_count;
            check(count>=1&&count<=3&&count>=alloc_generations_seen&&count<=alloc_generations_seen+1,
                  "allocated generation count moved without one coherent activation");
            if(count>alloc_generations_seen) {
                const unsigned expected=count==1?provisioning_epoch:count==2?warm_epoch:repeat_epoch;
                check(d.alloc_current_epoch==expected&&d.alloc_current_base==128*(count-1)&&
                      d.alloc_current_first==128*(count-1)+64&&d.alloc_current_last==128*count,
                      "actually paid generation did not install exact current relative bounds");
                if(count>1)
                    check(d.alloc_previous_valid&&d.alloc_previous_base==128*(count-2)&&
                          d.alloc_previous_last==128*(count-1)&&d.alloc_last_report_valid&&
                          d.alloc_last_report_activated&&!d.alloc_last_report_status&&
                          d.alloc_last_report_paid_mask==15&&d.alloc_last_report_revoke_paid&&
                          d.alloc_last_report_install_paid&&d.alloc_last_report_to_epoch==expected,
                          "new paid page lost the genuine retired-scope history");
                ++alloc_generations_seen;
            }
        }
        if(d.publish_valid&&d.publish_ready)
            check(d.alloc_current_live&&d.alloc_stage_allowed&&d.ingest_page_epoch==d.alloc_current_epoch&&
                  (d.stage_ticket==d.alloc_current_first||d.stage_ticket==d.alloc_current_last),
                  "fresh stage left the real current allocator range");
    }
    void tick() {''')
    r('        observe_ledger();\n        observe_post();','        watch_allocator();\n        observe_ledger();\n        observe_post();')
    r("""        d.rotate_valid=0; d.rotate_from_epoch=provisioning_epoch; d.rotate_to_epoch=warm_epoch;""",
      """        d.rotate_valid=0; d.rotate_from_epoch=provisioning_epoch; d.rotate_to_epoch=warm_epoch;
        d.alloc_request_prior_end=0;d.alloc_request_meta_base=alloc_meta_start;d.alloc_request_meta_end=alloc_meta_end;""")
    p.many("        if(d.rotate_valid&&d.rotate_ready) {","        if(d.alloc_lower_fire) {",3)
    # Retain the explicit upper observation introduced above.
    r("""    void watch_allocator() {
        check(!d.alloc_protocol_fault,"allocator falsely diagnosed a true stock receipt");
        if(d.alloc_lower_fire) {""", """    void watch_allocator() {
        check(!d.alloc_protocol_fault,"allocator falsely diagnosed a true stock receipt");
        if(d.rotate_valid&&d.rotate_ready) {""")
    r("check(!repeat_books&&d.repeat_eligible&&d.rotate_from_epoch==warm_epoch&&\n                  d.rotate_to_epoch==repeat_epoch",
      "check(!repeat_books&&d.repeat_eligible&&d.alloc_lower_from_epoch==warm_epoch&&\n                  d.alloc_lower_to_epoch==repeat_epoch")
    r("check(rotate_books==0 && d.rotate_from_epoch==provisioning_epoch &&\n                  d.rotate_to_epoch==warm_epoch",
      "check(rotate_books==0 && d.alloc_lower_from_epoch==provisioning_epoch &&\n                  d.alloc_lower_to_epoch==warm_epoch")
    r("accepted(warm_api::Rotate{d.rotate_from_epoch,d.rotate_to_epoch});",
      "accepted(warm_api::Rotate{d.alloc_lower_from_epoch,d.alloc_lower_to_epoch});")
    r("""        d.rotate_from_epoch=start.from_epoch;d.rotate_to_epoch=start.to_epoch;d.rotate_valid=1;
        wait([&] { return rotate_books==1; },"real warm page rotation never booked");
        d.rotate_valid=0;""",
      """        reject_allocator(start.from_epoch,start.to_epoch,192,alloc_meta_start,alloc_meta_end);
        reject_allocator(start.from_epoch,start.to_epoch,128,alloc_meta_start+(1ull<<32),alloc_meta_end+(1ull<<32));
        proposal(start.from_epoch,start.to_epoch,128);
        wait([&] { return rotate_books==1; },"real warm page rotation never booked");""")
    r("""    void deny_repeat(unsigned from) {
        d.rotate_from_epoch=from;d.rotate_to_epoch=repeat_epoch;d.rotate_valid=1;""",
      """    void proposal(unsigned from,unsigned to,std::uint64_t prior_end) {
        const auto before=alloc_requests;
        d.rotate_from_epoch=from;d.rotate_to_epoch=to;d.alloc_request_prior_end=prior_end;
        d.alloc_request_meta_base=alloc_meta_start;d.alloc_request_meta_end=alloc_meta_end;
        d.rotate_valid=1;
        wait([&] { return alloc_requests==before+1; },"validated upper proposal never booked");
        d.rotate_valid=0;
    }
    void reject_allocator(unsigned from,unsigned to,std::uint64_t prior_end,
                          std::uint64_t lo,std::uint64_t hi) {
        const auto before=alloc_requests, lower=alloc_lowers;
        d.rotate_from_epoch=from;d.rotate_to_epoch=to;d.alloc_request_prior_end=prior_end;
        d.alloc_request_meta_base=lo;d.alloc_request_meta_end=hi;d.rotate_valid=1;
        hold(hold_edges);
        check(!d.rotate_ready&&!d.alloc_lower_valid&&alloc_requests==before&&alloc_lowers==lower,
              "malformed or unsupported proposed window escaped to the stock lifecycle");
        d.rotate_valid=0;
        ++alloc_denials;
    }
    void deny_repeat(unsigned from) {
        d.rotate_from_epoch=from;d.rotate_to_epoch=repeat_epoch;d.rotate_valid=1;
        d.alloc_request_prior_end=d.alloc_current_last;
        d.alloc_request_meta_base=alloc_meta_start;d.alloc_request_meta_end=alloc_meta_end;""")
    r("""        d.rotate_from_epoch=warm_epoch;d.rotate_to_epoch=repeat_epoch;d.rotate_valid=1;
        wait([&] { return repeat_books==1; },"verified old page did not hand off its exact new owner");
        d.rotate_valid=0;""",
      """        proposal(warm_epoch,repeat_epoch,256);
        wait([&] { return repeat_books==1; },"verified old page did not hand off its exact new owner");""")
    r("""        if(third_run_requested) dispatch_third(jobs3);
    }""",
      """        if(third_run_requested) {
            dispatch_third(jobs3);
            if(!third_original_b_error)
                reject_allocator(repeat_epoch,repeat_epoch+1,384,alloc_meta_start,alloc_meta_end);
        }
    }""")
    r('        std::cout<<"PASS p192_typed_third',
      '''        const unsigned expected_gen=warm_error?1u:repeat_media?2u:repeat_requested?3u:2u;
        const unsigned expected_rot=repeat_requested?2u:1u;
        check(alloc_requests==expected_rot&&alloc_lowers==expected_rot&&
              alloc_generations_seen==expected_gen&&d.alloc_current_last==128u*expected_gen,
              "allocator credited a missing activation or extra unsupported lower command");
        if(warm_error||repeat_media)
            check(d.alloc_last_report_valid&&!d.alloc_last_report_activated&&d.alloc_last_report_status==3&&
                  d.alloc_last_report_paid_mask==3,
                  "genuine rejected generation head was not retained as a paid failure");
        std::cout<<"PASS p193_generation_allocator''')
    r(r'''<<" typed_new_retired="<<typed_third_retired<<'\n';''',
      r'''<<" typed_new_retired="<<typed_third_retired<<" alloc_requests="<<alloc_requests
                 <<" alloc_lowers="<<alloc_lowers<<" alloc_denials="<<alloc_denials
                 <<" alloc_prior_b_held="<<alloc_prior_b_held
                 <<" alloc_generations="<<alloc_generations_seen<<" alloc_current_last="<<d.alloc_current_last
                 <<" alloc_last_activated="<<unsigned(d.alloc_last_report_activated)<<'\n';''')
    return p.s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P192 typed driver")
    text=project(raw.decode())
    with a.out.open("x") as f:f.write(text)

if __name__=="__main__":
    main()
