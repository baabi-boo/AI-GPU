#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run the optional P169 client over the exact P168 typed pin transport."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

cli=ArgumentParser(allow_abbrev=False)
cli.add_argument("--source",type=Path,required=True)
cli.add_argument("--out",type=Path,required=True)
a=cli.parse_args()
raw=a.source.read_bytes()
if sha256(raw).hexdigest()!="b3fc3980c63c24800d8cace60542c4c298acad4a0e26b2a85a7c43d45532376d":
    raise ValueError("P168 driver no longer matches measured bytes")
s=raw.decode("ascii").replace("Vtb_p168_guarded_host_transport_top","Vtb_p169_dxa_transport_client_top")

def replace(old,new):
    global s
    if s.count(old)!=1:raise ValueError("lost exact P168 driver anchor "+repr(old[:100]))
    s=s.replace(old,new,1)

def cut(a,b,c):
    global s
    i=s.index(a)
    j=s.index(b,i+len(a))
    s=s[:i]+c+s[j:]

replace('#include "dxa_guarded_batch.h"','#include "dxa_transport_client.h"')
replace('namespace session_api = vortex::dxa::guarded_batch;',
        'namespace session_api = vortex::dxa::guarded_batch;\nnamespace client_api = vortex::dxa::transport_client;')
replace('static_assert(src_base + 4*256 + 4 == 0x641',
        '''constexpr Job partial_job{Job::Partial,"first-paid-partial",0xa7,slot,6,1,4,0x03c,0x020,0x060,p33_accepted,0};
static_assert(src_base + 4*256 + 4 == 0x641''')
replace('    session_api::Session batch;', '''    client_api::Client client;
    const session_api::Session& batch=client.session();
    unsigned proper_partial_reports=0, preserved_service_on_transport_error=0;''')
replace('unsigned next_token=1, tr_captures=0,','unsigned tr_captures=0,')
replace('bool bad_command=false, late_stop=false, setup_stop=false;',
        'bool partial_mode=false, late_stop=false, setup_stop=false;')
replace('    Record record_for(const Job& job) const {',
        '''    const Job& first_job() const { return partial_mode?partial_job:jobs[1]; }
    Record record_for(const Job& job) const {''')
replace('bool(d.host_success) == (!fail_transport && j.child()),',
        'bool(d.host_success) == (!fail_transport && j.child() && j.kind != Job::Partial),')

cut('    unsigned put(', '    void disposition(', '''    unsigned put(unsigned kind,unsigned epoch=0,unsigned tag=0,unsigned ticket=0,
                 unsigned index=0,const Beat& data=Beat{}) {
        check(!d.tr_cmd_valid,"overlapping upper command");
        const auto cmd=client.pending_command();
        check(cmd && static_cast<unsigned>(cmd->kind)==kind && cmd->epoch==epoch &&
              cmd->tag==tag && cmd->ticket==ticket && cmd->seed_index==index
              && cmd->seed==data && cmd->token==tr_captures+1,
              "production client did not produce independently expected upper packet");
        const auto token=cmd->token;
        const auto before=tr_captures, takes=tr_takes;
        const auto child_before=batch.phase();
        d.tr_cmd_kind=static_cast<unsigned>(cmd->kind); d.tr_cmd_token=token;
        d.tr_cmd_epoch=cmd->epoch; d.tr_cmd_tag=cmd->tag; d.tr_cmd_ticket=cmd->ticket;
        d.tr_cmd_index=cmd->seed_index; pack(d.tr_cmd_data,cmd->seed);
        d.tr_cmd_valid=1;
        wait([&] { return tr_captures==before+1; },"expected upper capture absent");
        d.tr_cmd_valid=0;
        check(tr_takes==takes && client.accept_capture(*cmd)==session_api::Event::advanced
              && batch.phase()==child_before && !client.pending_command(),
              "upper capture created a nested lower-taken credit");
        return token;
    }
''')
replace('''        check(tr_takes+tr_cancels+tr_bad==before+1 && tr_take_token==token
              && tr_take_kind==kind && tr_disposition_code==code,
              "management receipt didn't pay exactly once");''',
'''        check(tr_takes+tr_cancels+tr_bad==before+1 && tr_take_token==token
              && tr_take_kind==kind && tr_disposition_code==code,
              "management receipt didn't pay exactly once");
        const client_api::ManagementReceipt received{static_cast<client_api::Disposition>(tr_disposition_code),
             static_cast<client_api::CommandKind>(tr_take_kind),static_cast<std::uint16_t>(tr_take_token)};
        check(client.accept_disposition(received)==(code?session_api::Event::halted:session_api::Event::advanced),
              "client did not attribute independently witnessed disposition");''')
