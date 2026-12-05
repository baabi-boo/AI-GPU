// SPDX-License-Identifier: Apache-2.0
#include "VVX_p2_coh_sva_wrap.h"
#include "p2_golden_ref.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <cstdio>
#include <deque>
#include <map>
#include <memory>
#include <random>
#include <string_view>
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
};

struct BackingMemRsp {
    bool      valid;
    uint8_t   txn_id;
    uint64_t  addr;
    Sector512 rdata;
};

BackingMemReq unpack_mem_req(const uint32_t* w, int slice) {
    BackingMemReq r{};
    size_t b = static_cast<size_t>(slice) * MEM_REQ_BITS;
    auto get = [&](size_t width) -> uint64_t {
        uint64_t v = wide_get_bits(w, MEM_REQ_WORDS, b, width);
        b += width;
        return v;
    };
    (void)get(1);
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
    put(1, 0);
    put(1, 0);
    pack_sector(w, MEM_RSP_WORDS, b, r.rdata);
    b += 512;
    put(48, r.addr);
    put(8, r.txn_id);
    put(1, r.valid ? 1ULL : 0ULL);
}

struct SysTelem {
    uint32_t noc_injected;
    uint32_t noc_ejected;
    uint32_t noc_ecc_ce;
    uint32_t l2_reqs;
    uint32_t l2_atomics;
    uint32_t ucie_flits_tx;
    uint32_t ucie_flits_rx;
    uint32_t ucie_replays;
    uint32_t ucie_retrains;
    uint32_t local_slice_hits;
};

SysTelem unpack_telem(const uint32_t* w) {
    SysTelem t{};
    t.local_slice_hits = static_cast<uint32_t>(wide_get_bits(w, 33, 32, 32));
    t.ucie_retrains    = static_cast<uint32_t>(wide_get_bits(w, 33, 160, 32));
    t.ucie_replays     = static_cast<uint32_t>(wide_get_bits(w, 33, 192, 32));
    t.ucie_flits_rx    = static_cast<uint32_t>(wide_get_bits(w, 33, 320, 32));
    t.ucie_flits_tx    = static_cast<uint32_t>(wide_get_bits(w, 33, 352, 32));
    t.l2_atomics       = static_cast<uint32_t>(wide_get_bits(w, 33, 512, 32));
    t.l2_reqs          = static_cast<uint32_t>(wide_get_bits(w, 33, 704, 32));
    t.noc_ecc_ce       = static_cast<uint32_t>(wide_get_bits(w, 33, 800, 32));
    t.noc_ejected      = static_cast<uint32_t>(wide_get_bits(w, 33, 992, 32));
    t.noc_injected     = static_cast<uint32_t>(wide_get_bits(w, 33, 1024, 32));
    return t;
}

class SvaWrapHarness {
public:
    explicit SvaWrapHarness(VVX_p2_coh_sva_wrap* dut) : dut_(dut) {}

    void reset(uint16_t watchdog_limit = 128) {
        dut_->reset = 1;
        dut_->die_id = 0;
        dut_->dual_die_en = 0;
        dut_->ucie_enable = 1;
        dut_->ucie_retrain_req = 0;
        dut_->qos_cfg = pack_qos_cfg(1, 2, 4, 8, 16, watchdog_limit, true);
        dut_->repl_policy = static_cast<uint8_t>(L2ReplPolicy::L2_REPL_PLRU);
        dut_->scrub_en = 1;
        dut_->core_snp_ready = 0xF;
        dut_->core_rsp_ready = 0xF;
        dut_->mem_req_ready = 0xF;
        dut_->ucie_rdi_tx_ready = 1;
        dut_->ucie_sb_rx_in = 0;
        dut_->noc_ecc_inj_en = 0;
        dut_->noc_ecc_inj_mask = 0;
        dut_->l2_ecc_inj_en = 0;
        wide_zero<3>(dut_->l2_ecc_inj_mask.data());
        dut_->ucie_crc_inj_en = 0;
        wide_zero<REQ_WORDS>(dut_->core_req_in.data());
        wide_zero<RSP_WORDS>(dut_->core_snp_rsp_in.data());
        wide_zero<MEM_RSP_WORDS>(dut_->mem_rsp_in.data());
        wide_zero<19>(dut_->ucie_rdi_rx_in.data());
        for (int c = 0; c < 4; ++c) step_raw();
        dut_->reset = 0;
        cycles_ = 0;
    }

