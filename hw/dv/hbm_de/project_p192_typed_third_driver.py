#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Drive original third POST, checked intake and result edges through P192."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN = "48872c4ba82673a6fca13342ccbca0256b6a7b7598b232166db65d52095e1186"

class Projection:
    def __init__(self,s):self.s=s
    def replace(self,a,b):
        if self.s.count(a)!=1:raise ValueError(f"unbound typed third role {a!r}")
        self.s=self.s.replace(a,b,1)

def project(s):
    p=Projection(s);r=p.replace
    r('#include "dxa_warm_client.h"\nnamespace warm_api=vortex::dxa::warm_client;',
      '''#include "dxa_warm_client.h"
#include "dxa_third_post_client.h"
namespace warm_api=vortex::dxa::warm_client;
namespace third_api=vortex::dxa::third_post_client;''')
    r('    unsigned third_held_report=0, third_held_host=0, third_seen_jobs=0, third_denials=0;',
      '''    unsigned third_held_report=0, third_held_host=0, third_seen_jobs=0, third_denials=0;
    third_api::Session third_session;
    unsigned typed_third_capture=0,typed_third_reads=0,typed_third_activation=0;
    unsigned typed_third_retired=0,typed_third_hosts=0,typed_third_post=0,typed_third_allow=0;''')
    r("    warm_api::Frontier frontier() const {", """    third_api::LedgerWitness third_ledger() const {
        third_api::LedgerWitness out{};
        out.booked=d.ledger_booked;out.epoch=d.ledger_booked_epoch;
        out.base=d.ledger_booked_base;out.first=d.ledger_first_ticket;out.last=d.ledger_last_ticket;
        out.drained=d.ledger_drained;out.sealed=d.ledger_sealed;
        out.sealed_epoch=d.ledger_sealed_epoch;out.sealed_end=d.ledger_sealed_end_ticket;
        out.stage_seen=d.ledger_stage_seen;out.ingest_paid=d.ledger_ingest_paid;
        out.metadata_paid={static_cast<std::uint8_t>(d.ledger_metadata_paid&3u),
                           static_cast<std::uint8_t>((d.ledger_metadata_paid>>2u)&3u)};
        out.host_paid=d.ledger_host_paid;out.retire_seen=d.ledger_retire_seen;
        out.fault=d.ledger_protocol_fault||d.ledger_transport_fault||d.ledger_terminal_failed;
        return out;
    }
    third_api::LiveEpisode third_live() const {
        return {active_page(),bool(d.repeat_released),bool(d.third_route),third_ledger()};
    }
    void third_retire() {
        check(third_session.observe_retirement(frontier(),third_ledger())==third_api::Event::progressed,
              "typed third client failed to accept the exact immediate stock retire frontier");
        ++typed_third_retired;
    }
    warm_api::Frontier frontier() const {""")
    r("""                ++third_seen_jobs;
            } else if(warm_active) {""",
      """                check(third_session.accept_job(exact,frontier())==
                      (fail_transport?third_api::Event::stopped:third_api::Event::progressed),
                      "typed third actor lost actual original result or its transport failure");
                ++typed_third_hosts;
                ++third_seen_jobs;
            } else if(warm_active) {""")
    r("""            ++third_post_books;
        }""",
      """            check(third_session.accept_post_capture(warm_api::Post{d.third_post_page_epoch})==
                      third_api::Event::progressed,"typed third client did not own the actual POST capture");
            ++typed_third_post;
            ++third_post_books;
        }""")
    r("""            if(d.third_post_rsp_ready)++third_post_paid;
            else ++third_held_report;""",
      """            if(d.third_post_rsp_ready) {
                const warm_api::PostReceipt paid{d.third_post_rsp_page_epoch,d.third_post_rsp_status,
                    d.third_post_rsp_paid_mask,d.third_post_rsp_lo_bresp,d.third_post_rsp_hi_bresp};
                check(third_session.accept_post(paid,frontier())==third_api::Event::progressed,
                      "typed third client refused actual original POST payment");
                ++third_post_paid;
            } else ++third_held_report;""")
    r("            if(d.rotate_rsp_ready) ++repeat_reports;",
      """            if(d.rotate_rsp_ready) {
                if(third_run_requested) {
                    const warm_api::ActivateReceipt result{{d.rotate_rsp_from_epoch,d.rotate_rsp_to_epoch},
                        d.rotate_rsp_status,d.rotate_rsp_paid_mask,bool(d.rotate_rsp_revoke_paid),
                        bool(d.rotate_rsp_install_paid)};
                    check(third_session.accept_activation(result)==third_api::Event::progressed,
                          "typed third client rejected the exact new paid original activation");
                    ++typed_third_activation;
                }
                ++repeat_reports;
            }""")
    r("""            if(warm_active&&!repeat_scope)
                accepted(warm_api::Ingest{d.ingest_page_epoch,{d.stage_ticket,d.stage_epoch,d.publish_tag}});
            ++ingest_book;""",
      """            if(warm_active&&!repeat_scope)
                accepted(warm_api::Ingest{d.ingest_page_epoch,{d.stage_ticket,d.stage_epoch,d.publish_tag}});
            if(third_run_requested&&repeat_scope) {
                const warm_api::Ingest took{d.ingest_page_epoch,{d.stage_ticket,d.stage_epoch,d.publish_tag}};
                check(third_session.accept_ingest_capture(took)==third_api::Event::progressed,
                      "typed third client lost actual new intake identity");
                ++typed_third_capture;
            }
            ++ingest_book;""")
    r("""                      d.ingress_report_status==(repeat_read_fault?2:0),"third stage lacked paid protected intake ownership");
                } else if(warm_active) {""",
      """                      d.ingress_report_status==(repeat_read_fault?2:0),"third stage lacked paid protected intake ownership");
                    if(third_run_requested) {
                        check(third_session.accept_ingest(receipt,frontier())==third_api::Event::progressed,
                              "typed third client refused exact checked terminal");
                        ++typed_third_reads;
                    }
                } else if(warm_active) {""")
    r("""    void repeat_page() {
        repeat_scope=true;""",
      """    void repeat_page() {
        std::array<Job,2> jobs3{jobs[1],jobs[2]};
        for(auto& j:jobs3) { j.warm_page=true;j.repeat_page=true; }
        if(third_run_requested) {
            std::array<vortex::dxa::guarded_batch::Identity,2> expected{};
            for(unsigned i=0;i<2;++i) expected[i]={jobs3[i].ticket(),jobs3[i].epoch(),
                                                   static_cast<std::uint8_t>(jobs3[i].tag)};
            check(third_session.prepare(warm_session,active_page(),frontier(),third_ledger(),repeat_epoch,expected)==
                  third_api::Preparation::prepared,"typed third client could not bind real prior warm witnesses");
        }
        repeat_scope=true;""")
    r("""        const auto previous=meta_storage;
        std::array<Job,2> jobs3{jobs[1],jobs[2]};
        for(auto& j:jobs3) { j.warm_page=true;j.repeat_page=true; }
        const auto a=record_for(jobs3[0]),""",
      """        const auto previous=meta_storage;
        const auto a=record_for(jobs3[0]),""")
    r("""            if(third_run_requested) {
                d.third_post_page_epoch=repeat_epoch;d.third_post_valid=1;""",
      """            if(third_run_requested) {
                check(third_session.observe_page(third_live())==third_api::Event::progressed,
                      "typed third client did not see real registered third page/route");
                check(!third_session.pending_post(),"typed third POST preview before both real stages");
                d.third_post_page_epoch=repeat_epoch;d.third_post_valid=1;""")
    r("""        begin(pair[0]);
        d.third_post_page_epoch=repeat_epoch;d.third_post_valid=1;
        wait([&] { return third_post_books==1; },"actual third POST not booked");""",
      """        begin(pair[0]);
        const auto preview=third_session.pending_post();
        check(preview&&preview->page_epoch==repeat_epoch&&!third_session.present_post(false,third_live(),frontier()),
              "typed actor exposed before independent READY");
        d.third_post_page_epoch=preview->page_epoch;d.third_post_valid=0;
        d.clk=0; d.eval();
        const auto offer=third_session.present_post(d.third_post_ready,third_live(),frontier());
        check(offer&&offer->page_epoch==preview->page_epoch,"no exact typed POST with independent actual READY");
        d.third_post_valid=1;
        wait([&] { return third_post_books==1; },"actual third POST not booked");""")
    r("""        wait([&] { return d.rsp_valid; },"actual third accepted POST did not release older original host debt");
        hold(hold_edges);""",
      """        if(!d.third_host_allow)
            check(third_session.observe_host_allow(false,third_live(),frontier())==third_api::Event::waiting,
                  "ungranted third host was not an ordinary wait");
        wait([&] { return d.rsp_valid; },"actual third accepted POST did not release older original host debt");
        check(third_session.observe_host_allow(d.third_host_allow,third_live(),frontier())==
              third_api::Event::progressed,"typed actor did not see separate actual monotonic episode grant");
        ++typed_third_allow;
        hold(hold_edges);""")
    r("""        if(third_original_b_error) {
            hold(hold_edges);""",
      """        if(third_original_b_error) {
            const auto& paid=third_session.jobs()[0];
            check(third_session.stopped()&&paid&&paid->original.second_response==2&&
                  paid->service.committed_bytes[0]==20&&paid->service.committed_bytes[2]==20&&
                  typed_third_hosts==1&&typed_third_retired==0,
                  "typed third actor did not retain detailed actual service on original completion B failure");
            hold(hold_edges);""")
    r("""              "first third-page owner did not actually retire or wrongly retired younger");
        begin(pair[1]);""",
      """              "first third-page owner did not actually retire or wrongly retired younger");
        third_retire();
        begin(pair[1]);""")
    r("""        take_after_second();
        current=nullptr;""",
      """        take_after_second();
        third_retire();
        check(third_session.successful_pair()&&typed_third_retired==2&&typed_third_hosts==2,
              "typed endpoint completed without both exact genuine stock retirement witnesses");
        current=nullptr;""")
    r("PASS p191_third_post","PASS p192_typed_third")
    r(r'''<<" third_denials="<<third_denials<<" third_jobs="<<third_seen_jobs<<'\n';''',
      r'''<<" third_denials="<<third_denials<<" third_jobs="<<third_seen_jobs
                 <<" typed_new_activation="<<typed_third_activation<<" typed_new_ingest="<<typed_third_capture
                 <<" typed_new_stage="<<typed_third_reads<<" typed_new_post="<<typed_third_post
                 <<" typed_new_grant="<<typed_third_allow<<" typed_new_hosts="<<typed_third_hosts
                 <<" typed_new_retired="<<typed_third_retired<<'\n';''')
    return p.s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P191 mounted driver")
    text=project(raw.decode())
    with a.out.open("x") as f:f.write(text)

if __name__=="__main__":
    main()