replace('''        d.tr_init_ready=1; tick(); d.tr_init_ready=0;
        check(tr_init_pays==1,"true setup result did not pay");''',
'''        const client_api::InitializationReceipt initialization{d.tr_init_token,d.tr_init_mask,
            d.tr_init_bresp,bool(d.tr_init_interrupted)};
        d.tr_init_ready=1; tick(); d.tr_init_ready=0;
        check(tr_init_pays==1 && client.accept_initialization(initialization)==
              (setup_stop?session_api::Event::halted:session_api::Event::advanced),
              "true setup result did not pay");''')
replace('''        check(batch.accept_offer(*pending)==session_api::Event::advanced && !batch.pending(),
              "session failed to attribute actual accepted ingest");''',
'''        check(!batch.pending(),"session failed to attribute actual accepted ingest");''')
replace('''        d.tr_ingest_ready=1;
        wait([&] { return ingest_responses==reports+1; }, "typed ingress report did not pay");
        d.tr_ingest_ready=0;
        check(batch.accept_ingest(result)==''',
'''        const client_api::IngestReceipt ingress{d.tr_ingest_token,result};
        d.tr_ingest_ready=1;
        wait([&] { return ingest_responses==reports+1; }, "typed ingress report did not pay");
        d.tr_ingest_ready=0;
        check(client.accept_ingest(ingress)==''')

replace('''        check(d.tr_completion_valid,"completion missing after paid HI and genuine stock terminal");
        const session_api::Completion got{{d.tr_completion_ticket,d.tr_completion_epoch,d.tr_completion_tag},
            bool(d.tr_completion_success),d.tr_completion_b0,d.tr_completion_b1};
        d.tr_completion_ready=1;
        wait([&] { return p.outer==1; }, "true outward receipt didn't pay");
        d.tr_completion_ready=0;
        check(batch.accept_completion(got)==(fail_transport?session_api::Event::halted:session_api::Event::advanced)
              && batch.completed()[index] && batch.completed()[index]->success==!fail_transport,
              "session did not preserve the actual matched typed completion");''',
'''        check(d.tr_completion_valid && d.tr_completion_payload_exact && !client.completed()[index],
              "detailed result missing or stored while genuine upper result still held");
        const session_api::Completion got{{d.tr_completion_ticket,d.tr_completion_epoch,d.tr_completion_tag},
            bool(d.tr_completion_success),d.tr_completion_b0,d.tr_completion_b1};
        const client_api::ServiceReport service{
            d.tr_service_publish_status,d.tr_service_publish_committed_bytes,bool(d.tr_service_fetch_valid),
            d.tr_service_fetch_status,d.tr_service_fetch_meta_beats,bool(d.tr_service_fetch_corrected),
            bool(d.tr_service_child_valid),d.tr_service_aggregate_cta_mask,d.tr_service_aggregate_notified_mask,
            d.tr_service_aggregate_outcome,d.tr_service_aggregate_status,d.tr_service_aggregate_codec_status,
            {d.tr_service_committed_bytes[0],d.tr_service_committed_bytes[1],d.tr_service_committed_bytes[2]},
            bool(d.tr_service_lease_protocol_fault)};
        check(service.publish_status==d.rsp_publish_status
              && service.publish_committed_bytes==d.rsp_publish_committed_bytes
              && service.fetch_valid==bool(d.rsp_fetch_valid) && service.fetch_status==d.rsp_fetch_status
              && service.fetch_meta_beats==d.rsp_fetch_meta_beats && service.fetch_corrected==bool(d.rsp_fetch_corrected)
              && service.child_valid==bool(d.rsp_child_valid) && service.aggregate_cta_mask==d.rsp_agg_cta_mask
              && service.aggregate_notified_mask==d.rsp_agg_notified_mask
              && service.aggregate_outcome==d.rsp_agg_outcome && service.aggregate_status==d.rsp_agg_status
              && service.aggregate_codec_status==d.rsp_agg_codec_status
              && service.lease_protocol_fault==bool(d.rsp_lease_protocol_fault),
              "named upper report fields differed from original true stock service");
        for(unsigned c=0;c<3;++c)
            check(service.committed_bytes[c]==d.rsp_agg_bytes[c],"original per-CTA prefix was not carried through");
        d.tr_completion_ready=1;
        wait([&] { return p.outer==1; }, "true outward receipt didn't pay");
        d.tr_completion_ready=0;
        check(client.accept_completion({got,service})==(fail_transport?session_api::Event::halted:session_api::Event::advanced)
              && batch.completed()[index] && client.completed()[index],
              "session did not preserve the actual matched typed completion");
        const auto& receipt=*client.completed()[index];
        const auto& report=receipt.service;
        check(receipt.original.identity.ticket==current->ticket() && receipt.original.identity.epoch==current->epoch()
              && receipt.original.identity.tag==current->tag && receipt.original.success==got.success
              && receipt.original.first_response==got.first_response
              && receipt.original.second_response==got.second_response
              && report.publish_status==service.publish_status
              && report.publish_committed_bytes==service.publish_committed_bytes
              && report.fetch_valid==service.fetch_valid && report.fetch_status==service.fetch_status
              && report.fetch_meta_beats==service.fetch_meta_beats && report.fetch_corrected==service.fetch_corrected
              && report.child_valid==service.child_valid && report.aggregate_cta_mask==service.aggregate_cta_mask
              && report.aggregate_notified_mask==service.aggregate_notified_mask
              && report.aggregate_outcome==service.aggregate_outcome && report.aggregate_status==service.aggregate_status
              && report.aggregate_codec_status==service.aggregate_codec_status
              && report.committed_bytes==service.committed_bytes && report.lease_protocol_fault==service.lease_protocol_fault,
              "paid public report was reconstructed or mutated");
        if (current->kind==Job::Partial) {
            check(!got.success && !got.first_response && !got.second_response
                  && report.aggregate_outcome==2 && report.aggregate_status==3
                  && report.aggregate_cta_mask==5 && report.aggregate_notified_mask==5
                  && report.committed_bytes==std::array<std::uint16_t,3>{8,0,8},
                  "clean completion transport erased real inner partial failure");
            ++proper_partial_reports;
        } else if(fail_transport) {
            check(!got.success && !got.first_response && got.second_response==2
                  && !report.aggregate_outcome && !report.aggregate_status
                  && report.committed_bytes==std::array<std::uint16_t,3>{20,0,20},
                  "outward failure erased genuine successful inner service report");
            ++preserved_service_on_transport_error;
        }''')
