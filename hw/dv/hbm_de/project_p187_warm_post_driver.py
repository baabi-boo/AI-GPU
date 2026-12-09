#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the sealed P186 mounted driver with exact warm POST observations."""
import argparse
from hashlib import sha256
from pathlib import Path

EXPECTED="a778e0c51b274293afe9c0fa0daead5e7cd0d5580691e5bc40e58895eeb9373a"

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    options=p.parse_args()
    raw=options.source.read_bytes()
    if sha256(raw).hexdigest()!=EXPECTED:raise ValueError("changed P186 mounted driver")
    s=raw.decode()
    def rep(a,b):
        nonlocal s
        if s.count(a)!=1:raise ValueError(f'unbound P186 driver role {a[:80]}')
        s=s.replace(a,b,1)
    rep("if(rotate_books && d.rsp_valid && !d.rsp_ready)", "if(rotate_books && !warm_active && d.rsp_valid && !d.rsp_ready)")
    rep("d.slot_live==(current->ticket()==64?2:0)", "d.slot_live==(current->slot_b()?0:2)")
    rep("kind == Good ? 6 : kind == Partial ? 3 : 0", "kind == Good ? (warm_page?5u:6u) : kind == Partial ? 3u : 0u")
    rep("unsigned(kind==Good && i>0)", "unsigned(kind==Good && !warm_page && i>0)")
    rep("unsigned(current->kind == Job::Good),", "unsigned(current->kind == Job::Good && !current->warm_page),")
    rep("const auto expected = error ? Word{0} : (words.at(p.src_rsp + current->origin) ^ (current->slot_b()?0x3fc7429bu:0u));",
    """Word expected=0;
            if(!error) for (unsigned i=0;i<4;++i)
                expected|=Word(source_byte(current->source()+4*(current->origin+p.src_rsp)+i))<<(8*i);""")
    rep('                  "new page did not stage two real changed descriptors or minted a second dispatch");',
    '''                  "new page did not stage two real changed descriptors or minted a second dispatch");
            begin(fresh[0]);
            ax_write(0x120,256);
            hold(hold_edges);
            check(!p.launch&&!d.rsp_valid&&d.qualified_tail==128&&d.retired_tail==128&&!d.write_req_valid,
                  "unpaid warm upper word let a new outer transaction through");
            ax_write(0x124,0);
            for(unsigned i=0;i<2;++i) {
                if(i) begin(fresh[1]);
                wait([&] { return p.launch==1; },"warm protected descriptor did not reach real service");
                wait([&] { return flight&&flight->port==2&&flight->ordinal==0&&flight->cas; },
                     "real warm job never accessed separate device HBM");
                hold(3); flight->due=cycles;
                deliver_ctas();
                wait([&] { return cmp_b==5+2*i&&cmp_phase==CmpPhase::B; },
                     "second warm completion B was never genuinely owed");
                take_after_second();
            }
            current=nullptr;
            for(unsigned c=0;c<3;++c) for(auto row:stock_rows) stock(c,row,false);
            check(d.staged_tail==256&&d.qualified_tail==256&&d.retired_tail==256&&!d.slot_live&&
                  !d.dispatch_owed&&total.outer==4&&total.commit==40&&total.stock_read==54&&
                  cmp_b==8&&cmp_store==8&&registered_reports==4,
                  "actual second batch did not drain at exact final boundary");''')
    rep("PASS p186_metadata_warm","PASS p187_raw_second_batch")
    rep('    unsigned revoke_offers=0, revoke_pays=0, reopen_offers=0, reopen_pays=0;',
    '''    unsigned revoke_offers=0, revoke_pays=0, reopen_offers=0, reopen_pays=0;
    bool warm_cmp_error=false;
    unsigned post_commands=0, post_aw=0, post_w=0, post_taken=0, post_bs=0;
    unsigned held_lob=0, held_hib=0, post_reports=0, held_post=0, held_job_due_post=0;''')
    rep('            if(m=="warm-media") warm_error=true;',
    '''            if(m=="warm-media") warm_error=true;
            if(m=="warm-cmp-error") warm_cmp_error=true;''')
    rep('        d.rotate_rsp_ready=0; d.ingest_page_epoch=provisioning_epoch;',
    '''        d.rotate_rsp_ready=0; d.ingest_page_epoch=provisioning_epoch;
        d.warm_post_page_epoch=0;d.warm_post_valid=0;d.warm_post_rsp_ready=0;
        d.warm_post_allow_lo_b=0;d.warm_post_allow_hi_b=0;''')
    rep('        observe_outer();\n        observe_host();',
    '''        observe_post();
        observe_outer();
        observe_host();''')
    rep('    void observe_host() {',
    '''    void observe_post() {
        check(!d.warm_post_fault,"unexpected split-POST ownership fault");
        if(d.warm_post_valid&&d.warm_post_ready) {
            check(!post_commands&&warm_active&&d.warm_post_route&&d.warm_post_page_epoch==warm_epoch&&
                  d.staged_tail==256&&d.qualified_tail==128&&d.retired_tail==128&&d.slot_live==3,
                  "warm command escaped exact active page/stage scope");
            ++post_commands;
        }
        if(d.warm_post_aw_fire) {
            check(post_commands==1&&post_aw<2&&post_bs==post_aw&&
                  d.warm_post_awaddr==(post_aw==0?0x120:0x124),
                  "a real AXI-Lite address escaped split ownership or ordering");
            ++post_aw;
        }
        if(d.warm_post_w_fire) {
            check(post_commands==1&&post_w<2&&post_bs==post_w&&d.warm_post_wstrb==15&&
                  d.warm_post_wdata==(post_w==0?256:0),
                  "a real AXI-Lite value escaped split ownership or ordering");
            ++post_w;
        }
        if(d.warm_post_writer_taken) {
            check(post_taken<2&&post_aw==post_taken+1&&post_w==post_taken+1&&
                  d.warm_post_writer_taken_kind==(post_taken==0?6:5),
                  "writer notification without exact true AW and W");
            ++post_taken;
        }
        if(d.warm_post_stock_b_visible) {
            check(post_bs<2&&post_aw==post_bs+1&&post_w==post_bs+1&&
                  !d.warm_post_stock_bresp,"unmatched stock AXI-Lite B");
            if(d.warm_post_stock_b_paid) {
                check(post_taken==post_bs+1,"real AXI-Lite B paid before true writer join");
                ++post_bs;
            } else if(post_bs==0) {
                check(d.qualified_tail==128&&total.launches==2,
                      "LO-only hold launched a warm job or advanced the qualification boundary");
                ++held_lob;
            } else {
                check(d.qualified_tail==256||d.qualified_tail==128,
                      "held real HI B invented a different stock commit");
                ++held_hib;
            }
        }
        if(d.warm_post_rsp_valid) {
            check(post_bs==2&&d.qualified_tail==256&&d.retired_tail==128&&
                  !d.warm_post_host_allowed&&d.warm_post_rsp_page_epoch==warm_epoch&&
                  !d.warm_post_rsp_status&&d.warm_post_rsp_paid_mask==3&&
                  !d.warm_post_rsp_lo_bresp&&!d.warm_post_rsp_hi_bresp,
                  "held POST result lost writer result or stock committed tail identity");
            if(d.warm_post_rsp_ready)++post_reports;
            else ++held_post;
        }
        if(d.warm_post_host_seen&&!d.warm_post_host_allowed) {
            check(!d.rsp_valid&&d.retired_tail==128&&d.slot_live==3,
                  "warm gated host receipt escaped before the real POST result paid");
            ++held_job_due_post;
        }
    }
    void observe_host() {''')
    rep("        hold(hold_edges);\n        check(!d.publish_ready&&d.rotate_rsp_valid", '''        d.warm_post_page_epoch=warm_epoch;
        d.warm_post_valid=1;
        hold(hold_edges);
        check(!d.warm_post_ready&&!post_commands&&!post_aw&&!post_w,
              "unpaid held page activation admitted a warm POST");
        d.warm_post_valid=0;
        check(!d.publish_ready&&d.rotate_rsp_valid''')
    rep('        if(warm_error) {\n            check(!d.page_active', '''        if(warm_error) {
            d.warm_post_page_epoch=warm_epoch;d.warm_post_valid=1;
            hold(hold_edges);
            check(!d.warm_post_ready&&!post_commands&&!post_aw&&!post_w,
                  "failed page activation granted a new POST");
            d.warm_post_valid=0;
            check(!d.page_active''')
    rep('''            begin(fresh[0]);
            ax_write(0x120,256);''','''            d.warm_post_page_epoch=provisioning_epoch;d.warm_post_valid=1;
            hold(hold_edges);
            check(!d.warm_post_ready&&!post_commands&&!post_aw&&!post_w,"old epoch obtained warm POST authority");
            d.warm_post_valid=0;

            begin(fresh[0]);
            d.warm_post_page_epoch=warm_epoch;d.warm_post_valid=1;
            wait([&] { return post_commands==1; },"new paid page could not book warm POST");
            d.warm_post_valid=0;
            wait([&] { return d.warm_post_stock_b_visible; },"no real LO AXI-Lite B");
            hold(hold_edges);
            check(post_bs==0&&post_aw==1&&post_w==1&&!p.launch&&!d.rsp_valid,
                  "held LO stock B exposed a real younger half or job");
            d.warm_post_allow_lo_b=1;
            wait([&] { return post_bs==1; },"LO payment unavailable");
            wait([&] { return d.warm_post_stock_b_visible; },"no real HI AXI-Lite B");''')
    a=s.index('            hold(hold_edges);\n            check(!p.launch&&!d.rsp_valid&&d.qualified_tail==128')
    b=s.index('            current=nullptr;',a)
    s=s[:a]+'''            wait([&] { return p.launch==1; },"warm dispatch failed while actual HI B was held");
            check(post_bs==1&&d.qualified_tail==256&&d.retired_tail==128&&
                  !d.warm_post_rsp_valid&&!d.warm_post_host_allowed,
                  "stock commit versus held HI B blurred");
            wait([&] { return flight&&flight->port==2&&flight->ordinal==0&&flight->cas; },
                 "genuine warm payload did not hit device memory");
            hold(3);flight->due=cycles;
            deliver_ctas();
            wait([&] { return cmp_b==5&&cmp_phase==CmpPhase::B; },
                 "first new job never genuinely owed second B");
            hold(hold_edges);
            check(!d.warm_post_host_seen&&!d.rsp_valid&&d.retired_tail==128,
                  "host escaped its own genuine withheld B");
            fail_transport=warm_cmp_error;
            allow_second=true;
            wait([&] { return cmp_b==6; },"first warm original data-path B didn't pay");
            wait([&] { return d.warm_post_host_seen; },"no actual pending warm host completion");
            hold(hold_edges);
            check(!d.rsp_valid&&!d.warm_post_rsp_valid&&d.retired_tail==128&&held_hib>=hold_edges,
                  "unpaid HI B incorrectly exposed a result or retired a job");
            d.warm_post_allow_hi_b=1;
            wait([&] { return d.warm_post_rsp_valid; },"exact warm terminal not emitted");
            hold(hold_edges);
            check(!d.rsp_valid&&!d.warm_post_host_allowed&&d.warm_post_host_seen&&
                  held_post>=hold_edges&&held_job_due_post>=2*hold_edges,
                  "held paid POST receipt authorized early job retirement");
            d.warm_post_rsp_ready=1;
            wait([&] { return post_reports==1; },"actual held warm result didn't pay");
            d.warm_post_rsp_ready=0;
            wait([&] { return d.rsp_valid; },"paid warm result didn't release actual original host debt");
            d.rsp_ready=1;
            wait([&] { return p.outer==1; },"first new original host report never paid");
            d.rsp_ready=0;
            if(warm_cmp_error) {
                hold(hold_edges);
                check(d.queue_parked&&d.dispatch_owed&&d.slot_live==3&&d.retired_tail==128&&
                      total.outer==3&&total.launches==3&&cmp_b==6&&cmp_store==5,
                      "matched warm completion transport error retired a slot or ran the younger");
                report_p187();
                return;
            }
            check(!d.queue_parked&&d.retired_tail==192&&d.slot_live==2&&!d.dispatch_owed,
                  "paid first warm continuation didn't release its own exact slot");
            begin(fresh[1]);
            wait([&] { return p.launch==1; },"second protected warm descriptor did not reach real service");
            wait([&] { return flight&&flight->port==2&&flight->ordinal==0&&flight->cas; },
                 "second real warm job never accessed device memory");
            hold(3);flight->due=cycles;
            deliver_ctas();
            wait([&] { return cmp_b==7&&cmp_phase==CmpPhase::B; },
                 "second warm completion path did not owe its matched B");
            take_after_second();
'''+s[b:]
    rep('''            current=nullptr;
            for(unsigned c=0;c<3;++c) for(auto row:stock_rows) stock(c,row,false);
            check(d.staged_tail==256''','''            current=nullptr;
            for(const unsigned ticket:{192u,320u}) {
                command(fresh[0]);d.stage_ticket=ticket;d.stage_epoch=fresh[0].epoch();
                d.ingest_page_epoch=warm_epoch;
                hold(hold_edges);
                check(!d.publish_ready&&!d.src_axi_arvalid&&ingest_book==4&&stage_goods==4,
                      "freed warm slots accepted same-page duplicate or third ticket");
                d.publish_valid=0;
            }
            for(unsigned c=0;c<3;++c) for(auto row:stock_rows) stock(c,row,false);
            check(d.staged_tail==256''')
    rep('''        std::cout<<"PASS p187_raw_second_batch''','''        report_p187();
    }

    void report_p187() {
        std::cout<<"PASS p187_warm_post''')
    rep('mode="<<(warm_error?"warm-media":"warm-ok")','mode="<<(warm_error?"warm-media":warm_cmp_error?"warm-cmp-error":"warm-ok")')
    rep(r'''<<" reads="<<actual_r<<" stage_paid="<<stage_goods<<" warm_hold="<<rotate_hold<<'\n';''',
    r'''<<" reads="<<actual_r<<" stage_paid="<<stage_goods<<" warm_hold="<<rotate_hold
                 <<" post_aw="<<post_aw<<" post_w="<<post_w<<" post_b="<<post_bs
                 <<" post_reports="<<post_reports<<" lo_hold="<<held_lob<<" hi_hold="<<held_hib
                 <<" post_hold="<<held_post<<" gated_warm_host="<<held_job_due_post
                 <<" final_retired="<<d.retired_tail<<" final_slots="<<unsigned(d.slot_live)
                 <<" completion_b="<<cmp_b<<" cta_commits="<<total.commit<<'\n';''')
    with options.out.open("x") as f:f.write(s)

if __name__=="__main__":
    main()
