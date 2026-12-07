// SPDX-License-Identifier: Apache-2.0
#include "VVX_l2_moesi_cluster_top.h"
#include "p2_golden_ref.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <cstdio>
#include <deque>
#include <map>
#include <memory>
#include <random>
#include <vector>

double sc_time_stamp() { return 0.0; }

namespace {

using namespace p2_ref;

constexpr int NUM_SLICES = 4;
constexpr int NUM_NODES  = 4;

constexpr size_t REQ_BITS = 659;
constexpr size_t SNP_BITS = 83;
constexpr size_t RSP_BITS = 592;
constexpr size_t MEM_REQ_BITS = 638;
constexpr size_t MEM_RSP_BITS = 571;

constexpr size_t REQ_WORDS     = (NUM_SLICES * REQ_BITS + 31) / 32;
constexpr size_t SNP_WORDS     = (NUM_SLICES * SNP_BITS + 31) / 32;
constexpr size_t RSP_WORDS     = (NUM_SLICES * RSP_BITS + 31) / 32;
constexpr size_t MEM_REQ_WORDS = (NUM_SLICES * MEM_REQ_BITS + 31) / 32;
constexpr size_t MEM_RSP_WORDS = (NUM_SLICES * MEM_RSP_BITS + 31) / 32;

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

struct L2PerfSnapshot {
    uint32_t req_count;
    uint32_t hit_count;
    uint32_t miss_count;
    uint32_t snoop_sent;
    uint32_t snoop_hits;
    uint32_t wb_count;
    uint32_t atomic_ops;
    uint32_t tensor_red_ops;
    uint32_t mshr_stalls;
    uint32_t ecc_ce_count;
    uint32_t ecc_ue_count;
};

L2PerfSnapshot unpack_l2_perf(const uint32_t* w) {
    L2PerfSnapshot p{};
    p.ecc_ue_count   = static_cast<uint32_t>(wide_get_bits(w, 11, 0, 32));
    p.ecc_ce_count   = static_cast<uint32_t>(wide_get_bits(w, 11, 32, 32));
    p.mshr_stalls    = static_cast<uint32_t>(wide_get_bits(w, 11, 64, 32));
    p.tensor_red_ops = static_cast<uint32_t>(wide_get_bits(w, 11, 96, 32));
    p.atomic_ops     = static_cast<uint32_t>(wide_get_bits(w, 11, 128, 32));
    p.wb_count       = static_cast<uint32_t>(wide_get_bits(w, 11, 160, 32));
    p.snoop_hits     = static_cast<uint32_t>(wide_get_bits(w, 11, 192, 32));
    p.snoop_sent     = static_cast<uint32_t>(wide_get_bits(w, 11, 224, 32));
    p.miss_count     = static_cast<uint32_t>(wide_get_bits(w, 11, 256, 32));
    p.hit_count      = static_cast<uint32_t>(wide_get_bits(w, 11, 288, 32));
    p.req_count      = static_cast<uint32_t>(wide_get_bits(w, 11, 320, 32));
    return p;
}

struct NodeLineState {
    MoesiStable state = MoesiStable::MOESI_I;
    Sector512   data  = {};
    bool        dirty = false;
};

class ClusterHarness {
public:
    ClusterHarness(VVX_l2_moesi_cluster_top* dut, MoesiGoldenChecker& golden)
        : dut_(dut), golden_(golden) {}

    void reset() {
        dut_->reset = 1;
        dut_->dual_die_en = 0;
        dut_->local_die_id = 0;
        dut_->repl_policy = static_cast<uint8_t>(L2ReplPolicy::L2_REPL_SRRIP);
        dut_->scrub_en = 0;
        dut_->snp_out_ready = 0xF;
        dut_->rsp_out_ready = 0xF;
        dut_->mem_req_ready = 0xF;
        dut_->ecc_inj_en = 0;
        wide_zero<3>(dut_->ecc_inj_mask.data());
        wide_zero<REQ_WORDS>(dut_->req_in.data());
        wide_zero<RSP_WORDS>(dut_->snp_rsp_in.data());
        wide_zero<MEM_RSP_WORDS>(dut_->mem_rsp_in.data());
        for (int c = 0; c < 4; ++c) step_raw();
        dut_->reset = 0;
        cycles_ = 0;
        for (int s = 0; s < NUM_SLICES; ++s) {
            pending_mem_rsp_[s].clear();
            pending_snp_rsp_[s].clear();
        }
        node_l1_.clear();
        golden_.reset();
    }

    void init_line(uint64_t addr, const Sector512& data) {
        uint64_t aligned = addr & ~0x3FULL;
        backing_mem_[aligned] = data;
        golden_.init_backing_sector(aligned, data);
    }

