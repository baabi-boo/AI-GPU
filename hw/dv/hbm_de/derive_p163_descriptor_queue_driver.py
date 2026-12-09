#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
from hashlib import sha256
from pathlib import Path
import argparse

def once(s,a,b):
    if s.count(a)!=1: raise ValueError(f"unexpected exact driver context: {a[:90]}")
    return s.replace(a,b,1)
def region(s,a,b,v):
    if s.count(a)!=1 or s.count(b)!=1: raise ValueError(f"unexpected driver range: {a!r}")
    return s[:s.index(a)]+v+s[s.index(b):]
p=argparse.ArgumentParser(allow_abbrev=False)
p.add_argument("--source",type=Path,required=True)
p.add_argument("--out",type=Path,required=True)
a=p.parse_args()
raw=a.source.read_bytes()
if sha256(raw).hexdigest()!="caf0b216e368020f437eb182c7b488f76c950cbaceeccfb1f889d0944376af8d":
    raise ValueError("unexpected stock P34 native driver")
s=raw.decode().replace("tb_dxa_v2_guarded_descriptor_service_top","tb_p163_descriptor_queue_top")
s=once(s,'constexpr unsigned hold_edges', 'constexpr unsigned reject_src = 0x4bd, reject_lo = 0x480, reject_hi = 0x600;\nconstexpr unsigned hold_edges')
start=s.index('constexpr char reject_hex[]')
end=s.index('constexpr char good_hex[]',start)
s=s[:start]+once(s[start:end],"3d020000","bd040000")+s[end:]
s=once(s,'{Job::Reject,"fetched-reject",0x37,slot,5,0,256,0x03c,0x000,0x100,p33_fetch_rejected,p32_bad_span}',
       '{Job::Reject,"fetched-reject",0xa7,0x400,5,0,256,0x13c,0x120,0x160,p33_fetch_rejected,p32_bad_span}')
s=once(s,'{Job::Good,"publication-first",0xa7,slot,5,0,4,0x03c,0x000,0x100,p33_accepted,0}',
       '{Job::Good,"first-ready-tile",0xa7,slot,5,0,4,0x03c,0x020,0x060,p33_accepted,0}')
s=once(s,'    unsigned publish_status, fetch_status;','''    unsigned publish_status, fetch_status;
    unsigned source() const { return kind == Reject ? reject_src : src_base; }
    unsigned payload_lower() const { return kind == Reject ? reject_lo : payload_lo; }
    unsigned payload_upper() const { return kind == Reject ? reject_hi : payload_hi; }
    unsigned ticket() const { return kind == Reject ? 128 : 64; }
    unsigned epoch() const { return kind == Reject ? 0x125u : 0x124u; }''')
s=once(s,'d.publish_payload_window_base = payload_lo;','d.publish_payload_window_base = j.payload_lower();')
s=once(s,'d.publish_payload_window_end = payload_hi;','d.publish_payload_window_end = j.payload_upper();')
s=once(s,'d.publish_source_base = src_base;','d.publish_source_base = j.source();')
s=once(s,'d.fetch_payload_window_base == payload_lo && d.fetch_payload_window_end == payload_hi',
       'd.fetch_payload_window_base == current->payload_lower() && d.fetch_payload_window_end == current->payload_upper()')
s=once(s,'d.lease_payload_window_base == payload_lo && d.lease_payload_window_end == payload_hi',
       'd.lease_payload_window_base == current->payload_lower() && d.lease_payload_window_end == current->payload_upper()')
s=once(s,'if (current && p.launch && !p.outer) {','if (current && p.launch && !p.outer && !service_seen) {')
s=once(s,'check(!d.publish_ready && !d.leaf_publish_valid,','check(!d.leaf_publish_valid,')
s=once(s,'    unsigned cycles = 0, checks = 0, lsu_tag = 0;', '''    unsigned cycles = 0, checks = 0, lsu_tag = 0;
    enum class CmpPhase { AW, W, B };
    CmpPhase cmp_phase = CmpPhase::AW;
    unsigned cmp_aw = 0, cmp_w = 0, cmp_b = 0, cmp_store = 0, cmp_withheld = 0;
    unsigned stage_count = 0, registered_reports = 0, real_services = 0, real_writer = 0;
    bool service_seen = false, fail_transport = false, incorrect_bid = false,
         invalid_strobe = false, allow_second = false;
    Beat cmp_pending{};
    std::array<Beat,2> cmp_mem{};
    bool seen_observer = false;''')
