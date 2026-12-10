// SPDX-License-Identifier: Apache-2.0
#include "dxa_cold_kpair_sim_runner.h"

#include <charconv>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <iterator>
#include <string_view>
#include <vector>

int main(int argc,char** argv) {
    using vortex::dxa::cold_kpair::Identity;
    using vortex::dxa::cold_kpair::Outcome;
    namespace sim=vortex::dxa::cold_kpair::sim;
    if(argc!=3 || !sim::paid_lease_retire_enabled()) return 1;
    const std::string_view end_at(argv[2]);
    std::uint32_t budget=0;
    const auto parsed=std::from_chars(end_at.data(),end_at.data()+end_at.size(),budget);
    if(parsed.ec!=std::errc{} || parsed.ptr!=end_at.data()+end_at.size() || budget==0) return 1;
    std::ifstream input(argv[1],std::ios::binary);
    if(!input) return 1;
    const std::vector<std::uint8_t> frame((std::istreambuf_iterator<char>(input)),{});
    constexpr Identity id{0x15e09031,0x1e2a0bea,0xe3,0x72,0x9b,0x87};
    const auto result=sim::run_file_frame(frame.data(),frame.size(),id,11,budget);
    if(result.outcome!=Outcome::protocol_fault || !result.lease_close_timed_out || !result.timed_out ||
       result.cycles!=budget || result.paid_lease_retire || !result.delivered_result ||
       result.paid_result_packets!=1 || result.live_lease_payload_samples!=12 ||
       !result.lease_live_at_result_boundary || result.early_lease_departure) return 2;
    std::printf("P227_LEASE_CLOSE_BUDGET_PASS cycles=%u original_paid=1 close_paid=0 timeout=1\n",
                unsigned(result.cycles));
    return 0;
}