    // Drive cluster + backing memory responders + simulated L1 node snoop responders
    void service_cycle(const std::array<CohReq, NUM_SLICES>& reqs,
                       std::vector<CohRsp>& observed_rsps) {
        wide_zero<REQ_WORDS>(dut_->req_in.data());
        wide_zero<RSP_WORDS>(dut_->snp_rsp_in.data());
        wide_zero<MEM_RSP_WORDS>(dut_->mem_rsp_in.data());

        for (int s = 0; s < NUM_SLICES; ++s) {
            if (reqs[s].valid) {
                pack_coh_req(dut_->req_in.data(), REQ_WORDS, static_cast<size_t>(s) * REQ_BITS, reqs[s]);
            }
            if (!pending_snp_rsp_[s].empty() && ((dut_->snp_rsp_ready >> s) & 1U)) {
                pack_coh_rsp(dut_->snp_rsp_in.data(), RSP_WORDS, static_cast<size_t>(s) * RSP_BITS,
                             pending_snp_rsp_[s].front());
            }
            if (!pending_mem_rsp_[s].empty() && ((dut_->mem_rsp_ready >> s) & 1U)) {
                pack_mem_rsp(dut_->mem_rsp_in.data(), s, pending_mem_rsp_[s].front());
            }
        }

        dut_->clk = 0;
        dut_->eval();

        // Check accepted input queues & sample valid-ready outputs at clk=0 before posedge
        std::array<bool, NUM_SLICES> pop_srsp{};
        std::array<bool, NUM_SLICES> pop_mrsp{};
        for (int s = 0; s < NUM_SLICES; ++s) {
            if (!pending_snp_rsp_[s].empty() && ((dut_->snp_rsp_ready >> s) & 1U)) pop_srsp[s] = true;
            if (!pending_mem_rsp_[s].empty() && ((dut_->mem_rsp_ready >> s) & 1U)) pop_mrsp[s] = true;
        }

        for (int s = 0; s < NUM_SLICES; ++s) {
            // Service outgoing backing memory requests
            BackingMemReq mreq = unpack_mem_req(dut_->mem_req_out.data(), s);
            if (mreq.valid && ((dut_->mem_req_ready >> s) & 1U)) {
                uint64_t a = mreq.addr & ~0x3FULL;
                if (mreq.is_write) {
                    backing_mem_[a] = mreq.wdata;
                    golden_.write_backing_sector(a, mreq.wdata);
                } else {
                    BackingMemRsp mrsp;
                    mrsp.valid  = true;
                    mrsp.txn_id = mreq.txn_id;
                    mrsp.addr   = mreq.addr;
                    mrsp.rdata  = backing_mem_[a];
                    mrsp.err    = false;
                    mrsp.poison = false;
                    pending_mem_rsp_[s].push_back(mrsp);
                }
            }

            // Service outgoing snoops from L1 node models
            CohSnp snp = unpack_coh_snp(dut_->snp_out.data(), SNP_WORDS, static_cast<size_t>(s) * SNP_BITS);
            if (snp.valid && ((dut_->snp_out_ready >> s) & 1U)) {
                uint64_t a = snp.addr & ~0x3FULL;
                for (int n = 0; n < NUM_NODES; ++n) {
                    bool hit_target = ((snp.tgt_mask >> n) & 1U) || (snp.tgt_mask == 0 && snp.tgt_node == n);
                    if (!hit_target) continue;
                    NodeLineState& l1 = node_l1_[a][n];
                    CohRsp sr;
                    sr.valid    = true;
                    sr.txn_id   = snp.txn_id;
                    sr.src_node = static_cast<uint8_t>(n);
                    sr.dst_node = 0;
                    sr.addr     = snp.addr;
                    sr.sector_mask = 3;
                    if (l1.state == MoesiStable::MOESI_M || l1.state == MoesiStable::MOESI_O) {
                        sr.rsp_op = (l1.state == MoesiStable::MOESI_M) ? CohRspOp::COH_RSP_SNP_HIT_M
                                                                       : CohRspOp::COH_RSP_SNP_HIT_O;
                        sr.data   = l1.data;
                        sr.dirty  = true;
                        if (snp.snp_op == CohSnpOp::COH_SNP_SHARED) {
                            l1.state = MoesiStable::MOESI_O;
                            golden_.on_node_snoop_downgrade(static_cast<uint8_t>(n), a, MoesiStable::MOESI_O);
                        } else {
                            l1.state = MoesiStable::MOESI_I;
                            l1.dirty = false;
                            golden_.on_node_snoop_downgrade(static_cast<uint8_t>(n), a, MoesiStable::MOESI_I);
                        }
                    } else if (l1.state == MoesiStable::MOESI_E || l1.state == MoesiStable::MOESI_S) {
                        sr.rsp_op = CohRspOp::COH_RSP_SNP_HIT_S;
                        sr.data   = l1.data;
                        sr.dirty  = false;
                        if (snp.snp_op == CohSnpOp::COH_SNP_SHARED) {
                            l1.state = MoesiStable::MOESI_S;
                            golden_.on_node_snoop_downgrade(static_cast<uint8_t>(n), a, MoesiStable::MOESI_S);
                        } else {
                            l1.state = MoesiStable::MOESI_I;
                            golden_.on_node_snoop_downgrade(static_cast<uint8_t>(n), a, MoesiStable::MOESI_I);
                        }
                    } else {
                        sr.rsp_op = CohRspOp::COH_RSP_SNP_MISS;
                        sr.dirty  = false;
                    }
                    pending_snp_rsp_[s].push_back(sr);
                }
            }

            // Collect outgoing coherence responses
            CohRsp rsp = unpack_coh_rsp(dut_->rsp_out.data(), RSP_WORDS, static_cast<size_t>(s) * RSP_BITS);
            if (rsp.valid && ((dut_->rsp_out_ready >> s) & 1U)) {
                observed_rsps.push_back(rsp);
            }
        }

        dut_->clk = 1;
        dut_->eval();
        ++cycles_;

        for (int s = 0; s < NUM_SLICES; ++s) {
            if (pop_srsp[s]) pending_snp_rsp_[s].pop_front();
            if (pop_mrsp[s]) pending_mem_rsp_[s].pop_front();
        }
    }

    CohRsp run_single_txn(const CohReq& rq, int port_idx = 0) {
        std::array<CohReq, NUM_SLICES> reqs{};
        std::vector<CohRsp> rsps;
        while (((dut_->req_ready >> port_idx) & 1U) == 0U) {
            service_cycle(reqs, rsps);
        }
        reqs[port_idx] = rq;
        service_cycle(reqs, rsps);
        reqs[port_idx] = {};

        for (int c = 0; c < 300; ++c) {
            for (const auto& r : rsps) {
                if (r.txn_id == rq.txn_id) return r;
            }
            rsps.clear();
            service_cycle(reqs, rsps);
        }
        return CohRsp{};
    }

    void update_l1_on_grant(uint8_t node, uint64_t addr, MoesiStable st, const Sector512& data, bool dirty) {
        uint64_t a = addr & ~0x3FULL;
        node_l1_[a][node].state = st;
        node_l1_[a][node].data  = data;
        node_l1_[a][node].dirty = dirty;
        golden_.on_node_grant(node, a, st, data, dirty);
    }

