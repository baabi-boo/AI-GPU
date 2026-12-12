// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DXA_COLD_KPAIR_SECOND_HOST_FRAME_H
#define AIGPU_DXA_COLD_KPAIR_SECOND_HOST_FRAME_H

#include "dxa_cold_kpair_sim_runner.h"

namespace vortex::dxa::cold_kpair::sim {

// Independent of host struct layout, compiler alignment and endianness.
// Original prepare/install/close were not part of ResultPacket: keep zero.
inline constexpr std::array<std::uint8_t,8> host_frame_magic{'D','X','A','R','S','L','T','1'};
inline constexpr std::size_t host_frame_header_bytes=16;
inline constexpr std::size_t host_frame_record_bytes=28+beat_bytes;
using SecondHostFrame=std::array<std::uint8_t,host_frame_header_bytes+2*host_frame_record_bytes>;
static_assert(host_frame_record_bytes==92 && SecondHostFrame{}.size()==200);

inline std::optional<SecondHostFrame> make_second_host_frame(const RunResult& result) {
    const auto& audit=result.second_host_audit;
    if(result.outcome!=Outcome::complete || result.adapter_fault || result.undrained || !result.media_idle
       || result.paid_result_packets!=1 || result.paid_second_host_packets!=1
       || !result.second_host_accepted || result.second_host_fault_retired || result.second_host_alias_denied
       || !audit.read_revoke_paid || !audit.write_revoke_paid || !audit.write_close_paid || !audit.allocation_live
       || !result.delivered_result || !result.sampled_second_host || !result.paid_second_host
       || !(*result.sampled_second_host==*result.paid_second_host))
        return std::nullopt;

    const auto& first=*result.delivered_result;
    const auto& second=*result.paid_second_host;
    if(!first.epoch || !second.epoch || first.epoch==second.epoch || !second.prepare_id
       || first.dst!=destination || second.destination!=secondary_destination
       || second.close_tag!=(second.install_tag^0x3du))
        return std::nullopt;
    SecondHostFrame framed{};
    std::size_t offset=0;
    for(auto byte:host_frame_magic) framed[offset++]=byte;
    const auto put=[&](std::uint64_t value,std::size_t bytes) {
        for(std::size_t i=0;i<bytes;++i)
            framed[offset++]=std::uint8_t(value>>(8u*i));
    };
    put(1,2); put(2,2); put(host_frame_record_bytes,4);
    const auto record=[&](std::uint8_t slot,std::uint32_t epoch,std::uint32_t prepare,std::uint64_t dst,
                          std::uint8_t desc,std::uint8_t install,std::uint8_t write,std::uint8_t read,
                          std::uint8_t close,const Beat& bytes) {
        put(slot,1); put(desc,1); put(install,1); put(write,1); put(read,1); put(close,1); put(0,2);
        put(epoch,4); put(prepare,4); put(dst,8); put(bytes.size(),2); put(0,2);
        for(auto byte:bytes) framed[offset++]=byte;
    };
    record(1,first.epoch,0,first.dst,first.descriptor,0,first.export_tag,first.verify_tag,0,first.bytes);
    record(2,second.epoch,second.prepare_id,second.destination,second.desc,second.install_tag,
           second.write_tag,second.read_tag,second.close_tag,second.bytes);
    return framed;
}

} // namespace vortex::dxa::cold_kpair::sim
#endif
