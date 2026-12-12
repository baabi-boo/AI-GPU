// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DXA_COLD_KPAIR_SECOND_SOURCE_EVIDENCE_H
#define AIGPU_DXA_COLD_KPAIR_SECOND_SOURCE_EVIDENCE_H

#include <array>
#include <cstddef>
#include <cstdint>
#include <tuple>

namespace vortex::dxa::cold_kpair::sim {

inline constexpr std::size_t second_source_bytes_limit=192;
using SourceTagLedgers=std::array<std::array<std::uint32_t,8>,2>;

constexpr bool tag_seen(const SourceTagLedgers& ledger,unsigned lane,std::uint8_t tag) {
    return (ledger[lane][tag/32] & (std::uint32_t{1} << (tag%32)))!=0;
}
constexpr bool tag_class_seen(const SourceTagLedgers& ledger,unsigned lane,std::uint8_t tag) {
    return tag_seen(ledger,lane,tag) || tag_seen(ledger,lane,std::uint8_t(tag^0x80u));
}
constexpr void record_tag(SourceTagLedgers& ledger,unsigned lane,std::uint8_t tag) {
    ledger[lane][tag/32]|=std::uint32_t{1} << (tag%32);
}
constexpr std::uint8_t source_disable_tag(std::uint8_t tag) { return std::uint8_t(tag^0x3du); }

struct SourceCfgEvent {
    std::uint32_t cycle=0,base=0,end=0;
    std::uint8_t lane=0,kind=0,tag=0,status=0,proof=0;
    bool enable=false,read=false,write=false;
};
struct SourceGuardEvent {
    std::uint32_t cycle=0,beat=0;
    std::uint8_t lane=0,kind=0,tag=0;
};
struct SourceInstallReport {
    std::uint32_t epoch=0,prepare=0;
    std::uint16_t tags=0;
    std::uint8_t status=0,seen=0,rollback=0;
    bool operator==(const SourceInstallReport& x) const {
        return std::tie(epoch,prepare,tags,status,seen,rollback)==
               std::tie(x.epoch,x.prepare,x.tags,x.status,x.seen,x.rollback);
    }
};
struct SourceCloseReport {
    std::uint32_t epoch=0,prepare=0;
    std::uint16_t install_tags=0,revoke_tags=0;
    std::uint8_t source_tag=0,p245_desc=0,status=0,revoked=0;
    bool operator==(const SourceCloseReport& x) const {
        return std::tie(epoch,prepare,install_tags,revoke_tags,source_tag,p245_desc,status,revoked)==
               std::tie(x.epoch,x.prepare,x.install_tags,x.revoke_tags,x.source_tag,x.p245_desc,x.status,x.revoked);
    }
};

struct SecondSourceAudit {
    static constexpr std::size_t cfg_bound=12,guard_bound=128;
    std::array<SourceCfgEvent,cfg_bound> cfg{};
    std::array<SourceGuardEvent,guard_bound> guard{};
    std::array<SourceCfgEvent,2> cfg_pending_commands{};
    std::array<std::uint8_t,second_source_bytes_limit> bytes{};
    SourceTagLedgers retired{},current{},tracked{};
    std::array<std::uint8_t,2> guard_pending_tags{};
    std::uint32_t epoch=0,prepare=0;
    std::uint32_t install_cmd=0,install_paid=0,consume=0,handoff=0,close_cmd=0,close_paid=0,ack=0;
    std::uint32_t last_cycle=0,terminal_cycle=0,terminal_bytes=0;
    std::uint32_t expected_bytes=0;
    std::uint64_t source_phy_reads=0,source_phy_writes=0,source_phy_paid=0;
    std::uint64_t close_phy_reads=0,close_phy_writes=0,close_phy_paid=0;
    unsigned install_held=0,close_held=0,quiet_tail_samples=0;
    std::size_t cfg_count=0,guard_count=0,byte_count=0;
    std::uint16_t install_tags=0;
    std::uint8_t source_tag=0,desc=0,raw_installed=0,raw_rollback=0,raw_revoked=0;
    std::uint8_t terminal_tag=0,terminal_status=0,guard_pending=0,cfg_pending=0;
    bool enabled=false,closed=false,fault=false,invalid=false,timeout=false;
    bool terminal_corrected=false;
};

} // namespace vortex::dxa::cold_kpair::sim
#endif