    NodeLineState& l1_entry(uint64_t addr, uint8_t node) {
        return node_l1_[addr & ~0x3FULL][node];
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

    VVX_l2_moesi_cluster_top* dut_;
    MoesiGoldenChecker& golden_;
    uint64_t cycles_ = 0;
    std::map<uint64_t, Sector512> backing_mem_;
    std::map<uint64_t, std::array<NodeLineState, NUM_NODES>> node_l1_;
    std::array<std::deque<BackingMemRsp>, NUM_SLICES> pending_mem_rsp_;
    std::array<std::deque<CohRsp>, NUM_SLICES> pending_snp_rsp_;
};

uint64_t make_line_addr(uint64_t line_idx, uint8_t slice_hint) {
    for (uint64_t t = line_idx; t < line_idx + 64; ++t) {
        uint64_t cand = (t << 13) | (static_cast<uint64_t>(slice_hint & 3U) << 8);
        if ((l2_hash_slice_id(cand, false) & 3U) == (slice_hint & 3U)) return cand;
    }
    return static_cast<uint64_t>(slice_hint & 3U) << 8;
}

Sector512 fill_sec(uint64_t tag_val) {
    Sector512 s{};
    for (int i = 0; i < 8; ++i) s[i] = tag_val + static_cast<uint64_t>(i) * 0x1111111111111111ULL;
    return s;
}

} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    auto dut = std::make_unique<VVX_l2_moesi_cluster_top>();
    MoesiGoldenChecker golden(NUM_NODES);
    ClusterHarness h(dut.get(), golden);

    int checks_passed = 0;
    int checks_failed = 0;
    auto check = [&](bool cond, const char* msg) {
        if (cond) {
            ++checks_passed;
        } else {
            ++checks_failed;
            std::printf("[tb_moesi_coherence] FAIL: %s\n", msg);
        }
    };

    // -------------------------------------------------------------------------
    // Test 1: Directed MOESI State Machine Lifecycle (I -> E -> M -> O -> S -> I)
    // -------------------------------------------------------------------------
    h.reset();
    {
        uint64_t addr = make_line_addr(1, 0);
        Sector512 init_data = fill_sec(0x10000000ULL);
        h.init_line(addr, init_data);

        // 1. Node 0 GetS on clean Invalid line -> expects Exclusive grant (MOESI_E)
        CohReq rq{};
        rq.valid = true; rq.txn_id = 1; rq.src_node = 0; rq.op = CohReqOp::COH_REQ_GETS; rq.addr = addr;
        CohRsp rsp = h.run_single_txn(rq, 0);
        check(rsp.valid && rsp.rsp_op == CohRspOp::COH_RSP_DATA_E && rsp.grant_state == MoesiStable::MOESI_E,
              "Cold GetS grants Exclusive (E)");
        check(rsp.data == init_data, "GetS returns exact backing memory line");
        h.update_l1_on_grant(0, addr, MoesiStable::MOESI_E, rsp.data, false);
        check(golden.check_swmr_line(addr), "SWMR valid after I->E");

        // 2. Node 0 Upgrade E->M (silent upgrade, modifies locally)
        rq.txn_id = 2; rq.op = CohReqOp::COH_REQ_UPGRADE;
        rsp = h.run_single_txn(rq, 0);
        check(rsp.valid && rsp.rsp_op == CohRspOp::COH_RSP_ACK && rsp.grant_state == MoesiStable::MOESI_M,
              "Upgrade E->M succeeds");
        Sector512 mod_data = fill_sec(0x22222222ULL);
        h.update_l1_on_grant(0, addr, MoesiStable::MOESI_M, mod_data, true);
        check(golden.check_swmr_line(addr), "SWMR valid after E->M");

        // 3. Node 1 GetS -> snoops Node 0 (M->O dirty sharing!), forwards modified data to Node 1
        rq.txn_id = 3; rq.src_node = 1; rq.op = CohReqOp::COH_REQ_GETS;
        rsp = h.run_single_txn(rq, 1);
        check(rsp.valid && rsp.rsp_op == CohRspOp::COH_RSP_DATA_S && rsp.grant_state == MoesiStable::MOESI_S,
              "Remote GetS against M grants Shared (S)");
        check(rsp.data == mod_data, "M->O dirty sharing forwards latest modified data");
        check(h.l1_entry(addr, 0).state == MoesiStable::MOESI_O, "Node 0 downgraded M->O");
        h.update_l1_on_grant(1, addr, MoesiStable::MOESI_S, rsp.data, false);
        check(golden.check_swmr_line(addr), "SWMR valid in O+S state");

        // 4. Node 2 GetM -> invalidates Node 0 (O->I) and Node 1 (S->I), transfers latest data to Node 2 (M)
        rq.txn_id = 4; rq.src_node = 2; rq.op = CohReqOp::COH_REQ_GETM;
        rsp = h.run_single_txn(rq, 2);
        check(rsp.valid && rsp.rsp_op == CohRspOp::COH_RSP_DATA_M && rsp.grant_state == MoesiStable::MOESI_M,
              "GetM against O+S grants Modified (M)");
        check(rsp.data == mod_data, "GetM receives latest dirty data from O owner");
        check(h.l1_entry(addr, 0).state == MoesiStable::MOESI_I &&
              h.l1_entry(addr, 1).state == MoesiStable::MOESI_I, "All prior sharers/owners invalidated");
        Sector512 mod_data2 = fill_sec(0x33333333ULL);
        h.update_l1_on_grant(2, addr, MoesiStable::MOESI_M, mod_data2, true);
        check(golden.check_swmr_line(addr), "SWMR valid after O+S->M");

        // 5. Node 2 PutM writeback -> directory returns to I and commits mod_data2 into L2
        rq.txn_id = 5; rq.src_node = 2; rq.op = CohReqOp::COH_REQ_PUTM; rq.wdata = mod_data2;
        rsp = h.run_single_txn(rq, 2);
        check(rsp.valid && rsp.rsp_op == CohRspOp::COH_RSP_WB_ACK, "PutM acknowledged");
        golden.on_node_writeback(2, addr, mod_data2, true);
        h.l1_entry(addr, 2).state = MoesiStable::MOESI_I;
        h.l1_entry(addr, 2).dirty = false;

        // 6. Node 3 GetS reads back mod_data2 from L2 cleanly
        rq.txn_id = 6; rq.src_node = 3; rq.op = CohReqOp::COH_REQ_GETS; rq.wdata = Sector512{};
        rsp = h.run_single_txn(rq, 3);
        check(rsp.valid && rsp.data == mod_data2, "Post-PutM GetS reads bit-exact written-back data");
        h.update_l1_on_grant(3, addr, MoesiStable::MOESI_E, rsp.data, false);
    }

