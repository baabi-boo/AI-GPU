// SPDX-License-Identifier: Apache-2.0
// Fixed public interface for the 2x2, four-slice, two-instance testbench.
// This file contains no model constructor, simulation loop, or private RTL access.
#pragma once
#include "VVX_p2_coherent_soc_top.h"
#include "scheduler.hpp"
#include "raw_trace.hpp"
#include "p2_golden_ref.h"
#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <utility>

namespace normal_bridge {
namespace fd = fabric_driver;
namespace p2 = p2_ref;
using Dut = VVX_p2_coherent_soc_top;
using Dies = std::array<Dut*,2>;
inline void need(bool ok, const char* msg) { if (!ok) throw std::logic_error(msg); }
static_assert(sizeof(std::declval<Dut&>().core_req_in)==83*4);
static_assert(sizeof(std::declval<Dut&>().core_rsp_out)==74*4);
static_assert(sizeof(std::declval<Dut&>().core_snp_out)==11*4);
static_assert(sizeof(std::declval<Dut&>().core_snp_rsp_in)==74*4);
static_assert(sizeof(std::declval<Dut&>().mem_req_out)==80*4);
static_assert(sizeof(std::declval<Dut&>().mem_rsp_in)==72*4);
static_assert(sizeof(std::declval<Dut&>().ucie_rdi_tx_out)==19*4);
static_assert(sizeof(std::declval<Dut&>().ucie_rdi_rx_in)==19*4);
static_assert(sizeof(std::declval<Dut&>().telemetry_out)==33*4);
struct Accepted { unsigned port; p2::CohRsp wire; };
struct Frame { fd::Sample sample{}; std::optional<Accepted> transfer{}; };

// The ordinary legacy request queues must be empty. Never append an offer to
// a queue at every tick: the scheduler holds a single level through stalls.
inline void apply(const Dies& ds, const fd::Drive& c, std::size_t queued_requests) {
    need(!queued_requests, "normal adapter requires exclusive request buses");
    for (unsigned die=0; die<2; ++die) {
        auto& d=*ds[die];
        p2::wide_zero<83>(d.core_req_in.data());
        d.core_rsp_ready=static_cast<unsigned>((c.rsp_ready>>(4*die))&15);
    }
    if (!c.offer) return;
    const auto& q=*c.offer;
    need(q.port<8 && q.addr==fd::Address && q.mask==3, "out-of-scope directed request");
    p2::CohReq r{};
    r.valid=true; r.txn_id=q.id; r.src_node=q.port%4; r.src_die=q.port/4;
    r.op=q.op==fd::Op::GetM ? p2::CohReqOp::COH_REQ_GETM : p2::CohReqOp::COH_REQ_GETS;
    r.addr=q.addr; r.sector_mask=q.mask;
    p2::pack_coh_req(ds[q.port/4]->core_req_in.data(),83,659*(q.port%4),r);
}

template<class T> inline bool direction_agrees(const T& a,const T& b) {
    if(a.ucie_rdi_tx_ready!=b.ucie_rdi_rx_ready || a.ucie_sb_tx_out!=b.ucie_sb_rx_in) return false;
    for(unsigned k=0;k<19;++k) if(a.ucie_rdi_tx_out[k]!=b.ucie_rdi_rx_in[k]) return false;
    return true;
}
// A nonconvergent sample is diagnostic only. Keep final evaluated inputs/outputs;
// do not rewire after the final comparison and accidentally hide the disagreement.
inline ordinary_raw::Settle settle_low(const Dies& ds) {
    using R=ordinary_raw::Settle;
    if(ds[0]==ds[1] || ds[0]->clk || ds[1]->clk) return R::NotLowOrDistinct;
    for(unsigned pass=0;pass<16;++pass) {
        ds[0]->eval(); ds[1]->eval();
        if(direction_agrees(*ds[0],*ds[1]) && direction_agrees(*ds[1],*ds[0])) return R::FixedPoint;
        if(pass==15) break;
        for(unsigned i=0;i<2;++i) {
            Dut& a=*ds[i]; const Dut& b=*ds[1-i];
            a.ucie_rdi_tx_ready=b.ucie_rdi_rx_ready; a.ucie_sb_rx_in=b.ucie_sb_tx_out;
            for(unsigned k=0;k<19;++k) a.ucie_rdi_rx_in[k]=b.ucie_rdi_tx_out[k];
        }
    }
    return R::PassLimit;
}

// Decode the same immutable copies that were persisted, not live model ports.
inline Frame capture(const ordinary_raw::Pair& ds, unsigned edge, std::size_t queues) {
    Frame f{}; auto& s=f.sample;
    s.edge=edge; bool quiet=!queues;
    need(direction_agrees(ds[0],ds[1]) && direction_agrees(ds[1],ds[0]),"crosswire not settled");
    for(unsigned i=0;i<2;++i) {
        const auto& d=ds[i]; need(!d.clk && d.die_id==i,"wrong clock phase or die");
        s.reset|=d.reset; s.req_ready|=(d.core_req_ready&15)<<(4*i); s.rsp_ready|=(d.core_rsp_ready&15)<<(4*i);
        std::uint64_t z=d.ucie_status_out;
        bool active=((z>>37)&15)==5 && ((z>>36)&1) && !((z>>35)&1) && !((z>>32)&1);
        s.alarm|=!active || d.noc_deadlock_alert || d.noc_ecc_ue_alert;
        auto next=std::uint32_t((z>>24)&255), ack=std::uint32_t((z>>16)&255), exp=std::uint32_t((z>>8)&255);
        quiet&=active && !((z>>34)&1) && !(z&255) && next==ack && ack==((ds[1-i].ucie_status_out>>8)&255);
        auto o=8*i; s.quiet.stamp[o]=next; s.quiet.stamp[o+1]=ack; s.quiet.stamp[o+2]=exp;
        constexpr std::array<unsigned,5> idx{0,6,7,8,9};
        for(unsigned k=0;k<idx.size();++k) s.quiet.stamp[o+3+k]=d.telemetry_out[idx[k]];
        auto flit=p2::unpack_ucie_rdi(d.ucie_rdi_tx_out.data(),19,0);
        // Inactive bus bits need not be zero. Conservatively wait even for pure ACKs.
        quiet&=!flit.valid || flit.is_idle;
        for(unsigned p=0;p<4;++p) {
            const unsigned slot=4*i+p;
            auto req=p2::unpack_coh_req(d.core_req_in.data(),83,659*p);
            auto g=p2::unpack_coh_rsp(d.core_rsp_out.data(),74,592*p);
            auto sn=p2::unpack_coh_snp(d.core_snp_out.data(),11,83*p);
            auto sr=p2::unpack_coh_rsp(d.core_snp_rsp_in.data(),74,592*p);
            auto mr=p2::wide_get_bits(d.mem_req_out.data(),80,638*p+637,1);
            auto ms=p2::wide_get_bits(d.mem_rsp_in.data(),72,571*p+570,1);
            quiet&=!(req.valid||g.valid||sn.valid||sr.valid||mr||ms);
            if (req.valid) {
                need(req.addr==fd::Address && req.src_node==p && req.src_die==i && !req.poison
                     && (req.op==p2::CohReqOp::COH_REQ_GETM||req.op==p2::CohReqOp::COH_REQ_GETS),"invalid request representation");
                s.presented[slot]=fd::Req{slot,req.txn_id,static_cast<unsigned>(req.addr),req.sector_mask,
                    req.op==p2::CohReqOp::COH_REQ_GETM?fd::Op::GetM:fd::Op::GetS};
            }
            if (!g.valid) continue;
            need(g.addr==fd::Address,"grant not for the full 48-bit directed address");
            fd::Grant v{g.txn_id,static_cast<unsigned>(g.addr),g.sector_mask,
                g.rsp_op==p2::CohRspOp::COH_RSP_DATA_M?fd::Response::DataM:g.rsp_op==p2::CohRspOp::COH_RSP_DATA_S?fd::Response::DataS:fd::Response::Other,
                g.grant_state==p2::MoesiStable::MOESI_M?fd::Access::M:g.grant_state==p2::MoesiStable::MOESI_S?fd::Access::S:fd::Access::Other,
                g.poison,g.ecc_ue,{}};
            for(unsigned w=0;w<19;++w) v.bits[w]=static_cast<std::uint32_t>(
                p2::wide_get_bits(d.core_rsp_out.data(),74,592*p+32*w,w==18?16:32));
            s.granted[slot]=v;
            if(d.core_rsp_ready&(1u<<p)) {
                need(!f.transfer,"multiple accepted grants in single-transaction mode");
                f.transfer=Accepted{slot,g};
            }
        }
    }
    s.quiet.idle=quiet; return f;
}
} // namespace normal_bridge
