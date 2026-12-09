// SPDX-License-Identifier: Apache-2.0
#include "experimental/dxa_cold_kpair_client.h"

#include <array>
#include <cstdio>
#include <stdexcept>
#include <utility>

namespace {
using namespace vortex::dxa::cold_kpair;
constexpr Identity id{0x15e09031,0x1e2a0bea,0xe3,0x72,0x9b,0x87};
unsigned checks=0;

void require(bool condition,const char* message) {
    ++checks;
    if(!condition) throw std::runtime_error(message);
}

template<class C>
C accept(Client& client,std::optional<std::uint32_t> address={}) {
    const auto a=client.present(),b=client.present();
    require(a && b && a->generation==b->generation &&
            std::holds_alternative<C>(a->command),"wrong stable original command offer");
    const auto cmd=std::get<C>(a->command);
    require(client.accept(*a,address),"wrong exact command take");
    return cmd;
}

void accepted_setup(Client& c) {
    require(accept<Prepare>(c).id==id.prepare_id,"prepare cookie changed");
    require(c.response_ready()==ReportKind::prepare && !c.present(),"prepare report came after effect");
    require(c.receive(PrepareReport{id.prepare_id,0,3,0,0}),"prepare receipt did not pay");
    require(!c.present(),"prepare receipt was mistaken for live lease");
    c.observe({true,false,false,false,false,false,0});
    require(accept<BootStart>(c).id==id.epoch && c.response_ready()==ReportKind::boot,
            "boot report is not payable immediately from start take");
}

void ready_to_import(Client& c,const std::array<std::uint8_t,151>& bytes) {
    accepted_setup(c);
    const unsigned offset=frame_begin-source_begin;
    for(unsigned i=0;i<source_beats;++i) {
        const auto addr=source_begin+i*beat_bytes;
        const auto beat=accept<BootData>(c,addr);
        require(beat.id==id.epoch && beat.address==addr,"boot data owner/scope changed");
        for(unsigned j=0;j<beat_bytes;++j) {
            const unsigned pos=i*beat_bytes+j;
            const auto expected=pos>=offset && pos<offset+bytes.size()?bytes[pos-offset]:0;
            require(beat.bytes[j]==expected,"logical bytes or zero padding changed");
        }
    }
    require(!c.present() && c.response_ready()==ReportKind::boot,"boot read confirmation bypassed");
    require(c.receive(BootReport{id.epoch,0,3,3,false,0}),"valid boot report lost");
    c.observe({true,false,false,false,false,false,0});
    require(!c.present(),"boot payment was mistaken for later source-open");
    c.observe({true,true,false,false,false,false,0});
}

void prepare_export(Client& c,const std::array<std::uint8_t,151>& bytes,
                    DestinationSlot slot=DestinationSlot::primary) {
    ready_to_import(c,bytes);
    const auto in=accept<Import>(c);
    require(in.address==frame_begin && in.bytes==bytes.size() && in.tag==id.import_tag,"import range/cookie changed");
    require(c.receive(ImportReport{id.epoch,id.import_tag,0,0,0,3,3,true}) && !c.present(),
            "import response was mistaken for paid publication");
    c.observe({true,true,true,false,false,false,id.epoch});
    require(accept<Compute>(c).descriptor==id.descriptor &&
            c.receive(ComputeReport{id.epoch,id.descriptor,0,0,0xff,true,true,true}),"compute take/pay");
    require(accept<Authorize>(c).slot==slot,"destination selector changed before accepted authority");
    require(c.receive(AuthorizeReport{id.epoch,0x9d,0,0,true}) && !c.present(),"configuration report bypassed live grant");
    c.observe({true,true,true,true,false,false,id.epoch});
    accept<Export>(c);
}

void ready_to_close(Client& c) {
    require(c.receive(ExportReport{id.epoch,destination,id.descriptor,id.export_tag,0,64,0,true,false,false}),
            "valid export receipt lost");
    accept<Verify>(c);
    require(c.response_ready()==ReportKind::verify,"write close was incorrectly required before paying VERIFY");
    require(c.receive(VerifyReport{id.epoch,destination,id.descriptor,id.export_tag,id.verify_tag,
                                   0,64,0,0,true,true,false,false}),"valid verify receipt lost");
}

void good_path(const std::array<std::uint8_t,151>& bytes) {
    auto c=Client::create(id,bytes.data(),bytes.size());
    require(c.has_value(),"valid frame rejected");
    prepare_export(*c,bytes);
    ready_to_close(*c);
    require(!c->present() && c->outcome()==Outcome::running,"result reported before the paid close");
    c->observe({true,true,true,true,false,false,id.epoch});
    require(c->outcome()==Outcome::running,"unpaid close became success");
    c->observe({true,true,true,false,true,false,id.epoch});
    require(c->outcome()==Outcome::complete && !c->present() && !c->response_ready(),
            "closed session was reusable");
}

void negative_paths(const std::array<std::uint8_t,151>& bytes) {
    {
        auto c=Client::create(id,bytes.data(),bytes.size());
        accepted_setup(*c);
        require(!c->receive(BootReport{id.epoch,7,0,0,false,0}) &&
                c->outcome()==Outcome::device_failure && !c->present(),
                "early owned boot failure waited for all three writes");
    }
    {
        auto c=Client::create(id,bytes.data(),bytes.size());
        accepted_setup(*c);
        auto offer=c->present();
        require(offer && !c->accept(*offer,source_begin+beat_bytes) &&
                c->outcome()==Outcome::protocol_fault,"foreign stock boot address accepted");
    }
    {
        auto c=Client::create(id,bytes.data(),bytes.size());
        ready_to_import(*c,bytes);
        accept<Import>(*c);
        require(!c->receive(ImportReport{id.epoch,id.import_tag,1,2,5,0,0,true}) &&
                c->outcome()==Outcome::device_failure && !c->present(),
                "a rejected frame continued to compute");
    }
    {
        auto c=Client::create(id,bytes.data(),bytes.size());
        const auto old=c->present();
        require(old && c->accept(*old),"prime one accepted prepare");
        require(!c->accept(*old) && c->outcome()==Outcome::protocol_fault,
                "stale duplicate accepted command");
    }
    {
        auto c=Client::create(id,bytes.data(),bytes.size());
        Client moved(std::move(*c));
        require(moved.present() && !c->present(),"move left two active producers");
    }
    {
        auto c=Client::create(id,bytes.data(),bytes.size());
        accept<Prepare>(*c);
        require(!c->receive(PrepareReport{id.prepare_id+1,0,3,0,0}) &&
                c->outcome()==Outcome::protocol_fault && !c->last_report(),"foreign setup report acquired lease");
    }
    {
        auto c=Client::create(id,bytes.data(),bytes.size());
        auto forged=*c->present();
        forged.command=Prepare{id.prepare_id+1};
        require(!c->accept(forged) && c->outcome()==Outcome::protocol_fault,
                "same-generation foreign command was accepted");
    }
    {
        auto c=Client::create(id,bytes.data(),bytes.size());
        auto held=*c->present();
        c->observe({false,false,false,false,false,true,0},true);
        require(c->outcome()==Outcome::running && c->accept(held) &&
                c->response_ready()==ReportKind::prepare,"fault erased held offer or owed report");
        require(!c->receive(PrepareReport{id.prepare_id,3,0,0,0}) && c->last_report() &&
                std::get<PrepareReport>(*c->last_report()).status==3 &&
                c->outcome()==Outcome::protocol_fault && !c->present(),"late fault opened boot");
    }
    {
        auto c=Client::create(id,bytes.data(),bytes.size());
        accepted_setup(*c);
        c->observe({true,false,false,false,false,true,0});
        require(!c->present() && c->response_ready()==ReportKind::boot &&
                c->outcome()==Outcome::running,"late fault drove unexposed boot data");
        const auto paid=BootReport{id.epoch,6,0,0,false,0};
        require(!c->receive(paid) && c->last_report() &&
                std::get<BootReport>(*c->last_report()).status==6 &&
                c->outcome()==Outcome::protocol_fault,
                "late fault erased actual boot protocol payment");
    }
}
void failed_write_close(const std::array<std::uint8_t,151>& bytes) {
    const ExportReport fail{id.epoch,destination,id.descriptor,id.export_tag,4,0,5,true,true,false};
    {
        auto c=Client::create(id,bytes.data(),bytes.size(),WriteErrorPolicy::wait_for_stock_close);
        prepare_export(*c,bytes);
        c->observe({true,true,true,true,false,false,id.epoch});
        require(c->response_ready()==ReportKind::export_result && !c->failed_write_close_owed(),
                "a held report was misread as close authority");
        require(c->receive(fail) && c->outcome()==Outcome::running && c->failed_write_close_owed() &&
                !c->present() && !c->response_ready(),"a paid WRITE error opened a verify request");
        c->observe({true,true,true,true,false,false,id.epoch});
        require(c->outcome()==Outcome::running,"live write grant was mistaken for cleanup");
        c->observe({true,true,true,false,true,false,id.epoch});
        require(c->outcome()==Outcome::device_failure && !c->failed_write_close_owed() &&
                c->last_report() && std::get<ExportReport>(*c->last_report()).write_status==5,
                "stock close altered the paid error");
    }
    {
        auto c=Client::create(id,bytes.data(),bytes.size(),WriteErrorPolicy::wait_for_stock_close);
        prepare_export(*c,bytes);
        auto malformed=fail;
        malformed.write_paid=false;
        require(!c->receive(malformed) && c->outcome()==Outcome::protocol_fault &&
                !c->failed_write_close_owed() && !c->present(),"unpaid failed WRITE authorized close");
    }
    {
        auto c=Client::create(id,bytes.data(),bytes.size());
        prepare_export(*c,bytes);
        require(!c->receive(fail) && c->outcome()==Outcome::device_failure &&
                !c->failed_write_close_owed() && !c->present(),"default host changed error policy");
    }
}
void paid_result_paths(const std::array<std::uint8_t,151>& bytes) {
    ResultPacket exact{id.epoch,destination,id.descriptor,id.export_tag,id.verify_tag,{}};
    exact.bytes.fill(0xa5);
    {
        auto c=Client::create(id,bytes.data(),bytes.size(),WriteErrorPolicy::stop_on_report,
                              ResultPolicy::require_paid_payload);
        prepare_export(*c,bytes);
        ready_to_close(*c);
        require(!c->result_ready(),"verify report paid before physical write close");
        c->observe({true,true,true,false,true,false,id.epoch});
        require(c->result_ready() && c->outcome()==Outcome::running && !c->present(),
                "seeing close skipped the separately paid result packet");
        require(c->receive_result(exact) && c->outcome()==Outcome::complete &&
                !c->result_ready(),"original result packet did not complete once");
        require(!c->receive_result(exact),"duplicate result payment accepted");
    }
    {
        auto c=Client::create(id,bytes.data(),bytes.size(),WriteErrorPolicy::stop_on_report,
                              ResultPolicy::require_paid_payload);
        prepare_export(*c,bytes);
        ready_to_close(*c);
        require(!c->receive_result(exact) && c->outcome()==Outcome::protocol_fault,
                "readback storage event was mistaken for close authority");
    }
    {
        auto c=Client::create(id,bytes.data(),bytes.size(),WriteErrorPolicy::stop_on_report,
                              ResultPolicy::require_paid_payload);
        prepare_export(*c,bytes);
        ready_to_close(*c);
        c->observe({true,true,true,false,true,false,id.epoch});
        auto foreign=exact;
        ++foreign.verify_tag;
        require(!c->receive_result(foreign) && c->outcome()==Outcome::protocol_fault,
                "wrong verify tag purchased a result");
    }
    {
        auto c=Client::create(id,bytes.data(),bytes.size(),WriteErrorPolicy::stop_on_report,
                              ResultPolicy::require_paid_payload);
        prepare_export(*c,bytes);
        ready_to_close(*c);
        c->observe({true,true,true,false,true,false,id.epoch});
        c->observe({true,true,true,false,true,true,id.epoch});
        require(c->result_ready() && c->outcome()==Outcome::running,
                "diagnostic withdrew readiness for the original held result");
        require(!c->receive_result(exact) && c->outcome()==Outcome::protocol_fault,
                "late fault got collapsed into success");
    }
}
void secondary_result_path(const std::array<std::uint8_t,151>& bytes) {
    constexpr auto slot=DestinationSlot::secondary;
    constexpr auto addr=result_address(slot);
    static_assert(addr==secondary_destination && addr!=destination);
    {
        auto c=Client::create(id,bytes.data(),bytes.size(),WriteErrorPolicy::stop_on_report,
                              ResultPolicy::require_paid_payload,slot);
        prepare_export(*c,bytes,slot);
        require(c->receive(ExportReport{id.epoch,addr,id.descriptor,id.export_tag,0,64,0,true,false,false}),
                "paid second-slot export was rejected");
        accept<Verify>(*c);
        require(c->receive(VerifyReport{id.epoch,addr,id.descriptor,id.export_tag,id.verify_tag,
                                       0,64,0,0,true,true,false,false}),
                "paid second-slot verification was rejected");
        c->observe({true,true,true,false,true,false,id.epoch});
        require(c->receive_result(ResultPacket{id.epoch,addr,id.descriptor,id.export_tag,id.verify_tag,{}}) &&
                c->outcome()==Outcome::complete,"wrong destination in accepted secondary packet");
    }
    {
        auto c=Client::create(id,bytes.data(),bytes.size(),WriteErrorPolicy::stop_on_report,
                              ResultPolicy::require_paid_payload,slot);
        prepare_export(*c,bytes,slot);
        require(!c->receive(ExportReport{id.epoch,destination,id.descriptor,id.export_tag,0,64,0,true,false,false}) &&
                c->outcome()==Outcome::protocol_fault && !c->present(),
                "alias to default output slot bought a secondary verification");
    }
}
void checked_raw_paths(const std::array<std::uint8_t,151>& bytes) {
    auto create=[&](FrameCheck check) {
        return Client::create(id,bytes.data(),bytes.size(),WriteErrorPolicy::stop_on_report,
                              ResultPolicy::metadata_only,DestinationSlot::primary,check);
    };
    require(!create({FrameCodec::lz4,{}}) && !create({FrameCodec::gzip,1}),
            "missed codec-specific independent checksum admission");
    {
        auto c=create({FrameCodec::lz4,0});
        require(c.has_value(),"zero decoded CRC must have presence, not optional absence");
        ready_to_import(*c,bytes);
        const auto in=accept<Import>(*c);
        require(in.decoded_crc32==0,"zero raw expected CRC changed");
        require(c->receive(ImportReport{id.epoch,id.import_tag,0,0,0,3,3,true,true,true,0,0,FrameCodec::lz4}),
                "authentic checked raw codec report refused");
        require(!c->present(),"checked raw verdict substituted for the stock publication");
        c->observe({true,true,true,false,false,false,id.epoch});
        require(c->present() && std::holds_alternative<Compute>(c->present()->command),
                "paid raw receipt plus actual publication did not reach compute");
    }
    {
        auto c=create({FrameCodec::snappy,0x8723ea29});
        require(c.has_value(),"valid Snappy descriptor refused");
        ready_to_import(*c,bytes);
        require(accept<Import>(*c).decoded_crc32==0x8723ea29,"typed raw CRC changed in transit");
        require(!c->receive(ImportReport{id.epoch,id.import_tag,1,2,0,0,0,true,true,true,4,0,FrameCodec::snappy}) &&
                c->outcome()==Outcome::device_failure && !c->present(),
                "paid decoded-CRC failure continued to tensor work");
    }
    {
        auto c=create({FrameCodec::lz4,0x87});
        ready_to_import(*c,bytes);
        accept<Import>(*c);
        require(!c->receive(ImportReport{id.epoch,id.import_tag,0,0,0,3,3,true,false,false,0,0,FrameCodec::lz4}) &&
                c->outcome()==Outcome::protocol_fault && !c->present(),
                "missing independent raw terminal created new compute authority");
    }
}
void selected_codec_echo(const std::array<std::uint8_t,151>& bytes) {
    auto c=Client::create(id,bytes.data(),bytes.size(),WriteErrorPolicy::stop_on_report,
                          ResultPolicy::metadata_only,DestinationSlot::primary,
                          FrameCheck{FrameCodec::lz4,0x334d1359});
    require(c.has_value(),"typed codec selection refused");
    ready_to_import(*c,bytes);
    const auto issue=accept<Import>(*c);
    require(issue.codec==FrameCodec::lz4 && issue.crc_present && issue.decoded_crc32==0x334d1359,
            "accepted import lost codec or checksum scope");
    require(!c->receive(ImportReport{id.epoch,id.import_tag,0,0,0,3,3,true,true,true,0,0,FrameCodec::snappy}) &&
            c->outcome()==Outcome::protocol_fault && !c->present(),
            "another successfully checked codec was misattributed to this accepted descriptor");
}
}

int main() {
    std::array<std::uint8_t,151> payload{};
    for(unsigned i=0;i<payload.size();++i) payload[i]=std::uint8_t(i^0x5a);
    try {
        require(!Client::create(id,nullptr,0),"empty frame was accepted");
        require(!Client::create(id,payload.data(),max_frame_bytes+1),"oversize frame was accepted");
        good_path(payload);
        negative_paths(payload);
        failed_write_close(payload);
        paid_result_paths(payload);
        secondary_result_path(payload);
        checked_raw_paths(payload);
        selected_codec_echo(payload);
        std::printf("P219_TYPED_COLD_CLIENT_PASS checks=%u\n",checks);
        return 0;
    } catch(const std::exception& e) {
        std::fprintf(stderr,"cold client verification failed: %s\n",e.what());
        return 1;
    }
}
