// SPDX-License-Identifier: Apache-2.0
#include "VVX_p2_coherent_soc_top.h"
#include "p2_golden_ref.h"
#include <verilated.h>
#include "bridge.hpp"
#include "ordinary_host_tick.hpp"

#include <array>
#include <cstdint>
#include <cstdio>
#include <deque>
#include <map>
#include <memory>
#include <random>
#include <string>
#include <vector>

double sc_time_stamp() { return 0.0; }

namespace {

using namespace p2_ref;

constexpr int MESH_X     = 2;
constexpr int MESH_Y     = 2;
constexpr int NUM_NODES  = MESH_X * MESH_Y;
constexpr int NUM_SLICES = 4;

constexpr size_t REQ_BITS     = 659;
constexpr size_t SNP_BITS     = 83;
constexpr size_t RSP_BITS     = 592;
constexpr size_t MEM_REQ_BITS = 638;
constexpr size_t MEM_RSP_BITS = 571;

constexpr size_t REQ_WORDS     = (NUM_NODES * REQ_BITS + 31) / 32;
constexpr size_t SNP_WORDS     = (NUM_NODES * SNP_BITS + 31) / 32;
constexpr size_t RSP_WORDS     = (NUM_NODES * RSP_BITS + 31) / 32;
constexpr size_t MEM_REQ_WORDS = (NUM_SLICES * MEM_REQ_BITS + 31) / 32;
constexpr size_t MEM_RSP_WORDS = (NUM_SLICES * MEM_RSP_BITS + 31) / 32;

uint64_t pack_qos_cfg(uint8_t w0, uint8_t w1, uint8_t w2, uint8_t w3,
                      uint8_t age_thresh, uint16_t starve_lim, bool strict_crit) {
    uint64_t v = 0;
    v |= (strict_crit ? 1ULL : 0ULL);
    v |= (static_cast<uint64_t>(starve_lim) & 0xFFFULL) << 1;
    v |= (static_cast<uint64_t>(age_thresh) & 0xFFULL) << 13;
    v |= (static_cast<uint64_t>(w0) & 0xFULL) << 21;
    v |= (static_cast<uint64_t>(w1) & 0xFULL) << 25;
    v |= (static_cast<uint64_t>(w2) & 0xFULL) << 29;
    v |= (static_cast<uint64_t>(w3) & 0xFULL) << 33;
    return v;
}

struct BackingMemReq {
    bool      valid;
    bool      is_write;
    uint8_t   txn_id;
    uint64_t  addr;
    Sector512 wdata;
    bool      poison;
};

struct BackingMemRsp {
    bool      valid;
    uint8_t   txn_id;
    uint64_t  addr;
    Sector512 rdata;
    bool      err;
    bool      poison;
};

BackingMemReq unpack_mem_req(const uint32_t* w, int slice) {
    BackingMemReq r{};
    size_t b = static_cast<size_t>(slice) * MEM_REQ_BITS;
    auto get = [&](size_t width) -> uint64_t {
        uint64_t v = wide_get_bits(w, MEM_REQ_WORDS, b, width);
        b += width;
        return v;
    };
    r.poison = get(1) != 0;
    (void)get(3);
    (void)get(64);
    r.wdata = unpack_sector(w, MEM_REQ_WORDS, b);
    b += 512;
    r.addr = get(48);
    r.txn_id = static_cast<uint8_t>(get(8));
    r.is_write = get(1) != 0;
    r.valid = get(1) != 0;
    return r;
}

void pack_mem_rsp(uint32_t* w, int slice, const BackingMemRsp& r) {
    size_t b = static_cast<size_t>(slice) * MEM_RSP_BITS;
    auto put = [&](size_t width, uint64_t v) {
        wide_set_bits(w, MEM_RSP_WORDS, b, width, v);
        b += width;
    };
    put(1, r.poison ? 1ULL : 0ULL);
    put(1, r.err ? 1ULL : 0ULL);
    pack_sector(w, MEM_RSP_WORDS, b, r.rdata);
    b += 512;
    put(48, r.addr);
    put(8, r.txn_id);
    put(1, r.valid ? 1ULL : 0ULL);
}

struct LinkStatus {
    UcieLtssmState state;
    bool           link_up;
    bool           fatal_link_err;
};

LinkStatus unpack_ucie_status(uint64_t raw) {
    LinkStatus s{};
    s.fatal_link_err = ((raw >> 32) & 1ULL) != 0;
    s.link_up        = ((raw >> 36) & 1ULL) != 0;
    s.state          = static_cast<UcieLtssmState>((raw >> 37) & 0xFU);
    return s;
}

struct SysTelemetry {
    uint32_t noc_injected;
    uint32_t noc_ejected;
    uint32_t noc_ecc_ce;
    uint32_t l2_reqs;
    uint32_t l2_hits;
    uint32_t l2_misses;
    uint32_t l2_atomics;
    uint32_t ucie_flits_tx;
    uint32_t ucie_flits_rx;
    uint32_t ucie_crc_errs;
    uint32_t ucie_replays;
    uint32_t d2d_coh_hops;
    uint32_t local_slice_hits;
    uint32_t remote_die_fwds;
};

// p2_system_telemetry_t packed MSB->LSB:
//   noc(320) -> l2(352) -> ucie(288) -> d2d_coherent_hops(32) -> local_slice_hits(32) -> remote_die_fwds(32)
//   Total = 1056 bits = 33 x 32-bit words
SysTelemetry unpack_sys_telem(const uint32_t* w) {
    SysTelemetry t{};
    t.remote_die_fwds  = static_cast<uint32_t>(wide_get_bits(w, 33, 0, 32));
    t.local_slice_hits = static_cast<uint32_t>(wide_get_bits(w, 33, 32, 32));
    t.d2d_coh_hops     = static_cast<uint32_t>(wide_get_bits(w, 33, 64, 32));
    // ucie starts at bit 96 (9 words): remote_fwd(96), credit_stalls(128), retrain(160), replay(192),
    //   nak_recv(224), nak_sent(256), crc_errs(288), flits_rx(320), flits_tx(352)
    t.ucie_replays  = static_cast<uint32_t>(wide_get_bits(w, 33, 192, 32));
    t.ucie_crc_errs = static_cast<uint32_t>(wide_get_bits(w, 33, 288, 32));
    t.ucie_flits_rx = static_cast<uint32_t>(wide_get_bits(w, 33, 320, 32));
    t.ucie_flits_tx = static_cast<uint32_t>(wide_get_bits(w, 33, 352, 32));
    // l2 starts at bit 384 (11 words): ecc_ue(384), ecc_ce(416), mshr(448), tred(480), atomics(512),
    //   wb(544), snp_hits(576), snp_sent(608), miss(640), hit(672), req(704)
    t.l2_atomics = static_cast<uint32_t>(wide_get_bits(w, 33, 512, 32));
    t.l2_misses  = static_cast<uint32_t>(wide_get_bits(w, 33, 640, 32));
    t.l2_hits    = static_cast<uint32_t>(wide_get_bits(w, 33, 672, 32));
    t.l2_reqs    = static_cast<uint32_t>(wide_get_bits(w, 33, 704, 32));
    // noc starts at bit 736 (10 words): wdt(736), ue(768), ce(800), mcast(832), swa(864), vca(896),
    //   stalls(928), routed(960), ejected(992), injected(1024)
    t.noc_ecc_ce   = static_cast<uint32_t>(wide_get_bits(w, 33, 800, 32));
    t.noc_ejected  = static_cast<uint32_t>(wide_get_bits(w, 33, 992, 32));
    t.noc_injected = static_cast<uint32_t>(wide_get_bits(w, 33, 1024, 32));
    return t;
}

struct AgentLine {
    MoesiStable state = MoesiStable::MOESI_I;
    Sector512   data  = {};
    bool        dirty = false;
};

class DualDieHarness {
public:
    DualDieHarness(VVX_p2_coherent_soc_top* d0, VVX_p2_coherent_soc_top* d1, MoesiGoldenChecker& golden)
        : dies_{d0, d1}, golden_(golden) {}

