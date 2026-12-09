#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Mount diagnostic AXI host metadata fixtures over the original P163 checks."""
import argparse
from hashlib import sha256
from pathlib import Path

def one(s,x,y):
    if s.count(x)!=1: raise ValueError("changed exact P163 driver role: "+x[:100])
    return s.replace(x,y,1)

p=argparse.ArgumentParser(allow_abbrev=False)
p.add_argument("--source",type=Path,required=True)
p.add_argument("--out",type=Path,required=True)
a=p.parse_args()
r=a.source.read_bytes()
if sha256(r).hexdigest()!="07b08f98a0e2ff9d715e9a661392c96d5d8c5f477fbc921e5e4846e9c9e0d1ff":
    raise ValueError("expected exact mounted P163 driver")
s=r.decode().replace("tb_p163_descriptor_queue_top","tb_p164_descriptor_host_ingress_top")
s=one(s,"    unsigned source() const { return kind == Reject ? reject_src : src_base; }","    bool slot_b() const { return meta == 0x400; }\n    unsigned source() const { return slot_b() ? reject_src : src_base; }")
s=one(s,"return kind == Reject ? reject_lo : payload_lo;","return slot_b() ? reject_lo : payload_lo;")
s=one(s,"return kind == Reject ? reject_hi : payload_hi;","return slot_b() ? reject_hi : payload_hi;")
s=one(s,"return kind == Reject ? 128 : 64;","return slot_b() ? 128 : 64;")
s=one(s,"return kind == Reject ? 0x125u : 0x124u;","return slot_b() ? 0x125u : 0x124u;")
s=one(s,"return kind == Good && i == 0 ? 8 : 9;","return ((source()+4*origin)>>6) + unsigned(kind==Good && i>0);")
s=one(s,'{Job::Reject,"fetched-reject",0xa7,0x400,5,0,256,0x13c,0x120,0x160,p33_fetch_rejected,p32_bad_span}',
       '{Job::Reject,"upstream-bad-span",0xa7,slot,5,0,256,0x03c,0x020,0x060,p33_fetch_rejected,p32_bad_span}')
s=one(s,'{Job::Partial,"aggregate-first-media-fail",0xe7,slot,6,1,4,0x13c,0x100,0x180,p33_accepted,0}',
       '{Job::Good,"second-ready-tile",0xa7,0x400,5,0,4,0x13c,0x120,0x160,p33_accepted,0}')
s=one(s,'        return Byte(words[o/4] >> (8*(o%4)));\n    }',
       '''        return Byte(words[o/4] >> (8*(o%4)));
    }
    if (addr>=reject_src && addr<reject_src+20) {
        const unsigned o=addr-reject_src;
        return Byte((words[o/4] ^ 0x3fc7429bu) >> (8*(o%4)));
    }''')
s=one(s,"d.dxa_cmd_source_base == src_base","d.dxa_cmd_source_base == current->source()")
s=one(s,"d.src_addr == src_base + 4*(current->origin + p.src_req)","d.src_addr == current->source() + 4*(current->origin + p.src_req)")
s=one(s,"Byte(words[e+current->origin] >> (8*i))","source_byte(current->source()+4*(e+current->origin)+i)")
s=one(s,"const auto expected = error ? Word{0} : words.at(p.src_rsp + current->origin);",
       "const auto expected = error ? Word{0} : (words.at(p.src_rsp + current->origin) ^ (current->slot_b()?0x3fc7429bu:0u));")
s=one(s,"    Beat metadata(unsigned ordinal) const {","""    Record record_for(const Job& job) const {
        Record bytes=records.at(job.kind);
        for(unsigned i=0;i<4;++i) bytes[8+i]=Byte(job.source()>>(8*i));
        return bytes;
    }
    Beat metadata(unsigned ordinal) const {""")
s=one(s,"records.at(current->kind)[64*ordinal+i]","record_for(*current)[64*ordinal+i]")
s=one(s,'    bool seen_observer = false;', '''    bool seen_observer = false;
    enum class InMode { Good, ReadError, ReadErrorLow, WrongRId, BadLast, BadSpan, BadRecord };
    InMode ingress_mode=InMode::Good;
    const Job* ingesting=nullptr;
    Record immutable_host{};
    unsigned ingest_book=0, ingest_responses=0, actual_ar=0, actual_r=0, job_ar=0, job_r=0, stage_goods=0;
    unsigned ar_due=0, registered_ar=0, ingress_ar_held=0, ingress_r_delay=0;
    bool host_read_debt=false;
    std::uint64_t owed_address=0;
    unsigned host_typed_failures=0;''')
