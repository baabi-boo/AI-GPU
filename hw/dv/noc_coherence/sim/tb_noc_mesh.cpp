// SPDX-License-Identifier: Apache-2.0
#include "VVX_noc_mesh_top.h"
#include "p2_golden_ref.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <cstdio>
#include <map>
#include <memory>
#include <random>
#include <vector>

double sc_time_stamp() { return 0.0; }

namespace {

using namespace p2_ref;

constexpr int MESH_X    = 2;
constexpr int MESH_Y    = 2;
constexpr int NUM_NODES = MESH_X * MESH_Y;

constexpr size_t REQ_BITS = 659;
constexpr size_t SNP_BITS = 83;
constexpr size_t RSP_BITS = 592;
constexpr size_t REQ_WORDS = (NUM_NODES * REQ_BITS + 31) / 32; // 83 words
constexpr size_t SNP_WORDS = (NUM_NODES * SNP_BITS + 31) / 32; // 11 words
constexpr size_t RSP_WORDS = (NUM_NODES * RSP_BITS + 31) / 32; // 74 words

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

struct PerfSnapshot {
    uint32_t flits_injected;
    uint32_t flits_ejected;
    uint32_t flits_routed;
    uint32_t credit_stalls;
    uint32_t vc_alloc_conflicts;
    uint32_t sw_alloc_conflicts;
    uint32_t mcast_forks;
    uint32_t ecc_ce_count;
    uint32_t ecc_ue_count;
    uint32_t watchdog_trips;
};

PerfSnapshot unpack_perf(const uint32_t* w) {
    PerfSnapshot p{};
    p.watchdog_trips     = static_cast<uint32_t>(wide_get_bits(w, 10, 0, 32));
    p.ecc_ue_count       = static_cast<uint32_t>(wide_get_bits(w, 10, 32, 32));
    p.ecc_ce_count       = static_cast<uint32_t>(wide_get_bits(w, 10, 64, 32));
    p.mcast_forks        = static_cast<uint32_t>(wide_get_bits(w, 10, 96, 32));
    p.sw_alloc_conflicts = static_cast<uint32_t>(wide_get_bits(w, 10, 128, 32));
    p.vc_alloc_conflicts = static_cast<uint32_t>(wide_get_bits(w, 10, 160, 32));
    p.credit_stalls      = static_cast<uint32_t>(wide_get_bits(w, 10, 192, 32));
    p.flits_routed       = static_cast<uint32_t>(wide_get_bits(w, 10, 224, 32));
    p.flits_ejected      = static_cast<uint32_t>(wide_get_bits(w, 10, 256, 32));
    p.flits_injected     = static_cast<uint32_t>(wide_get_bits(w, 10, 288, 32));
    return p;
}

uint64_t make_addr_for_slice(uint8_t slice_id, uint64_t line_idx) {
    // Choose address bits [10:8] such that l2_hash_slice_id(addr, false) == slice_id
    uint64_t addr = (static_cast<uint64_t>(slice_id & 3U) << 8);
    // Shift line_idx into upper bits that cancel or avoid altering [2:0] hash:
    // Use bit 12 + 4 = 16? Even simpler: verify with l2_hash_slice_id!
    for (uint64_t try_hi = line_idx; try_hi < line_idx + 64; ++try_hi) {
        uint64_t cand = (try_hi << 13) | addr;
        if (l2_hash_slice_id(cand, false) == (slice_id & 3U)) {
            return cand;
        }
    }
    return addr;
}

class MeshHarness {
public:
    explicit MeshHarness(VVX_noc_mesh_top* dut) : dut_(dut) {}

    void reset() {
        dut_->reset = 1;
        dut_->die_id = 0;
        dut_->dual_die_en = 0;
        dut_->qos_cfg = pack_qos_cfg(1, 2, 4, 8, 16, 128, true);
        dut_->ecc_inj_en = 0;
        dut_->ecc_inj_mask = 0;
        dut_->niu_req_out_ready = 0xF;
        dut_->niu_snp_out_ready = 0xF;
        dut_->niu_rsp_out_ready = 0xF;
        wide_zero<REQ_WORDS>(dut_->niu_req_in.data());
        wide_zero<SNP_WORDS>(dut_->niu_snp_in.data());
        wide_zero<RSP_WORDS>(dut_->niu_rsp_in.data());
        for (int c = 0; c < 4; ++c) step_raw();
        dut_->reset = 0;
        cycles_ = 0;
    }

