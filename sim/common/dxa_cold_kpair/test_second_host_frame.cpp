// SPDX-License-Identifier: Apache-2.0
#include "dxa_cold_kpair_second_host_frame.h"

#include <cstdlib>
#include <cstdio>

namespace {
using namespace vortex::dxa::cold_kpair;
using namespace vortex::dxa::cold_kpair::sim;
unsigned checks=0;
void ck(bool value,const char* why) {
    if(!value) {
        std::fprintf(stderr,"P244 frame %u: %s\n",checks,why);
        std::exit(1);
    }
    ++checks;
}
RunResult example() {
    RunResult test;
    Beat first{},second{};
    for(std::size_t i=0;i<beat_bytes;++i) {
        first[i]=std::uint8_t(i);
        second[i]=std::uint8_t(255-i);
    }
    test.outcome=Outcome::complete; test.media_idle=true; test.second_host_accepted=true;
    test.paid_result_packets=1; test.paid_second_host_packets=1;
    test.delivered_result=ResultPacket{0x12345678,destination,0x72,0x9b,0x87,first};
    test.sampled_second_host=test.paid_second_host=SecondHostPacket{0xd4c9b611,0x0abceedf,secondary_destination,
        0x24,0xb5,0x62,0x55,0x88,second};
    auto& audit=test.second_host_audit;
    audit.read_revoke_paid=true;audit.write_revoke_paid=true;audit.write_close_paid=true;audit.allocation_live=true;
    return test;
}
} // namespace

int main() {
    const auto frame=make_second_host_frame(example());
    ck(frame && frame->size()==200,"one complete 200-byte host frame");
    constexpr std::array<std::uint8_t,16> header{
        'D','X','A','R','S','L','T','1', 1,0, 2,0, 92,0,0,0
    };
    constexpr std::array<std::uint8_t,28> first_record{
        1,0x72,0,0x9b,0x87,0,0,0, 0x78,0x56,0x34,0x12, 0,0,0,0, 0,3,0,0,0,0,0,0, 64,0,0,0
    };
    constexpr std::array<std::uint8_t,28> second_record{
        2,0x24,0xb5,0x62,0x55,0x88,0,0, 0x11,0xb6,0xc9,0xd4, 0xdf,0xee,0xbc,0x0a, 0x40,3,0,0,0,0,0,0, 64,0,0,0
    };
    for(std::size_t i=0;i<header.size();++i) ck((*frame)[i]==header[i],"byte-exact version/count/length");
    for(std::size_t i=0;i<first_record.size();++i) {
        ck((*frame)[16+i]==first_record[i],"original tuple and reserved fields");
        ck((*frame)[108+i]==second_record[i],"secondary tuple, endianness, tags and reserved fields");
    }
    for(std::size_t i=0;i<beat_bytes;++i) {
        ck((*frame)[44+i]==i,"byte-exact original host body placed first");
        ck((*frame)[136+i]==255-i,"byte-exact distinct second host body");
    }

    for(unsigned mode=0;mode<19;++mode) {
        auto denied=example();
        switch(mode) {
            case 0: denied.outcome=Outcome::protocol_fault; break;
            case 1: denied.outcome=Outcome::device_failure; break;
            case 2: denied.undrained=true; break;
            case 3: denied.adapter_fault=true; break;
            case 4: denied.paid_result_packets=0; break;
            case 5: denied.paid_second_host_packets=2; break;
            case 6: denied.sampled_second_host->bytes[63]^=1u; break;
            case 7: denied.paid_second_host.reset(); break;
            case 8: denied.second_host_fault_retired=true; break;
            case 9: denied.second_host_alias_denied=true; break;
            case 10: denied.second_host_audit.read_revoke_paid=false; break;
            case 11: denied.second_host_audit.write_revoke_paid=false; break;
            case 12: denied.second_host_audit.write_close_paid=false; break;
            case 13: denied.second_host_audit.allocation_live=false; break;
            case 14: denied.delivered_result->epoch=denied.paid_second_host->epoch; break;
            case 15: denied.sampled_second_host->close_tag=denied.paid_second_host->close_tag=0x08; break;
            case 16: denied.sampled_second_host->destination=denied.paid_second_host->destination=destination; break;
            case 17: denied.sampled_second_host->prepare_id=denied.paid_second_host->prepare_id=0; break;
            case 18: denied.media_idle=false; break;
            default: std::abort();
        }
        ck(!make_second_host_frame(denied),"no speculative, stale, foreign, failed or undrained pair can serialize");
    }
    std::printf("P244_SECOND_HOST_FRAME_PASS checks=%u bytes=200\n",checks);
}