    void reset() {
        for (int die = 0; die < 2; ++die) {
            auto* d = dies_[die];
            d->reset = 1;
            d->die_id = die;
            d->dual_die_en = 1;
            d->ucie_enable = 1;
            d->ucie_retrain_req = 0;
            d->qos_cfg = pack_qos_cfg(1, 2, 4, 8, 16, 128, true);
            d->repl_policy = static_cast<uint8_t>(L2ReplPolicy::L2_REPL_SRRIP);
            d->scrub_en = 0;
            d->core_snp_ready = 0xF;
            d->core_rsp_ready = 0xF;
            d->mem_req_ready = 0xF;
            d->ucie_rdi_tx_ready = 1;
            d->ucie_sb_rx_in = 0;
            d->noc_ecc_inj_en = 0;
            d->noc_ecc_inj_mask = 0;
            d->l2_ecc_inj_en = 0;
            wide_zero<3>(d->l2_ecc_inj_mask.data());
            d->ucie_crc_inj_en = 0;
            wide_zero<REQ_WORDS>(d->core_req_in.data());
            wide_zero<RSP_WORDS>(d->core_snp_rsp_in.data());
            wide_zero<MEM_RSP_WORDS>(d->mem_rsp_in.data());
            wide_zero<19>(d->ucie_rdi_rx_in.data());
            pending_core_req_[die].fill(std::deque<CohReq>{});
            pending_snp_rsp_[die].fill(std::deque<CohRsp>{});
            pending_mem_rsp_[die].fill(std::deque<BackingMemRsp>{});
        }
        for (int c = 0; c < 4; ++c) step_raw();
        dies_[0]->reset = 0;
        dies_[1]->reset = 0;
        cycles_ = 0;
        backing_mem_.clear();
        agent_cache_.clear();
        golden_.reset();
    }

