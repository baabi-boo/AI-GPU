#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project a P167 host adapter onto the frozen P165 modeled board oracles."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

p=ArgumentParser(allow_abbrev=False)
p.add_argument("--source", type=Path, required=True)
p.add_argument("--out", type=Path, required=True)
a=p.parse_args()
raw=a.source.read_bytes()
if sha256(raw).hexdigest()!="8a77c886112958476ec49600a0cd92dc4db073fe3a29f255a845d72b6031c596":
    raise ValueError("P165 driver no longer matches the measured bytes")
s=raw.decode("ascii")

def replace(old,new):
    global s
    if s.count(old)!=1: raise ValueError("lost unique P165 anchor "+repr(old[:100]))
    s=s.replace(old,new,1)

def replace_body(first,next_method,body):
    global s
    start=s.index(first)
    end=s.index(next_method,start+len(first))
    s=s[:start]+body+s[end:]

replace('#include "Vtb_p165_banked_descriptor_queue_top.h"',
        '#include "Vtb_p165_banked_descriptor_queue_top.h"\n#include "dxa_guarded_batch.h"')
replace('using Record = std::array<Byte, 128>;',
        'using Record = std::array<Byte, 128>;\nnamespace session_api = vortex::dxa::guarded_batch;')
replace('    Record immutable_host{};','    session_api::Session batch;')
replace('    bool seed_error=false, read_error=false;', '''    bool seed_error=false, read_error=false, span_error=false;
    unsigned batch_doorbells=0, batch_doorbell_paid=0, held_doorbell=0;''')
replace('    void ax_write(unsigned addr, unsigned data, unsigned mask=15) {',
        '''    void ax_write(unsigned addr, unsigned data, unsigned mask=15,
                  const session_api::Offer* session_offer=nullptr) {''')
replace('''        wait([&] { return d.ax_bvalid; }, "actual stock CSR response not held");
        check(d.ax_bresp==0,"stock CSR did not claim intended decoded word");
        d.ax_bready=1; tick(); d.ax_bready=0; d.ax_wstrb=15;''','''        if (session_offer) {
            check(batch.accept_offer(*session_offer)==session_api::Event::advanced,
                  "session did not attribute the real AW+W pair");
            ++batch_doorbells;
        }
        wait([&] { return d.ax_bvalid; }, "actual stock CSR response not held");
        if (session_offer) for(unsigned n=0;n<hold_edges;++n) {
            check(d.ax_bvalid && !d.ax_bready && !batch.pending() &&
                  batch.phase()==(addr==0x120?session_api::Phase::low_receipt:session_api::Phase::high_receipt)
                  && !batch.completed()[0], "held real AXI-Lite B paid or replayed a session offer");
            ++held_doorbell;
            tick();
        }
        const auto resp=d.ax_bresp;
        check(d.ax_bvalid && resp==0,"stock CSR did not claim intended decoded word");
        d.ax_bready=1; tick(); d.ax_bready=0; d.ax_wstrb=15;
        if (session_offer) {
            check(batch.accept_doorbell({addr,resp})==session_api::Event::advanced,
                  "session did not attribute the real AXI-Lite B");
            ++batch_doorbell_paid;
        }''')