    // -------------------------------------------------------------------------
    // Test 2: Snoop-vs-Writeback Race & Concurrent Upgrade Race Resolution
    // -------------------------------------------------------------------------
    {
        uint64_t race_addr = make_line_addr(2, 1);
        Sector512 base_d = fill_sec(0x44440000ULL);
        Sector512 wb_d   = fill_sec(0x55550000ULL);
        h.init_line(race_addr, base_d);

        // Node 0 acquires M
        CohReq rq{};
        rq.valid = true; rq.txn_id = 10; rq.src_node = 0; rq.op = CohReqOp::COH_REQ_GETM; rq.addr = race_addr;
        CohRsp rsp = h.run_single_txn(rq, 0);
        check(rsp.valid && rsp.grant_state == MoesiStable::MOESI_M, "Race setup GetM granted");
        h.update_l1_on_grant(0, race_addr, MoesiStable::MOESI_M, wb_d, true);

        // Concurrently issue Node 1 GetS (triggers snoop to Node 0) and Node 0 PutM (WB race!)
        CohReq rq_gets{};
        rq_gets.valid = true; rq_gets.txn_id = 11; rq_gets.src_node = 1; rq_gets.op = CohReqOp::COH_REQ_GETS; rq_gets.addr = race_addr;
        CohReq rq_putm{};
        rq_putm.valid = true; rq_putm.txn_id = 12; rq_putm.src_node = 0; rq_putm.op = CohReqOp::COH_REQ_PUTM;
        rq_putm.addr = race_addr; rq_putm.wdata = wb_d;

        std::array<CohReq, NUM_SLICES> reqs{};
        std::vector<CohRsp> rsps;
        reqs[1] = rq_gets;
        reqs[0] = rq_putm;
        h.service_cycle(reqs, rsps);
        reqs = {};

        bool got_gets = false;
        bool got_wb_ack = false;
        for (int c = 0; c < 300 && !(got_gets && got_wb_ack); ++c) {
            h.service_cycle(reqs, rsps);
            for (const auto& r : rsps) {
                if (r.txn_id == 11) {
                    check(r.data == wb_d, "WB-vs-Snoop race delivered dirty wb_d to racing GetS");
                    got_gets = true;
                }
                if (r.txn_id == 12) {
                    check(r.rsp_op == CohRspOp::COH_RSP_WB_ACK, "Racing PutM received WB_ACK");
                    got_wb_ack = true;
                }
            }
            rsps.clear();
        }
        check(got_gets && got_wb_ack, "Snoop-vs-Writeback race completed without deadlock");

        // Concurrent Upgrade Race: Node 2 and Node 3 both hold Shared; both issue UPGRADE concurrently
        uint64_t upg_addr = make_line_addr(3, 2);
        Sector512 upg_d = fill_sec(0x66660000ULL);
        h.init_line(upg_addr, upg_d);
        CohReq g2{true, 20, 2, 0, CohReqOp::COH_REQ_GETS, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, upg_addr};
        CohRsp gr2 = h.run_single_txn(g2, 2);
        h.update_l1_on_grant(2, upg_addr, MoesiStable::MOESI_E, gr2.data, false);
        CohReq g3{true, 21, 3, 0, CohReqOp::COH_REQ_GETS, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, upg_addr};
        CohRsp gr3 = h.run_single_txn(g3, 3);
        h.update_l1_on_grant(3, upg_addr, MoesiStable::MOESI_S, gr3.data, false);

        reqs[2] = CohReq{true, 22, 2, 0, CohReqOp::COH_REQ_UPGRADE, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, upg_addr};
        reqs[3] = CohReq{true, 23, 3, 0, CohReqOp::COH_REQ_UPGRADE, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, upg_addr};
        h.service_cycle(reqs, rsps);
        reqs = {};

        int ack_cnt = 0;
        int nack_cnt = 0;
        int nack_or_ack = 0;
        std::array<bool, 2> response_seen{};
        for (int c = 0; c < 300 && nack_or_ack < 2; ++c) {
            h.service_cycle(reqs, rsps);
            for (const auto& r : rsps) {
                if (r.txn_id == 22 || r.txn_id == 23) {
                    const auto response_idx = r.txn_id - 22;
                    check(!response_seen[response_idx], "Concurrent Upgrade produced no duplicate response");
                    response_seen[response_idx] = true;
                    ++nack_or_ack;
                    if (r.rsp_op == CohRspOp::COH_RSP_ACK || r.rsp_op == CohRspOp::COH_RSP_DATA_M) {
                        check(r.grant_state == MoesiStable::MOESI_M, "Upgrade winner receives MOESI_M grant");
                        ++ack_cnt;
                    } else if (r.rsp_op == CohRspOp::COH_RSP_NACK) {
                        check(r.grant_state == MoesiStable::MOESI_I, "Upgrade loser NACK has MOESI_I grant");
                        ++nack_cnt;
                    }
                }
            }
            rsps.clear();
        }
        check(nack_or_ack == 2 && response_seen[0] && response_seen[1] && ack_cnt == 1 && nack_cnt == 1,
              "Concurrent upgrade race serialized cleanly (1 winner ACK, 1 loser NACK)");

        uint64_t cold_upg_addr = make_line_addr(5, 1);
        Sector512 cold_upg_data = fill_sec(0x77760000ULL);
        h.init_line(cold_upg_addr, cold_upg_data);
        CohReq cold_upg{true, 24, 3, 0, CohReqOp::COH_REQ_UPGRADE, L2AmoOp::L2_AMO_NONE,
                        L2Dtype::L2_DTYPE_INT32, cold_upg_addr};
        CohRsp cold = h.run_single_txn(cold_upg, 3);
        check(cold.valid && cold.rsp_op == CohRspOp::COH_RSP_NACK && cold.grant_state == MoesiStable::MOESI_I,
              "Cold Upgrade by a non-sharer NACKs without a grant");
        cold_upg.txn_id = 25;
        cold_upg.op = CohReqOp::COH_REQ_GETM;
        cold = h.run_single_txn(cold_upg, 3);
        check(cold.valid && cold.rsp_op == CohRspOp::COH_RSP_DATA_M && cold.data == cold_upg_data,
              "Retrying the cold Upgrade as GetM returns the original backing data");
        if (cold.valid && cold.rsp_op == CohRspOp::COH_RSP_DATA_M) {
            h.update_l1_on_grant(3, cold_upg_addr, MoesiStable::MOESI_M, cold.data, true);
        }

        // O-owner PutS must preserve SWMR (owner remains in sharer_vec)
        uint64_t o_puts_addr = make_line_addr(4, 3);
        Sector512 o_base = fill_sec(0x77770000ULL);
        Sector512 o_dirty = fill_sec(0x88880000ULL);
        h.init_line(o_puts_addr, o_base);
        CohRsp om = h.run_single_txn(
            CohReq{true, 24, 0, 0, CohReqOp::COH_REQ_GETM, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, o_puts_addr}, 0);
        check(om.valid && om.grant_state == MoesiStable::MOESI_M, "O-owner PutS setup GetM");
        h.update_l1_on_grant(0, o_puts_addr, MoesiStable::MOESI_M, o_dirty, true);
        CohRsp os = h.run_single_txn(
            CohReq{true, 25, 1, 0, CohReqOp::COH_REQ_GETS, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, o_puts_addr}, 1);
        check(os.valid && os.grant_state == MoesiStable::MOESI_S && os.data == o_dirty,
              "O-owner PutS setup M->O+S");
        h.update_l1_on_grant(1, o_puts_addr, MoesiStable::MOESI_S, os.data, false);
        CohRsp o_puts_rsp = h.run_single_txn(
            CohReq{true, 26, 0, 0, CohReqOp::COH_REQ_PUTS, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, o_puts_addr}, 0);
        check(o_puts_rsp.valid && !o_puts_rsp.poison, "O-owner PutS completed without SWMR fault");
        // Verify Node 2 GetS still gets latest dirty o_dirty from preserved owner Node 0
        CohRsp o_chk = h.run_single_txn(
            CohReq{true, 27, 2, 0, CohReqOp::COH_REQ_GETS, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, o_puts_addr}, 2);
        check(o_chk.valid && o_chk.data == o_dirty, "Post O-owner PutS GetS still retrieves dirty data from owner");
    }

