// SPDX-License-Identifier: Apache-2.0
#include "dxa_cold_kpair_sim_runner.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <fstream>

namespace {
using namespace vortex::dxa::cold_kpair;
const char* label(Outcome outcome) {
    switch(outcome) {
        case Outcome::running:return "running";
        case Outcome::complete:return "complete";
        case Outcome::device_failure:return "device_failure";
        case Outcome::protocol_fault:return "protocol_fault";
    }
    return "unknown";
}
} // namespace

int main(int argc,char** argv) {
    using namespace vortex::dxa::cold_kpair;
    if(argc!=2) {
        std::fprintf(stderr,"usage: dxa-cold-kpair-sim INPUT.gz\n");
        return 1;
    }
    std::ifstream in(argv[1],std::ios::binary);
    std::array<std::uint8_t,max_frame_bytes+1> frame{};
    if(!in.is_open()) {
        std::fprintf(stderr,"could not open input file\n");
        return 1;
    }
    in.read(reinterpret_cast<char*>(frame.data()),static_cast<std::streamsize>(frame.size()));
    const auto length=in.gcount();
    if(in.bad() || length<1 || std::size_t(length)>max_frame_bytes) {
        std::fprintf(stderr,"expected a nonempty gzip frame of at most %zu bytes\n",max_frame_bytes);
        return 1;
    }
    constexpr Identity id{0x15e09031,0x1e2a0bea,0xe3,0x72,0x9b,0x87};
    const auto result=sim::run_file_frame(frame.data(),std::size_t(length),id);
    const ImportReport* imported=result.paid_reports[2] ? std::get_if<ImportReport>(&*result.paid_reports[2]) : nullptr;
    const VerifyReport* verified=result.paid_reports[6] ? std::get_if<VerifyReport>(&*result.paid_reports[6]) : nullptr;
    std::printf("DXA_COLD_KPAIR_SIM outcome=%s cycles=%u commands=%u phy_writes=%llu phy_reads=%llu "
                "phy_paid=%llu media_idle=%u host_paid=%u undrained=%u "
                "verified_bytes=%u write_closed=%u prepare_held=%u boot_held=%u verify_held=%u timed_out=%u\n",
                label(result.outcome),unsigned(result.cycles),result.accepted_commands,
                static_cast<unsigned long long>(result.media.committed_writes),
                static_cast<unsigned long long>(result.media.read_commands),
                static_cast<unsigned long long>(result.media.paid_completions),
                unsigned(result.media_idle),result.sampled_report_payments,unsigned(result.undrained),
                result.outcome==Outcome::complete && verified && verified->status==0 ? unsigned(verified->bytes):0u,unsigned(result.write_closed),
                unsigned(result.held_report_samples[0]),unsigned(result.held_report_samples[1]),
                unsigned(result.held_report_samples[6]),unsigned(result.timed_out));
    if(imported)
        std::printf("DXA_COLD_KPAIR_IMPORT status=%u de_status=%u gzip_status=%u tmem_paid=%u rows=%u\n",
                    unsigned(imported->status),unsigned(imported->de_status),unsigned(imported->gzip_status),
                    unsigned(imported->tmem_paid),unsigned(imported->row_qualified));
    if(result.outcome==Outcome::complete) return 0;
    return result.outcome==Outcome::device_failure ? 2 : 1;
}