replace('if(m=="bad-command") bad_command=true;','if(m=="partial-payload") partial_mode=true;')
replace('||m=="bad-command"||m=="late-stop"','||m=="partial-payload"||m=="late-stop"')
replace('unsigned(bad_command)+unsigned(late_stop)','unsigned(partial_mode)+unsigned(late_stop)')
cut('    void provision() {','        const auto boot=batch.pending();','''    void prepare_work() {
        auto input=[](const Job& j,unsigned source) {
            vortex::dxa::le128::Descriptor record{};
            record.source=source; record.rank=1; record.element_log2=2; record.expected_bytes=20;
            record.axes[0]={static_cast<std::uint16_t>(j.shape),5,static_cast<std::int32_t>(j.origin),j.stride};
            return session_api::Job{j.epoch(),static_cast<std::uint8_t>(j.tag),record};
        };
        std::array<session_api::Job,2> work{{input(first_job(),first_job().source()),
                                          input(jobs[2],span_error?src_base:jobs[2].source())}};
        check(client.prepare(provisioning_epoch,work).status==session_api::Preparation::ready,
              "reusable client could not prepare both exact jobs before initialization");
        work={};
    }
    void provision() {
        const auto a=record_for(first_job());
        auto b=record_for(jobs[2]);
        if (span_error) for(unsigned i=0;i<4;++i) b[8+i]=Byte(src_base>>(8*i));
        for(unsigned lane=0;lane<4;++lane)
            for(unsigned i=0;i<64;++i) seed_image[lane][i]=(lane<2?a:b)[64*(lane&1u)+i];

''')
replace('bootstrap_book==1 && batch.accept_offer(*boot)==session_api::Event::advanced',
        'bootstrap_book==1 && batch.phase()==session_api::Phase::seed')