s=one(s,'        drive_host();\n        d.eval();','        drive_host();\n        drive_ingress_model();\n        d.eval();')
s=one(s,'        observe_host();\n        observe_guard_returns();','        observe_host();\n        observe_ingress_model();\n        observe_guard_returns();')
s=one(s,'        if (d.publish_valid && d.publish_ready) {\n            check((stage_count',
       '        if (d.ingress_staged_fire) {\n            check((stage_count')
s=one(s,'d.stage_ticket == 64','d.ingress_staged_ticket == 64')
s=one(s,'d.stage_ticket == 128','d.ingress_staged_ticket == 128')
s=one(s,'            ++stage_count;','''            check(ingesting && job_ar==2 && job_r==2 && ingress_mode==InMode::Good &&
                  d.ingress_staged_epoch==ingesting->epoch(),"real P163 stage escaped complete checked host intake");
            ++stage_count; ++stage_goods;''')
s=one(s,'    void stage(const Job& j, bool first) {','    bool rejects_protocol() const {\n        return ingress_mode==InMode::WrongRId || ingress_mode==InMode::BadLast;\n    }\n    unsigned expected_status() const {\n        switch(ingress_mode) {\n        case InMode::ReadError:case InMode::ReadErrorLow:return 2;\n        case InMode::BadRecord:return 3;\n        case InMode::BadSpan:return 4;\n        default:return 0;\n        }\n    }\n    unsigned required_reads() const { return ingress_mode==InMode::ReadErrorLow?1:2; }\n    const char* mode_name() const {\n        switch(ingress_mode) {\n        case InMode::ReadError:return "source-slverr";\n        case InMode::ReadErrorLow:return "lower-source-slverr";\n        case InMode::WrongRId:return "wrong-source-rid";\n        case InMode::BadLast:return "not-last";\n        case InMode::BadSpan:return "clean-bad-span";\n        case InMode::BadRecord:return "clean-bad-record";\n        default:return "normal";\n        }\n    }\n    void drive_ingress_model() {\n        d.src_axi_arready = !host_read_debt && ingress_ar_held>=3;\n        d.src_axi_rvalid = host_read_debt && cycles>=ar_due;\n        d.src_axi_rid = (ingress_mode==InMode::WrongRId && job_r==1) ? 0x39 : 0x19;\n        d.src_axi_rlast = !(ingress_mode==InMode::BadLast && job_r==1);\n        d.src_axi_rresp = ((ingress_mode==InMode::ReadError && job_r==1) ||\n                          (ingress_mode==InMode::ReadErrorLow && job_r==0)) ? 2 : 0;\n        Beat line{};\n        if (host_read_debt) {\n            const unsigned offset = (owed_address & 64) ? 64 : 0;\n            for(unsigned i=0;i<64;++i) line[i]=immutable_host[offset+i];\n        }\n        pack(d.src_axi_rdata,line);\n    }\n    void observe_ingress_model() {\n        if (d.publish_valid && d.publish_ready) {\n            check(ingesting && d.stage_ticket==ingesting->ticket() && d.stage_epoch==ingesting->epoch(),\n                  "no actual matching trusted ingest command");\n            ++ingest_book;\n        }\n        if (d.src_axi_arvalid) {\n            check(ingesting && !host_read_debt && job_ar<required_reads() && job_ar==job_r &&\n                  d.src_axi_araddr==0x8000+(ingesting->slot_b()?128:0)+64*job_ar &&\n                  d.src_axi_arid==0x19 && !d.src_axi_arlen && d.src_axi_arsize==6 && d.src_axi_arburst==1 &&\n                  !d.ingress_staged_fire,"host descriptor request before bound authorization or with wrong shape");\n            if(!d.src_axi_arready) ++ingress_ar_held;\n            else {\n                owed_address=d.src_axi_araddr;\n                host_read_debt=true; ar_due=cycles+5;\n                ++actual_ar; ++job_ar;\n            }\n        }\n        if (host_read_debt && cycles<ar_due && d.src_axi_rready)\n            ++ingress_r_delay;\n        if (d.src_axi_rvalid && d.src_axi_rready) {\n            check(ingesting && host_read_debt && job_ar==job_r+1 && !d.ingress_staged_fire,\n                  "unmatched host AXI R or premature stage on raw response edge");\n            ++actual_r; ++job_r; host_read_debt=false;\n        }\n        if(d.ingress_report_valid) {\n            check(ingesting && !host_read_debt && job_ar==required_reads() && job_r==required_reads() && !rejects_protocol() &&\n                  d.ingress_report_ticket==ingesting->ticket() && d.ingress_report_epoch==ingesting->epoch() &&\n                  d.ingress_report_tag==ingesting->tag && d.ingress_report_status==expected_status() &&\n                  d.ingress_report_meta_beats==(expected_status()==2?required_reads()-1:2) &&\n                  bool(d.ingress_report_stage_paid)==(ingress_mode==InMode::Good),\n                  "typed ingest report not from exact matched reads plus decoder/stage payment");\n            if(d.ingress_ready_to_report) {\n                ++ingest_responses;\n                if(expected_status()!=0) ++host_typed_failures;\n            }\n        }\n    }\n    void acquire(const Job& j) {\n        check(!ingesting && !host_read_debt,"overlapped trusted host slot snapshot ownership");\n        ingesting=&j;\n        command(j);\n        d.stage_ticket=j.ticket(); d.stage_epoch=j.epoch();\n        immutable_host=record_for(j);\n        if(ingress_mode==InMode::BadRecord) {\n            check(!immutable_host[116],"clean reserved-byte control was already invalid");\n            immutable_host[116]=1;\n        }\n        job_ar=job_r=0;\n        const unsigned before=ingest_book, reports=ingest_responses;\n        wait([&] { return ingest_book==before+1; }, "trusted ingress command never accepted");\n        d.publish_valid=0;\n        if (rejects_protocol()) {\n            wait([&] { return d.ingress_parked && job_r==2; }, "actual malformed second R was not observed/parked");\n            hold(hold_edges);\n            check(d.ingress_protocol_fault && !d.ingress_report_valid && !d.src_axi_arvalid\n                  && !d.src_axi_rready && !d.staged_tail && !d.slot_live && !d.ingress_staged_fire,\n                  "protocol-aborted acquisition synthesized staging or report");\n        } else {\n            wait([&] { return d.ingress_report_valid; }, "exact typed ingress terminal unavailable");\n            const auto status=expected_status();\n            hold(hold_edges);\n            check(d.ingress_report_valid && d.ingress_report_status==status &&\n                  !d.ingress_parked && bool(d.staged_tail == j.ticket())==(status==0),\n                  "held typed ingress result drifted or authorized a denied descriptor");\n            d.ingress_ready_to_report=1;\n            wait([&] { return ingest_responses==reports+1; }, "typed ingress report did not pay");\n            d.ingress_ready_to_report=0;\n        }\n        ingesting=nullptr;\n    }\n'+'\n    void legacy_stage(const Job& j, bool first) {')
s=one(s,'        d.trusted_profile_enabled=0; d.stop_new=0;', '''        for (int i=1;i<argc;++i) {
            const std::string m=argv[i];
            if(m=="source-slverr") ingress_mode=InMode::ReadError;
            else if(m=="lower-source-slverr") ingress_mode=InMode::ReadErrorLow;
            else if(m=="wrong-source-rid") ingress_mode=InMode::WrongRId;
            else if(m=="not-last") ingress_mode=InMode::BadLast;
            else if(m=="clean-bad-span") ingress_mode=InMode::BadSpan;
            else if(m=="clean-bad-record") ingress_mode=InMode::BadRecord;
        }
        d.ingress_enabled=0; d.ingress_ready_to_report=0;
        d.src_axi_arready=0; d.src_axi_rvalid=0; d.src_axi_rid=0; d.src_axi_rresp=0; d.src_axi_rlast=0;
        pack(d.src_axi_rdata,Beat{});
        d.trusted_profile_enabled=0; d.stop_new=0;''')