    void bind_normal(normal_bridge::Bridge& b) { normal_=&b; }

    void init_line(uint64_t addr, const Sector512& sec) {
        uint64_t a = addr & ~0x3FULL;
        backing_mem_[a] = sec;
        golden_.init_backing_sector(a, sec);
    }

    template<class Observer = p2_ref::host_tick::NoObserver>
    void service_cycle(std::vector<CohRsp>& completed_rsps, Observer&& observer = {}) {
        QueueRetirement pops{};
        p2_ref::host_tick::Operations ops{
            [&] { pack_pending(); },
            [&](bool high) { dies_[0]->clk = high; dies_[1]->clk = high; },
            [&] { cross_wire_turn(); },
            [&] { service_settled(completed_rsps, pops); },
            [&] { dies_[0]->eval(); dies_[1]->eval(); },
            [&] { retire_pops(pops); },
        };
        p2_ref::ordinary_host::run_tick(ops, cycles_, normal_, dies_, *this,
            [&] { return request_count(); }, [&] { return pending_count(); },
            std::forward<Observer>(observer));
    }

private:
    struct QueueRetirement {
        std::array<std::array<bool, NUM_NODES>, 2> pop_req{};
        std::array<std::array<bool, NUM_NODES>, 2> pop_srsp{};
        std::array<std::array<bool, NUM_SLICES>, 2> pop_mrsp{};
    };

    std::size_t request_count() const {
        std::size_t requests=0;
        for (const auto& die : pending_core_req_) for (const auto& q : die) requests+=q.size();
        return requests;
    }