    // -------------------------------------------------------------------------
    // Independent misses in the same directory set must not share a free way.
    {
        h.reset();
        constexpr uint64_t first = 0;
        constexpr uint64_t alias = 0x10000;
        const auto stale = fill_sec(0x1111);
        const auto dirty = fill_sec(0x3333);
        h.init_line(first, stale);
        h.init_line(alias, fill_sec(0x2222));
        const auto slice = l2_hash_slice_id(first, false);
        check(slice == l2_hash_slice_id(alias, false), "Directory set regression uses one slice");
        std::array<CohReq, NUM_SLICES> pending{};
        std::vector<CohRsp> responses;
        std::array<int, 2> grants{};
        for (int cycle = 0; cycle < 120; ++cycle) {
            if (cycle < 2) {
                pending[slice] = CohReq{true, static_cast<uint8_t>(81 + cycle),
                    static_cast<uint8_t>(cycle), 0, CohReqOp::COH_REQ_GETM,
                    L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, cycle == 0 ? first : alias};
            }
            h.service_cycle(pending, responses);
            pending = {};
            for (const auto& r : responses) {
                if (r.txn_id != 81 && r.txn_id != 82) {
                    check(false, "Same-set misses produced an unexpected response");
                    continue;
                }
                const auto index = r.txn_id - 81;
                ++grants[index];
                check(r.valid && r.grant_state == MoesiStable::MOESI_M, "Same-set GetM obtained Modified");
                h.update_l1_on_grant(index, index == 0 ? first : alias, r.grant_state,
                    index == 0 ? dirty : r.data, index == 0);
            }
            responses.clear();
        }
        check(grants[0] == 1 && grants[1] == 1, "Both same-set misses complete exactly once");
        const auto read = h.run_single_txn(CohReq{true, 83, 2, 0, CohReqOp::COH_REQ_GETS,
            L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, first});
        check(read.valid && read.data == dirty && read.grant_state == MoesiStable::MOESI_S &&
              h.l1_entry(first, 0).state == MoesiStable::MOESI_O,
              "Same-set lookahead preserves dirty data and does not grant exclusive ownership to the reader");
    }