s=once(s,'        d.eval();\n        observe_outer();','        drive_host();\n        d.eval();\n        observe_outer();\n        observe_host();')
s=region(s,'        check(bool(d.publish_fire) == (d.publish_valid && d.publish_ready)',
         '        d.clk = 1;', '''        if (d.publish_valid && d.publish_ready) {
            check((stage_count == 0 && d.stage_ticket == 64) ||
                  (stage_count == 1 && d.stage_ticket == 128), "accepted duplicate or wrong queue stage");
            ++stage_count;
        }
        check(bool(d.publish_fire) == (d.leaf_publish_valid && d.leaf_publish_ready),
              "queued dispatch not identical to true P33 acceptance");
        if (d.publish_fire) {
            check(current && !p.launch && !d.lease_valid && !d.rsp_valid &&
                  d.actual_dispatch_ticket == current->ticket() && d.actual_dispatch_epoch == current->epoch() &&
                  d.qualified_tail >= current->ticket() && d.retired_tail == current->ticket() - 64,
                  "real mount issued stale/unstaged/younger descriptor or same-edge old retirement");
            ++p.launch; ++total.launches;
        }
''')
s=once(s,'        const auto& j = *current;\n        check(d.rsp_tag == j.tag',
       '''        const auto& j = *current;
        check(service_seen && seen_observer && d.dispatch_owed && d.slot_live &&
              d.host_ticket == j.ticket() && d.host_epoch == j.epoch() && !d.host_first_bresp &&
              d.host_second_bresp == (fail_transport ? 2 : 0) &&
              bool(d.host_success) == (!fail_transport && j.child()),
              "typed host result lacks exact two-response, identity or success evidence");
        check(d.rsp_tag == j.tag''')