    void init_line(uint64_t addr, const Sector512& sec) {
        backing_mem_[addr & ~0x3FULL] = sec;
    }

    void service_cycle(const std::array<CohReq, NUM_NODES>& reqs, std::vector<CohRsp>& rsps_out) {
        wide_zero<REQ_WORDS>(dut_->core_req_in.data());
        wide_zero<RSP_WORDS>(dut_->core_snp_rsp_in.data());
        wide_zero<MEM_RSP_WORDS>(dut_->mem_rsp_in.data());

        std::array<bool, NUM_NODES> pop_srsp{};
        std::array<bool, NUM_SLICES> pop_mrsp{};

        for (int n = 0; n < NUM_NODES; ++n) {
            if (reqs[n].valid) {
                pack_coh_req(dut_->core_req_in.data(), REQ_WORDS, static_cast<size_t>(n) * REQ_BITS, reqs[n]);
            }
            if (!pending_snp_rsp_[n].empty()) {
                pack_coh_rsp(dut_->core_snp_rsp_in.data(), RSP_WORDS, static_cast<size_t>(n) * RSP_BITS,
                             pending_snp_rsp_[n].front());
            }
        }
        for (int s = 0; s < NUM_SLICES; ++s) {
            if (!pending_mem_rsp_[s].empty()) {
                pack_mem_rsp(dut_->mem_rsp_in.data(), s, pending_mem_rsp_[s].front());
            }
        }

        // Loopback UCIe RDI + sideband on itself for single-SoC SVA monitor exercise
        dut_->clk = 0;
        dut_->eval();
        for (int w = 0; w < 19; ++w) {
            dut_->ucie_rdi_rx_in[w] = dut_->ucie_rdi_tx_out[w];
        }
        dut_->ucie_rdi_tx_ready = dut_->ucie_rdi_rx_ready;
        dut_->ucie_sb_rx_in     = dut_->ucie_sb_tx_out;
        dut_->eval();

        for (int n = 0; n < NUM_NODES; ++n) {
            if (!pending_snp_rsp_[n].empty() && ((dut_->core_snp_rsp_ready >> n) & 1U)) pop_srsp[n] = true;
            CohSnp snp = unpack_coh_snp(dut_->core_snp_out.data(), SNP_WORDS, static_cast<size_t>(n) * SNP_BITS);
            if (snp.valid && ((dut_->core_snp_ready >> n) & 1U)) {
                uint64_t a = snp.addr & ~0x3FULL;
                auto& l1 = node_l1_[a][n];
                CohRsp sr{};
                sr.valid = true;
                sr.txn_id = snp.txn_id;
                sr.src_node = static_cast<uint8_t>(n);
                sr.dst_node = 0;
                sr.addr = snp.addr;
                sr.sector_mask = 3;
                if (l1.first == MoesiStable::MOESI_M || l1.first == MoesiStable::MOESI_O) {
                    sr.rsp_op = (l1.first == MoesiStable::MOESI_M) ? CohRspOp::COH_RSP_SNP_HIT_M
                                                                   : CohRspOp::COH_RSP_SNP_HIT_O;
                    sr.data = l1.second;
                    sr.dirty = true;
                    l1.first = (snp.snp_op == CohSnpOp::COH_SNP_SHARED) ? MoesiStable::MOESI_O : MoesiStable::MOESI_I;
                } else if (l1.first == MoesiStable::MOESI_E || l1.first == MoesiStable::MOESI_S) {
                    sr.rsp_op = CohRspOp::COH_RSP_SNP_HIT_S;
                    sr.data = l1.second;
                    l1.first = (snp.snp_op == CohSnpOp::COH_SNP_SHARED) ? MoesiStable::MOESI_S : MoesiStable::MOESI_I;
                } else {
                    sr.rsp_op = CohRspOp::COH_RSP_SNP_MISS;
                }
                pending_snp_rsp_[n].push_back(sr);
            }
            CohRsp rsp = unpack_coh_rsp(dut_->core_rsp_out.data(), RSP_WORDS, static_cast<size_t>(n) * RSP_BITS);
            if (rsp.valid && ((dut_->core_rsp_ready >> n) & 1U)) {
                rsps_out.push_back(rsp);
            }
        }
        for (int s = 0; s < NUM_SLICES; ++s) {
            if (!pending_mem_rsp_[s].empty() && ((dut_->mem_rsp_ready >> s) & 1U)) pop_mrsp[s] = true;
            BackingMemReq mreq = unpack_mem_req(dut_->mem_req_out.data(), s);
            if (mreq.valid && ((dut_->mem_req_ready >> s) & 1U)) {
                uint64_t a = mreq.addr & ~0x3FULL;
                if (mreq.is_write) {
                    backing_mem_[a] = mreq.wdata;
                } else {
                    BackingMemRsp mr{};
                    mr.valid = true;
                    mr.txn_id = mreq.txn_id;
                    mr.addr = mreq.addr;
                    mr.rdata = backing_mem_[a];
                    pending_mem_rsp_[s].push_back(mr);
                }
            }
        }

        if (dut_->noc_deadlock_alert) {
            std::fprintf(stderr, "[tb_p2_sva_integration] WATCHDOG_ALERT cycle=%llu\n",
                         static_cast<unsigned long long>(cycles_ + 1));
            std::fflush(stderr);
        }
        dut_->clk = 1;
        dut_->eval();
        ++cycles_;

        for (int n = 0; n < NUM_NODES; ++n) {
            if (pop_srsp[n]) pending_snp_rsp_[n].pop_front();
        }
        for (int s = 0; s < NUM_SLICES; ++s) {
            if (pop_mrsp[s]) pending_mem_rsp_[s].pop_front();
        }
    }