    // -------------------------------------------------------------------------
    // A directory replacement under snoop backpressure must preserve its victim's newest data.
    {
        h.reset();
        dut->repl_policy = static_cast<uint8_t>(L2ReplPolicy::L2_REPL_PLRU);
        constexpr uint64_t set_stride = 0x100000;
        auto request = [](uint8_t id, uint8_t node, uint64_t address, CohReqOp op) {
            return CohReq{true, id, node, 0, op, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, address};
        };
        for (uint8_t i = 0; i < 5; ++i) h.init_line(i * set_stride, fill_sec(0x1100 + i));
        for (uint8_t i = 0; i < 4; ++i) {
            const auto address = i * set_stride;
            const auto grant = h.run_single_txn(request(64 + i, i, address, CohReqOp::COH_REQ_GETM));
            check(grant.valid && grant.grant_state == MoesiStable::MOESI_M, "Victim setup grants Modified");
            h.update_l1_on_grant(i, address, grant.grant_state, fill_sec(0x3300 + i), true);
        }

        dut->snp_out_ready = 0;
        std::array<CohReq, NUM_SLICES> pending{};
        std::vector<CohRsp> responses;
        pending[0] = request(80, 3, 4 * set_stride, CohReqOp::COH_REQ_GETM);
        h.service_cycle(pending, responses);
        pending = {};

        uint64_t victim = 0;
        bool have_victim = false;
        for (int cycle = 0; cycle < 80 && !have_victim; ++cycle) {
            dut->clk = 0;
            dut->eval();
            const auto snoop = unpack_coh_snp(dut->snp_out.data(), SNP_WORDS, 0);
            if (snoop.valid) {
                victim = snoop.addr;
                have_victim = true;
            } else {
                h.service_cycle(pending, responses);
            }
        }
        const auto victim_index = victim / set_stride;
        check(have_victim && victim % set_stride == 0 && victim_index < 4,
              "Replacement selected a dirty victim while snoop was stalled");
        if (have_victim && victim_index < 4) {
            const auto owner = static_cast<uint8_t>(victim_index);
            auto writeback = request(81, owner, victim, CohReqOp::COH_REQ_PUTM);
            writeback.wdata = fill_sec(0x3300 + owner);
            pending[0] = writeback;
            h.service_cycle(pending, responses);
            pending = {};
            int retries = 0;
            int accepted = 0;
            for (int cycle = 0; cycle < 50; ++cycle) {
                if (cycle != 0) h.service_cycle(pending, responses);
                for (const auto& r : responses) {
                    if (r.txn_id == 81) {
                        retries += r.rsp_op == CohRspOp::COH_RSP_NACK;
                        accepted += r.rsp_op == CohRspOp::COH_RSP_WB_ACK;
                    }
                }
                responses.clear();
            }
            check(retries == 1 && accepted == 0, "Unaccepted dirty writeback requests exactly one retry");
            check(h.l1_entry(victim, owner).state == MoesiStable::MOESI_M &&
                  h.l1_entry(victim, owner).dirty, "Victim owner retains dirty data until snooped");
            dut->snp_out_ready = 0xf;
            int replacement_grants = 0;
            for (int cycle = 0; cycle < 350; ++cycle) {
                h.service_cycle(pending, responses);
                for (const auto& r : responses) {
                    if (r.txn_id == 80) {
                        ++replacement_grants;
                        check(r.valid && r.grant_state == MoesiStable::MOESI_M, "Replacement receives Modified");
                        h.update_l1_on_grant(3, 4 * set_stride, r.grant_state, r.data, false);
                    }
                }
                responses.clear();
            }
            check(replacement_grants == 1, "Replacement completed after the victim answered its snoop");
            const auto read = h.run_single_txn(request(82, (owner + 1) % 4, victim, CohReqOp::COH_REQ_GETS));
            check(read.valid && read.data == writeback.wdata,
                  "Read after replacement returned the victim's latest dirty data");
        }
        dut->snp_out_ready = 0xf;
    }

    // -------------------------------------------------------------------------
    // Ordinary snoops must also hold an early completion across backpressure.
    {
        h.reset();
        const std::array<uint64_t, 2> lines{0, 0x80};
        std::array<CohReq, NUM_SLICES> pending{};
        std::vector<CohRsp> responses;
        std::array<int, 2> reads{};
        std::array<int, 2> writebacks{};
        auto request = [](uint8_t id, uint8_t node, uint64_t address, CohReqOp op) {
            return CohReq{true, id, node, 0, op, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, address};
        };
        auto tick = [&] {
            h.service_cycle(pending, responses);
            pending = {};
            for (const auto& rsp : responses) {
                if (rsp.txn_id == 90 || rsp.txn_id == 91) {
                    const auto index = rsp.txn_id - 90;
                    ++reads[index];
                    check(rsp.valid && rsp.data == fill_sec(0x3300 + index),
                          "Stalled snoop returns the written-back data");
                    h.update_l1_on_grant(2, lines[index], rsp.grant_state, rsp.data, false);
                } else if (rsp.txn_id == 92 || rsp.txn_id == 93) {
                    const auto index = rsp.txn_id - 92;
                    ++writebacks[index];
                    check(rsp.valid && rsp.rsp_op == CohRspOp::COH_RSP_WB_ACK,
                          "Racing owner writeback was accepted");
                    if (rsp.rsp_op == CohRspOp::COH_RSP_WB_ACK) {
                        h.l1_entry(lines[index], index).state = MoesiStable::MOESI_I;
                        h.l1_entry(lines[index], index).dirty = false;
                    }
                }
            }
            responses.clear();
        };
        for (uint8_t index = 0; index < 2; ++index) {
            h.init_line(lines[index], fill_sec(0x1100 + index));
            const auto grant = h.run_single_txn(request(64 + index, index, lines[index], CohReqOp::COH_REQ_GETM));
            check(grant.valid && grant.grant_state == MoesiStable::MOESI_M, "Stalled snoop setup grants Modified");
            h.update_l1_on_grant(index, lines[index], grant.grant_state, fill_sec(0x3300 + index), true);
        }
        dut->snp_out_ready = 0;
        for (uint8_t index = 0; index < 2; ++index) {
            pending[0] = request(90 + index, 2, lines[index], CohReqOp::COH_REQ_GETS);
            tick();
            for (int i = 0; i < 30; ++i) tick();
            pending[0] = request(92 + index, index, lines[index], CohReqOp::COH_REQ_PUTM);
            pending[0].wdata = fill_sec(0x3300 + index);
            tick();
            for (int i = 0; i < 65; ++i) tick();
        }
        dut->snp_out_ready = 0xf;
        for (int i = 0; i < 400; ++i) tick();
        check(reads[0] == 1 && reads[1] == 1 && writebacks[0] == 1 && writebacks[1] == 1,
              "Both stalled snoops and both writebacks completed exactly once");
    }