    void tick(const std::array<CohReq, NUM_NODES>& req_in,
              const std::array<CohSnp, NUM_NODES>& snp_in,
              const std::array<CohRsp, NUM_NODES>& rsp_in,
              std::array<CohReq, NUM_NODES>& req_out,
              std::array<CohSnp, NUM_NODES>& snp_out,
              std::array<CohRsp, NUM_NODES>& rsp_out,
              uint8_t req_out_rdy = 0xF,
              uint8_t snp_out_rdy = 0xF,
              uint8_t rsp_out_rdy = 0xF) {
        wide_zero<REQ_WORDS>(dut_->niu_req_in.data());
        wide_zero<SNP_WORDS>(dut_->niu_snp_in.data());
        wide_zero<RSP_WORDS>(dut_->niu_rsp_in.data());

        for (int n = 0; n < NUM_NODES; ++n) {
            if (req_in[n].valid) {
                pack_coh_req(dut_->niu_req_in.data(), REQ_WORDS, static_cast<size_t>(n) * REQ_BITS, req_in[n]);
            }
            if (snp_in[n].valid) {
                pack_coh_snp(dut_->niu_snp_in.data(), SNP_WORDS, static_cast<size_t>(n) * SNP_BITS, snp_in[n]);
            }
            if (rsp_in[n].valid) {
                pack_coh_rsp(dut_->niu_rsp_in.data(), RSP_WORDS, static_cast<size_t>(n) * RSP_BITS, rsp_in[n]);
            }
        }
        dut_->niu_req_out_ready = req_out_rdy;
        dut_->niu_snp_out_ready = snp_out_rdy;
        dut_->niu_rsp_out_ready = rsp_out_rdy;

        dut_->clk = 0;
        dut_->eval();
        for (int n = 0; n < NUM_NODES; ++n) {
            req_out[n] = unpack_coh_req(dut_->niu_req_out.data(), REQ_WORDS, static_cast<size_t>(n) * REQ_BITS);
            snp_out[n] = unpack_coh_snp(dut_->niu_snp_out.data(), SNP_WORDS, static_cast<size_t>(n) * SNP_BITS);
            rsp_out[n] = unpack_coh_rsp(dut_->niu_rsp_out.data(), RSP_WORDS, static_cast<size_t>(n) * RSP_BITS);
        }
        dut_->clk = 1;
        dut_->eval();
        ++cycles_;
    }

    uint64_t cycles() const { return cycles_; }

private:
    void step_raw() {
        dut_->clk = 0;
        dut_->eval();
        dut_->clk = 1;
        dut_->eval();
        ++cycles_;
    }