replace('(!f.write&&read_error&&lane==1)', '(!f.write&&read_error&&lane==3)')
replace('((read_error&&job_r==1)?2:0)', '((ingress_mode==InMode::ReadError&&job_r==1)?2:0)')
replace_body('    void acquire(const Job& j) {','    void legacy_stage', '''    void acquire(const Job& j) {
        check(!ingesting && !host_read_debt,"overlapped trusted host slot snapshot ownership");
        const auto pending=batch.pending();
        const auto* cmd=pending?std::get_if<session_api::Ingest>(&*pending):nullptr;
        check(cmd && cmd->identity.ticket==j.ticket() && cmd->identity.epoch==j.epoch()
              && cmd->identity.tag==j.tag,"software did not own exact expected ingest offer");
        const auto id=cmd->identity;
        ingesting=&j;
        d.publish_valid=1; d.publish_tag=id.tag;
        d.stage_ticket=id.ticket; d.stage_epoch=id.epoch;
        job_ar=job_r=0;
        const unsigned before=ingest_book, reports=ingest_responses;
        wait([&] { return ingest_book==before+1; }, "trusted ingress command never accepted");
        d.publish_valid=0;
        check(batch.accept_offer(*pending)==session_api::Event::advanced && !batch.pending(),
              "session failed to attribute actual accepted ingest");
        wait([&] { return d.ingress_report_valid; }, "exact typed ingress terminal unavailable");
        const auto status=expected_status();
        for(unsigned n=0;n<hold_edges;++n) {
            check(!batch.pending() && batch.phase()==session_api::Phase::ingest_receipt
                  && !batch.staged()[j.slot_b()?1:0] && !d.ingress_ready_to_report,
                  "held ingest result changed software position before actual pay");
            tick();
        }
        check(d.ingress_report_valid && d.ingress_report_status==status && !d.ingress_parked
              && (d.staged_tail==j.ticket())==(status==0),
              "held typed ingress result drifted or authorized a denied descriptor");
        const session_api::IngestReceipt result{{d.ingress_report_ticket,d.ingress_report_epoch,d.ingress_report_tag},
            d.ingress_report_status,d.ingress_report_meta_beats,bool(d.ingress_report_stage_paid)};
        d.ingress_ready_to_report=1;
        wait([&] { return ingest_responses==reports+1; }, "typed ingress report did not pay");
        d.ingress_ready_to_report=0;
        check(batch.accept_ingest(result)==(status?session_api::Event::halted:session_api::Event::advanced),
              "session lost matching typed ingest outcome");
        ingesting=nullptr;
    }

''')
replace('''        d.rsp_ready=1;
        wait([&] { return p.outer==1; }, "true outward receipt didn't pay");
        d.rsp_ready=0;''','''        const unsigned index=current->slot_b()?1u:0u;
        check(!batch.completed()[index] && batch.phase()==session_api::Phase::completion
              && !batch.pending() && d.rsp_valid && !d.rsp_ready,
              "held actual host output paid or replayed a software command");
        const session_api::Completion got{{d.host_ticket,d.host_epoch,d.rsp_tag},
            bool(d.host_success),d.host_first_bresp,d.host_second_bresp};
        d.rsp_ready=1;
        wait([&] { return p.outer==1; }, "true outward receipt didn't pay");
        d.rsp_ready=0;
        check(batch.accept_completion(got)==(fail_transport?session_api::Event::halted:session_api::Event::advanced)
              && batch.completed()[index] && batch.completed()[index]->success==!fail_transport,
              "session did not preserve the actual matched typed completion");''')
replace('''            if(m=="read-media") read_error=true;''','''            if(m=="read-media") read_error=true;
            if(m=="bad-span") span_error=true;
            check(m=="normal"||m=="read-media"||m=="seed-media"||m=="bad-span"||m=="fail-second-b",
                  "unknown P167 scenario");''')
replace('''        check(!(seed_error&&read_error),"choose one modeled media failure lane");
        ingress_mode=read_error?InMode::ReadError:InMode::Good;''','''        check(unsigned(seed_error)+unsigned(read_error)+unsigned(span_error)+unsigned(fail_transport)<=1,
              "choose one independent P167 case");
        ingress_mode=InMode::Good;''')
