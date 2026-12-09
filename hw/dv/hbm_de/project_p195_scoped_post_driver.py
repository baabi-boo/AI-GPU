#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Watch a real fourth stock POST and original host completion, separately."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="fd971d651bce22ef88ae5e86317e2c2a2d653d3fb384965243e1f9783f9b397c"

def project(s):
    def edit(a,b):
        nonlocal s
        if s.count(a)!=1:raise ValueError(f"unbound P194 host role {a!r}")
        s=s.replace(a,b,1)
    edit("    bool fourth_requested=false,fourth_scope=false,fourth_active=false,fourth_media=false,fourth_read_fault=false;",
         """    bool fourth_requested=false,fourth_scope=false,fourth_active=false,fourth_media=false,fourth_read_fault=false;
    bool fourth_post_requested=false,fourth_host_error=false,fourth_running=false;
    unsigned fourth_post_books=0,fourth_aw=0,fourth_w=0,fourth_takes=0,fourth_b=0,fourth_post_paid=0;
    unsigned fourth_held_lo=0,fourth_held_hi=0,fourth_held_report=0,fourth_held_host=0,fourth_denials=0;
    unsigned fourth_hosts=0,fourth_host_retires=0;""")
    edit("""            if(third_running) {
                check(d.third_host_allow""",
         """            if(fourth_running) {
                check(d.fourth_post_host_allowed&&fourth_post_paid==1&&fourth_hosts<2&&
                      exact.original.identity.ticket==(fourth_hosts==0?448u:512u)&&
                      exact.original.identity.epoch==current->epoch()&&exact.original.identity.tag==current->tag&&
                      exact.service.committed_bytes[0]==20&&exact.service.committed_bytes[1]==0&&
                      exact.service.committed_bytes[2]==20&&exact.service.aggregate_notified_mask==selected,
                      "fourth outward original detailed result lost the paid scoped route or committed service bytes");
                ++fourth_hosts;
            } else if(third_running) {
                check(d.third_host_allow""")
    edit("                  !d.dxa_cmd_oob_fill && !d.dxa_cmd_swizzle",
         """                  d.dxa_cmd_oob_fill==(current->fourth_page?(current->slot_b()?0x31u:0x23u):0u) &&
                  !d.dxa_cmd_swizzle""")
    edit("        observe_third_post();\n        observe_outer();",
         "        observe_third_post();\n        observe_fourth_post();\n        observe_outer();")
    edit("""            const auto status=expected_status();
            hold(hold_edges);""",
         """            const auto status=expected_status();
            if(fourth_post_requested&&fourth_scope&&j.slot_b()&&status==0) {
                d.fourth_post_valid=1;d.fourth_post_page_epoch=fourth_epoch;d.fourth_post_expected_end=512;
                hold(hold_edges);
                check(d.staged_tail==512&&d.ingress_report_valid&&!d.ingress_ready_to_report&&
                      d.ledger_ingest_paid==1&&!d.fourth_post_ready&&!fourth_post_books&&!fourth_aw&&!fourth_w&&
                      d.fourth_actual_stock_tail==384,
                      "unpaid second checked intake authorized a scoped POST");
                d.fourth_post_valid=0;++fourth_denials;
            }
            hold(hold_edges);""")
    edit('            if(m=="fourth-media") fourth_media=true;',
         '''            if(m=="fourth-post-ok"||m=="fourth-post-host-error") {
                fourth_requested=true; repeat_requested=true; third_run_requested=true;
                fourth_post_requested=true; fourth_host_error=m=="fourth-post-host-error";
            }
            if(m=="fourth-media") fourth_media=true;''')
    edit("        d.third_post_valid=0;d.third_post_rsp_ready=0;d.third_post_page_epoch=0;",
         """        d.third_post_valid=0;d.third_post_rsp_ready=0;d.third_post_page_epoch=0;
        d.fourth_post_valid=0;d.fourth_post_rsp_ready=0;d.fourth_post_page_epoch=0;
        d.fourth_post_expected_end=0;d.fourth_post_allow_lo_b=0;d.fourth_post_allow_hi_b=0;""")
    edit('              "fourth page attempted unimplemented fourth POST, dispatch or retirement");',
         '''              "fourth stage accidentally issued a POST before explicit typed admission");
        if(fourth_post_requested) dispatch_fourth(next);''')
    edit("    void report_p187() {",DRIVER_FUNCS+"    void report_p187() {")
    edit("PASS p194_reusable_warm_lifecycle","PASS p195_scoped_fourth_post")
    edit('<<" mode="<<(fourth_requested?',
         '<<" mode="<<(fourth_post_requested?(fourth_host_error?"fourth-post-host-error":"fourth-post-ok"):fourth_requested?')
    edit('<<" fourth_hold="<<fourth_hold<<" fourth_stage="<<fourth_stages<<" fourth_checked="<<fourth_checked',
         '''<<" fourth_hold="<<fourth_hold<<" fourth_stage="<<fourth_stages<<" fourth_checked="<<fourth_checked
                 <<" fourth_post_books="<<fourth_post_books<<" fourth_post_aw="<<fourth_aw<<" fourth_post_w="<<fourth_w
                 <<" fourth_writer_takes="<<fourth_takes<<" fourth_post_b="<<fourth_b<<" fourth_post_paid="<<fourth_post_paid
                 <<" fourth_held_lo="<<fourth_held_lo<<" fourth_held_hi="<<fourth_held_hi
                 <<" fourth_held_report="<<fourth_held_report<<" fourth_held_host="<<fourth_held_host
                 <<" fourth_denials="<<fourth_denials<<" fourth_hosts="<<fourth_hosts<<" fourth_host_retires="<<fourth_host_retires
                 <<" fourth_actual_tail="<<d.fourth_actual_stock_tail''')
    return s