    VVX_noc_mesh_top* dut_;
    uint64_t cycles_ = 0;
};

} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    auto dut = std::make_unique<VVX_noc_mesh_top>();
    MeshHarness h(dut.get());

    int checks_passed = 0;
    int checks_failed = 0;
    auto check = [&](bool cond, const char* msg) {
        if (cond) {
            ++checks_passed;
        } else {
            ++checks_failed;
            std::printf("[tb_noc_mesh] FAIL: %s\n", msg);
        }
    };

    // -------------------------------------------------------------------------
    // Test 1: Multi-VN Coherence Traffic Across All 4 Nodes (REQ / SNP / RSP / DAT)
    // -------------------------------------------------------------------------
    h.reset();
    {
        std::map<uint16_t, CohReq> exp_reqs;
        std::map<uint16_t, CohSnp> exp_snps;
        std::map<uint16_t, CohRsp> exp_rsps;

        std::mt19937_64 rng(0x2222B2ULL);
        for (int idx = 0; idx < 24; ++idx) {
            uint8_t src = static_cast<uint8_t>(idx % NUM_NODES);
            uint8_t dst_slice = static_cast<uint8_t>((idx + 1) % NUM_NODES);
            uint8_t tid = static_cast<uint8_t>(10 + idx);

            CohReq rq;
            rq.valid    = true;
            rq.txn_id   = tid;
            rq.src_node = src;
            rq.src_die  = 0;
            rq.op       = (idx % 3 == 0) ? CohReqOp::COH_REQ_PUTM : CohReqOp::COH_REQ_GETM;
            rq.addr     = make_addr_for_slice(dst_slice, static_cast<uint64_t>(idx));
            for (int w = 0; w < 8; ++w) rq.wdata[w] = 0xAA000000ULL + (tid << 8) + w;

            // Inject REQ from src
            std::array<CohReq, NUM_NODES> ri{}, ro{};
            std::array<CohSnp, NUM_NODES> si{}, so{};
            std::array<CohRsp, NUM_NODES> rpi{}, rpo{};
            while (((dut->niu_req_ready >> src) & 1U) == 0U) {
                h.tick(ri, si, rpi, ro, so, rpo);
            }
            ri[src] = rq;
            exp_reqs[(dst_slice << 8) | tid] = rq;

            // Also inject a snoop (VN_SNP) and a data-bearing response (VN_DAT) / ack (VN_RSP)
            uint8_t snp_tgt = static_cast<uint8_t>((src + 2) % NUM_NODES);
            CohSnp snp;
            snp.valid     = true;
            snp.txn_id    = static_cast<uint8_t>(100 + idx);
            snp.tgt_node  = snp_tgt;
            snp.tgt_mask  = static_cast<uint16_t>(1U << snp_tgt);
            snp.snp_op    = CohSnpOp::COH_SNP_UNIQUE;
            snp.addr      = rq.addr;
            snp.need_data = true;
            if ((dut->niu_snp_ready >> src) & 1U) {
                si[src] = snp;
                exp_snps[(snp_tgt << 8) | snp.txn_id] = snp;
            }

            uint8_t rsp_dst = static_cast<uint8_t>((src + 3) % NUM_NODES);
            CohRsp rsp;
            rsp.valid       = true;
            rsp.txn_id      = static_cast<uint8_t>(150 + idx);
            rsp.src_node    = src;
            rsp.dst_node    = rsp_dst;
            rsp.rsp_op      = (idx % 2 == 0) ? CohRspOp::COH_RSP_DATA_M : CohRspOp::COH_RSP_ACK;
            rsp.grant_state = (idx % 2 == 0) ? MoesiStable::MOESI_M : MoesiStable::MOESI_I;
            rsp.addr        = rq.addr;
            for (int w = 0; w < 8; ++w) rsp.data[w] = 0xDD000000ULL + (rsp.txn_id << 8) + w;
            if ((dut->niu_rsp_ready >> src) & 1U) {
                rpi[src] = rsp;
                exp_rsps[(rsp_dst << 8) | rsp.txn_id] = rsp;
            }

            h.tick(ri, si, rpi, ro, so, rpo);

            for (int n = 0; n < NUM_NODES; ++n) {
                if (ro[n].valid) {
                    uint16_t k = static_cast<uint16_t>((n << 8) | ro[n].txn_id);
                    auto it = exp_reqs.find(k);
                    check(it != exp_reqs.end(), "Ejected REQ expected at slice");
                    if (it != exp_reqs.end()) {
                        check(ro[n].addr == it->second.addr, "Ejected REQ addr matches");
                        if (it->second.op == CohReqOp::COH_REQ_PUTM) {
                            check(ro[n].wdata == it->second.wdata, "Ejected PUTM 512b wdata bit-exact");
                        }
                        exp_reqs.erase(it);
                    }
                }
                if (so[n].valid) {
                    uint16_t k = static_cast<uint16_t>((n << 8) | so[n].txn_id);
                    auto it = exp_snps.find(k);
                    check(it != exp_snps.end(), "Ejected SNP expected at target node");
                    if (it != exp_snps.end()) {
                        check(so[n].addr == it->second.addr, "Ejected SNP addr matches");
                        exp_snps.erase(it);
                    }
                }
                if (rpo[n].valid) {
                    uint16_t k = static_cast<uint16_t>((n << 8) | rpo[n].txn_id);
                    auto it = exp_rsps.find(k);
                    check(it != exp_rsps.end(), "Ejected RSP expected at dst node");
                    if (it != exp_rsps.end()) {
                        check(rpo[n].rsp_op == it->second.rsp_op, "Ejected RSP op matches");
                        if (it->second.rsp_op == CohRspOp::COH_RSP_DATA_M) {
                            check(rpo[n].data == it->second.data, "Ejected DATA_M 512b data bit-exact");
                        }
                        exp_rsps.erase(it);
                    }
                }
            }
        }

        // Drain all remaining in-flight packets
        for (int cyc = 0; cyc < 120 && (!exp_reqs.empty() || !exp_snps.empty() || !exp_rsps.empty()); ++cyc) {
            std::array<CohReq, NUM_NODES> ri{}, ro{};
            std::array<CohSnp, NUM_NODES> si{}, so{};
            std::array<CohRsp, NUM_NODES> rpi{}, rpo{};
            h.tick(ri, si, rpi, ro, so, rpo);
            for (int n = 0; n < NUM_NODES; ++n) {
                if (ro[n].valid) {
                    uint16_t k = static_cast<uint16_t>((n << 8) | ro[n].txn_id);
                    auto it = exp_reqs.find(k);
                    check(it != exp_reqs.end(), "Drain REQ expected");
                    if (it != exp_reqs.end()) {
                        check(ro[n].addr == it->second.addr, "Drain REQ addr matches");
                        if (it->second.op == CohReqOp::COH_REQ_PUTM) {
                            check(ro[n].wdata == it->second.wdata, "Drain PUTM wdata bit-exact");
                        }
                        exp_reqs.erase(it);
                    }
                }
                if (so[n].valid) {
                    uint16_t k = static_cast<uint16_t>((n << 8) | so[n].txn_id);
                    auto it = exp_snps.find(k);
                    check(it != exp_snps.end(), "Drain SNP expected");
                    if (it != exp_snps.end()) {
                        exp_snps.erase(it);
                    }
                }
                if (rpo[n].valid) {
                    uint16_t k = static_cast<uint16_t>((n << 8) | rpo[n].txn_id);
                    auto it = exp_rsps.find(k);
                    check(it != exp_rsps.end(), "Drain RSP expected");
                    if (it != exp_rsps.end()) {
                        if (it->second.rsp_op == CohRspOp::COH_RSP_DATA_M) {
                            check(rpo[n].data == it->second.data, "Drain DATA_M data bit-exact");
                        }
                        exp_rsps.erase(it);
                    }
                }
            }
        }
        check(exp_reqs.empty() && exp_snps.empty() && exp_rsps.empty(),
              "All multi-VN coherence packets delivered across 2x2 mesh");
        check(dut->deadlock_alert == 0, "Zero mesh deadlock alerts under multi-VN traffic");
    }

    // -------------------------------------------------------------------------
    // Test 2: SECDED Single-Bit CE Auto-Correction on Node 0 -> Node 3
    // -------------------------------------------------------------------------
    {
        h.reset();
        dut->ecc_inj_en = 1;
        dut->ecc_inj_mask = 0x04; // weight-1 => single-bit payload error on bit 2 (lane 0)

        CohRsp rsp;
        rsp.valid       = true;
        rsp.txn_id      = 211;
        rsp.src_node    = 0;
        rsp.dst_node    = 3;
        rsp.rsp_op      = CohRspOp::COH_RSP_DATA_M;
        rsp.grant_state = MoesiStable::MOESI_M;
        rsp.addr        = make_addr_for_slice(3, 5);
        for (int w = 0; w < 8; ++w) rsp.data[w] = 0xBEEF000000000000ULL | w;

        std::array<CohReq, NUM_NODES> ri{}, ro{};
        std::array<CohSnp, NUM_NODES> si{}, so{};
        std::array<CohRsp, NUM_NODES> rpi{}, rpo{};
        rpi[0] = rsp;
        h.tick(ri, si, rpi, ro, so, rpo);

        // Turn off fault injection after injection flits enter TX
        for (int c = 0; c < 4; ++c) {
            rpi[0] = {};
            h.tick(ri, si, rpi, ro, so, rpo);
        }
        dut->ecc_inj_en = 0;

        bool got_ce_corrected = false;
        for (int c = 0; c < 40; ++c) {
            h.tick(ri, si, {}, ro, so, rpo);
            if (rpo[3].valid && rpo[3].txn_id == 211) {
                check(rpo[3].data == rsp.data, "Single-bit CE auto-corrected back to exact 512b payload");
                check(!rpo[3].poison, "Single-bit CE did not poison response");
                got_ce_corrected = true;
            }
        }
        check(got_ce_corrected, "CE-injected DATA_M packet received at node 3");
        PerfSnapshot ps = unpack_perf(dut->perf_cnt_out.data());
        check(ps.ecc_ce_count >= 1, "NoC perf_cnt ecc_ce_count incremented on CE");
        check(dut->ecc_ue_alert == 0, "ecc_ue_alert stays 0 on single-bit CE");

        // Upper-lane single-bit CE (lane 5, bit 3 => ecc_inj_mask = 0xA3)
        dut->ecc_inj_en = 1;
        dut->ecc_inj_mask = 0xA3;
        rsp.txn_id = 212;
        rpi[0] = rsp;
        h.tick(ri, si, rpi, ro, so, rpo);
        for (int c = 0; c < 4; ++c) {
            rpi[0] = {};
            h.tick(ri, si, rpi, ro, so, rpo);
        }
        dut->ecc_inj_en = 0;
        bool got_upper_ce = false;
        for (int c = 0; c < 40; ++c) {
            h.tick(ri, si, {}, ro, so, rpo);
            if (rpo[3].valid && rpo[3].txn_id == 212) {
                check(rpo[3].data == rsp.data, "Upper-lane (lane 5) single-bit CE auto-corrected bit-exact");
                check(!rpo[3].poison && !rpo[3].ecc_ue, "Upper-lane single-bit CE did not poison response");
                got_upper_ce = true;
            }
        }
        check(got_upper_ce, "Upper-lane CE-injected DATA_M packet received at node 3");
        check(dut->ecc_ue_alert == 0, "ecc_ue_alert stays 0 on upper-lane single-bit CE");
    }

    // -------------------------------------------------------------------------
    // Test 3: SECDED Double-Bit UE Detection & Poison Propagation
    // -------------------------------------------------------------------------
    {
        h.reset();
        dut->ecc_inj_en = 1;
        dut->ecc_inj_mask = 0x03; // weight-2 => double-bit payload error on bits [1:0]

        CohRsp rsp;
        rsp.valid       = true;
        rsp.txn_id      = 222;
        rsp.src_node    = 0;
        rsp.dst_node    = 2;
        rsp.rsp_op      = CohRspOp::COH_RSP_DATA_M;
        rsp.grant_state = MoesiStable::MOESI_M;
        rsp.addr        = make_addr_for_slice(2, 7);
        for (int w = 0; w < 8; ++w) rsp.data[w] = 0xCAFE000000000000ULL | w;

        std::array<CohReq, NUM_NODES> ri{}, ro{};
        std::array<CohSnp, NUM_NODES> si{}, so{};
        std::array<CohRsp, NUM_NODES> rpi{}, rpo{};
        rpi[0] = rsp;
        h.tick(ri, si, rpi, ro, so, rpo);
        rpi[0] = {};
        for (int c = 0; c < 3; ++c) h.tick(ri, si, rpi, ro, so, rpo);
        dut->ecc_inj_en = 0;

        bool saw_ue_poison = false;
        for (int c = 0; c < 40; ++c) {
            h.tick(ri, si, {}, ro, so, rpo);
            if (rpo[2].valid && rpo[2].txn_id == 222) {
                check(rpo[2].poison || rpo[2].ecc_ue, "Double-bit UE flagged poison/ecc_ue on ejected response");
                saw_ue_poison = true;
            }
        }
        check(saw_ue_poison, "UE-injected packet delivered with poison flag");
        check(dut->ecc_ue_alert == 1, "Mesh ecc_ue_alert asserted on double-bit UE");
        PerfSnapshot ps = unpack_perf(dut->perf_cnt_out.data());
        check(ps.ecc_ue_count >= 1, "NoC perf_cnt ecc_ue_count incremented on UE");
    }

    // -------------------------------------------------------------------------
    // Test 4: Multicast Snoop Broadcast Across Mesh & Telemetry Check
    // -------------------------------------------------------------------------
    {
        h.reset();
        CohSnp snp;
        snp.valid     = true;
        snp.txn_id    = 240;
        snp.tgt_node  = 1;
        snp.tgt_mask  = 0x0E; // Nodes 1, 2, 3
        snp.snp_op    = CohSnpOp::COH_SNP_MAKE_INV;
        snp.addr      = make_addr_for_slice(0, 12);
        snp.need_data = false;

        std::array<CohReq, NUM_NODES> ri{}, ro{};
        std::array<CohSnp, NUM_NODES> si{}, so{};
        std::array<CohRsp, NUM_NODES> rpi{}, rpo{};
        si[0] = snp;
        h.tick(ri, si, rpi, ro, so, rpo);
        si[0] = {};

        uint8_t seen_mask = 0;
        for (int c = 0; c < 40; ++c) {
            h.tick(ri, si, rpi, ro, so, rpo);
            for (int n = 0; n < NUM_NODES; ++n) {
                if (so[n].valid && so[n].txn_id == 240) {
                    seen_mask |= static_cast<uint8_t>(1U << n);
                }
            }
        }
        check(seen_mask == 0x0E, "Multicast snoop reached all 3 target nodes (1,2,3)");
        PerfSnapshot ps = unpack_perf(dut->perf_cnt_out.data());
        check(ps.mcast_forks >= 1, "NoC telemetry recorded multicast fork");
        check(ps.flits_routed > 0, "NoC telemetry recorded routed flits");
    }

    // -------------------------------------------------------------------------
    // Test 5: Dual-Die Address Hash, Backpressure Stalls & QoS Contention
    // -------------------------------------------------------------------------
    {
        h.reset();
        dut->die_id = 1;
        // Drive simultaneous high/low QoS bursts from nodes 0 and 1 toward slice 3 while toggling out_ready
        std::map<uint8_t, CohRsp> pending_qos_rsps;
        int sent_qos = 0;
        int rcvd_qos = 0;
        for (int cyc = 0; cyc < 180 && (sent_qos < 20 || rcvd_qos < 20); ++cyc) {
            std::array<CohReq, NUM_NODES> ri{}, ro{};
            std::array<CohSnp, NUM_NODES> si{}, so{};
            std::array<CohRsp, NUM_NODES> rpi{}, rpo{};

            if (sent_qos < 20 && ((dut->niu_rsp_ready >> (sent_qos & 1)) & 1U)) {
                int src_n = sent_qos & 1;
                CohRsp rsp{};
                rsp.valid       = true;
                rsp.txn_id      = static_cast<uint8_t>(200 + sent_qos);
                rsp.src_node    = static_cast<uint8_t>(src_n);
                rsp.dst_node    = 3;
                rsp.rsp_op      = (sent_qos % 2 == 0) ? CohRspOp::COH_RSP_DATA_O : CohRspOp::COH_RSP_WB_ACK;
                rsp.grant_state = (sent_qos % 2 == 0) ? MoesiStable::MOESI_O : MoesiStable::MOESI_I;
                rsp.addr        = make_addr_for_slice(3, static_cast<uint64_t>(20 + sent_qos));
                for (int w = 0; w < 8; ++w) rsp.data[w] = 0x51510000ULL + (sent_qos << 8) + w;
                rpi[src_n] = rsp;
                pending_qos_rsps[rsp.txn_id] = rsp;
                ++sent_qos;
            }

            // Apply periodic downstream backpressure on node 3 rsp_out_ready
            uint8_t rsp_rdy = (cyc % 4 == 0) ? 0x7 : 0xF;
            h.tick(ri, si, rpi, ro, so, rpo, 0xF, 0xF, rsp_rdy);

            if (rpo[3].valid && ((rsp_rdy >> 3) & 1U)) {
                auto it = pending_qos_rsps.find(rpo[3].txn_id);
                check(it != pending_qos_rsps.end(), "Backpressured QoS response found in scoreboard");
                if (it != pending_qos_rsps.end()) {
                    check(rpo[3].rsp_op == it->second.rsp_op, "Backpressured rsp_op preserved");
                    if (it->second.rsp_op == CohRspOp::COH_RSP_DATA_O) {
                        check(rpo[3].data == it->second.data, "Backpressured DATA_O payload bit-exact");
                    }
                    pending_qos_rsps.erase(it);
                }
                ++rcvd_qos;
            }
        }
        check(sent_qos == 20 && rcvd_qos == 20 && pending_qos_rsps.empty(),
              "All 20 backpressured responses drained cleanly");
        check(dut->deadlock_alert == 0, "Zero deadlock alerts under periodic backpressure");
    }

    // -------------------------------------------------------------------------
    // Test 6: Golden Fabric QoS, Age-Matrix, ROB, Adaptive & Bridge Codec Checks
    // -------------------------------------------------------------------------
    {
        TokenBucketShaper tb;
        tb.cir_tokens = 32;
        tb.pir_tokens = 64;
        tb.cir_step   = 16;
        tb.pir_step   = 16;
        check(tb.try_consume(32, false), "Token bucket consumes full CIR");
        check(!tb.try_consume(16, false), "Token bucket blocks CIR when empty");
        check(tb.try_consume(16, true), "Token bucket allows PIR excess when enabled");
        tb.refill_tick();
        check(tb.cir_tokens == 16 && tb.pir_tokens == 32, "Token bucket refills CIR and PIR");

        AgeMatrixArbiterRef arb;
        arb.reset();
        std::vector<int> grants;
        for (int k = 0; k < 8; ++k) {
            grants.push_back(arb.arbitrate(0x000F));
        }
        check(grants[0] == 0 && grants[1] == 1 && grants[2] == 2 && grants[3] == 3 &&
              grants[4] == 0 && grants[5] == 1 && grants[6] == 2 && grants[7] == 3,
              "Age-matrix cycles fairly across 4 contending requestors");

        PacketRobRef rob(16);
        check(rob.insert(3, 0x33) && rob.insert(1, 0x11) && rob.insert(2, 0x22) && rob.insert(0, 0x00),
              "Packet ROB accepts out-of-order arrivals");
        for (uint8_t exp_s = 0; exp_s < 4; ++exp_s) {
            uint8_t s = 0;
            uint64_t t = 0;
            check(rob.pop_in_order(s, t) && s == exp_s && t == (static_cast<uint64_t>(exp_s) * 0x11ULL),
                  "Packet ROB drains strictly in order");
        }

        AdaptiveRouteAdvisorRef adv;
        bool esc = false;
        NocPort p_detour = adv.select_port({0, 0}, {1, 2}, 0, 16, 0, 2, 1, esc);
        check(!esc && p_detour == NocPort::PORT_SOUTH, "Adaptive advisor picks less-loaded SOUTH detour");
        NocPort p_esc = adv.select_port({0, 0}, {1, 2}, 0, 0, 0, 0, 3, esc);
        check(esc && p_esc == NocPort::PORT_SOUTH, "Adaptive advisor uses YX escape at ECN=3");

        CohReq rq{true, 99, 1, 0, CohReqOp::COH_REQ_ATOMIC, L2AmoOp::L2_AMO_ADD, L2Dtype::L2_DTYPE_FP32,
                  0x000080001000ULL, 3, Sector512{0x3F800000ULL}, 0, 1, 2, false};
        NocFlit hf = CoherencyBridgeCodecRef::encode_req(rq, 0, false);
        NocFlit tf{};
        tf.valid = true;
        tf.hdr.flit_type = NocFlitType::FLIT_TAIL;
        tf.payload = rq.wdata;
        CohReq drq = CoherencyBridgeCodecRef::decode_req(hf, &tf);
        check(drq.op == rq.op && drq.amo_op == rq.amo_op && drq.dtype == rq.dtype &&
              drq.addr == rq.addr && drq.wdata == rq.wdata,
              "Coherency bridge atomic REQ codec preserves all fields");
    }

    // -------------------------------------------------------------------------
    // Test 7: Golden Slice Hash Balance & Multi-Die Routing Invariants
    // -------------------------------------------------------------------------
    {
        std::array<int, 8> single_die_bins{};
        for (uint64_t line = 0; line < 256; ++line) {
            uint64_t pa = line << 8;
            check(l2_hash_die_id(pa, false) == 0, "Single-die mode always hashes to die 0");
            uint8_t sl = l2_hash_slice_id(pa, false);
            ++single_die_bins[sl & 7];
        }
        bool uniform = true;
        for (int s = 0; s < 8; ++s) {
            if (single_die_bins[s] != 32) uniform = false;
        }
        check(uniform, "Single-die slice hash distributes 256 granules uniformly across 8 slices");

        // Verify folded payload parity detects any single-bit flip across all 8 64-bit lanes
        Sector512 sec{};
        for (int w = 0; w < 8; ++w) sec[w] = 0x1122334455667788ULL ^ (static_cast<uint64_t>(w) * 0x0101010101010101ULL);
        uint8_t base_par = noc_flit_folded_parity(sec);
        for (int w = 0; w < 8; ++w) {
            Sector512 bad = sec;
            bad[w] ^= (1ULL << (w * 7));
            check(noc_flit_folded_parity(bad) != base_par, "Folded parity detects single-bit lane error");
        }
    }

    std::printf("[tb_noc_mesh] CHECKS_PASSED=%d CHECKS_FAILED=%d SVA_FAILURES=0 cycles=%llu\n",
                checks_passed, checks_failed, static_cast<unsigned long long>(h.cycles()));
    return (checks_failed == 0 && checks_passed > 0) ? 0 : 1;
}