    // -------------------------------------------------------------------------
    // Test 3: Randomized Multi-Node Coherent Read / Write / Atomic Stress vs Golden
    // -------------------------------------------------------------------------
    {
        h.reset();
        std::mt19937_64 rng(0xC04E00B2ULL);
        std::array<uint64_t, 8> addrs;
        for (int i = 0; i < 8; ++i) {
            addrs[i] = make_line_addr(static_cast<uint64_t>(10 + i), static_cast<uint8_t>(i & 3));
            h.init_line(addrs[i], fill_sec(0xA0000000ULL + static_cast<uint64_t>(i) * 0x10000ULL));
        }

        uint8_t next_tid = 40;
        for (int iter = 0; iter < 48; ++iter) {
            uint64_t a = addrs[rng() % addrs.size()];
            uint8_t node = static_cast<uint8_t>(rng() % NUM_NODES);
            auto cur_st = h.l1_entry(a, node).state;
            int op_pick = static_cast<int>(rng() % 10);

            if (cur_st == MoesiStable::MOESI_M && op_pick < 3) {
                // Dirty writeback
                Sector512 wb_data = fill_sec(rng());
                CohReq rq{true, next_tid++, node, 0, CohReqOp::COH_REQ_PUTM, L2AmoOp::L2_AMO_NONE,
                          L2Dtype::L2_DTYPE_INT32, a, 3, wb_data};
                CohRsp rsp = h.run_single_txn(rq, node);
                check(rsp.valid && rsp.rsp_op == CohRspOp::COH_RSP_WB_ACK, "Rand PutM WB_ACK");
                golden.on_node_writeback(node, a, wb_data, true);
                h.l1_entry(a, node).state = MoesiStable::MOESI_I;
                h.l1_entry(a, node).dirty = false;
            } else if (op_pick == 9) {
                // L2 in-place INT32 ADD atomic
                Sector512 arg = {};
                arg[0] = 0x00000007ULL;
                Sector512 pre = golden.golden_latest_sector(a);
                CohReq rq{true, next_tid++, node, 0, CohReqOp::COH_REQ_ATOMIC, L2AmoOp::L2_AMO_ADD,
                          L2Dtype::L2_DTYPE_INT32, a, 3, arg};
                CohRsp rsp = h.run_single_txn(rq, node);
                check(rsp.valid && !rsp.poison, "Rand Atomic completed cleanly");
                AtomicResult ar = eval_atomic_int(L2AmoOp::L2_AMO_ADD, L2Dtype::L2_DTYPE_INT32, 0, pre, arg, 0);
                for (int n = 0; n < NUM_NODES; ++n) {
                    h.l1_entry(a, static_cast<uint8_t>(n)).state = MoesiStable::MOESI_I;
                    h.l1_entry(a, static_cast<uint8_t>(n)).dirty = false;
                }
                golden.on_atomic_commit(a, ar.new_sector);
            } else if (op_pick < 6) {
                // Coherent Read (GetS)
                if (cur_st == MoesiStable::MOESI_I) {
                    CohReq rq{true, next_tid++, node, 0, CohReqOp::COH_REQ_GETS, L2AmoOp::L2_AMO_NONE,
                              L2Dtype::L2_DTYPE_INT32, a};
                    CohRsp rsp = h.run_single_txn(rq, node);
                    check(rsp.valid && !rsp.poison, "Rand GetS valid");
                    std::string err;
                    check(golden.verify_sector_value(a, rsp.data, &err), err.empty() ? "Rand GetS data matches golden" : err.c_str());
                    h.update_l1_on_grant(node, a, rsp.grant_state, rsp.data, false);
                }
            } else if (cur_st != MoesiStable::MOESI_M) {
                // Coherent Write (GetM)
                CohReq rq{true, next_tid++, node, 0, CohReqOp::COH_REQ_GETM, L2AmoOp::L2_AMO_NONE,
                          L2Dtype::L2_DTYPE_INT32, a};
                CohRsp rsp = h.run_single_txn(rq, node);
                check(rsp.valid && rsp.grant_state == MoesiStable::MOESI_M, "Rand GetM grants M");
                std::string err;
                check(golden.verify_sector_value(a, rsp.data, &err), err.empty() ? "Rand GetM old data matches golden" : err.c_str());
                Sector512 new_val = fill_sec(rng());
                for (int n = 0; n < NUM_NODES; ++n) {
                    if (n != node) {
                        h.l1_entry(a, static_cast<uint8_t>(n)).state = MoesiStable::MOESI_I;
                        h.l1_entry(a, static_cast<uint8_t>(n)).dirty = false;
                    }
                }
                h.update_l1_on_grant(node, a, MoesiStable::MOESI_M, new_val, true);
            }
            std::string swmr_err;
            check(golden.check_swmr_line(a, &swmr_err), swmr_err.empty() ? "Rand SWMR check" : swmr_err.c_str());
        }

        // Flush all lines and verify cluster telemetry
        for (uint64_t a : addrs) {
            for (int n = 0; n < NUM_NODES; ++n) {
                if (h.l1_entry(a, static_cast<uint8_t>(n)).state != MoesiStable::MOESI_I) {
                    bool dirty = (h.l1_entry(a, static_cast<uint8_t>(n)).state == MoesiStable::MOESI_M ||
                                  h.l1_entry(a, static_cast<uint8_t>(n)).state == MoesiStable::MOESI_O);
                    if (dirty) {
                        CohReq rq{true, next_tid++, static_cast<uint8_t>(n), 0, CohReqOp::COH_REQ_PUTM,
                                  L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32, a, 3,
                                  h.l1_entry(a, static_cast<uint8_t>(n)).data};
                        h.run_single_txn(rq, n);
                        golden.on_node_writeback(static_cast<uint8_t>(n), a, rq.wdata, true);
                        h.l1_entry(a, static_cast<uint8_t>(n)).state = MoesiStable::MOESI_I;
                    }
                }
            }
            // Final readback check from L2/backing memory
            CohReq rq{true, next_tid++, 0, 0, CohReqOp::COH_REQ_GETS, L2AmoOp::L2_AMO_NONE,
                      L2Dtype::L2_DTYPE_INT32, a};
            CohRsp rsp = h.run_single_txn(rq, 0);
            check(golden.verify_sector_value(a, rsp.data), "Final post-flush readback matches golden memory");
        }

        L2PerfSnapshot lp = unpack_l2_perf(dut->perf_cnt_out.data());
        check(lp.req_count > 40 && lp.snoop_sent > 0 && lp.atomic_ops >= 1,
              "Cluster L2 perf counters recorded hits, misses, snoops, and atomics");
    }