replace('seed_takes==lane+1 && batch.accept_offer(*pending)==session_api::Event::advanced',
        'seed_takes==lane+1')
replace('''        d.tr_boot_ready=1;
        wait([&] { return bootstrap_report==1; },"true held boot proof not paid");
        d.tr_boot_ready=0;
        check(batch.accept_boot(result)==''',
'''        const client_api::BootReceipt old_boot{d.tr_boot_token,result};
        d.tr_boot_ready=1;
        wait([&] { return bootstrap_report==1; },"true held boot proof not paid");
        d.tr_boot_ready=0;
        check(client.accept_boot(old_boot)==''')
replace('batch.observe_activation()','client.observe_activation()')
replace('true_aw==aw+1 && true_w==ws+1 && batch.accept_offer(*pending)==session_api::Event::advanced',
        'true_aw==aw+1 && true_w==ws+1 && !batch.pending()')
replace('''        d.tr_post_ready=1; tick(); d.tr_post_ready=0;
        check(true_b==before+1 && tr_post_pays==pays+1
              && batch.accept_doorbell({high?0x124u:0x120u,0})==session_api::Event::advanced,''',
'''        const client_api::PostReceipt report{d.tr_post_token,bool(d.tr_post_hi),d.tr_post_bresp};
        d.tr_post_ready=1; tick(); d.tr_post_ready=0;
        check(true_b==before+1 && tr_post_pays==pays+1
              && client.accept_post(report)==session_api::Event::advanced,''')
cut('        if (bad_command) {','        setup();','        prepare_work();\n')
replace('acquire(jobs[1]);','acquire(first_job());')
replace('begin(jobs[1]);','begin(first_job());')
replace('batch.observe_transport_loss();','client.observe_transport_loss();')
replace('!batch.pending()&&d.slot_live==3&&!d.retired_tail,','!client.pending_command()&&d.slot_live==3&&!d.retired_tail,')
replace('''            wait([&] { return flight&&flight->port==2&&flight->ordinal==0&&flight->cas; },
                 "actual separate device HBM source read not present");
            hold(3); flight->due=cycles;''',
'''            if (current->kind==Job::Partial) {
                wait([&] { return flight && flight->port==2 && flight->ordinal==2 && flight->cas
                                   && flight->error && p.commit==4 && p.src_rsp==2; },
                     "genuine third read media terminal not preceded by actual selected four writes");
                for(unsigned n=0;n<hold_edges;++n) {
                    check(flight && flight->due==withheld && !flight->paid && p.commit==4
                          && !d.rsp_valid && !client.completed()[0],
                          "late partial candidate retired before actual injected old medium return");
                    ++total.held_partial_error;
                    tick();
                }
                flight->due=cycles;
            } else {
                wait([&] { return flight&&flight->port==2&&flight->ordinal==0&&flight->cas; },
                     "actual separate device HBM source read not present");
                hold(3); flight->due=cycles;
            }''')
replace('!batch.completed()[1]&&batch.completed()[0]&&!batch.completed()[0]->success,',
        '!batch.completed()[1]&&batch.completed()[0]&&!batch.completed()[0]->success\n                  && preserved_service_on_transport_error==1,')
replace('total.launches==2&&total.commit==20&&total.stock_read==27&&',
        'total.launches==2&&total.commit==(partial_mode?14u:20u)&&total.stock_read==27&&')
replace('&& batch.completed()[0]&&batch.completed()[1]&&d.retired_tail==128&&!d.slot_live,',
        '''&& batch.completed()[0]&&batch.completed()[1]&&d.retired_tail==128&&!d.slot_live
              && proper_partial_reports==unsigned(partial_mode)
              && total.held_partial_error==(partial_mode?hold_edges:0u)
              && total.phy_error==unsigned(partial_mode),''')
replace("PASS p168_guarded_transport","PASS p169_transport_client")
replace('bad_command?"bad-command"','partial_mode?"partial-payload"')
replace('<<" held_host_behind_hi="<<held_host_behind_hi',
        '''<<" held_host_behind_hi="<<held_host_behind_hi
                 <<" detailed_partial="<<proper_partial_reports
                 <<" detailed_transport_error="<<preserved_service_on_transport_error
                 <<" held_partial_phys="<<total.held_partial_error
                 <<" payload_media_errors="<<total.phy_error''')
with a.out.open("x",encoding="ascii") as f:
    f.write(s)
