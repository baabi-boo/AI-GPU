// SPDX-License-Identifier: Apache-2.0
// Public ordinary pins only. Nothing in this header evaluates a model or writes an input.
#pragma once
#include <array>
#include <cstdint>
#include <locale>
#include <ostream>
#include <sstream>
#include <stdexcept>
#include <string_view>

namespace ordinary_raw {
using U32=std::uint32_t; using U64=std::uint64_t;
template<std::size_t N> using Words=std::array<U32,N>;

// Store the complete ordinary public interfaces, not merely decoded events or valid lanes.
// Packed words are unsigned, least-significant first, including final Verilator storage words.
struct Pins {
    U32 clk{}, reset{}, die_id{}, dual_die_en{}, ucie_enable{}, ucie_retrain_req{}, repl_policy{}, scrub_en{};
    U32 core_req_ready{}, core_snp_ready{}, core_snp_rsp_ready{}, core_rsp_ready{}, mem_req_ready{}, mem_rsp_ready{};
    U32 ucie_rdi_tx_ready{}, ucie_rdi_rx_ready{}, ucie_sb_tx_out{}, ucie_sb_rx_in{}, noc_deadlock_alert{}, noc_ecc_ue_alert{};
    U64 qos_cfg{}, ucie_status_out{};
    Words<83> core_req_in{}; Words<11> core_snp_out{}; Words<74> core_snp_rsp_in{}, core_rsp_out{};
    Words<80> mem_req_out{}; Words<72> mem_rsp_in{};
    Words<19> ucie_rdi_tx_out{}, ucie_rdi_rx_in{};
    Words<4> l2_ecc_status_out{}; Words<33> telemetry_out{};
};
using Pair=std::array<Pins,2>;

template<std::size_t N, class W> void take(Words<N>& out, const W& in) {
    static_assert(sizeof(W)==sizeof(U32)*N, "generated port storage width changed");
    for (std::size_t i=0;i<N;++i) out[i]=U32(in[i]);
}
template<class T> Pins freeze(const T& d) {
    Pins p{};
#define RAW_SCALAR(f) p.f=d.f
    RAW_SCALAR(clk); RAW_SCALAR(reset); RAW_SCALAR(die_id); RAW_SCALAR(dual_die_en); RAW_SCALAR(ucie_enable);
    RAW_SCALAR(ucie_retrain_req); RAW_SCALAR(repl_policy); RAW_SCALAR(scrub_en); RAW_SCALAR(qos_cfg);
    RAW_SCALAR(core_req_ready); RAW_SCALAR(core_snp_ready); RAW_SCALAR(core_snp_rsp_ready); RAW_SCALAR(core_rsp_ready);
    RAW_SCALAR(mem_req_ready); RAW_SCALAR(mem_rsp_ready); RAW_SCALAR(ucie_rdi_tx_ready); RAW_SCALAR(ucie_rdi_rx_ready);
    RAW_SCALAR(ucie_sb_tx_out); RAW_SCALAR(ucie_sb_rx_in); RAW_SCALAR(ucie_status_out);
    RAW_SCALAR(noc_deadlock_alert); RAW_SCALAR(noc_ecc_ue_alert);
#undef RAW_SCALAR
#define RAW_WORDS(f) take(p.f,d.f)
    RAW_WORDS(core_req_in); RAW_WORDS(core_snp_out); RAW_WORDS(core_snp_rsp_in); RAW_WORDS(core_rsp_out);
    RAW_WORDS(mem_req_out); RAW_WORDS(mem_rsp_in); RAW_WORDS(ucie_rdi_tx_out); RAW_WORDS(ucie_rdi_rx_in);
    RAW_WORDS(l2_ecc_status_out); RAW_WORDS(telemetry_out);
#undef RAW_WORDS
    return p;
}

enum class Settle { FixedPoint, NotLowOrDistinct, PassLimit };
constexpr std::string_view label(Settle x) {
    switch(x) {
        case Settle::FixedPoint: return "fixed_point";
        case Settle::NotLowOrDistinct: return "not_low_or_distinct";
        case Settle::PassLimit: return "pass_limit";
    }
    throw std::logic_error("unknown settle result");
}
template<std::size_t N> void words(std::ostream& o, const Words<N>& w) {
    o<<'[';
    for(std::size_t i=0;i<N;++i) { if(i) o<<','; o<<w[i]; }
    o<<']';
}
inline void die(std::ostream& o, const Pins& d) {
    o<<"{\"clock\":"<<d.clk<<",\"reset\":"<<d.reset<<",\"die_id\":"<<d.die_id;
    o<<",\"ready\":["<<d.core_req_ready<<','<<d.core_snp_ready<<','<<d.core_snp_rsp_ready<<','<<d.core_rsp_ready<<']';
    o<<",\"req\":"; words(o,d.core_req_in); o<<",\"snp\":"; words(o,d.core_snp_out);
    o<<",\"reply\":"; words(o,d.core_snp_rsp_in); o<<",\"grant\":"; words(o,d.core_rsp_out);
    o<<",\"mem_req\":"; words(o,d.mem_req_out); o<<",\"mem_rsp\":"; words(o,d.mem_rsp_in);
    o<<",\"mem_req_ready\":"<<d.mem_req_ready<<",\"mem_rsp_ready\":"<<d.mem_rsp_ready;
    o<<",\"tx\":"; words(o,d.ucie_rdi_tx_out); o<<",\"rx\":"; words(o,d.ucie_rdi_rx_in);
    o<<",\"tx_ready\":"<<d.ucie_rdi_tx_ready<<",\"rx_ready\":"<<d.ucie_rdi_rx_ready;
    o<<",\"sb_tx\":"<<d.ucie_sb_tx_out<<",\"sb_rx\":"<<d.ucie_sb_rx_in<<",\"status\":"<<d.ucie_status_out;
    o<<",\"telemetry\":"; words(o,d.telemetry_out);
    o<<",\"noc_alarm\":["<<d.noc_deadlock_alert<<','<<d.noc_ecc_ue_alert<<']';
    o<<",\"l2_ecc_status\":"; words(o,d.l2_ecc_status_out);
    o<<",\"dual_die_en\":"<<d.dual_die_en<<",\"ucie_enable\":"<<d.ucie_enable<<",\"ucie_retrain_req\":"<<d.ucie_retrain_req
     <<",\"repl_policy\":"<<d.repl_policy<<",\"scrub_en\":"<<d.scrub_en<<",\"qos_cfg\":"<<d.qos_cfg<<'}';
}
inline void write(std::ostream& dest, U64 seq, bool measured, U64 edge, U64 pending, Settle settled, const Pair& p) {
    // Caller formatting flags/locale cannot turn a JSON number into hex/grouped text.
    std::ostringstream row;
    row.exceptions(std::ios::badbit|std::ios::failbit); row.imbue(std::locale::classic());
    row<<"{\"schema\":2,\"seq\":"<<seq<<",\"phase\":\""<<(measured?"measured":"setup")<<"\",\"edge\":"<<edge
       <<",\"settle\":\""<<label(settled)<<"\",\"pending\":"<<pending<<",\"dies\":[";
    die(row,p[0]); row<<','; die(row,p[1]); row<<"]}\n";
    // Submit only a complete line. Flush before any gate can throw or act on the row.
    auto s=row.str(); dest.write(s.data(),std::streamsize(s.size())); dest.flush();
    if(!dest) throw std::runtime_error("could not persist raw ordinary pre-edge row");
}
} // namespace ordinary_raw
