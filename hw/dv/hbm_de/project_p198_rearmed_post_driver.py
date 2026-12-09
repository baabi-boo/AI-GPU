#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reuse the existing per-pair scoreboard on the genuinely rearmed owner."""
import argparse
from hashlib import sha256
from pathlib import Path
import re

PIN="f31ae53d1e9a820756234f49ae4a29d571645af703cae8f1ffcaebfc340a6de6"

def translate_pair_checks(code):
    # The same original fixture handshake recipe is used with the next
    # exact pair, not a parallel AXI-Lite or original-device model.
    code=code.replace("repeat_epoch","__OLD_EPOCH__").replace("fourth","fifth").replace("__OLD_EPOCH__","fourth_epoch")
    code=code.replace("d.fifth_","d.fourth_")
    code=code.replace("scoped_actor","fifth_actor").replace("scoped_live()","fifth_client_live()")
    for role in ("hosts","retires","nonretiring_observations","stock_nonreusable"):
        code=code.replace("scoped_"+role,"fifth_scoped_"+role)
    code=code.replace("fifth_running=true;third_running=false;",
                      """fifth_running=true;fourth_running=false;third_running=false;
        // The shared response controls were enabled by the completed old episode.
        d.fourth_post_allow_lo_b=0;d.fourth_post_allow_hi_b=0;""")
    values={384:512,448:576,512:640}
    code=re.sub(r"\b("+"|".join(map(str,values))+r")(?=u?\b)",lambda m:str(values[int(m[0])]),code)
    code=re.sub(r"\b(cmp_b|cmp_store)==(13|14|15|16)\b",
                lambda m:m[1]+"=="+str(int(m[2])+4),code)
    code=code.replace("total.commit==70","total.commit==90").replace("total.commit==80","total.commit==100")
    code=code.replace("total.stock_read==108","total.stock_read==135")
    for role in ("total.launches","total.outer"):
        code=code.replace(role+"==7",role+"==9").replace(role+"==8",role+"==10")
    return code