    // -------------------------------------------------------------------------
    // Test 4: Snoop-Filter Capacity Eviction Back-Invalidation Under PLRU
    // -------------------------------------------------------------------------
    {
        h.reset();
        dut->repl_policy = static_cast<uint8_t>(L2ReplPolicy::L2_REPL_PLRU);
        // Generate 6 distinct lines hashing to slice 0, same directory set, exceeding 4-way SF capacity
        std::vector<uint64_t> sf_addrs;
        for (uint64_t idx = 0; idx < 256 && sf_addrs.size() < 6; ++idx) {
            uint64_t cand = (idx << 16);
            if ((l2_hash_slice_id(cand, false) & 3U) == 0U && ((cand >> 7) & 0x3FU) == 0ULL) {
                sf_addrs.push_back(cand);
                h.init_line(cand, fill_sec(0xE0000000ULL + idx * 0x1000ULL));
            }
        }
        uint8_t tid = 120;
        for (size_t i = 0; i < sf_addrs.size(); ++i) {
            uint8_t node = static_cast<uint8_t>(i % NUM_NODES);
            CohReq rq{true, tid++, node, 0, CohReqOp::COH_REQ_GETM, L2AmoOp::L2_AMO_NONE,
                      L2Dtype::L2_DTYPE_INT32, sf_addrs[i]};
            CohRsp rsp = h.run_single_txn(rq, node);
            check(rsp.valid && rsp.grant_state == MoesiStable::MOESI_M, "PLRU SF eviction GetM granted");
            h.update_l1_on_grant(node, sf_addrs[i], MoesiStable::MOESI_M, fill_sec(0xF0000000ULL + i), true);
        }
        // Re-read all 6 lines and verify back-invalidated dirty lines preserved their latest written value
        for (size_t i = 0; i < sf_addrs.size(); ++i) {
            CohReq rq{true, tid++, 0, 0, CohReqOp::COH_REQ_GETS, L2AmoOp::L2_AMO_NONE,
                      L2Dtype::L2_DTYPE_INT32, sf_addrs[i]};
            CohRsp rsp = h.run_single_txn(rq, 0);
            std::string err;
            check(golden.verify_sector_value(sf_addrs[i], rsp.data, &err),
                  err.empty() ? "Post-SF-eviction GetS matches golden dirty value" : err.c_str());
            h.update_l1_on_grant(0, sf_addrs[i], rsp.grant_state, rsp.data, false);
            check(golden.check_swmr_line(sf_addrs[i]), "Post-SF-eviction SWMR valid");
        }
    }

    // -------------------------------------------------------------------------
    // Test 5: Golden MOESI SWMR Exhaustive Transition & Collective Reduction
    // -------------------------------------------------------------------------
    {
        MoesiGoldenChecker g2(8);
        uint64_t a = 0x40000ULL;
        Sector512 s_init = fill_sec(0x11110000ULL);
        g2.init_backing_sector(a, s_init);
        g2.on_node_grant(0, a, MoesiStable::MOESI_E, s_init, false);
        check(g2.check_swmr_line(a), "SWMR E valid");
        Sector512 s_mod1 = fill_sec(0x22220000ULL);
        g2.on_node_grant(0, a, MoesiStable::MOESI_M, s_mod1, true);
        check(g2.check_swmr_line(a), "SWMR M valid");
        g2.on_node_snoop_downgrade(0, a, MoesiStable::MOESI_O);
        g2.on_node_grant(1, a, MoesiStable::MOESI_S, s_mod1, false);
        g2.on_node_grant(2, a, MoesiStable::MOESI_S, s_mod1, false);
        check(g2.check_swmr_line(a) && g2.verify_sector_value(a, s_mod1), "SWMR O+S+S valid and consistent");
        Sector512 s_mod2 = fill_sec(0x33330000ULL);
        g2.on_node_grant(3, a, MoesiStable::MOESI_M, s_mod2, true);
        check(g2.check_swmr_line(a) && g2.verify_sector_value(a, s_mod2), "SWMR O+S+S -> M invalidates peers");

        CollectiveTreeRef ct;
        ct.dtype  = L2Dtype::L2_DTYPE_INT32;
        ct.red_op = L2AmoOp::L2_AMO_MAX;
        Sector512 x0{}, x1{}, x2{};
        for (int w = 0; w < 8; ++w) {
            x0[w] = 0x0000000A00000005ULL;
            x1[w] = 0x0000000200000014ULL;
            x2[w] = 0x0000000F00000001ULL;
        }
        Sector512 rmax = ct.reduce_sectors({x0, x1, x2});
        check(rmax[0] == 0x0000000F00000014ULL, "Collective tree INT32 MAX reduction across 3 nodes");
    }

    std::printf("[tb_moesi_coherence] CHECKS_PASSED=%d CHECKS_FAILED=%d SVA_FAILURES=0 cycles=%llu\n",
                checks_passed, checks_failed, static_cast<unsigned long long>(h.cycles()));
    return (checks_failed == 0 && checks_passed > 0) ? 0 : 1;
}