    std::size_t pending_count() const {
        std::size_t pending=0;
        for (const auto& die : pending_core_req_) for (const auto& q : die) pending+=q.size();
        for (const auto& die : pending_snp_rsp_) for (const auto& q : die) pending+=q.size();
        for (const auto& die : pending_mem_rsp_) for (const auto& q : die) pending+=q.size();
        return pending;
    }

    void pack_pending() {
        for (int die = 0; die < 2; ++die) {
            auto* d = dies_[die];
            wide_zero<REQ_WORDS>(d->core_req_in.data());
            wide_zero<RSP_WORDS>(d->core_snp_rsp_in.data());
            wide_zero<MEM_RSP_WORDS>(d->mem_rsp_in.data());

            for (int n = 0; n < NUM_NODES; ++n) {
                if (!pending_core_req_[die][n].empty()) {
                    pack_coh_req(d->core_req_in.data(), REQ_WORDS, static_cast<size_t>(n) * REQ_BITS,
                                 pending_core_req_[die][n].front());
                }
                if (!pending_snp_rsp_[die][n].empty()) {
                    pack_coh_rsp(d->core_snp_rsp_in.data(), RSP_WORDS, static_cast<size_t>(n) * RSP_BITS,
                                 pending_snp_rsp_[die][n].front());
                }
            }
            for (int s = 0; s < NUM_SLICES; ++s) {
                if (!pending_mem_rsp_[die][s].empty()) {
                    pack_mem_rsp(d->mem_rsp_in.data(), s, pending_mem_rsp_[die][s].front());
                }
            }
        }
    }

    void cross_wire_turn() {
        dies_[0]->eval();
        dies_[1]->eval();
        for (int w = 0; w < 19; ++w) {
            dies_[0]->ucie_rdi_rx_in[w] = dies_[1]->ucie_rdi_tx_out[w];
            dies_[1]->ucie_rdi_rx_in[w] = dies_[0]->ucie_rdi_tx_out[w];
        }
        dies_[0]->ucie_rdi_tx_ready = dies_[1]->ucie_rdi_rx_ready;
        dies_[1]->ucie_rdi_tx_ready = dies_[0]->ucie_rdi_rx_ready;
        dies_[0]->ucie_sb_rx_in     = dies_[1]->ucie_sb_tx_out;
        dies_[1]->ucie_sb_rx_in     = dies_[0]->ucie_sb_tx_out;
    }