helpers='    void drive_host() {\n        d.cmp_awready = (cycles%4 != 0);\n        d.cmp_wready = (cycles%5 != 1);\n        const bool second_now = (cmp_b&1u) != 0;\n        d.cmp_bvalid = cmp_phase == CmpPhase::B && (!second_now || allow_second);\n        d.cmp_bid = (incorrect_bid && second_now) ? 1 : 0;\n        d.cmp_bresp = fail_transport && second_now ? 2 : 0;\n    }\n    void observe_host() {\n        if (d.service_terminal_fire) {\n            check(current && p.launch && !service_seen && p.pub_result==1 &&\n                  p.agg==unsigned(current->child()) && d.dispatch_owed,\n                  "P34 terminal transferred without true private obligations");\n            service_seen=true; ++real_services;\n        }\n        if (d.writer_book_fire) {\n            check(service_seen && real_writer+1==real_services && d.dispatch_owed && !d.rsp_valid,\n                  "completion enqueue was not after actual P34 terminal");\n            ++real_writer;\n        }\n        if (d.cmp_awvalid) {\n            check(current && service_seen && real_writer==real_services && cmp_phase==CmpPhase::AW &&\n                  d.cmp_awaddr==0x1000+64*(cmp_b&1u) && !d.cmp_awid &&\n                  !d.cmp_awlen && d.cmp_awsize==6 && d.cmp_awburst==1 &&\n                  d.retired_tail==current->ticket()-64 && !d.rsp_valid,\n                  "unexpected stock completion AW or run-ahead");\n            if (d.cmp_awready) { ++cmp_aw; cmp_phase=CmpPhase::W; }\n        }\n        if (d.cmp_wvalid) {\n            check(current && cmp_phase==CmpPhase::W && d.cmp_wstrb==UINT64_MAX && d.cmp_wlast,\n                  "stock completion W lacked exact AW or byte strobes");\n            Beat want{};\n            for(unsigned i=0;i<8;++i) want[i]=Byte(std::uint64_t(current->ticket())>>(8*i));\n            check(unpack<64>(d.cmp_wdata)==want, "host AW/W did not carry exact prior full sequence");\n            if (d.cmp_wready) { cmp_pending=unpack<64>(d.cmp_wdata); ++cmp_w; cmp_phase=CmpPhase::B; }\n        }\n        if (d.cmp_bready && cmp_phase==CmpPhase::B && !d.cmp_bvalid) {\n            check(current && (cmp_b&1u) && !d.rsp_valid && d.dispatch_owed &&\n                  d.retired_tail==current->ticket()-64, "held real second B released queue");\n            ++cmp_withheld;\n        }\n        if (d.cmp_bvalid && d.cmp_bready) {\n            check(current && cmp_phase==CmpPhase::B && d.dispatch_owed && !d.rsp_valid,\n                  "unexpected or unowned actual host B");\n            if (!d.cmp_bresp && !d.cmp_bid) { cmp_mem[cmp_b&1u]=cmp_pending; ++cmp_store; }\n            ++cmp_b; cmp_phase=CmpPhase::AW;\n        }\n        if (d.observer_update) {\n            check(current && !seen_observer && cmp_b==current->ticket()/32 && d.dispatch_owed,\n                  "observer terminal without new matched pair");\n            seen_observer=true; ++registered_reports;\n        }\n    }\n    void ax_write(unsigned addr, unsigned data, unsigned mask=15) {\n        d.ax_awaddr=addr; d.ax_wdata=data; d.ax_wstrb=mask;\n        d.ax_awvalid=d.ax_wvalid=1; d.ax_bready=0;\n        for (unsigned i=0;i<24 && (d.ax_awvalid||d.ax_wvalid);++i) {\n            d.clk=0; d.eval();\n            const bool aw=d.ax_awvalid&&d.ax_awready, w=d.ax_wvalid&&d.ax_wready;\n            tick();\n            if (aw) d.ax_awvalid=0;\n            if (w) d.ax_wvalid=0;\n        }\n        check(!d.ax_awvalid&&!d.ax_wvalid,"AXI-Lite did not accept both address and full word");\n        wait([&] { return d.ax_bvalid; }, "actual stock CSR response not held");\n        check(d.ax_bresp==0,"stock CSR did not claim intended decoded word");\n        d.ax_bready=1; tick(); d.ax_bready=0; d.ax_wstrb=15;\n    }\n    void stage(const Job& j, bool first) {\n        command(j);\n        d.stage_ticket=j.ticket(); d.stage_epoch=j.epoch();\n        wait([&] { return stage_count==(first?1u:2u); }, "trusted exact slot not accepted");\n        d.publish_valid=0;\n    }\n    void begin(const Job& j) {\n        current=&j;\n        p={}; service_seen=seen_observer=allow_second=false;\n        d.rsp_ready=0;\n        d.publish_terminal_allow=d.aggregate_terminal_allow=1;\n        d.cta_ready=canary_cta;\n    }\n    void take_after_second() {\n        check(current && real_services==real_writer && (cmp_b&1u) && d.dispatch_owed,\n              "missing first true B, or service/writer debt not real");\n        const auto before=cmp_withheld;\n        hold(hold_edges);\n        check(cmp_withheld>=before+hold_edges && !d.rsp_valid && d.slot_live &&\n              d.retired_tail==current->ticket()-64,"second physical B hold exposed or released younger");\n        allow_second=true;\n        wait([&] { return d.rsp_valid; }, "qualified held host response never appeared");\n        hold(hold_edges);\n        check(d.retired_tail==current->ticket()-64 && d.slot_live && d.dispatch_owed,\n              "actual transport pair completed but host hold did not retain lease");\n        d.rsp_ready=1;\n        wait([&] { return p.outer==1; }, "true outward receipt didn\'t pay");\n        d.rsp_ready=0;\n        if(fail_transport) {\n            check(d.queue_parked && d.dispatch_owed && d.retired_tail==0 && d.slot_live==3,\n                  "attributed B error released an uncertain allocation");\n        } else {\n            check(!d.queue_parked && !d.dispatch_owed && d.retired_tail==current->ticket() &&\n                  d.slot_live==(current->ticket()==64?2:0), "host-paid exact old slot did not retire");\n        }\n    }\n    void deliver_ctas() {\n        wait([&] { return d.cta_valid == selected; }, "real sparse recipient receipts not offered");\n        d.cta_ready = canary_cta | 4;\n        wait([&] { return p.cta == 4; }, "CTA2 did not independently accept first");\n        hold(3);\n        check(!d.agg_valid && !d.rsp_valid && d.cta_valid == 1, "CTA0 hold did not delay actual aggregate");\n        d.cta_ready = 7;\n        wait([&] { return p.cta == selected; }, "held CTA0 did not really accept");\n    }\n'
s=region(s,"    void start(const Job& j,", "\npublic:\n",helpers)
s=once(s,'        ctx.commandArgs(argc, argv);','''        ctx.commandArgs(argc, argv);
        for (int i=1; i<argc; ++i) {
            const std::string arg=argv[i];
            if(arg=="fail-second-b") fail_transport=true;
            if(arg=="wrong-second-bid") incorrect_bid=true;
            if(arg=="partial-tail-hi") invalid_strobe=true;
        }
        check(unsigned(fail_transport)+unsigned(incorrect_bid)+unsigned(invalid_strobe)<=1,
              "choose one independent outcome mode");
        d.trusted_profile_enabled=0; d.stop_new=0;
        d.stage_ticket=0; d.stage_epoch=0;
        d.ax_awvalid=0; d.ax_awaddr=0; d.ax_wvalid=0; d.ax_wdata=0; d.ax_wstrb=15; d.ax_bready=0;
        d.ax_arvalid=0; d.ax_araddr=0; d.ax_rready=0;
        d.cmp_awready=0; d.cmp_wready=0; d.cmp_bvalid=0; d.cmp_bid=0; d.cmp_bresp=0;''')