replace_body('    void provision() {','    void output()', '''    void provision() {
        const auto a=record_for(jobs[1]);
        auto b=record_for(jobs[2]);
        if (span_error) for(unsigned i=0;i<4;++i) b[8+i]=Byte(src_base>>(8*i));
        for(unsigned lane=0;lane<4;++lane)
            for(unsigned i=0;i<64;++i) seed_image[lane][i]=(lane<2?a:b)[64*(lane&1u)+i];

        auto input=[](const Job& j,unsigned source) {
            vortex::dxa::le128::Descriptor record{};
            record.source=source; record.rank=1; record.element_log2=2;
            record.expected_bytes=20; record.axes[0]={5,5,0,j.stride};
            return session_api::Job{j.epoch(),static_cast<std::uint8_t>(j.tag),record};
        };
        std::array<session_api::Job,2> work{{input(jobs[1],jobs[1].source()),
                                          input(jobs[2],span_error?src_base:jobs[2].source())}};
        check(batch.prepare(provisioning_epoch,work).status==session_api::Preparation::ready,
              "software could not encode both exact modeled jobs");
        work={}; // The caller's descriptors are not borrowed by the session.
        const auto boot=batch.pending();
        const auto* cmd=boot?std::get_if<session_api::Boot>(&*boot):nullptr;
        check(cmd && cmd->epoch==provisioning_epoch,"software failed to offer owned bootstrap");
        d.boot_epoch=cmd->epoch; d.boot_valid=1;
        wait([&] { return bootstrap_book==1; },"trusted boot scope not accepted");
        d.boot_valid=0;
        check(batch.accept_offer(*boot)==session_api::Event::advanced,"actual boot accept was not owned");
        for(unsigned lane=0;lane<4;++lane) {
            const auto pending=batch.pending();
            const auto* seed=pending?std::get_if<session_api::Seed>(&*pending):nullptr;
            check(seed && seed->index==lane && seed->epoch==provisioning_epoch && seed->data==seed_image[lane],
                  "codec-owned private seed drifted from independent fixture bytes");
            wait([&] { return d.seed_ready || d.boot_rsp_valid; },"no real seed admission or early typed boot outcome");
            if (d.boot_rsp_valid) break;  // No younger offer was driven onto the interface.
            d.seed_index=seed->index; d.seed_epoch=seed->epoch;
            pack(d.seed_data,seed->data); d.seed_valid=1;
            wait([&] { return seed_takes==lane+1; },"ascending independent actual metadata seed not accepted");
            d.seed_valid=0;
            check(batch.accept_offer(*pending)==session_api::Event::advanced,"true seed offer was not owned");
        }
        wait([&] { return d.boot_rsp_valid; },"media seed did not reach true final proof");
        const auto pending_phase=seed_error?session_api::Phase::seed:session_api::Phase::boot_receipt;
        for(unsigned n=0;n<hold_edges;++n) {
            check(batch.phase()==pending_phase && !batch.boot_result() && !d.boot_rsp_ready
                  && !d.publish_valid && !d.metadata_activated && d.boot_rsp_valid
                  && bool(d.metadata_read_window_open)==!seed_error,
                  "held boot receipt advanced software or hardware authorization");
            tick();
        }
        const session_api::BootReceipt result{d.boot_rsp_epoch,d.boot_rsp_status,d.boot_rsp_paid_mask,
            bool(d.boot_rsp_write_cfg_paid),bool(d.boot_rsp_read_cfg_paid)};
        d.boot_rsp_ready=1;
        wait([&] { return bootstrap_report==1; },"true held boot proof not paid");
        d.boot_rsp_ready=0;
        check(batch.accept_boot(result)==(seed_error?session_api::Event::halted:session_api::Event::advanced)
              && batch.boot_result() && !batch.pending(),"boot pay skipped receipt or activation gate");
        if (!seed_error) {
            wait([&] { return d.metadata_activated; },"paid boot did not register actual activation");
            check(batch.observe_activation()==session_api::Event::advanced,"live hardware activation was not observed");
        }
    }
    void ring(unsigned register_address) {
        const auto pending=batch.pending();
        const auto* w=pending?std::get_if<session_api::Doorbell>(&*pending):nullptr;
        check(w && w->address==register_address && w->data==(register_address==0x120?128:0)
              && w->strobe==15,"runtime did not own the exact full-word doorbell");
        ax_write(w->address,w->data,w->strobe,&*pending);
    }
    void all() {
        for(unsigned c=0;c<3;++c) for(auto row:stock_rows) stock(c,row,true);
        ax_write(0x110,0x1000); ax_write(0x114,0);
        ax_write(0x000,1); ax_write(0x11c,1);
        d.trusted_profile_enabled=1; d.ingress_enabled=1;
        check(!d.metadata_activated&&!ingest_book&&!actual_ar&&!d.publish_valid&&!d.queue_busy,
              "bare profile enable or doorbell enabled ingress before provisioning");
        provision();
        if(seed_error) {
            hold(hold_edges);
            check(seed_takes==3&&seed_commits==2&&meta_seed_acks==3&&meta_wr_paid==1&&!meta_rd_cfgs&&
                  !meta_rd_paid&&!actual_ar&&!actual_r&&!stage_count&&!total.launches&&
                  meta_phy_failures==1&&meta_native_errors==1&&!meta_storage[2]&&!meta_storage[3]&&
                  batch.reason()==session_api::Reason::boot_denied&&!batch.pending(),
                  "actual seed failure did not retain exact successful prefix / zero younger effects");
            output();
            return;
        }
        check(seed_takes==4&&seed_commits==4&&meta_seed_acks==4&&meta_wr_paid==1&&meta_rd_paid==1&&
              meta_writes==std::array<unsigned,4>{1,1,1,1}&&!actual_ar,
              "metadata activation lacked all distinct real paid protected seeds");
        acquire(jobs[1]);
        if (read_error||span_error)
            ingress_mode=read_error?InMode::ReadError:InMode::BadSpan;
        acquire(jobs[2]);
        if(read_error||span_error) {
            hold(hold_edges);
            check(ingest_book==2&&actual_ar==4&&actual_r==4&&ingest_responses==2&&host_typed_failures==1&&
                  meta_reads==std::array<unsigned,4>{1,1,1,1}&&meta_phy_failures==unsigned(read_error)&&
                  meta_native_errors==unsigned(read_error)&&stage_count==1&&d.slot_live==1&&d.staged_tail==64&&
                  !d.qualified_tail&&!d.retired_tail&&!total.launches&&!total.commit&&!cmp_aw&&!batch_doorbells&&
                  batch.staged()[0]&&batch.staged()[0]->stage_paid&&batch.staged()[1]&&!batch.staged()[1]->stage_paid&&
                  batch.reason()==session_api::Reason::ingest_denied&&!batch.pending(),
                  "second typed ingress denial lost staged A or incorrectly let the batch post");
            output();
            return;
        }
        check(ingest_book==2&&ingest_responses==2&&actual_ar==4&&actual_r==4&&stage_goods==2&&
              d.slot_live==3&&d.staged_tail==128&&!d.qualified_tail&&!total.launches,
              "stock metadata reads staged with a false dispatch or lease alias");
        begin(jobs[1]);
        ring(0x120);
        hold(hold_edges);
        check(!p.launch&&!d.rsp_valid&&!d.qualified_tail&&!d.write_req_valid,
              "uncommitted stock LO opened the device descriptor path");
        ring(0x124);
        for(unsigned i=0;i<(fail_transport?1u:2u);++i) {
            if(i) begin(jobs[2]);
            wait([&] { return p.launch==1; },"validated metadata job did not reach real P34");
            wait([&] { return flight&&flight->port==2&&flight->ordinal==0&&flight->cas; },
                 "actual separate device HBM source read not present");
            hold(3); flight->due=cycles;
            deliver_ctas();
            wait([&] { return cmp_b==2*i+1&&cmp_phase==CmpPhase::B; },
                 "actual legacy host result path did not owe the second B");
            take_after_second();
        }
        if(fail_transport) {
            hold(hold_edges);
            check(d.queue_parked&&d.slot_live==3&&!d.retired_tail&&total.launches==1&&total.commit==10&&cmp_b==2&&
                  batch.reason()==session_api::Reason::completion_transport&&!batch.pending()&&
                  !batch.completed()[1]&&batch.completed()[0]&&!batch.completed()[0]->success,
                  "real second B failure falsely reused a slot or paid younger work");
            output();
            return;
        }
        current=nullptr;
        for(unsigned c=0;c<3;++c) for(auto row:stock_rows) stock(c,row,false);
        check(meta_reads==std::array<unsigned,4>{1,1,1,1}&&meta_real_cpls==std::array<unsigned,4>{2,2,2,2}&&
              meta_native_writes==meta_writes&&meta_native_reads==meta_reads&&meta_native_returns==meta_real_cpls&&
              !meta_phy_failures&&!meta_native_errors&&total.launches==2&&total.commit==20&&total.stock_read==27&&
              total.outer==2&&cmp_b==4&&batch.phase()==session_api::Phase::finished&&!batch.pending()
              && batch.completed()[0]&&batch.completed()[1]&&d.retired_tail==128&&!d.slot_live,
              "exact new software+stock device completion evidence differs");
        output();
    }
''')
replace('PASS p165_banked_descriptor_queue','PASS p167_guarded_batch')
replace('<<(seed_error?"seed-media":read_error?"read-media":"normal")',
        '<<(seed_error?"seed-media":read_error?"read-media":span_error?"bad-span":fail_transport?"fail-second-b":"normal")')
replace('                 <<" stock_read="<<total.stock_read',
        '''                 <<" stock_read="<<total.stock_read
                 <<" batch_lohi="<<batch_doorbells<<" batch_lohi_paid="<<batch_doorbell_paid
                 <<" held_axil="<<held_doorbell<<" completion_b="<<cmp_b
                 <<" retired="<<d.retired_tail<<" live="<<unsigned(d.slot_live)''')
with a.out.open("x",encoding="ascii") as f:
    f.write(s)