    void service_settled(std::vector<CohRsp>& completed_rsps, QueueRetirement& pops) {
        auto& [pop_req, pop_srsp, pop_mrsp] = pops;
        for (int die = 0; die < 2; ++die) {
            auto* d = dies_[die];
            for (int n = 0; n < NUM_NODES; ++n) {
                if (!pending_core_req_[die][n].empty() && ((d->core_req_ready >> n) & 1U)) {
                    pop_req[die][n] = true;
                }
                if (!pending_snp_rsp_[die][n].empty() && ((d->core_snp_rsp_ready >> n) & 1U)) {
                    pop_srsp[die][n] = true;
                }
            }
            for (int s = 0; s < NUM_SLICES; ++s) {
                if (!pending_mem_rsp_[die][s].empty() && ((d->mem_rsp_ready >> s) & 1U)) {
                    pop_mrsp[die][s] = true;
                }
            }
        }

        for (int die = 0; die < 2; ++die) {
            auto* d = dies_[die];
            for (int n = 0; n < NUM_NODES; ++n) {
                // Service incoming core snoop from local L1 model
                CohSnp snp = unpack_coh_snp(d->core_snp_out.data(), SNP_WORDS, static_cast<size_t>(n) * SNP_BITS);
                if (snp.valid && ((d->core_snp_ready >> n) & 1U)) {
                    uint64_t a = snp.addr & ~0x3FULL;
                    uint8_t global_node = static_cast<uint8_t>(die * 8 + n);
                    AgentLine& l1 = agent_cache_[a][global_node];
                    CohRsp sr{};
                    sr.valid = true;
                    sr.txn_id = snp.txn_id;
                    sr.src_node = global_node;
                    sr.dst_node = 0;
                    sr.addr = snp.addr;
                    sr.sector_mask = 3;
                    if (l1.state == MoesiStable::MOESI_M || l1.state == MoesiStable::MOESI_O) {
                        sr.rsp_op = (l1.state == MoesiStable::MOESI_M) ? CohRspOp::COH_RSP_SNP_HIT_M
                                                                       : CohRspOp::COH_RSP_SNP_HIT_O;
                        sr.data = l1.data;
                        sr.dirty = true;
                        if (snp.snp_op == CohSnpOp::COH_SNP_SHARED) {
                            l1.state = MoesiStable::MOESI_O;
                            golden_.on_node_snoop_downgrade(global_node, a, MoesiStable::MOESI_O);
                        } else {
                            l1.state = MoesiStable::MOESI_I;
                            l1.dirty = false;
                            golden_.on_node_snoop_downgrade(global_node, a, MoesiStable::MOESI_I);
                        }
                    } else if (l1.state == MoesiStable::MOESI_E || l1.state == MoesiStable::MOESI_S) {
                        sr.rsp_op = CohRspOp::COH_RSP_SNP_HIT_S;
                        sr.data = l1.data;
                        sr.dirty = false;
                        if (snp.snp_op == CohSnpOp::COH_SNP_SHARED) {
                            l1.state = MoesiStable::MOESI_S;
                            golden_.on_node_snoop_downgrade(global_node, a, MoesiStable::MOESI_S);
                        } else {
                            l1.state = MoesiStable::MOESI_I;
                            golden_.on_node_snoop_downgrade(global_node, a, MoesiStable::MOESI_I);
                        }
                    } else {
                        sr.rsp_op = CohRspOp::COH_RSP_SNP_MISS;
                    }
                    pending_snp_rsp_[die][n].push_back(sr);
                }

                // Collect core responses
                CohRsp rsp = unpack_coh_rsp(d->core_rsp_out.data(), RSP_WORDS, static_cast<size_t>(n) * RSP_BITS);
                if (rsp.valid && ((d->core_rsp_ready >> n) & 1U)) {
                    completed_rsps.push_back(rsp);
                }
            }

            // Service backing memory requests
            for (int s = 0; s < NUM_SLICES; ++s) {
                BackingMemReq mreq = unpack_mem_req(d->mem_req_out.data(), s);
                if (mreq.valid && ((d->mem_req_ready >> s) & 1U)) {
                    uint64_t a = mreq.addr & ~0x3FULL;
                    if (mreq.is_write) {
                        backing_mem_[a] = mreq.wdata;
                        golden_.write_backing_sector(a, mreq.wdata);
                    } else {
                        BackingMemRsp mrsp{};
                        mrsp.valid = true;
                        mrsp.txn_id = mreq.txn_id;
                        mrsp.addr = mreq.addr;
                        mrsp.rdata = backing_mem_[a];
                        pending_mem_rsp_[die][s].push_back(mrsp);
                    }
                }
            }
        }
    }

    void retire_pops(const QueueRetirement& pops) {
        const auto& [pop_req, pop_srsp, pop_mrsp] = pops;
        for (int die = 0; die < 2; ++die) {
            for (int n = 0; n < NUM_NODES; ++n) {
                if (pop_req[die][n]) pending_core_req_[die][n].pop_front();
                if (pop_srsp[die][n]) pending_snp_rsp_[die][n].pop_front();
            }
            for (int s = 0; s < NUM_SLICES; ++s) {
                if (pop_mrsp[die][s]) pending_mem_rsp_[die][s].pop_front();
            }
        }
    }

public:

    CohRsp exec_txn(int die, int local_node, const CohReq& rq) {
        pending_core_req_[die][local_node].push_back(rq);
        std::vector<CohRsp> rsps;
        for (int c = 0; c < 600; ++c) {
            service_cycle(rsps);
            for (const auto& r : rsps) {
                if (r.txn_id == rq.txn_id) return r;
            }
            rsps.clear();
        }
        return CohRsp{};
    }