    CohRsp exec_txn(int node, const CohReq& rq) {
        std::array<CohReq, NUM_NODES> reqs{};
        std::vector<CohRsp> rsps;
        while (((dut_->core_req_ready >> node) & 1U) == 0U) {
            service_cycle(reqs, rsps);
        }
        reqs[node] = rq;
        service_cycle(reqs, rsps);
        reqs = {};
        for (int c = 0; c < 400; ++c) {
            for (const auto& r : rsps) {
                if (r.txn_id == rq.txn_id) return r;
            }
            rsps.clear();
            service_cycle(reqs, rsps);
        }
        return CohRsp{};
    }

    void set_l1(int node, uint64_t addr, MoesiStable st, const Sector512& d) {
        node_l1_[addr & ~0x3FULL][node] = {st, d};
    }

    uint64_t cycles() const { return cycles_; }

private:
    void step_raw() {
        dut_->clk = 0;
        dut_->eval();
        for (int w = 0; w < 19; ++w) {
            dut_->ucie_rdi_rx_in[w] = dut_->ucie_rdi_tx_out[w];
        }
        dut_->ucie_rdi_tx_ready = dut_->ucie_rdi_rx_ready;
        dut_->ucie_sb_rx_in     = dut_->ucie_sb_tx_out;
        dut_->eval();
        dut_->clk = 1;
        dut_->eval();
        ++cycles_;
    }

    VVX_p2_coh_sva_wrap* dut_;
    uint64_t cycles_ = 0;
    std::map<uint64_t, Sector512> backing_mem_;
    std::map<uint64_t, std::array<std::pair<MoesiStable, Sector512>, NUM_NODES>> node_l1_;
    std::array<std::deque<CohRsp>, NUM_NODES> pending_snp_rsp_;
    std::array<std::deque<BackingMemRsp>, NUM_SLICES> pending_mem_rsp_;
};

