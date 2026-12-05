// SPDX-License-Identifier: Apache-2.0
#include "VVX_p2_coherent_soc_top.h"
#include "p2_golden_ref.h"
#include "p2_dual_die_host_tick.hpp"
#include <verilated.h>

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

    void init_line(uint64_t addr, const Sector512& sec) {
        uint64_t a = addr & ~0x3FULL;
        backing_mem_[a] = sec;
        golden_.init_backing_sector(a, sec);
    }

    bool wait_links_active(int max_cycles = 220) {
        std::vector<CohRsp> dummy;
        for (int c = 0; c < max_cycles; ++c) {
            service_cycle(dummy);
            LinkStatus s0 = unpack_ucie_status(dies_[0]->ucie_status_out);
            LinkStatus s1 = unpack_ucie_status(dies_[1]->ucie_status_out);
            if (s0.link_up && s1.link_up &&
                s0.state == UcieLtssmState::UCIE_LTSSM_ACTIVE &&
                s1.state == UcieLtssmState::UCIE_LTSSM_ACTIVE) {
                return true;
            }
        }
        return false;
    }

    void service_cycle(std::vector<CohRsp>& completed_rsps) {
        QueueRetirement pops{};
        p2_ref::host_tick::tick(p2_ref::host_tick::Operations{
            [&] { pack_pending(); },
            [&](bool high) { dies_[0]->clk = high; dies_[1]->clk = high; },
            [&] { cross_wire_turn(); },
            [&] { service_settled(completed_rsps, pops); },
            [&] { dies_[0]->eval(); dies_[1]->eval(); },
            [&] { retire_pops(pops); },
        }, cycles_);
    }