    AgentLine& l1(int die, int local_node, uint64_t addr) {
        return agent_cache_[addr & ~0x3FULL][die * 8 + local_node];
    }

    void update_l1(int die, int local_node, uint64_t addr, MoesiStable st, const Sector512& data, bool dirty) {
        uint64_t a = addr & ~0x3FULL;
        uint8_t gn = static_cast<uint8_t>(die * 8 + local_node);
        agent_cache_[a][gn].state = st;
        agent_cache_[a][gn].data  = data;
        agent_cache_[a][gn].dirty = dirty;
        golden_.on_node_grant(gn, a, st, data, dirty);
    }

    uint64_t cycles() const { return cycles_; }

private:
    void step_raw() {
        auto cross_wire = [&]() {
            dies_[0]->eval();
            dies_[1]->eval();
            for (int w = 0; w < 19; ++w) {
                dies_[0]->ucie_rdi_rx_in[w] = dies_[1]->ucie_rdi_tx_out[w];
                dies_[1]->ucie_rdi_rx_in[w] = dies_[0]->ucie_rdi_tx_out[w];
            }
            dies_[0]->ucie_rdi_tx_ready = dies_[1]->ucie_rdi_rx_ready;
            dies_[1]->ucie_rdi_tx_ready = dies_[0]->ucie_rdi_rx_ready;
            dies_[0]->ucie_sb_rx_in     = dies_[1]->ucie_sb_tx_out;
            dies_[1]->ucie_sb_rx_in     = dies_[0]->ucie_sb_tx_out;
        };

        dies_[0]->clk = 0; dies_[1]->clk = 0;
        cross_wire();
        cross_wire();
        dies_[0]->clk = 1; dies_[1]->clk = 1;
        dies_[0]->eval(); dies_[1]->eval();
        ++cycles_;
    }

    std::array<VVX_p2_coherent_soc_top*, 2> dies_;
    MoesiGoldenChecker& golden_;
    normal_bridge::Bridge* normal_=nullptr;
    uint64_t cycles_ = 0;
    std::map<uint64_t, Sector512> backing_mem_;
    std::map<uint64_t, std::array<AgentLine, 16>> agent_cache_;
    std::array<std::array<std::deque<CohReq>, NUM_NODES>, 2> pending_core_req_;
    std::array<std::array<std::deque<CohRsp>, NUM_NODES>, 2> pending_snp_rsp_;
    std::array<std::array<std::deque<BackingMemRsp>, NUM_SLICES>, 2> pending_mem_rsp_;
};

uint64_t make_dual_die_addr(uint8_t home_die, uint8_t slice_hint, uint64_t idx) {
    for (uint64_t cand_hi = idx; cand_hi < idx + 512; ++cand_hi) {
        uint64_t pa = (cand_hi << 8);
        if (l2_hash_die_id(pa, true) == (home_die & 1U) &&
            (l2_hash_slice_id(pa, true) & 3U) == (slice_hint & 3U)) {
            return pa;
        }
    }
    return 0;
}

Sector512 make_sec(uint64_t seed) {
    Sector512 s{};
    for (int i = 0; i < 8; ++i) s[i] = seed ^ (0x9E3779B97F4A7C15ULL * static_cast<uint64_t>(i + 1));
    return s;
}

} // namespace