s=region(s,'    void all() {','\n};\n}  // namespace',
         '    void all() {\n        for (unsigned c=0;c<3;++c) for (auto row:stock_rows) stock(c,row,true);\n        ax_write(0x110,0x1000); ax_write(0x114,0);\n        ax_write(0x000,1); ax_write(0x11c,1);\n        command(jobs[1]); d.stage_ticket=64; d.stage_epoch=jobs[1].epoch();\n        hold(4);\n        check(!stage_count&&!d.publish_ready&&!d.queue_busy,"MMIO enable alone authorized a trusted stage");\n        d.publish_valid=0;\n        d.trusted_profile_enabled=1;\n        stage(jobs[1],true); stage(jobs[0],false);\n        check(d.slot_live==3&&d.staged_tail==128&&d.qualified_tail==0,"wrong true two-slot admission");\n        begin(jobs[1]);\n        ax_write(0x120,128);\n        hold(hold_edges);\n        check(!p.launch&&!d.rsp_valid&&!d.qualified_tail&&!d.write_req_valid,\n              "uncommitted actual low half released a descriptor");\n        if(invalid_strobe) {\n            ax_write(0x124,0,1);\n            hold(hold_edges);\n            check(d.queue_parked&&d.queue_protocol&&d.slot_live==3&&d.staged_tail==128&&\n                  !d.qualified_tail&&!d.retired_tail&&!d.dispatch_owed&&!total.launches&&!cmp_aw&&!d.rsp_valid,\n                  "partial stock HI authorized fresh dispatch or forgave a queued record");\n            output();\n            return;\n        }\n        ax_write(0x124,0);\n        wait([&] { return p.launch==1; }, "actual high half did not authorize exact old head");\n        wait([&] { return flight&&flight->port==2&&flight->ordinal==0&&flight->cas; },\n             "actual held first source CAS missing");\n        hold(3);\n        flight->due=cycles;\n        deliver_ctas();\n        wait([&] { return cmp_b==1 && cmp_phase==CmpPhase::B; },"real stock second B not owed");\n        if(incorrect_bid) {\n            hold(hold_edges);\n            check(!d.rsp_valid&&d.dispatch_owed&&d.retired_tail==0,\n                  "old head expired before absent second B");\n            allow_second=true;\n            wait([&] { return cmp_b==2&&d.queue_parked; }, "wrong BID was not physically offered or not parked");\n            hold(hold_edges);\n            check(d.queue_protocol&&d.slot_live==3&&d.dispatch_owed&&!d.retired_tail&&\n                  !d.rsp_valid&&!seen_observer&&!total.outer&&total.launches==1&&cmp_store==1,\n                  "wrong BID synthesized payment or let younger issue");\n            output();\n            return;\n        }\n        take_after_second();\n        if(fail_transport) {\n            current=nullptr;\n            hold(hold_edges);\n            check(total.launches==1&&real_services==1&&total.outer==1&&cmp_b==2&&cmp_store==1,\n                  "transport error admitted younger stage or invented its completion");\n        } else {\n            begin(jobs[0]);\n            wait([&] { return p.launch==1; }, "earned second descriptor never began after host payment");\n            wait([&] { return cmp_b==3 && cmp_phase==CmpPhase::B; }, "typed bad-span did not reach genuine stock progress");\n            take_after_second();\n            current=nullptr;\n            for (unsigned c=0;c<3;++c) for (auto row:stock_rows) stock(c,row,false);\n            check(total.launches==2&&real_services==2&&total.outer==2&&cmp_b==4&&cmp_store==4 &&\n                  total.fetch==2&&total.fetch_result==2&&total.req==std::array<unsigned,3>{4,4,6},\n                  "exact good and rejected DMA, real stock completion, or guard totals differ");\n        }\n        check(total.children==1&&total.agg==1&&total.cta==2&&total.ingress==10&&total.bank==10&&total.commit==10,\n              "true child, sparse actual CTA and LMEM commit counts differ");\n        Beat want{};\n        want[0] = fail_transport ? 64 : 128;\n        check(cmp_mem[0]==want && cmp_mem[1]==(fail_transport ? Beat{} : want),\n              "modeled host cells do not contain only the exact paid recent sequence");\n        output();\n    }\n    void output() {\n        std::cout<<"PASS p163_descriptor_queue checks="<<checks<<" cycles="<<cycles\n                 <<" stages="<<stage_count<<" dispatches="<<total.launches\n                 <<" services="<<real_services<<" observer_reports="<<registered_reports\n                 <<" host_paid="<<total.outer<<" real_aw="<<cmp_aw<<" real_w="<<cmp_w<<" real_b="<<cmp_b\n                 <<" stored_lines="<<cmp_store<<" cta_writes="<<total.commit<<" phy_writes="<<total.phy_wr\n                 <<" phy_reads="<<total.phy_rd<<" stock_read="<<total.stock_read<<\'\\n\';\n        d.final();\n    }\n')
with a.out.open("x") as f:f.write(s)