start=s.index('    void all() {')
end=s.index('\n};\n}  // namespace',start)
s=s[:start]+'    void all() {\n        for(unsigned c=0;c<3;++c) for(auto row:stock_rows) stock(c,row,true);\n        ax_write(0x110,0x1000); ax_write(0x114,0);\n        ax_write(0x000,1); ax_write(0x11c,1);\n        d.trusted_profile_enabled=1;\n        command(jobs[1]); d.stage_ticket=64; d.stage_epoch=jobs[1].epoch();\n        hold(4);\n        check(!ingest_book&&!actual_ar&&!d.publish_ready&&!d.queue_busy,\n              "stock enable without independent ingest authority accepted work");\n        d.publish_valid=0;\n        d.ingress_enabled=1;\n        if(ingress_mode!=InMode::Good) {\n            acquire(ingress_mode==InMode::BadSpan?jobs[0]:jobs[1]);\n            hold(hold_edges);\n            check(ingest_book==1&&actual_ar==required_reads()&&actual_r==required_reads()&&!stage_count&&!stage_goods&&\n                  !d.qualified_tail&&!total.launches&&!total.commit&&!total.native_req&&!cmp_aw&&!d.rsp_valid,\n                  "failed host descriptor acquisition had queue, CTA, guard or write side effects");\n            check(ingest_responses==(rejects_protocol()?0:1) && host_typed_failures==ingest_responses,\n                  "protocol vs whole typed denial attributable behavior differs");\n            output();\n            return;\n        }\n\n        acquire(jobs[1]); acquire(jobs[2]);\n        check(ingest_book==2&&ingest_responses==2&&actual_ar==4&&actual_r==4&&stage_goods==2&&\n              d.slot_live==3&&d.staged_tail==128&&!d.qualified_tail&&!total.launches,\n              "staging host descriptors itself dispatched work or aliased allocations");\n        begin(jobs[1]);\n        ax_write(0x120,128);\n        hold(hold_edges);\n        check(!p.launch&&!d.rsp_valid&&!d.qualified_tail&&!d.write_req_valid,\n              "real low register did not stay provisional");\n        ax_write(0x124,0);\n        for (unsigned i=0;i<2;++i) {\n            if (i) begin(jobs[2]);\n            wait([&] { return p.launch==1; },"real descriptor did not reach P34");\n            wait([&] { return flight&&flight->port==2&&flight->ordinal==0&&flight->cas; },\n                 "actual modeled HBM source read not present");\n            hold(3);\n            flight->due=cycles;\n            deliver_ctas();\n            wait([&] { return cmp_b==2*i+1&&cmp_phase==CmpPhase::B; },\n                 "held stock host progress missing after real CTA terminal");\n            take_after_second();\n        }\n        current=nullptr;\n        for(unsigned c=0;c<3;++c) for(auto row:stock_rows) stock(c,row,false);\n        Beat expected{}; expected[0]=128;\n        check(cmp_mem[0]==expected&&cmp_mem[1]==expected&&total.launches==2&&real_services==2&&total.outer==2&&\n              total.children==2&&total.agg==2&&total.commit==20&&cmp_b==4&&cmp_store==4&&\n              total.stock_read==27&&total.req==std::array<unsigned,3>{4,4,12}&&total.req==total.rsp,\n              "final independent completion, CTA, guarded media or stock read scope mismatch");\n        output();\n    }\n    void output() {\n        std::cout<<"PASS p164_descriptor_host_ingress checks="<<checks<<" cycles="<<cycles<<" mode="<<mode_name()\n                 <<" ingest_commands="<<ingest_book<<" host_ar="<<actual_ar<<" host_r="<<actual_r\n                 <<" ingress_reports="<<ingest_responses<<" typed_denials="<<host_typed_failures\n                 <<" stage_paid="<<stage_goods<<" dispatches="<<total.launches<<" cta_writes="<<total.commit\n                 <<" completion_b="<<cmp_b<<" host_paid="<<total.outer<<" stock_read="<<total.stock_read\n                 <<" first_ar_held="<<ingress_ar_held<<" host_r_delays="<<ingress_r_delay<<\'\\n\';\n        d.final();\n    }\n'+s[end:]
with a.out.open("x") as f:f.write(s)