namespace normal_bridge {
template<class HostObserver = p2_ref::host_tick::NoObserver>
unsigned normal_candidate(Dut& a, Dut& b, std::ostream& raw, std::ostream& markers, std::ostream& prelude,
                          HostObserver&& host_observer = {}) {
    static_assert(static_cast<unsigned>(p2::UcieLtssmState::UCIE_LTSSM_ACTIVE)==5);
    need(prelude.rdbuf() && prelude.rdbuf()!=raw.rdbuf() && prelude.rdbuf()!=markers.rdbuf(),
         "prelude needs its own receipt stream");
    static_assert(normal_prelude::Account::TrainingBound == ordinary_policy_v2::training_edges && normal_prelude::Account::SetupBound == ordinary_policy_v2::setup_edges);
    normal_prelude::Observer observer(prelude);
    need(&a!=&b,"two distinct dies required");
    p2::MoesiGoldenChecker golden(16);
    DualDieHarness h(&a,&b,golden);
    h.reset();
    need(!h.cycles(),"training must begin just after reset was released");
    while (observer.counts().stage()==normal_prelude::Next::Training) {
        std::vector<p2::CohRsp> ignored;
        h.service_cycle(ignored, host_observer); // exactly one rise; bridge/raw measurement is not bound yet
        observer.training_rise(h.cycles(),normal_prelude::read_post_rise(a,b));
    }
    need(p2::l2_hash_die_id(fd::Address,true)==1,"normal sector not remote from A");
    h.init_line(fd::Address,initial_sector());
    Bridge bridge(raw,markers); h.bind_normal(bridge);
    for (unsigned i=0;!bridge.done() && i<4096;++i) {
        std::vector<p2::CohRsp> ignored;
        const bool setup=!bridge.prelude_checkpoint().started;
        need(setup==(observer.counts().stage()==normal_prelude::Next::Setup),"setup/measurement boundary disagrees");
        need(setup || bridge.edges() <= ordinary_policy_v2::max_final_measured_edge, "no measured rise beyond inclusive cap");
        h.service_cycle(ignored, host_observer); // pinned raw pre-rise and bridge callbacks are unchanged
        if (setup) observer.setup_rise(h.cycles(),normal_prelude::read_post_rise(a,b),bridge.prelude_checkpoint());
        need(h.cycles()==std::uint64_t(observer.counts().training())+observer.counts().setup()+bridge.edges(),
             "training/setup/measured counts disagree with actual rises");
    }
    need(observer.counts().stage()==normal_prelude::Next::Measured && bridge.done(),
         "bounded normal scenario did not finish after a recorded prelude");
    return bridge.edges();
}
} // namespace normal_bridge

// Only this entry point is linked, never the default stress program.
#include <fstream>
#include <iostream>
int main(int argc, char** argv) {
    if (argc != 1) { std::cerr << "This clean-only fixture accepts no options.\n"; return 64; }
    try {
        // stage.py starts only in a newly created private directory.
        std::ofstream raw("raw-v2.jsonl", std::ios::binary);
        std::ofstream marks("markers.jsonl", std::ios::binary);
        std::ofstream prelude("prelude-v1.jsonl", std::ios::binary);
        prelude.exceptions(std::ios::badbit | std::ios::failbit);
        raw.exceptions(std::ios::badbit | std::ios::failbit);
        marks.exceptions(std::ios::badbit | std::ios::failbit);
        marks << std::unitbuf;
        VerilatedContext context;
        context.threads(1);
        context.commandArgs(argc, argv);
        auto a = std::make_unique<normal_bridge::Dut>(&context,"die0");
        auto b = std::make_unique<normal_bridge::Dut>(&context,"die1");
        auto measured = normal_bridge::normal_candidate(*a,*b,raw,marks,prelude);
        a->final(); b->final();
        raw.close(); marks.close(); prelude.close();
        if (context.gotError() || context.gotFinish()) {
            throw std::runtime_error("simulator error or unexpected finish");
        }
        std::cout << "CLEAN_NATIVE_TRACE_COMPLETE measured_edges=" << measured << '\n';
        return 0; // only the independent post-run checker can accept the evidence
    } catch (const std::exception& e) {
        std::cerr << "CLEAN_NATIVE_TRACE_INCOMPLETE " << e.what() << '\n';
        return 1;
    }
}