def project(s):
    def edit(a,b):
        nonlocal s
        if s.count(a)!=1:raise ValueError(f"unbound exact P197 driver role {a!r}")
        s=s.replace(a,b,1)
    start=s.index("    void observe_fourth_post() {")
    end=s.index("    void deny_fifth_unretired() {",start)
    fifth_helpers=translate_pair_checks(s[start:end])
    edit("    bool fifth_prior_b_error=false;",
         """    bool fifth_prior_b_error=false,fifth_post_requested=false,fifth_host_error=false,fifth_running=false;
    scoped_api::Session fifth_actor;
    unsigned fifth_rearms=0,fifth_post_books=0,fifth_aw=0,fifth_w=0,fifth_takes=0,fifth_b=0,fifth_post_paid=0;
    unsigned fifth_rearm_intake_challenges=0;
    unsigned fifth_held_lo=0,fifth_held_hi=0,fifth_held_report=0,fifth_held_host=0,fifth_denials=0;
    unsigned fifth_hosts=0,fifth_host_retires=0,fifth_scoped_hosts=0,fifth_scoped_retires=0;
    unsigned fifth_scoped_nonretiring_observations=0,fifth_scoped_stock_nonreusable=0;""")
    edit("    warm_api::Frontier frontier() const {",
         """    scoped_api::LiveScope fifth_client_live() const {
        auto result=scoped_live();
        result.writer_route=d.fourth_route&&d.fifth_scope_armed;
        return result;
    }
    warm_api::Frontier frontier() const {""")
    edit("""            if(fourth_running) {
                check(d.fourth_post_host_allowed""",
         """            if(fifth_running) {
                check(d.fourth_post_host_allowed&&fifth_post_paid==1&&fifth_hosts<2&&
                      exact.original.identity.ticket==(fifth_hosts==0?576u:640u)&&
                      exact.original.identity.epoch==current->epoch()&&exact.original.identity.tag==current->tag&&
                      exact.service.committed_bytes[0]==20&&exact.service.committed_bytes[1]==0&&
                      exact.service.committed_bytes[2]==20&&exact.service.aggregate_notified_mask==selected,
                      "fifth exact original result crossed an invalid shared route");
                check(fifth_actor.accept_original_paid(exact,frontier())==
                      (fail_transport?scoped_api::Event::stopped:scoped_api::Event::progressed),
                      "reused client lost genuine fifth original result before stock retire evidence");
                ++fifth_scoped_hosts;++fifth_hosts;
            } else if(fourth_running) {
                check(d.fourth_post_host_allowed""")
    edit("d.dxa_cmd_oob_fill==(current->fourth_page?(current->slot_b()?0x31u:0x23u):0u)",
         "d.dxa_cmd_oob_fill==(current->fifth_page?(current->slot_b()?0x64u:0x57u):current->fourth_page?(current->slot_b()?0x31u:0x23u):0u)")
    edit("        observe_fourth_post();\n        observe_outer();",
         """        if(d.fifth_rearm_fire) {
            check(fifth_scope&&fifth_reports==1&&!fifth_rearms&&!d.fifth_scope_armed&&d.fourth_route&&
                  d.scoped_actual_previous_routes_quiet&&d.fourth_post_host_allowed&&!d.fourth_post_stock_b_visible&&
                  !d.fourth_post_rsp_valid&&!d.fourth_writer_taken&&
                  d.alloc_current_epoch==fifth_epoch&&d.alloc_current_base==512&&d.alloc_current_last==640&&
                  d.ledger_sealed_epoch==fourth_epoch&&d.ledger_sealed_end_ticket==512&&
                  d.staged_tail==512&&d.qualified_tail==512&&d.retired_tail==512&&!d.slot_live&&
                  !d.dispatch_owed&&!d.ledger_ingress_seen&&!d.ledger_stage_seen&&!d.ledger_ingest_paid,
                  "same-owner rearm escaped exact genuine paid successor with virgin slots");
            check(d.publish_valid&&d.stage_ticket==576&&d.ingest_page_epoch==fifth_epoch&&
                  d.alloc_current_live&&d.alloc_stage_allowed&&!d.publish_ready&&!d.src_axi_arvalid&&
                  !d.ingress_staged_fire&&!d.ingress_report_valid,
                  "correct live fifth request escaped before the same-owner rearm edge");
            ++fifth_rearm_intake_challenges;
            ++fifth_rearms;
        }
        if(fifth_running) observe_fifth_post();
        else observe_fourth_post();
        observe_outer();""")
    edit("const bool scoped_original_pay=fourth_running&&d.rsp_valid&&d.rsp_ready;",
         "const bool scoped_original_pay=(fourth_running||fifth_running)&&d.rsp_valid&&d.rsp_ready;")
    edit("""            const auto note=scoped_actor.observe_retirement(stock_retire,frontier(),scoped_ledger(),stock_nonreusable);
            if(stock_nonreusable) ++scoped_stock_nonreusable;""",
         """            auto& actor=fifth_running?fifth_actor:scoped_actor;
            const auto note=actor.observe_retirement(stock_retire,frontier(),scoped_ledger(),stock_nonreusable);
            if(stock_nonreusable) {
                if (fifth_running) ++fifth_scoped_stock_nonreusable;
                else ++scoped_stock_nonreusable;
            }""")
    edit("""            if(stock_retire) ++scoped_retires; else ++scoped_nonretiring_observations;""",
         """            if(fifth_running) {
                if(stock_retire) ++fifth_scoped_retires;else ++fifth_scoped_nonretiring_observations;
            } else if(stock_retire) ++scoped_retires;else ++scoped_nonretiring_observations;""")
    edit("""            if(d.rotate_rsp_ready) ++fifth_reports;
            else ++fifth_hold;""",
         """            if(d.rotate_rsp_ready) {
                if(fifth_post_requested) {
                    const scoped_api::ActivateReceipt paid{{d.rotate_rsp_from_epoch,d.rotate_rsp_to_epoch},
                         d.rotate_rsp_status,d.rotate_rsp_paid_mask,bool(d.rotate_rsp_revoke_paid),
                         bool(d.rotate_rsp_install_paid)};
                    check(fifth_actor.accept_activation(paid,bool(d.scoped_actual_original_activate))==scoped_api::Event::progressed,
                          "second instance failed actual fifth stock activation receipt plus commit");
                }
                ++fifth_reports;
            } else ++fifth_hold;""")
    edit("            if(fourth_post_requested&&fourth_scope&&!fifth_scope) {",
         """            if(fifth_post_requested&&fifth_scope) {
                const scoped_api::Ingest took{d.ingest_page_epoch,{d.stage_ticket,d.stage_epoch,d.publish_tag}};
                check(fifth_actor.observe_ingest_take(took)==scoped_api::Event::progressed,
                      "reused client lost actual fifth checked-intake capture");
            } else if(fourth_post_requested&&fourth_scope&&!fifth_scope) {""")
    edit("""                    ++fifth_checked;""",
         """                    if(fifth_post_requested)
                        check(fifth_actor.accept_ingest_paid(receipt,frontier())==scoped_api::Event::progressed,
                              "reused client lost actual fifth paid checked stage");
                    ++fifth_checked;""")
    edit("""            if(fourth_post_requested&&fourth_scope&&!fifth_scope&&j.slot_b()&&status==0) {""",
         """            if(fifth_post_requested&&fifth_scope&&j.slot_b()&&status==0) {
                d.fourth_post_valid=1;d.fourth_post_page_epoch=fifth_epoch;d.fourth_post_expected_end=640;
                hold(hold_edges);
                check(d.staged_tail==640&&d.ingress_report_valid&&!d.ingress_ready_to_report&&
                      d.ledger_ingest_paid==1&&!d.fourth_post_ready&&!fifth_post_books&&!fifth_aw&&!fifth_w&&
                      d.fourth_actual_stock_tail==512&&!fifth_actor.pending_post(),
                      "fifth actual unpaid checked terminal made new scoped POST eligible");
                d.fourth_post_valid=0;++fifth_denials;
            }
            if(fourth_post_requested&&fourth_scope&&!fifth_scope&&j.slot_b()&&status==0) {""")
    edit('            if(m=="fourth-media") fourth_media=true;',
         '''            if(m=="fifth-post-ok"||m=="fifth-post-host-error") {
                fifth_requested=true;fourth_requested=true;repeat_requested=true;third_run_requested=true;
                fourth_post_requested=true;fifth_post_requested=true;
                fifth_host_error=m=="fifth-post-host-error";
            }
            if(m=="fourth-media") fourth_media=true;''')
    edit("""        fifth_scope=true;
        reject_allocator(repeat_epoch,fifth_epoch,512,alloc_meta_start,alloc_meta_end);""",
         """        if(fifth_post_requested) {
            const scoped_api::PriorDrain old{scoped_window(),active_page(),frontier(),scoped_ledger(),
                      bool(d.alloc_current_live),bool(d.scoped_actual_previous_routes_quiet)};
            std::array<scoped_api::Identity,2> expected{};
            for(unsigned index=0;index<expected.size();++index)
                expected[index]={next[index].ticket(),next[index].epoch(),static_cast<std::uint8_t>(next[index].tag)};
            check(fifth_actor.prepare(old,fifth_epoch,expected)==scoped_api::Preparation::prepared,
                  "reused client did not bind actual retired fourth scope before fifth rotation");
        }
        fifth_scope=true;
        reject_allocator(repeat_epoch,fifth_epoch,512,alloc_meta_start,alloc_meta_end);""")
    edit("""        check(!d.publish_ready&&!d.src_axi_arvalid&&fifth_hold>=hold_edges&&actual_ar==16&&stage_goods==8,""",
         """        check(!d.publish_ready&&!d.src_axi_arvalid&&!d.fifth_scope_armed&&!fifth_rearms&&
              fifth_hold>=hold_edges&&actual_ar==16&&stage_goods==8,""")
    edit("""              "held fifth result opened fresh actual reads");
        d.publish_valid=0;d.rotate_rsp_ready=1;""",
         """              "held fifth result opened fresh actual reads");
        // Keep the otherwise exact fresh request applied across real
        // original activation and the independently observed rearm edge.
        d.rotate_rsp_ready=1;""")
    edit("""        d.rotate_rsp_ready=0;
        if(fifth_media) {""",
         """        d.rotate_rsp_ready=0;
        if(fifth_media) {
            d.publish_valid=0;""")
    edit("""            fifth_active=true;
            command(next[0]);""",
         """            fifth_active=true;
            wait([&] {return d.fifth_scope_armed;}, "paid fifth scope never received real same-owner rearm");
            d.publish_valid=0;  // It was blocked preedge; no later take has happened yet.
            check(fifth_rearms==1&&fifth_rearm_intake_challenges==1&&d.fourth_route&&
                  !d.fourth_post_host_allowed&&d.retired_tail==512,
                  "named fifth arming remuxed route or retained old grant");
            if(fifth_post_requested)
                check(fifth_actor.observe_live(fifth_client_live(),frontier())==scoped_api::Event::progressed,
                      "reused client assigned authority before actual separately registered fifth scope arm");
            command(next[0]);""")
    edit("              !d.dispatch_owed&&!d.rsp_valid&&!d.fourth_post_ready&&",
         """              !d.dispatch_owed&&!d.rsp_valid&&!fifth_post_books&&!fifth_aw&&!fifth_w&&
              (fifth_post_requested||!d.fourth_post_ready)&&""")
    edit("""              "fifth actual stage must not POST, dispatch, return an original result, or retire");
    }""",
         """              "fifth actual stage must not POST, dispatch, return an original result, or retire");
        if(fifth_post_requested) dispatch_fifth(next);
    }""")
    edit("    void report_p187() {",fifth_helpers+"    void report_p187() {")
    edit("PASS p197_fifth_generation_fence","PASS p198_rearmed_scoped_post")
    edit('fifth_read_fault?"fifth-read-denied":"fifth-ok")',
         'fifth_read_fault?"fifth-read-denied":fifth_post_requested?(fifth_host_error?"fifth-post-host-error":"fifth-post-ok"):"fifth-ok")')
    edit('<<" fifth_checked="<<fifth_checked<<" fifth_prior_b_denial="<<fifth_denied_prior',
         '''<<" fifth_checked="<<fifth_checked<<" fifth_prior_b_denial="<<fifth_denied_prior
                 <<" fifth_rearms="<<fifth_rearms<<" fifth_rearm_intake_challenges="<<fifth_rearm_intake_challenges
                 <<" fifth_post_books="<<fifth_post_books
                 <<" fifth_post_aw="<<fifth_aw<<" fifth_post_w="<<fifth_w<<" fifth_writer_takes="<<fifth_takes
                 <<" fifth_post_b="<<fifth_b<<" fifth_post_paid="<<fifth_post_paid
                 <<" fifth_held_lo="<<fifth_held_lo<<" fifth_held_hi="<<fifth_held_hi
                 <<" fifth_held_report="<<fifth_held_report<<" fifth_held_host="<<fifth_held_host
                 <<" fifth_denials="<<fifth_denials<<" fifth_hosts="<<fifth_hosts<<" fifth_host_retires="<<fifth_host_retires
                 <<" fifth_cpu_hosts="<<fifth_scoped_hosts<<" fifth_cpu_retires="<<fifth_scoped_retires
                 <<" fifth_cpu_nonretire="<<fifth_scoped_nonretiring_observations
                 <<" fifth_cpu_stock_nonreusable="<<fifth_scoped_stock_nonreusable''')
    return s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P197 supported fifth driver")
    with a.out.open("x") as f:f.write(project(raw.decode()))

if __name__=="__main__":
    main()
