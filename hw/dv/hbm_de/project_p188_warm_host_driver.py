#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Wire the bounded host actor to the original P187 accepted board edges."""
import argparse
from hashlib import sha256
from pathlib import Path

EXPECTED="6c2a8fadac891bb31c6de8c15b1fea19a94e097ca462a3737f7a13b58093d583"

class Projection:
    def __init__(self,s):self.s=s
    def replace(self,a,b):
        if self.s.count(a)!=1:raise ValueError(f"unbound P188 driver role {a[:70]}")
        self.s=self.s.replace(a,b,1)

def project(s):
    p=Projection(s)
    r=p.replace
    r('#include <verilated.h>','#include <verilated.h>\n#include "dxa_warm_client.h"\nnamespace warm_api=vortex::dxa::warm_client;')
    r('    unsigned held_lob=0, held_hib=0, post_reports=0, held_post=0, held_job_due_post=0;',
      '''    unsigned held_lob=0, held_hib=0, post_reports=0, held_post=0, held_job_due_post=0;
    warm_api::Session warm_session;
    warm_api::ColdEvidence cold_evidence{};
    unsigned seen_cold_stage=0,seen_cold_job=0,seen_cold_boot=0;
    unsigned typed_offers=0, typed_stage=0, typed_jobs=0, typed_retired=0;''')
    r('    void observe_outer() {',
      '''    warm_api::Frontier frontier() const {
        return {d.staged_tail,d.qualified_tail,d.retired_tail,d.slot_live,bool(d.dispatch_owed)};
    }
    warm_api::ActivePage active_page() const {
        return {d.page_epoch,bool(d.page_active&&d.metadata_activated),bool(d.metadata_read_window_open)};
    }
    template <typename T> T present_warm(bool seed_ready=false) {
        const auto offer=warm_session.present(seed_ready);
        check(offer.has_value()&&std::holds_alternative<T>(*offer),"typed warm client offered wrong class");
        return std::get<T>(*offer);
    }
    void accepted(const warm_api::Offer& offer) {
        check(warm_session.accept(offer)==warm_api::Event::progressed,"typed actor lost exact accepted warm offer");
        ++typed_offers;
    }
    warm_api::DetailedCompletion completion() const {
        warm_api::DetailedCompletion report;
        report.original={{d.host_ticket,d.host_epoch,d.rsp_tag},bool(d.host_success),
                         d.host_first_bresp,d.host_second_bresp};
        auto& s=report.service;
        s.publish_status=d.rsp_publish_status;
        s.publish_committed_bytes=d.rsp_publish_committed_bytes;
        s.fetch_valid=d.rsp_fetch_valid;s.fetch_status=d.rsp_fetch_status;
        s.fetch_meta_beats=d.rsp_fetch_meta_beats;s.fetch_corrected=d.rsp_fetch_corrected;
        s.child_valid=d.rsp_child_valid;s.aggregate_cta_mask=d.rsp_agg_cta_mask;
        s.aggregate_notified_mask=d.rsp_agg_notified_mask;s.aggregate_outcome=d.rsp_agg_outcome;
        s.aggregate_status=d.rsp_agg_status;s.aggregate_codec_status=d.rsp_agg_codec_status;
        for(unsigned i=0;i<3;++i)s.committed_bytes[i]=d.rsp_agg_bytes[i];
        s.lease_protocol_fault=d.rsp_lease_protocol_fault;
        return report;
    }
    void accept_retire(bool warm) {
        if(warm) {
            check(warm_session.observe_retirement(frontier())==warm_api::Event::progressed,
                  "typed actor consumed an unearned warm retirement witness");
            ++typed_retired;
        }
    }
    void observe_outer() {''')
    r('        if (d.rsp_ready) { ++p.outer; ++total.outer; }',
      '''        if (d.rsp_ready) {
            const auto exact=completion();
            if(warm_active) {
                const auto event=warm_session.accept_job(exact);
                check(event==(fail_transport?warm_api::Event::stopped:warm_api::Event::progressed),
                      "typed client did not preserve actual original warm completion");
                ++typed_jobs;
            } else {
                check(seen_cold_job<cold_evidence.completed.size(),"third cold terminal");
                cold_evidence.completed[seen_cold_job++]=exact;
            }
            ++p.outer; ++total.outer;
        }''')
    r('            ++post_commands;',
      '''            accepted(warm_api::Post{d.warm_post_page_epoch});
            ++post_commands;''')
    r('            if(d.warm_post_rsp_ready)++post_reports;',
      '''            if(d.warm_post_rsp_ready) {
                const warm_api::PostReceipt proof{d.warm_post_rsp_page_epoch,d.warm_post_rsp_status,
                    d.warm_post_rsp_paid_mask,d.warm_post_rsp_lo_bresp,d.warm_post_rsp_hi_bresp};
                check(warm_session.accept_post(proof,frontier())==warm_api::Event::progressed,
                      "typed client paid wrong warm POST");
                ++post_reports;
            }''')
    r('        if(d.boot_valid&&d.boot_ready) ++bootstrap_book;',
      '''        if(d.boot_valid&&d.boot_ready) ++bootstrap_book;
        if(d.boot_rsp_valid&&d.boot_rsp_ready) {
            check(!seen_cold_boot++,"duplicate cold boot result");
            cold_evidence.boot={d.boot_rsp_epoch,d.boot_rsp_status,d.boot_rsp_paid_mask,
                                bool(d.boot_rsp_write_cfg_paid),bool(d.boot_rsp_read_cfg_paid)};
        }''')
    r('            ++rotate_books;',
      '''            accepted(warm_api::Rotate{d.rotate_from_epoch,d.rotate_to_epoch});
            ++rotate_books;''')
    r('        if(rotate_books && !warm_active && d.rsp_valid && !d.rsp_ready)',
      '        if(!warm_active && d.rsp_valid && !d.rsp_ready)')
    r('            if(d.rotate_rsp_ready)++rotate_reports;',
      '''            if(d.rotate_rsp_ready) {
                const warm_api::ActivateReceipt receipt{{d.rotate_rsp_from_epoch,d.rotate_rsp_to_epoch},
                    d.rotate_rsp_status,d.rotate_rsp_paid_mask,
                    bool(d.rotate_rsp_revoke_paid),bool(d.rotate_rsp_install_paid)};
                check(warm_session.accept_activation(receipt)==
                      (warm_error?warm_api::Event::stopped:warm_api::Event::progressed),
                      "typed client did not preserve actual page result");
                ++rotate_reports;
            }''')
    r('            ++seed_takes;',
      '''            if(warm_seeding) accepted(warm_api::Seed{d.seed_epoch,d.seed_index,unpack<64>(d.seed_data)});
            ++seed_takes;''')
    r('            ++ingest_book;',
      '''            if(warm_active)
                accepted(warm_api::Ingest{d.ingest_page_epoch,{d.stage_ticket,d.stage_epoch,d.publish_tag}});
            ++ingest_book;''')
    r('''            if(d.ingress_ready_to_report) {
                ++ingest_responses;''',
      '''            if(d.ingress_ready_to_report) {
                const vortex::dxa::guarded_batch::IngestReceipt receipt{
                    {d.ingress_report_ticket,d.ingress_report_epoch,d.ingress_report_tag},
                    d.ingress_report_status,d.ingress_report_meta_beats,bool(d.ingress_report_stage_paid)};
                if(warm_active) {
                    check(warm_session.accept_ingest(receipt)==warm_api::Event::progressed,
                          "typed actor did not accept the exact matched warm stage report");
                    ++typed_stage;
                } else {
                    check(seen_cold_stage<cold_evidence.ingest.size(),"third cold ingest terminal");
                    cold_evidence.ingest[seen_cold_stage++]=receipt;
                }
                ++ingest_responses;''')
    r('''        command(j);
        d.stage_ticket=j.ticket(); d.stage_epoch=j.epoch();
        immutable_host=record_for(j);''',
      '''        command(j);
        if(warm_active) {
            const auto offer=present_warm<warm_api::Ingest>();
            check(offer.job.ticket==j.ticket()&&offer.job.epoch==j.epoch()&&
                  offer.job.tag==j.tag&&offer.page_epoch==warm_epoch,"typed actor staged wrong identity");
            d.stage_ticket=offer.job.ticket;d.stage_epoch=offer.job.epoch;d.ingest_page_epoch=offer.page_epoch;
        } else {
            d.stage_ticket=j.ticket();d.stage_epoch=j.epoch();
        }
        immutable_host=record_for(j);''')
    r('''        d.rotate_valid=1;
        wait([&] { return rotate_books==1; },"verified old page rotation didn't book");
        d.rotate_valid=0;
        hold(hold_edges);
        check(!revoke_offers && d.metadata_read_window_open && !d.page_active && d.slot_live==3,
              "rotation did not close fresh ingest while retaining original slot debts");
        begin(jobs[1]);''','''        begin(jobs[1]);''')
    r('''        check(old_host_holds>=2*hold_edges,"both old original held host reports were not sampled");
        wait([&] { return revoke_pays==1; },"actual old read-window revoke did not pay");''',
      '''        check(old_host_holds>=2*hold_edges&&seen_cold_boot==1&&seen_cold_stage==2&&seen_cold_job==2,
              "old accepted hardware proofs are incomplete");
        std::array<Job,2> fresh{jobs[1],jobs[2]};
        for(auto& j:fresh) j.warm_page=true;
        std::array<warm_api::Job,2> typed{};
        for(unsigned i=0;i<2;++i) {
            typed[i].epoch=fresh[i].epoch();typed[i].tag=static_cast<std::uint8_t>(fresh[i].tag);
            check(vortex::dxa::le128::decode(record_for(fresh[i]),typed[i].descriptor)==
                  vortex::dxa::le128::WireStatus::ok,"actual existing LE128 codec rejected known record");
        }
        check(warm_session.prepare(cold_evidence,active_page(),frontier(),warm_epoch,typed).status==
              warm_api::Setup::prepared,"warm actor did not accept actual drained cold witness");
        const auto start=present_warm<warm_api::Rotate>();
        d.rotate_from_epoch=start.from_epoch;d.rotate_to_epoch=start.to_epoch;d.rotate_valid=1;
        wait([&] { return rotate_books==1; },"real warm page rotation never booked");
        d.rotate_valid=0;
        wait([&] { return revoke_pays==1; },"actual old read-window revoke did not pay");''')
    r('''        auto older=meta_storage;
        std::array<Job,2> fresh{jobs[1],jobs[2]};
        for(auto& j:fresh) j.warm_page=true;
        const auto a''',
      '''        auto older=meta_storage;
        const auto a''')
    r('''            d.seed_index=lane;d.seed_epoch=warm_epoch;pack(d.seed_data,seed_image[lane]);
            d.seed_valid=1;''',
      '''            wait([&] { return d.seed_ready; },"warm seed independent READY never appeared");
            const auto seed=present_warm<warm_api::Seed>(true);
            check(seed.index==lane&&seed.page_epoch==warm_epoch&&seed.bytes==seed_image[lane],
                  "production LE128 encode changed warm replacement bytes");
            d.seed_index=seed.index;d.seed_epoch=seed.page_epoch;pack(d.seed_data,seed.bytes);
            d.seed_valid=1;''')
    r('''        if(warm_error) {
            d.warm_post_page_epoch''',
      '''        if(warm_error) {
            check(warm_session.stop_reason()==warm_api::StopReason::reload_denied&&
                  !warm_session.present(false)&&typed_offers==4&&typed_stage==0&&
                  typed_jobs==0&&typed_retired==0,"actual warm media failure did not stop host actor");
            d.warm_post_page_epoch''')
    r('''            d.publish_valid=0;d.ingest_page_epoch=warm_epoch;warm_active=true;''',
      '''            d.publish_valid=0;d.ingest_page_epoch=warm_epoch;warm_active=true;
            check(warm_session.observe_page(active_page())==warm_api::Event::progressed,
                  "correct paid result lacked observable actual warm authorization");''')
    r('''            d.warm_post_page_epoch=warm_epoch;d.warm_post_valid=1;
            wait([&] { return post_commands==1; }''',
      '''            const auto offer=present_warm<warm_api::Post>();
            d.warm_post_page_epoch=offer.page_epoch;d.warm_post_valid=1;
            wait([&] { return post_commands==1; }''')
    r('''            wait([&] { return d.rsp_valid; },"paid warm result didn't release actual original host debt");
            d.rsp_ready=1;''',
      '''            wait([&] { return d.rsp_valid; },"paid warm result didn't release actual original host debt");
            check(warm_session.observe_host_allow(d.warm_post_host_allowed,frontier())==warm_api::Event::progressed,
                  "accepted POST did not provide real warm host permission");
            d.rsp_ready=1;''')
    r('''            if(warm_cmp_error) {
                hold(hold_edges);''',
      '''            if(warm_cmp_error) {
                check(warm_session.stop_reason()==warm_api::StopReason::host_transport&&
                      typed_offers==8&&typed_stage==2&&typed_jobs==1&&typed_retired==0&&
                      warm_session.jobs()[0]&&warm_session.jobs()[0]->original.second_response==2&&
                      warm_session.jobs()[0]->service.committed_bytes[0]==20,
                      "typed actor concealed actual original warm B error or its committed service");
                hold(hold_edges);''')
    r('''            begin(fresh[1]);
            wait([&]''',
      '''            accept_retire(true);
            begin(fresh[1]);
            wait([&]''')
    r('''            take_after_second();
            current=nullptr;''',
      '''            take_after_second();
            accept_retire(true);
            check(warm_session.phase()==warm_api::Phase::finished&&
                  typed_offers==8&&typed_stage==2&&typed_jobs==2&&typed_retired==2,
                  "typed warm session ended without each matching true retirement");
            current=nullptr;''')
    r('PASS p187_warm_post','PASS p188_warm_host')
    r('<<" completion_b="<<cmp_b<<" cta_commits="<<total.commit',
      '''<<" completion_b="<<cmp_b<<" cta_commits="<<total.commit
                 <<" typed_offers="<<typed_offers<<" typed_stages="<<typed_stage
                 <<" typed_jobs="<<typed_jobs<<" typed_retired="<<typed_retired''')
    return p.s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=EXPECTED:raise ValueError("changed exact P187 mounted driver")
    value=project(raw.decode())
    with a.out.open("x") as f:f.write(value)

if __name__=="__main__":
    main()
