// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DXA_COLD_KPAIR_SECOND_TMEM_EVIDENCE_H
#define AIGPU_DXA_COLD_KPAIR_SECOND_TMEM_EVIDENCE_H

#include <array>
#include <cstddef>
#include <cstdint>

namespace vortex::dxa::cold_kpair::sim {

struct NativeSecondStockSample {
    std::uint32_t cycle=0;
    std::uint8_t op=0;
    bool command=false, query_valid=false;
    std::uint64_t request=0, response=0, query_entry=0;
};
struct NativeSecondStockTrace {
    std::array<NativeSecondStockSample,4> samples{};
    std::size_t size=0;
};

// Raw packed VX_tmem_pkg layouts, LSB-first. The SV exports are asserted at
// 40-bit request / 36-bit response / 57-bit entry; no host padding/flags.
inline constexpr std::uint64_t stock_active_request=(std::uint64_t{1}<<35)|(std::uint64_t{64}<<16)
    |(std::uint64_t{32}<<8)|2;
inline constexpr std::uint64_t stock_free_request=stock_active_request | (std::uint64_t{1}<<39);
inline constexpr std::uint64_t stock_occupied_response=(std::uint64_t{1}<<35)|(std::uint64_t{1}<<28)
    |(std::uint64_t{64}<<9);
inline constexpr std::uint64_t stock_empty_response=stock_occupied_response ^ (std::uint64_t{64}<<9)
    ^ (std::uint64_t{5}<<32);
inline constexpr std::uint64_t stock_occupied_query=(std::uint64_t{1}<<56)|(std::uint64_t{1}<<50)
    |(std::uint64_t{64}<<31)|(std::uint64_t{32}<<23)|(std::uint64_t{2}<<16)|3;

inline constexpr bool append_second_stock_sample(NativeSecondStockTrace& trace,
                                                 const NativeSecondStockSample& x,bool retire) {
    if(!x.cycle || trace.size>=trace.samples.size() ||
       (trace.size && x.cycle<=trace.samples[trace.size-1].cycle)) return false;
    bool exact=false;
    switch(trace.size) {
        case 0:
            exact=x.command && x.op==(retire?1:0) && x.request==(retire?stock_free_request:stock_active_request)
                && !x.response && !x.query_valid && !x.query_entry;
            break;
        case 1:
            exact=!x.command && !x.op && !x.request && x.response==stock_occupied_response
                && !x.query_valid && !x.query_entry;
            break;
        case 2:
            exact=x.command && x.op==2 && x.request==stock_active_request
                && !x.response && !x.query_valid && !x.query_entry;
            break;
        case 3:
            exact=!x.command && !x.op && !x.request && x.query_valid
                && x.response==(retire?stock_empty_response:stock_occupied_response)
                && x.query_entry==(retire?0:stock_occupied_query);
            break;
        default: return false;
    }
    if(!exact) return false;
    trace.samples[trace.size++]=x;
    return true;
}

} // namespace vortex::dxa::cold_kpair::sim

#endif
