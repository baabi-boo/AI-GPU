#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Score original stock dispatch and retirement for the third page."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="6c88275ddf70deb8c97ff08e5a6d35d7a8686062b74ef64648fe2a6c43534262"

class Projection:
    def __init__(self,s):self.s=s
    def replace(self,a,b):
        if self.s.count(a)!=1:raise ValueError(f"unbound third fixture role {a!r}")
        self.s=self.s.replace(a,b,1)

def project(s):
    p=Projection(s);r=p.replace
    r('    bool lost_retire_control=false;',
      '''    bool lost_retire_control=false;
    bool third_run_requested=false, third_original_b_error=false, third_running=false;
    unsigned third_post_paid=0, third_post_books=0, third_aw=0, third_w=0;
    unsigned third_taken=0, third_b=0, third_held_lo=0, third_held_hi=0;
    unsigned third_held_report=0, third_held_host=0, third_seen_jobs=0, third_denials=0;''')
    r('            if(m=="repeat-ok"||m=="repeat-media"||m=="repeat-read-denied") repeat_requested=true;',
      '''            if(m=="repeat-ok"||m=="repeat-media"||m=="repeat-read-denied"||
               m=="third-ok"||m=="third-host-error") repeat_requested=true;
            if(m=="third-ok"||m=="third-host-error") third_run_requested=true;
            if(m=="third-host-error") third_original_b_error=true;''')
    r('        d.warm_post_allow_lo_b=0;d.warm_post_allow_hi_b=0;',
      '''        d.warm_post_allow_lo_b=0;d.warm_post_allow_hi_b=0;
        d.third_post_valid=0;d.third_post_rsp_ready=0;d.third_post_page_epoch=0;
        d.third_post_allow_lo_b=0;d.third_post_allow_hi_b=0;''')
    r('''            const auto exact=completion();
            if(warm_active) {''',
      '''            const auto exact=completion();
            if(third_running) {
                check(d.third_host_allow&&third_post_paid==1&&third_seen_jobs<2&&
                      exact.original.identity.ticket==(third_seen_jobs==0?320u:384u)&&
                      exact.original.identity.epoch==current->epoch()&&
                      exact.original.identity.tag==current->tag&&
                      exact.service.committed_bytes[0]==20&&exact.service.committed_bytes[2]==20&&
                      exact.service.aggregate_notified_mask==selected,
                      "third original detailed result lost paid scope, identity or committed service");
                ++third_seen_jobs;
            } else if(warm_active) {''')
    r('        observe_post();\n        observe_outer();','        observe_post();\n        observe_third_post();\n        observe_outer();')
    r('    void observe_host() {',
      '''    void observe_third_post() {
        check(!d.third_episode_fault,"third episode reported an unexpected ownership fault");
        if(d.third_post_valid&&d.third_post_ready) {
            check(third_running&&d.third_route&&d.third_post_page_epoch==repeat_epoch&&
                  !third_post_books&&d.staged_tail==384&&d.qualified_tail==256&&d.retired_tail==256&&
                  d.ledger_ingest_paid==3&&d.ledger_metadata_paid==10&&d.slot_live==3,
                  "third POST used a stale page or unpaid stage");
            ++third_post_books;
        }
        if(d.third_post_aw_fire) {
            check(third_post_books==1&&third_aw<2&&third_b==third_aw&&
                  d.third_post_awaddr==(third_aw==0?0x120:0x124),
                  "third exclusive writer lost exact lower/upper address order");
            ++third_aw;
        }
        if(d.third_post_w_fire) {
            check(third_post_books==1&&third_w<2&&third_b==third_w&&d.third_post_wstrb==15&&
                  d.third_post_wdata==(third_w==0?384:0),
                  "third exclusive writer lost full-strobe lower384/upper0 data");
            ++third_w;
        }
        if(d.third_post_writer_taken) {
            check(third_taken<2&&third_aw==third_taken+1&&third_w==third_taken+1&&
                  d.third_post_writer_taken_kind==(third_taken==0?7:5),
                  "third writer had no actual accepted AW/W");
            ++third_taken;
        }
        if(d.third_post_stock_b_visible) {
            check(third_b<2&&third_aw==third_b+1&&third_w==third_b+1&&
                  !d.third_post_stock_bresp,"not an authentic stock third POST B");
            if(d.third_post_stock_b_paid) {
                check(third_taken==third_b+1,"third B paid before actual lower/upper join");
                ++third_b;
            } else if(third_b==0) {
                check(!p.launch&&d.qualified_tail==256&&total.launches==4,
                      "third lower-only visible B issued warm dispatch");
                ++third_held_lo;
            } else {
                check(d.qualified_tail==384||d.qualified_tail==256,"unowned third qualified frontier");
                ++third_held_hi;
            }
        }
        if(d.third_post_rsp_valid) {
            check(third_b==2&&d.qualified_tail==384&&d.retired_tail==256&&
                  !d.third_host_allow&&d.third_post_rsp_page_epoch==repeat_epoch&&
                  !d.third_post_rsp_status&&d.third_post_rsp_paid_mask==3&&
                  !d.third_post_rsp_lo_bresp&&!d.third_post_rsp_hi_bresp,
                  "typed third result not bound to both actual responses");
            if(d.third_post_rsp_ready)++third_post_paid;
            else ++third_held_report;
        }
        if(d.third_host_seen&&!d.third_host_allow) {
            check(!d.rsp_valid&&d.retired_tail==256&&d.slot_live==3,
                  "original third host retirement leaked before exact POST pay");
            ++third_held_host;
        }
    }
    void observe_host() {''')
    r('''            repeat_active=true;
            if(repeat_read_fault)''',
      '''            if(third_run_requested) {
                d.third_post_page_epoch=repeat_epoch;d.third_post_valid=1;
                hold(hold_edges);
                check(!d.third_post_ready&&!third_post_books&&!third_aw&&!third_w,
                      "unstaged third generation booked optional POST");
                d.third_post_valid=0;
                ++third_denials;
            }
            repeat_active=true;
            if(repeat_read_fault)''')
    r('''        check(meta_wr_cfgs==1&&meta_wr_paid==1&&total.outer==4&&cmp_b==8&&post_commands==1,
              "repeat touched older writer, host receipts or split POST");
    }
''',
      '''        check(meta_wr_cfgs==1&&meta_wr_paid==1&&total.outer==4&&cmp_b==8&&post_commands==1,
              "repeat touched older writer, host receipts or split POST");
        if(third_run_requested) dispatch_third(jobs3);
    }

    void dispatch_third(const std::array<Job,2>& pair) {
        third_running=true;
        d.third_post_page_epoch=warm_epoch;d.third_post_valid=1;
        hold(hold_edges);
        check(!d.third_post_ready&&!third_post_books&&!third_aw&&!third_w,
              "old generation could book third POST");
        d.third_post_valid=0;
        ++third_denials;
        begin(pair[0]);
        d.third_post_page_epoch=repeat_epoch;d.third_post_valid=1;
        wait([&] { return third_post_books==1; },"actual third POST not booked");
        d.third_post_valid=0;
        wait([&] { return d.third_post_stock_b_visible; },"no true third LO B");
        hold(hold_edges);
        check(third_b==0&&third_aw==1&&third_w==1&&third_held_lo>=hold_edges&&!p.launch,
              "third LO hold accidentally booked HI or original work");
        d.third_post_allow_lo_b=1;
        wait([&] { return third_b==1; },"third LO must pay before HI");
        wait([&] { return d.third_post_stock_b_visible; },"no genuine third HI B");
        wait([&] { return p.launch==1; },"stock did not launch from the authentic third HI commit");
        check(third_b==1&&d.qualified_tail==384&&d.retired_tail==256&&
              !d.third_post_rsp_valid&&!d.third_host_allow,
              "third stock HI commit mistaken for B payment or retirement");
        wait([&] { return flight&&flight->port==2&&flight->ordinal==0&&flight->cas; },
             "third job never reached its real separate payload memory");
        hold(3);flight->due=cycles;
        deliver_ctas();
        wait([&] { return cmp_b==9&&cmp_phase==CmpPhase::B; },
             "third original completion write did not owe its own second B");
        hold(hold_edges);
        check(!d.third_host_seen&&!d.rsp_valid&&d.retired_tail==256,
              "third original host offer escaped while its own B was held");
        fail_transport=third_original_b_error;
        allow_second=true;
        wait([&] { return cmp_b==10; },"third original second B never paid");
        wait([&] { return d.third_host_seen; },"no actual pending third original host result");
        hold(hold_edges);
        check(!d.rsp_valid&&!d.third_post_rsp_valid&&d.retired_tail==256&&third_held_hi>=hold_edges,
              "third host/report escaped real unpaid HI B");
        d.third_post_allow_hi_b=1;
        wait([&] { return d.third_post_rsp_valid; },"third typed POST result never appeared");
        hold(hold_edges);
        check(!d.rsp_valid&&!d.third_host_allow&&d.third_host_seen&&
              third_held_report>=hold_edges&&third_held_host>=2*hold_edges,
              "third host result escaped held typed POST receipt");
        d.third_post_rsp_ready=1;
        wait([&] { return third_post_paid==1; },"third typed POST result never paid");
        d.third_post_rsp_ready=0;
        wait([&] { return d.rsp_valid; },"actual third accepted POST did not release older original host debt");
        hold(hold_edges);
        check(d.retired_tail==256&&p.outer==0&&d.rsp_valid,
              "unaccepted third original result retired or withdrew");
        d.rsp_ready=1;
        wait([&] { return p.outer==1; },"half of third pair's original host report did not pay");
        d.rsp_ready=0;
        if(third_original_b_error) {
            hold(hold_edges);
            check(d.ledger_terminal_failed&&d.ledger_host_paid==1&&!d.ledger_retire_seen&&!d.ledger_drained&&
                  d.ledger_sealed_end_ticket==256&&d.queue_parked&&d.dispatch_owed&&d.retired_tail==256&&
                  d.slot_live==3&&total.launches==5&&total.outer==5&&cmp_b==10&&cmp_store==9&&third_seen_jobs==1,
                  "actual failed third original B lost prior history or released its slot/younger job");
            return;
        }
        check(!d.queue_parked&&d.retired_tail==320&&d.slot_live==2&&!d.dispatch_owed&&d.ledger_retire_seen==1,
              "first third-page owner did not actually retire or wrongly retired younger");
        begin(pair[1]);
        wait([&] { return p.launch==1; },"no actual second third-page stock dispatch");
        wait([&] { return flight&&flight->port==2&&flight->ordinal==0&&flight->cas; },
             "second third-page payload never hit actual stock memory");
        hold(3);flight->due=cycles;
        deliver_ctas();
        wait([&] { return cmp_b==11&&cmp_phase==CmpPhase::B; },
             "second third-page completion lacked a matched second B");
        take_after_second();
        current=nullptr;
        for(unsigned c=0;c<3;++c) for(auto row:stock_rows) stock(c,row,false);
        check(d.staged_tail==384&&d.qualified_tail==384&&d.retired_tail==384&&!d.slot_live&&
              !d.dispatch_owed&&d.ledger_drained&&d.ledger_sealed_end_ticket==384&&
              total.outer==6&&total.launches==6&&total.commit==60&&total.stock_read==81&&
              cmp_b==12&&cmp_store==12&&third_seen_jobs==2,
              "third genuine final stock seal, local bytes or original completion counts differ");
    }
''')
    r('PASS p190_repeat_metadata','PASS p191_third_post')
    r('repeat_requested?"repeat-ok":"warm-ok"',
      'third_original_b_error?"third-host-error":third_run_requested?"third-ok":repeat_requested?"repeat-ok":"warm-ok"')
    r(r'''<<" staged_tail="<<d.staged_tail<<" qualified_tail="<<d.qualified_tail<<'\n';''',
      r'''<<" staged_tail="<<d.staged_tail<<" qualified_tail="<<d.qualified_tail
                 <<" third_posts="<<third_post_paid<<" third_post_aw="<<third_aw<<" third_post_b="<<third_b
                 <<" third_held_lo="<<third_held_lo<<" third_held_hi="<<third_held_hi
                 <<" third_held_result="<<third_held_report<<" third_held_host="<<third_held_host
                 <<" third_denials="<<third_denials<<" third_jobs="<<third_seen_jobs<<'\n';''')
    return p.s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args();r=a.source.read_bytes()
    if sha256(r).hexdigest()!=PIN:raise ValueError("changed exact P190 mounted driver")
    text=project(r.decode())
    with a.out.open("x") as f:f.write(text)

if __name__=="__main__":
    main()
