// SPDX-License-Identifier: Apache-2.0
#include "dxa_cold_kpair_sim_runner.h"

#include <array>
#include <cstdint>
#include <cstdio>
#include <cstring>

int main(int argc,char** argv) {
    using namespace vortex::dxa::cold_kpair;
    if(argc!=2) return 1;
    const auto expected=std::strcmp(argv[1],"1")==0 ? FrameCodec::lz4 :
        std::strcmp(argv[1],"2")==0 ? FrameCodec::snappy : FrameCodec::gzip;
    if(sim::configured_frame_codec()!=expected) return 2;
    constexpr Identity id{0x14db9a36,0x31cc8fbc,0xe3,0x72,0x9b,0x87};
    constexpr std::array<std::uint8_t,1> dummy{0x31};
    unsigned rejected=0;
    for(const auto codec:{FrameCodec::gzip,FrameCodec::lz4,FrameCodec::snappy}) {
        if(codec==expected) continue;
        FrameCheck check{codec,{}};
        if(codec!=FrameCodec::gzip) check.decoded_crc32=0;
        const auto out=sim::run_file_frame(dummy.data(),dummy.size(),id,11,512,
                                           sim::MediaScenario::clean,DestinationSlot::primary,check);
        if(out.outcome!=Outcome::protocol_fault || out.cycles || out.accepted_commands ||
           out.sampled_report_payments || out.media.paid_completions || out.delivered_result)
            return 3;
        ++rejected;
    }
    std::printf("P223_WRONG_BUILT_CODEC_PASS rejected_before_clock=%u\n",rejected);
}
