// SPDX-License-Identifier: Apache-2.0
#include "dxa_cold_kpair_sim_runner.h"

#include <charconv>
#include <cstdio>
#include <fstream>
#include <iterator>
#include <string_view>
#include <vector>

int main(int argc,char** argv) {
    using vortex::dxa::cold_kpair::Identity;
    using vortex::dxa::cold_kpair::Outcome;
    namespace sim=vortex::dxa::cold_kpair::sim;
    if(argc!=3 || !sim::paid_source_retire_enabled()) return 1;
    const std::string_view token(argv[2]);
    std::uint32_t budget=0;
    const auto parsed=std::from_chars(token.data(),token.data()+token.size(),budget);
    if(parsed.ec!=std::errc{} || parsed.ptr!=token.data()+token.size() || !budget) return 1;
    std::ifstream input(argv[1],std::ios::binary);
    if(!input) return 1;
    const std::vector<std::uint8_t> frame((std::istreambuf_iterator<char>(input)),{});
    constexpr Identity id{0x15e09031,0x1e2a0bea,0xe3,0x72,0x9b,0x87};
    const auto r=sim::run_file_frame(frame.data(),frame.size(),id,11,budget);
    if(r.cycles!=budget || r.outcome!=Outcome::protocol_fault || !r.delivered_result ||
       r.paid_result_packets!=1 || !r.paid_lease_retire || r.lease_close_timed_out ||
       !r.source_live_at_lease_boundary || r.early_source_departure || r.paid_source_retire ||
       r.held_source_retire_samples!=0 || !r.source_retire_timed_out || !r.timed_out) return 2;
    std::printf("P228_SOURCE_RETIRE_BUDGET_PASS cycles=%u lease_paid=1 source_paid=0 timeout=1\n",
                unsigned(r.cycles));
    return 0;
}