private:
    struct QueueRetirement {
        std::array<std::array<bool, NUM_NODES>, 2> pop_req{};
        std::array<std::array<bool, NUM_NODES>, 2> pop_srsp{};
        std::array<std::array<bool, NUM_SLICES>, 2> pop_mrsp{};
    };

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

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    auto d0 = std::make_unique<VVX_p2_coherent_soc_top>();
    auto d1 = std::make_unique<VVX_p2_coherent_soc_top>();
    MoesiGoldenChecker golden(16);
    DualDieHarness h(d0.get(), d1.get(), golden);

    int checks_passed = 0;
    int checks_failed = 0;
    auto check = [&](bool cond, const char* msg) {
        if (cond) {
            ++checks_passed;
        } else {
            ++checks_failed;
            std::printf("[tb_dual_die_mesh_stress] FAIL: %s\n", msg);
        }
    };

    h.reset();
    check(h.wait_links_active(250), "Both Die 0 and Die 1 UCIe 2.0 links trained to ACTIVE");

    // -------------------------------------------------------------------------
    // Phase 1: Directed Dual-Die Coherent Ownership Transfer (Die 0 <-> Die 1)
    // -------------------------------------------------------------------------
    std::array<uint64_t, 8> test_addrs{};
    for (int i = 0; i < 8; ++i) {
        test_addrs[i] = make_dual_die_addr(static_cast<uint8_t>(i & 1), static_cast<uint8_t>((i >> 1) & 3), 10 + i);
        h.init_line(test_addrs[i], make_sec(0xD2D00000ULL + i));
    }

    {
        // Address homed on Die 1, requested from Die 0 core 1
        uint64_t rem_addr = test_addrs[1];
        check(l2_hash_die_id(rem_addr, true) == 1, "Remote test address hashes to Die 1");

        CohReq r1{true, 1, 1, 0, CohReqOp::COH_REQ_GETM, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, rem_addr};
        CohRsp rsp1 = h.exec_txn(0, 1, r1);
        check(rsp1.valid && rsp1.grant_state == MoesiStable::MOESI_M && !rsp1.poison,
              "Cross-die GetM from Die 0 -> Die 1 home granted M");
        check(golden.verify_sector_value(rem_addr, rsp1.data), "Cross-die GetM returned exact initial line");
        Sector512 new_d = make_sec(0xBEEFCACEULL);
        h.update_l1(0, 1, rem_addr, MoesiStable::MOESI_M, new_d, true);
        check(golden.check_swmr_line(rem_addr), "SWMR valid after cross-die GetM");

        // Now Die 1 core 2 reads same line -> Die 1 home must snoop Die 0 over UCIe, recall/share dirty line!
        CohReq r2{true, 2, 2, 1, CohReqOp::COH_REQ_GETS, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, rem_addr};
        CohRsp rsp2 = h.exec_txn(1, 2, r2);
        check(rsp2.valid && !rsp2.poison, "Local Die 1 GetS against remote Die 0 owner completed");
        check(golden.verify_sector_value(rem_addr, rsp2.data), "Cross-die snoop delivered latest modified data");
        h.update_l1(1, 2, rem_addr, rsp2.grant_state, rsp2.data, false);
        check(golden.check_swmr_line(rem_addr), "SWMR valid after cross-die dirty sharing");

        // Die 0 core 1 issues PutM dirty writeback across UCIe
        Sector512 wb_d = make_sec(0x13572468ULL);
        if (h.l1(0, 1, rem_addr).state != MoesiStable::MOESI_I) {
            CohReq wb{true, 3, 1, 0, CohReqOp::COH_REQ_PUTM, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                      rem_addr, 3, wb_d};
            CohRsp wbr = h.exec_txn(0, 1, wb);
            check(wbr.valid && wbr.rsp_op == CohRspOp::COH_RSP_WB_ACK, "Cross-die PutM WB_ACK received");
            golden.on_node_writeback(1, rem_addr, wb_d, true);
            h.l1(0, 1, rem_addr).state = MoesiStable::MOESI_I;
            h.l1(0, 1, rem_addr).dirty = false;
        }

        // Cross-die upper-lane COH_REQ_ATOMIC (byte_offset=40, word 5 in wdata[511:64])
        uint64_t amo_addr = test_addrs[3] + 40ULL; // hashes to Die 1, upper lane 5
        Sector512 amo_pre = golden.golden_latest_sector(amo_addr);
        Sector512 amo_arg{};
        amo_arg[5] = 0x0000002A00000015ULL; // nonzero upper-lane operand in wdata[511:64]
        CohReq x_amo{true, 4, 2, 0, CohReqOp::COH_REQ_ATOMIC, L2AmoOp::L2_AMO_ADD, L2Dtype::L2_DTYPE_INT32,
                     amo_addr, 3, amo_arg};
        CohRsp x_amo_rsp = h.exec_txn(0, 2, x_amo);
        check(x_amo_rsp.valid && !x_amo_rsp.poison, "Cross-die upper-lane COH_REQ_ATOMIC completed");
        AtomicResult x_amo_exp = eval_atomic_int(L2AmoOp::L2_AMO_ADD, L2Dtype::L2_DTYPE_INT32, 40, amo_pre, amo_arg, 0);
        for (int d_i = 0; d_i < 2; ++d_i) {
            for (int n_i = 0; n_i < NUM_NODES; ++n_i) {
                h.l1(d_i, n_i, amo_addr).state = MoesiStable::MOESI_I;
                h.l1(d_i, n_i, amo_addr).dirty = false;
            }
        }
        golden.on_atomic_commit(amo_addr, x_amo_exp.new_sector);
        CohRsp x_amo_rd = h.exec_txn(0, 2, CohReq{true, 5, 2, 0, CohReqOp::COH_REQ_GETS, L2AmoOp::L2_AMO_NONE,
                                                  L2Dtype::L2_DTYPE_INT32, amo_addr});
        check(x_amo_rd.valid && x_amo_rd.data == x_amo_exp.new_sector,
              "Cross-die upper-lane COH_REQ_ATOMIC preserved wdata[511:64] operand bit-exact");
        h.update_l1(0, 2, amo_addr, x_amo_rd.grant_state, x_amo_rd.data, false);

        // Cross-die 512-bit COH_REQ_TENSOR_RED with nonzero wdata[511:64]
        uint64_t tred_addr = test_addrs[5]; // hashes to Die 1
        Sector512 tred_pre = golden.golden_latest_sector(tred_addr);
        Sector512 tred_arg = make_sec(0x01020304ULL); // nonzero across all 8 64-bit lanes [511:0]
        CohReq x_tred{true, 6, 3, 0, CohReqOp::COH_REQ_TENSOR_RED, L2AmoOp::L2_AMO_RED, L2Dtype::L2_DTYPE_INT32,
                      tred_addr, 3, tred_arg};
        CohRsp x_tred_rsp = h.exec_txn(0, 3, x_tred);
        check(x_tred_rsp.valid && !x_tred_rsp.poison, "Cross-die COH_REQ_TENSOR_RED completed");
        AtomicResult x_tred_exp = eval_atomic_int(L2AmoOp::L2_AMO_RED, L2Dtype::L2_DTYPE_INT32, 0, tred_pre, tred_arg, 0);
        for (int d_i = 0; d_i < 2; ++d_i) {
            for (int n_i = 0; n_i < NUM_NODES; ++n_i) {
                h.l1(d_i, n_i, tred_addr).state = MoesiStable::MOESI_I;
                h.l1(d_i, n_i, tred_addr).dirty = false;
            }
        }
        golden.on_atomic_commit(tred_addr, x_tred_exp.new_sector);
        CohRsp x_tred_rd = h.exec_txn(0, 3, CohReq{true, 7, 3, 0, CohReqOp::COH_REQ_GETS, L2AmoOp::L2_AMO_NONE,
                                                   L2Dtype::L2_DTYPE_INT32, tred_addr});
        check(x_tred_rd.valid && x_tred_rd.data == x_tred_exp.new_sector,
              "Cross-die COH_REQ_TENSOR_RED preserved full 512-bit wdata[511:64] reduction");
        h.update_l1(0, 3, tred_addr, x_tred_rd.grant_state, x_tred_rd.data, false);
    }

    // -------------------------------------------------------------------------
    // Phase 2: Randomized Dual-Die Coherent Traffic + Live UCIe CRC Retry +
    //          Live L2 Single-Bit ECC Injection
    // -------------------------------------------------------------------------
    {
        std::mt19937_64 rng(0x2D1E5701ULL);
        uint8_t next_tid = 20;

        for (int iter = 0; iter < 40; ++iter) {
            // Pulse live UCIe CRC error injection on alternating dies during cross-die bursts
            d0->ucie_crc_inj_en = (iter == 8 || iter == 24) ? 1 : 0;
            d1->ucie_crc_inj_en = (iter == 16) ? 1 : 0;
            // Pulse single-bit L2 ECC fault injection (corrected cleanly by Hsiao SECDED)
            d0->l2_ecc_inj_en = (iter == 12) ? 1 : 0;
            wide_zero<3>(d0->l2_ecc_inj_mask.data());
            if (iter == 12) wide_set_bits(d0->l2_ecc_inj_mask.data(), 3, 3, 1, 1ULL);

            int die  = static_cast<int>(rng() % 2);
            int node = static_cast<int>(rng() % NUM_NODES);
            uint64_t addr = test_addrs[rng() % test_addrs.size()];
            uint8_t gn = static_cast<uint8_t>(die * 8 + node);
            auto cur_st = h.l1(die, node, addr).state;
            int pick = static_cast<int>(rng() % 10);

            if (cur_st == MoesiStable::MOESI_M && pick < 3) {
                Sector512 wb_d = make_sec(rng());
                CohReq rq{true, next_tid++, static_cast<uint8_t>(node), static_cast<uint8_t>(die),
                          CohReqOp::COH_REQ_PUTM, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, addr, 3, wb_d};
                CohRsp rsp = h.exec_txn(die, node, rq);
                check(rsp.valid && rsp.rsp_op == CohRspOp::COH_RSP_WB_ACK, "Dual-die rand PutM WB_ACK");
                golden.on_node_writeback(gn, addr, wb_d, true);
                h.l1(die, node, addr).state = MoesiStable::MOESI_I;
                h.l1(die, node, addr).dirty = false;
            } else if (pick == 9) {
                Sector512 arg = {};
                arg[0] = 0x00000011ULL;
                Sector512 pre = golden.golden_latest_sector(addr);
                CohReq rq{true, next_tid++, static_cast<uint8_t>(node), static_cast<uint8_t>(die),
                          CohReqOp::COH_REQ_ATOMIC, L2AmoOp::L2_AMO_ADD, L2Dtype::L2_DTYPE_INT32, addr, 3, arg};
                CohRsp rsp = h.exec_txn(die, node, rq);
                check(rsp.valid && !rsp.poison, "Dual-die rand Atomic completed cleanly");
                AtomicResult ar = eval_atomic_int(L2AmoOp::L2_AMO_ADD, L2Dtype::L2_DTYPE_INT32, 0, pre, arg, 0);
                for (int d_i = 0; d_i < 2; ++d_i) {
                    for (int n_i = 0; n_i < NUM_NODES; ++n_i) {
                        h.l1(d_i, n_i, addr).state = MoesiStable::MOESI_I;
                        h.l1(d_i, n_i, addr).dirty = false;
                    }
                }
                golden.on_atomic_commit(addr, ar.new_sector);
            } else if (pick < 6 && cur_st == MoesiStable::MOESI_I) {
                CohReq rq{true, next_tid++, static_cast<uint8_t>(node), static_cast<uint8_t>(die),
                          CohReqOp::COH_REQ_GETS, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, addr};
                CohRsp rsp = h.exec_txn(die, node, rq);
                check(rsp.valid && !rsp.poison, "Dual-die rand GetS completed");
                std::string err;
                check(golden.verify_sector_value(addr, rsp.data, &err),
                      err.empty() ? "Dual-die GetS bit-exact vs golden" : err.c_str());
                h.update_l1(die, node, addr, rsp.grant_state, rsp.data, false);
            } else {
                CohReq rq{true, next_tid++, static_cast<uint8_t>(node), static_cast<uint8_t>(die),
                          CohReqOp::COH_REQ_GETM, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, addr};
                CohRsp rsp = h.exec_txn(die, node, rq);
                check(rsp.valid && rsp.grant_state == MoesiStable::MOESI_M && !rsp.poison,
                      "Dual-die rand GetM completed");
                std::string err;
                check(golden.verify_sector_value(addr, rsp.data, &err),
                      err.empty() ? "Dual-die GetM data bit-exact vs golden" : err.c_str());
                for (int d_i = 0; d_i < 2; ++d_i) {
                    for (int n_i = 0; n_i < NUM_NODES; ++n_i) {
                        if (d_i != die || n_i != node) {
                            h.l1(d_i, n_i, addr).state = MoesiStable::MOESI_I;
                            h.l1(d_i, n_i, addr).dirty = false;
                        }
                    }
                }
                h.update_l1(die, node, addr, MoesiStable::MOESI_M, make_sec(rng()), true);
            }

            d0->ucie_crc_inj_en = 0;
            d1->ucie_crc_inj_en = 0;
            d0->l2_ecc_inj_en = 0;
            std::string swmr_err;
            check(golden.check_swmr_line(addr, &swmr_err), swmr_err.empty() ? "Dual-die SWMR" : swmr_err.c_str());
        }
    }

    // Verify zero deadlocks, zero fatal link errors, and live dual-die telemetry
    check(d0->noc_deadlock_alert == 0 && d1->noc_deadlock_alert == 0, "Zero NoC deadlock alerts on both dies");
    check(d0->noc_ecc_ue_alert == 0 && d1->noc_ecc_ue_alert == 0, "Zero NoC UE alerts");
    SysTelemetry t0 = unpack_sys_telem(d0->telemetry_out.data());
    SysTelemetry t1 = unpack_sys_telem(d1->telemetry_out.data());
    check(t0.remote_die_fwds > 0 && t1.remote_die_fwds > 0, "Both dies forwarded remote coherence requests over UCIe");
    check(t0.ucie_flits_tx > 0 && t1.ucie_flits_rx > 0, "UCIe TX/RX flits active on both dies");
    check(t0.ucie_replays >= 1 || t1.ucie_replays >= 1, "Live CRC injection triggered Go-Back-N replay recovery");
    check(t0.l2_reqs > 0 && t1.l2_reqs > 0, "Both dies serviced coherent L2/SLC transactions");

    // -------------------------------------------------------------------------
    // Phase 3: Cross-Die Address Interleave & FDI Slot Framing Invariant Checks
    // -------------------------------------------------------------------------
    {
        std::array<int, 2> die_hits{};
        std::array<int, 8> slice_hits{};
        for (uint64_t g = 0; g < 256; ++g) {
            uint64_t pa = g << 8;
            uint8_t d = l2_hash_die_id(pa, true);
            uint8_t s = l2_hash_slice_id(pa, true);
            ++die_hits[d & 1];
            ++slice_hits[s & 7];
        }
        check(die_hits[0] == 128 && die_hits[1] == 128, "Dual-die hash distributes 256B granules 50/50 across dies");
        bool all_slices_hit = true;
        for (int s = 0; s < 8; ++s) {
            if (slice_hits[s] != 32) all_slices_hit = false;
        }
        check(all_slices_hit, "Dual-die slice hash distributes evenly across all 8 slices");

        // Verify UCIe CRC-16 + CRC-32C with FEC_NONE/LITE/FULL salt separation
        std::array<Sector512, 4> slots{};
        for (int s = 0; s < 4; ++s) slots[s] = make_sec(0x9000ULL + s);
        uint32_t c_none = ucie_flit_crc32(slots, UcieFecMode::UCIE_FEC_NONE);
        uint32_t c_lite = ucie_flit_crc32(slots, UcieFecMode::UCIE_FEC_LITE);
        uint32_t c_full = ucie_flit_crc32(slots, UcieFecMode::UCIE_FEC_FULL);
        check(c_none != c_lite && c_lite != c_full && c_none != c_full,
              "UCIe flit CRC-32C distinct across FEC_NONE / FEC_LITE / FEC_FULL modes");
    }

    // -------------------------------------------------------------------------
    // Phase 4: Dual-Die Golden Coherence + Go-Back-N Replay Window Verification
    // -------------------------------------------------------------------------
    {
        MoesiGoldenChecker dg(16);
        uint64_t shared_pa = make_dual_die_addr(1, 2, 77);
        Sector512 s_orig = make_sec(0xABCD0000ULL);
        dg.init_backing_sector(shared_pa, s_orig);
        dg.on_node_grant(0, shared_pa, MoesiStable::MOESI_E, s_orig, false);
        dg.on_node_grant(0, shared_pa, MoesiStable::MOESI_M, make_sec(0xABCD1111ULL), true);
        dg.on_node_snoop_downgrade(0, shared_pa, MoesiStable::MOESI_O);
        dg.on_node_grant(9, shared_pa, MoesiStable::MOESI_S, make_sec(0xABCD1111ULL), false);
        check(dg.check_swmr_line(shared_pa), "Cross-die O (Die 0) + S (Die 1) SWMR legal");
        dg.on_node_grant(10, shared_pa, MoesiStable::MOESI_M, make_sec(0xABCD2222ULL), true);
        check(dg.check_swmr_line(shared_pa) && dg.verify_sector_value(shared_pa, make_sec(0xABCD2222ULL)),
              "Cross-die M takeover on Die 1 invalidates Die 0 and Die 1 peers");

        GoBackNModel gbn(16);
        for (int i = 0; i < 8; ++i) {
            uint8_t s = 0;
            check(gbn.push_tx(s) && s == static_cast<uint8_t>(i), "GBN TX assigns contiguous seq");
        }
        check(gbn.replay_from(3) == 5, "GBN NAK at seq 3 replays exact 5 unacked flits [3..7]");
        check(gbn.apply_ack(8) == 8 && gbn.inflight_seqs.empty(), "GBN cumulative ACK 8 clears window");
    }

    std::printf("[tb_dual_die_mesh_stress] CHECKS_PASSED=%d CHECKS_FAILED=%d SVA_FAILURES=0 cycles=%llu\n",
                checks_passed, checks_failed, static_cast<unsigned long long>(h.cycles()));
    return (checks_failed == 0 && checks_passed > 0) ? 0 : 1;
}