DRIVER_FUNCS='''    void observe_fourth_post() {
        if(d.fourth_post_valid&&d.fourth_post_ready) {
            check(fourth_post_requested&&fourth_active&&!fourth_post_books&&d.fourth_route&&
                  d.fourth_post_page_epoch==fourth_epoch&&d.fourth_post_expected_end==512&&
                  d.ledger_ingest_paid==3&&d.ledger_stage_seen==3&&d.fourth_actual_stock_tail==384&&
                  d.qualified_tail==384&&d.retired_tail==384&&d.staged_tail==512&&d.slot_live==3,
                  "fourth POST captured before both concrete checked slot payments");
            ++fourth_post_books;
        }
        if(d.fourth_post_aw_fire) {
            check(fourth_post_books==1&&fourth_aw<2&&d.fourth_post_awaddr==(fourth_aw?0x124:0x120)&&
                  (fourth_aw==0||fourth_b==1),"fourth actual AW escaped exact LO then paid HI owner");
            ++fourth_aw;
        }
        if(d.fourth_post_w_fire) {
            check(fourth_post_books==1&&fourth_w<2&&d.fourth_post_wstrb==15&&
                  d.fourth_post_wdata==(fourth_w?0u:512u)&&(fourth_w==0||fourth_b==1),
                  "fourth actual W bypassed saved exact tail and full strobe");
            ++fourth_w;
        }
        if(d.fourth_writer_taken) {
            check(fourth_takes<2&&fourth_aw>=fourth_takes+1&&fourth_w>=fourth_takes+1&&
                  bool(d.fourth_writer_taken_hi)==(fourth_takes==1)&&!d.fourth_post_stock_b_paid,
                  "fourth writer notification lacked both true halves or paid B early");
            ++fourth_takes;
        }
        if(d.fourth_post_stock_b_visible) {
            check(fourth_b<2&&d.fourth_post_stock_bresp==0&&
                  d.fourth_actual_stock_tail==(fourth_b==0?384u:512u),
                  "fourth real B did not reflect exact separate original register commit");
            if(d.fourth_post_stock_b_paid) {
                check(fourth_takes==fourth_b+1,"paid B before original AW/W join"); ++fourth_b;
            } else if(!fourth_b) ++fourth_held_lo;
            else ++fourth_held_hi;
        }
        if(d.fourth_post_rsp_valid) {
            check(fourth_b==2&&!fourth_post_paid&&d.fourth_post_rsp_page_epoch==fourth_epoch&&
                  d.fourth_post_rsp_base==384&&d.fourth_post_rsp_last==512&&!d.fourth_post_rsp_status&&
                  d.fourth_post_rsp_paid_mask==3&&!d.fourth_post_rsp_lo_bresp&&!d.fourth_post_rsp_hi_bresp&&
                  !d.fourth_post_host_allowed,
                  "typed fourth POST result lacked actual scoped paid halves or granted too soon");
            if(d.fourth_post_rsp_ready) ++fourth_post_paid;
            else ++fourth_held_report;
        }
        if(d.fourth_original_raw_seen&&!d.fourth_post_host_allowed) {
            check(d.rsp_ready&&!d.rsp_valid&&!d.fourth_original_retire_fire&&d.retired_tail==384&&
                  !d.ledger_host_paid&&!fourth_hosts,
                  "eager fourth receiver accepted raw host debt before independent registered authority");
            ++fourth_held_host;
        }
        if(d.fourth_original_retire_fire) {
            check(fourth_running&&d.fourth_post_host_allowed&&current&&d.rsp_valid&&d.rsp_ready&&
                  d.fourth_original_retire_ticket==current->ticket()&&d.fourth_original_retire_epoch==current->epoch(),
                  "fourth stock retirement was not the exact paid original host transaction");
            ++fourth_host_retires;
        }
    }

'''
DRIVER_FUNCS+='''    void dispatch_fourth(const std::array<Job,2>& pair) {
        fourth_running=true;third_running=false;
        d.fourth_post_valid=1;d.fourth_post_page_epoch=repeat_epoch;d.fourth_post_expected_end=512;
        hold(hold_edges);
        check(!d.fourth_post_ready&&!fourth_post_books&&!fourth_aw&&!fourth_w&&d.fourth_actual_stock_tail==384,
              "stale prior scope captured fourth POST");
        ++fourth_denials;
        d.fourth_post_page_epoch=fourth_epoch;d.fourth_post_expected_end=448;
        hold(hold_edges);
        check(!d.fourth_post_ready&&!fourth_post_books&&!fourth_aw&&!fourth_w,"wrong pair-end echo captured POST");
        d.fourth_post_valid=0;++fourth_denials;

        begin(pair[0]);
        d.fourth_post_expected_end=512;d.fourth_post_valid=1;
        wait([&] {return fourth_post_books==1;},"real fourth scoped POST never captured");
        d.fourth_post_valid=0;
        wait([&] {return d.fourth_post_stock_b_visible;},"real fourth LO B never offered");
        d.fourth_post_valid=1;
        hold(hold_edges);
        check(!d.fourth_post_ready&&fourth_post_books==1&&!fourth_b&&fourth_aw==1&&fourth_w==1&&
              fourth_held_lo>=hold_edges&&!p.launch&&d.fourth_actual_stock_tail==384,
              "duplicate scoped request or held LO B released HI and original work");
        d.fourth_post_valid=0;++fourth_denials;
        d.fourth_post_allow_lo_b=1;
        wait([&] { return fourth_b==1; },"real fourth LO B never paid");
        wait([&] { return d.fourth_post_stock_b_visible; },"real fourth HI B never offered");
        wait([&] { return p.launch==1; },"stock did not launch after actual fourth HI commit");
        check(fourth_b==1&&d.fourth_actual_stock_tail==512&&d.qualified_tail==512&&
              d.retired_tail==384&&!d.fourth_post_rsp_valid&&!d.fourth_post_host_allowed,
              "fourth HI commit conflated with B payment, outward receipt or retirement");

        wait([&] { return flight&&flight->port==2&&flight->ordinal==0&&flight->cas; },
             "fourth original payload did not reach the real memory engine");
        hold(3);flight->due=cycles;
        deliver_ctas();
        wait([&] { return cmp_b==13&&cmp_phase==CmpPhase::B; },
             "fourth original result never owed its own second completion B");
        hold(hold_edges);
        check(!d.fourth_original_raw_seen&&!d.rsp_valid&&d.retired_tail==384,
              "fourth original host result escaped its own held completion B");
        fail_transport=fourth_host_error;
        d.rsp_ready=1;  // Challenge the raw/outward fence with an eager receiver.
        allow_second=true;
        wait([&] { return cmp_b==14; },"fourth original second completion B never paid");
        wait([&] { return d.fourth_original_raw_seen; },"no genuine pending fourth original host result");
        hold(hold_edges);
        check(!d.rsp_valid&&!d.fourth_post_rsp_valid&&!fourth_host_retires&&fourth_held_hi>=hold_edges,
              "fourth raw host payable while real HI B was held");
        d.fourth_post_allow_hi_b=1;
        wait([&] { return d.fourth_post_rsp_valid; },"typed fourth POST result never offered");
        hold(hold_edges);
        check(!d.rsp_valid&&!d.fourth_post_host_allowed&&d.fourth_original_raw_seen&&
              fourth_held_report>=hold_edges&&fourth_held_host>=2*hold_edges,
              "raw fourth result became public while typed POST was held");
        d.fourth_post_rsp_ready=1;
        wait([&] { return fourth_post_paid==1; },"typed fourth POST never independently paid");
        check(!p.outer&&!fourth_hosts&&!d.ledger_host_paid&&!fourth_host_retires,
              "actual typed POST payment edge improperly paid the eager original receiver");
        d.rsp_ready=0;
        d.fourth_post_rsp_ready=0;
        wait([&] { return d.rsp_valid&&d.fourth_post_host_allowed; },"registered fourth grant did not open real raw host debt");
        hold(hold_edges);
        check(d.retired_tail==384&&!fourth_hosts&&!fourth_host_retires&&d.rsp_valid,
              "held true fourth outward result retired without payment");
        d.rsp_ready=1;
        wait([&] { return p.outer==1; },"real fourth first outward result never paid");
        d.rsp_ready=0;
        if(fourth_host_error) {
            hold(hold_edges);
            check(fourth_hosts==1&&!fourth_host_retires&&d.ledger_host_paid==1&&!d.ledger_retire_seen&&
                  d.ledger_terminal_failed&&!d.ledger_drained&&d.ledger_sealed_end_ticket==384&&
                  d.queue_parked&&d.dispatch_owed&&d.retired_tail==384&&d.slot_live==3&&
                  total.launches==7&&total.outer==7&&total.commit==70&&cmp_b==14&&cmp_store==13&&
                  fourth_post_paid==1&&d.fourth_actual_stock_tail==512,
                  "genuine original fourth B failure rolled back POST or released an unretired slot");
            return;
        }
        check(!d.queue_parked&&d.retired_tail==448&&d.slot_live==2&&!d.dispatch_owed&&
              fourth_host_retires==1&&d.ledger_retire_seen==1,"real fourth first original slot did not retire at 448");
        begin(pair[1]);
        wait([&] { return p.launch==1; },"no real second fourth stock dispatch");
        wait([&] { return flight&&flight->port==2&&flight->ordinal==0&&flight->cas; },
             "second fourth original payload never hit actual stock engine");
        hold(3);flight->due=cycles;
        deliver_ctas();
        wait([&] { return cmp_b==15&&cmp_phase==CmpPhase::B; },"second fourth original completion B pair missing");
        take_after_second();
        current=nullptr;
        for(unsigned c=0;c<3;++c) for(auto row:stock_rows) stock(c,row,false);
        check(fourth_hosts==2&&fourth_host_retires==2&&d.staged_tail==512&&d.qualified_tail==512&&
              d.retired_tail==512&&!d.slot_live&&!d.dispatch_owed&&d.ledger_drained&&
              d.ledger_sealed_end_ticket==512&&d.ledger_sealed_epoch==fourth_epoch&&
              total.launches==8&&total.outer==8&&total.commit==80&&total.stock_read==108&&
              cmp_b==16&&cmp_store==16,"both real fourth original slots did not retire and seal exact 512");
    }

'''

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for name in ("source","out"):p.add_argument("--"+name,type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P194 compiled driver role")
    with a.out.open("x") as f:f.write(project(raw.decode()))

if __name__=="__main__":
    main()