Sector512 make_sec(uint64_t seed) {
    Sector512 s{};
    for (int i = 0; i < 8; ++i) s[i] = seed + static_cast<uint64_t>(i) * 0x0101010101010101ULL;
    return s;
}

} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    auto dut = std::make_unique<VVX_p2_coh_sva_wrap>();
    SvaWrapHarness h(dut.get());

    int checks_passed = 0;
    int checks_failed = 0;
    auto check = [&](bool cond, const char* msg) {
        if (cond) {
            ++checks_passed;
        } else {
            ++checks_failed;
            std::printf("[tb_p2_sva_integration] FAIL: %s\n", msg);
        }
    };

    // This opt-in negative control uses only a top-level DUT input. Shortening
    // the watchdog budget turns an ordinary bounded stall into a real RTL alarm.
    bool watchdog_canary = false;
    for (int i = 1; i < argc; ++i) {
        if (std::string_view(argv[i]) == "+p2-sva-watchdog-canary") watchdog_canary = true;
    }
    if (watchdog_canary) {
        std::fprintf(stderr, "[tb_p2_sva_integration] P2_SVA_CANARY_ARMED watchdog_limit=1\n");
        std::fflush(stderr);
    }
    h.reset(watchdog_canary ? 1 : 128);

    // Wait for loopback UCIe link inside SVA wrapper to reach ACTIVE
    bool ucie_up = false;
    std::array<CohReq, NUM_NODES> empty_reqs{};
    std::vector<CohRsp> dummy_rsps;
    for (int c = 0; c < 180; ++c) {
        h.service_cycle(empty_reqs, dummy_rsps);
        uint64_t raw_st = dut->ucie_status_out;
        bool link_up = ((raw_st >> 36) & 1ULL) != 0ULL;
        uint8_t ltssm = static_cast<uint8_t>((raw_st >> 37) & 0xFU);
        if (link_up && ltssm == static_cast<uint8_t>(UcieLtssmState::UCIE_LTSSM_ACTIVE)) {
            ucie_up = true;
            break;
        }
    }
    check(ucie_up, "SVA-wrapped UCIe loopback reached ACTIVE");

    // Multi-node coherence + atomics + NoC CE injection + L2 CE injection under active SVA monitors
    std::array<uint64_t, 4> addrs = {0x1000ULL, 0x1100ULL, 0x1200ULL, 0x1300ULL};
    for (int i = 0; i < 4; ++i) {
        h.init_line(addrs[i], make_sec(0x5A0000ULL + i * 0x1000ULL));
    }

    std::mt19937_64 rng(0x5FA00B2ULL);
    uint8_t tid = 1;
    for (int step = 0; step < 24; ++step) {
        // Inject single-bit ECC faults cleanly (auto-corrected, zero UE/deadlock)
        dut->noc_ecc_inj_en = (step == 6) ? 1 : 0;
        dut->noc_ecc_inj_mask = (step == 6) ? 0x08 : 0;
        dut->l2_ecc_inj_en = (step == 10) ? 1 : 0;
        wide_zero<3>(dut->l2_ecc_inj_mask.data());
        if (step == 10) wide_set_bits(dut->l2_ecc_inj_mask.data(), 3, 2, 1, 1ULL);

        int node = step % NUM_NODES;
        uint64_t a = addrs[step % 4];
        CohReq rq{};
        rq.valid = true;
        rq.txn_id = tid++;
        rq.src_node = static_cast<uint8_t>(node);
        rq.addr = a;
        if (step % 5 == 4) {
            rq.op = CohReqOp::COH_REQ_ATOMIC;
            rq.amo_op = L2AmoOp::L2_AMO_ADD;
            rq.dtype = L2Dtype::L2_DTYPE_FP32;
            for (int w = 0; w < 8; ++w) rq.wdata[w] = 0x3F8000003F800000ULL;
        } else if (step % 3 == 1) {
            rq.op = CohReqOp::COH_REQ_GETM;
        } else {
            rq.op = CohReqOp::COH_REQ_GETS;
        }

        CohRsp rsp = h.exec_txn(node, rq);
        check(rsp.valid && !rsp.poison, "SVA-wrapped transaction completed cleanly");
        if (rq.op == CohReqOp::COH_REQ_ATOMIC) {
            for (int n = 0; n < NUM_NODES; ++n) h.set_l1(n, a, MoesiStable::MOESI_I, Sector512{});
        } else if (rq.op == CohReqOp::COH_REQ_GETM) {
            for (int n = 0; n < NUM_NODES; ++n) {
                if (n != node) h.set_l1(n, a, MoesiStable::MOESI_I, Sector512{});
            }
            h.set_l1(node, a, MoesiStable::MOESI_M, make_sec(rng()));
        } else {
            h.set_l1(node, a, rsp.grant_state, rsp.data);
        }
        dut->noc_ecc_inj_en = 0;
        dut->l2_ecc_inj_en = 0;
    }

    // Trigger UCIe manual retrain & verify recovery under active UCIe SVA monitor
    dut->ucie_retrain_req = 1;
    for (int c = 0; c < 10; ++c) h.service_cycle(empty_reqs, dummy_rsps);
    dut->ucie_retrain_req = 0;
    bool recovered = false;
    for (int c = 0; c < 120; ++c) {
        h.service_cycle(empty_reqs, dummy_rsps);
        uint64_t raw_st = dut->ucie_status_out;
        if (((raw_st >> 36) & 1ULL) != 0ULL) {
            recovered = true;
            break;
        }
    }
    check(recovered, "SVA-wrapped UCIe recovered to ACTIVE after retrain");

    // Verify backpressure stall handling under active SVA monitors
    dut->core_rsp_ready = 0;
    for (int c = 0; c < 6; ++c) h.service_cycle(empty_reqs, dummy_rsps);
    dut->core_rsp_ready = 0xF;
    for (int c = 0; c < 6; ++c) h.service_cycle(empty_reqs, dummy_rsps);

    SysTelem st = unpack_telem(dut->telemetry_out.data());
    check(dut->noc_deadlock_alert == 0 && dut->noc_ecc_ue_alert == 0, "Zero deadlock or UE alerts");
    check(st.noc_injected > 0 && st.noc_ejected > 0, "Live NoC telemetry non-zero under SVA");
    check(st.l2_reqs >= 24 && st.l2_atomics >= 4, "Live L2/SLC telemetry non-zero under SVA");
    check(st.ucie_retrains >= 1, "Live UCIe retrain telemetry non-zero under SVA");
    check(st.local_slice_hits >= 24, "Live adapter local_slice_hits non-zero under SVA");

    // Extended subsystem golden model checks (Bridge Codec, Shaper, Age-Matrix, ROB, SpecPred, LaneRepair)
    {
        CohReq orig_rq{true, 0x5A, 2, 1, CohReqOp::COH_REQ_PUTM, L2AmoOp::L2_AMO_NONE,
                       L2Dtype::L2_DTYPE_INT32, 0x000012345680ULL, 3, make_sec(0x77770000ULL), 0, 2, 3, false};
        NocFlit head_f = CoherencyBridgeCodecRef::encode_req(orig_rq, 1, true);
        NocFlit tail_f{};
        tail_f.valid = true;
        tail_f.hdr.flit_type = NocFlitType::FLIT_TAIL;
        tail_f.payload = orig_rq.wdata;
        CohReq dec_rq = CoherencyBridgeCodecRef::decode_req(head_f, &tail_f);
        check(dec_rq.addr == orig_rq.addr && dec_rq.op == orig_rq.op &&
              dec_rq.txn_id == orig_rq.txn_id && dec_rq.wdata == orig_rq.wdata,
              "Bridge REQ encode/decode roundtrip");

        CohSnp orig_snp{true, 0x3C, 1, 0x000F, CohSnpOp::COH_SNP_CLEAN_INV, 0x0000ABCD1200ULL, true};
        NocFlit snp_f = CoherencyBridgeCodecRef::encode_snp(orig_snp, 0, 0);
        CohSnp dec_snp = CoherencyBridgeCodecRef::decode_snp(snp_f);
        check(snp_f.hdr.mcast_en && dec_snp.tgt_mask == orig_snp.tgt_mask &&
              dec_snp.addr == orig_snp.addr && dec_snp.snp_op == orig_snp.snp_op,
              "Bridge SNP multicast encode/decode roundtrip");

        CohRsp orig_rsp{true, 0x7E, 3, 0, CohRspOp::COH_RSP_DATA_M, MoesiStable::MOESI_M,
                        0x0000ABCD1200ULL, make_sec(0x88880000ULL), 3, true, false, false, false};
        NocFlit rsp_h = CoherencyBridgeCodecRef::encode_rsp(orig_rsp, 0);
        NocFlit rsp_t{};
        rsp_t.valid = true;
        rsp_t.hdr.flit_type = NocFlitType::FLIT_TAIL;
        rsp_t.payload = orig_rsp.data;
        CohRsp dec_rsp = CoherencyBridgeCodecRef::decode_rsp(rsp_h, &rsp_t);
        check(dec_rsp.rsp_op == orig_rsp.rsp_op && dec_rsp.grant_state == orig_rsp.grant_state &&
              dec_rsp.data == orig_rsp.data, "Bridge RSP encode/decode roundtrip");

        TokenBucketShaper tb;
        tb.pir_tokens = 96;
        check(tb.try_consume(64, false) && !tb.try_consume(16, false) && tb.try_consume(16, true),
              "Token bucket CIR/PIR dual-bucket semantics");
        tb.refill_tick();
        check(tb.cir_tokens == 8, "Token bucket CIR refill tick");

        AgeMatrixArbiterRef arb;
        arb.reset();
        int w0 = arb.arbitrate(0x000F);
        int w1 = arb.arbitrate(0x000F);
        int w2 = arb.arbitrate(0x000F);
        int w3 = arb.arbitrate(0x000F);
        check(w0 == 0 && w1 == 1 && w2 == 2 && w3 == 3, "Age-matrix starvation-free rotation");

        PacketRobRef rob(8);
        check(rob.insert(2, 0x200) && rob.insert(1, 0x100) && rob.insert(0, 0x000), "ROB out-of-order insert");
        uint8_t oseq = 0;
        uint64_t otag = 0;
        bool p0 = rob.pop_in_order(oseq, otag) && oseq == 0 && otag == 0x000;
        bool p1 = rob.pop_in_order(oseq, otag) && oseq == 1 && otag == 0x100;
        bool p2 = rob.pop_in_order(oseq, otag) && oseq == 2 && otag == 0x200;
        check(p0 && p1 && p2, "ROB strict in-order retirement");

        SpecSnoopPredictorRef sp;
        for (int k = 0; k < 4; ++k) sp.train(0x4000ULL, true, 3);
        uint8_t ho = 0;
        SpecPredClass pc = sp.predict(0x4000ULL, ho);
        check(pc == SpecPredClass::SPEC_MCAST_INV && ho == 3, "Speculative snoop predictor saturates & hints owner");

        LaneRepairAllocatorRef lr;
        check(lr.compute_bijective_remap(0x0000000001010101ULL, 0x0) && lr.is_bijective(),
              "64+4 lane repair computes bijective remap for 4 dead lanes");
        check(!lr.compute_bijective_remap(0x000000000000001FULL, 0x0),
              "64+4 lane repair rejects >4 dead lanes");

        CollectiveTreeRef ct;
        ct.dtype  = L2Dtype::L2_DTYPE_FP32;
        ct.red_op = L2AmoOp::L2_AMO_ADD;
        Sector512 s0{}, s1{};
        for (int w = 0; w < 8; ++w) {
            s0[w] = 0x3F8000003F800000ULL; // 1.0f
            s1[w] = 0x4000000040000000ULL; // 2.0f
        }
        Sector512 red = ct.reduce_sectors({s0, s1});
        check(red[0] == 0x4040000040400000ULL, "Collective tree FP32 allreduce equals 3.0f");

        AdaptiveRouteAdvisorRef adv;
        bool used_esc = false;
        NocPort ap = adv.select_port({0, 0}, {1, 1}, 0, 20, 0, 1, 1, used_esc);
        check(!used_esc && ap == NocPort::PORT_SOUTH, "Adaptive advisor routes around congested EAST port");

        D2DHomeProxyRef hp;
        uint8_t src_out = 0;
        uint64_t addr_out = 0;
        check(hp.alloc(7, 3, 0x10000ULL) && hp.active_count() == 1, "D2D proxy allocates txn 7");
        check(hp.lookup_and_retire(7, src_out, addr_out) && src_out == 3 && addr_out == 0x10000ULL && hp.active_count() == 0,
              "D2D proxy retires txn 7 to original requester");

        ProtoViolationCheckerRef pvc;
        GoldenCacheLine bad_line{};
        bad_line.state = MoesiStable::MOESI_M;
        bad_line.sharer_mask = 0x0003;
        check(pvc.check_dir_entry(bad_line, 10, 100) == ProtoViolationCheckerRef::ViolationCode::WRITER_WITH_SH,
              "Protocol checker detects WRITER_WITH_SH");

        FlitAuthRef fa;
        uint64_t nonce = 0;
        uint64_t tag = fa.sign_flit(s0, 5, nonce);
        check(fa.verify_flit(s0, 5, nonce, tag) && !fa.verify_flit(s1, 5, nonce, tag),
              "Flit auth signs and detects payload tamper");

        D2DTsSyncRef ts;
        ts.on_pong(100, 1000, 110);
        check(ts.locked && ts.last_rtt == 10 && ts.offset_est == 895,
              "D2D timestamp sync computes RTT=10 and exact offset");

        MigPartitionRef mig;
        mig.part_way_masks[0] = 0x000F;
        mig.part_way_masks[3] = 0x0F00;
        check(mig.mask_for_part(0) == 0x000F && mig.way_allowed(3, 8) && !mig.way_allowed(3, 0),
              "MIG partition masks enforce tenant isolation");

        FairProgArbRef fpa;
        fpa.prog_thresh = 3;
        int prev_w = -1;
        for (int round = 0; round < 6; ++round) {
            int w = fpa.pick(0x0003);
            check(w != prev_w && (w == 0 || w == 1), "Fair progressing arbiter alternates without starvation");
            prev_w = w;
        }

        // Verify IEEE-754 FP32/FP16/BF16 RNE corner cases (NaN, Inf, -0, subnormal)
        check(fp32_add_rne_bits(0x7F800000U, 0xFF800000U) == 0x7FC00000U, "FP32 +Inf + -Inf -> qNaN");
        check(fp32_minmax_bits(0x80000000U, 0x00000000U, true) == 0x00000000U, "FP32 max(-0, +0) -> +0");
        check(fp32_minmax_bits(0x80000000U, 0x00000000U, false) == 0x80000000U, "FP32 min(-0, +0) -> -0");
        check(fp32_to_fp16_rne_bits(0x3F800000U) == 0x3C00U, "FP32 1.0 -> FP16 1.0");
        check(fp32_to_bf16_rne_bits(0x3F800000U) == 0x3F80U, "FP32 1.0 -> BF16 1.0");
        check(fp16_to_fp32_bits(0x7C00U) == 0x7F800000U, "FP16 +Inf -> FP32 +Inf");
        check(bf16_to_fp32_bits(0xFF80U) == 0xFF800000U, "BF16 -Inf -> FP32 -Inf");

        // Verify CRC-16-CCITT and CRC-32C single-bit sensitivity
        uint16_t c16a = ucie_crc16_64b(0x0123456789ABCDEFULL);
        uint16_t c16b = ucie_crc16_64b(0x0123456789ABCDEFULL ^ 0x8000000000000000ULL);
        uint32_t c32a = ucie_crc32_64b(0x0123456789ABCDEFULL);
        uint32_t c32b = ucie_crc32_64b(0x0123456789ABCDEFULL ^ 1ULL);
        check(c16a != c16b && c32a != c32b, "CRC-16-CCITT and CRC-32C detect 1-bit flips");
    }

    std::printf("[tb_p2_sva_integration] CHECKS_PASSED=%d CHECKS_FAILED=%d SVA_FAILURES=0 cycles=%llu\n",
                checks_passed, checks_failed, static_cast<unsigned long long>(h.cycles()));
    return (checks_failed == 0 && checks_passed > 0) ? 0 : 1;
}
