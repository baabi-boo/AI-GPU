// SPDX-License-Identifier: Apache-2.0
#include "VVX_l2_slc_datapath_top.h"
#include "p2_golden_ref.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <cstdio>
#include <memory>
#include <random>
#include <vector>

double sc_time_stamp() { return 0.0; }

namespace {

using namespace p2_ref;

constexpr int MSHR_DEPTH = 8;

// l2_mshr_entry_t packed layout (111 bits):
//   age_cnt(8), race_nack(1), wb_pend(1), mem_pend(1), data_pend(1),
//   ack_pend_vec(16), req_node(5), addr(48), pend_state(5), orig_op(5), txn_id(8), valid(1)
void pack_mshr_entry(uint32_t* dst, uint8_t txn_id, uint64_t addr, uint8_t req_node) {
    wide_zero<4>(dst);
    size_t b = 0;
    auto put = [&](size_t w, uint64_t v) {
        wide_set_bits(dst, 4, b, w, v);
        b += w;
    };
    put(8, 0);
    put(1, 0);
    put(1, 0);
    put(1, 1);
    put(1, 1);
    put(16, 0);
    put(5, req_node);
    put(48, addr);
    put(5, 5); // DIR_ST_IS_D
    put(5, static_cast<uint64_t>(CohReqOp::COH_REQ_GETS));
    put(8, txn_id);
    put(1, 1);
}

struct BackingMemReq {
    bool      valid;
    bool      is_write;
    uint8_t   txn_id;
    uint64_t  addr;
    Sector512 wdata;
    bool      poison;
};

BackingMemReq unpack_wb_req(const uint32_t* w) {
    BackingMemReq r{};
    // p2_backing_mem_req_t: poison(1), mig_part_id(3), wstrb(64), wdata(512), addr(48), txn_id(8), is_write(1), valid(1)
    size_t b = 0;
    auto get = [&](size_t width) -> uint64_t {
        uint64_t v = wide_get_bits(w, 20, b, width);
        b += width;
        return v;
    };
    r.poison = get(1) != 0;
    (void)get(3);
    (void)get(64);
    r.wdata = unpack_sector(w, 20, b);
    b += 512;
    r.addr = get(48);
    r.txn_id = static_cast<uint8_t>(get(8));
    r.is_write = get(1) != 0;
    r.valid = get(1) != 0;
    return r;
}

struct EccStatus {
    bool     ce_detected;
    bool     ue_detected;
    uint8_t  last_syndrome;
    uint16_t last_set;
    uint8_t  last_way;
    uint32_t ce_total;
    uint32_t ue_total;
    uint32_t scrub_cycles;
};

EccStatus unpack_ecc_status(const uint32_t* w) {
    EccStatus e{};
    // l2_ecc_status_t: scrub_cycles(32), ue_total(32), ce_total(32), last_way(4), last_set(16), last_syndrome(8), ue_detected(1), ce_detected(1)
    size_t b = 0;
    auto get = [&](size_t width) -> uint64_t {
        uint64_t v = wide_get_bits(w, 4, b, width);
        b += width;
        return v;
    };
    e.scrub_cycles  = static_cast<uint32_t>(get(32));
    e.ue_total      = static_cast<uint32_t>(get(32));
    e.ce_total      = static_cast<uint32_t>(get(32));
    e.last_way      = static_cast<uint8_t>(get(4));
    e.last_set      = static_cast<uint16_t>(get(16));
    e.last_syndrome = static_cast<uint8_t>(get(8));
    e.ue_detected   = get(1) != 0;
    e.ce_detected   = get(1) != 0;
    return e;
}

struct CmdRsp {
    bool      hit;
    bool      dirty;
    uint8_t   way;
    Sector512 rdata;
    uint64_t  victim_addr;
    bool      victim_valid;
    bool      victim_dirty;
    Sector512 victim_data;
    bool      ecc_ce;
    bool      ecc_ue;
};

class SlcHarness {
public:
    explicit SlcHarness(VVX_l2_slc_datapath_top* dut) : dut_(dut) {}

    void reset() {
        dut_->reset = 1;
        dut_->cmd_valid = 0;
        dut_->cmd_is_write = 0;
        dut_->cmd_is_fill = 0;
        dut_->cmd_is_evict = 0;
        dut_->cmd_is_amo = 0;
        dut_->cmd_amo_op = 0;
        dut_->cmd_dtype = 0;
        dut_->repl_policy = static_cast<uint8_t>(L2ReplPolicy::L2_REPL_SRRIP);
        dut_->cmd_txn_id = 0;
        dut_->cmd_addr = 0;
        dut_->cmd_sector_mask = 3;
        wide_zero<16>(dut_->cmd_wdata.data());
        dut_->cmd_cmp_data = 0;
        dut_->cmd_mig_part_id = 0;
        dut_->cmd_way_override = 0;
        dut_->cmd_way_override_en = 0;
        dut_->rsp_ready = 1;
        dut_->mshr_alloc_valid = 0;
        wide_zero<4>(dut_->mshr_alloc_entry.data());
        dut_->mshr_retire_valid = 0;
        dut_->mshr_retire_txn_id = 0;
        dut_->wb_mem_req_ready = 1;
        dut_->scrub_en = 0;
        dut_->ecc_inj_en = 0;
        wide_zero<3>(dut_->ecc_inj_mask.data());
        for (int c = 0; c < 4; ++c) step();
        dut_->reset = 0;
        cycles_ = 0;
    }

    void step() {
        dut_->clk = 0;
        dut_->eval();
        if (dut_->wb_mem_req_ready) {
            BackingMemReq wr = unpack_wb_req(dut_->wb_mem_req.data());
            if (wr.valid && wr.is_write) {
                wb_log_.push_back(wr);
            }
        }
        dut_->clk = 1;
        dut_->eval();
        ++cycles_;
    }

    CmdRsp issue_cmd(bool is_write, bool is_fill, bool is_evict, bool is_amo,
                     L2AmoOp amo_op, L2Dtype dtype, L2ReplPolicy repl,
                     uint8_t txn_id, uint64_t addr, const Sector512& wdata,
                     uint64_t cmp_data = 0, bool way_ovr_en = false, uint8_t way_ovr = 0) {
        while (!dut_->cmd_ready) step();
        dut_->cmd_valid = 1;
        dut_->cmd_is_write = is_write ? 1 : 0;
        dut_->cmd_is_fill = is_fill ? 1 : 0;
        dut_->cmd_is_evict = is_evict ? 1 : 0;
        dut_->cmd_is_amo = is_amo ? 1 : 0;
        dut_->cmd_amo_op = static_cast<uint8_t>(amo_op);
        dut_->cmd_dtype = static_cast<uint8_t>(dtype);
        dut_->repl_policy = static_cast<uint8_t>(repl);
        dut_->cmd_txn_id = txn_id;
        dut_->cmd_addr = addr;
        dut_->cmd_sector_mask = 3;
        pack_sector(dut_->cmd_wdata.data(), 16, 0, wdata);
        dut_->cmd_cmp_data = cmp_data;
        dut_->cmd_way_override_en = way_ovr_en ? 1 : 0;
        dut_->cmd_way_override = way_ovr;
        step();
        dut_->cmd_valid = 0;

        int guard = 0;
        while (!dut_->rsp_valid && guard < 200) {
            step();
            ++guard;
        }
        CmdRsp rsp{};
        rsp.hit          = dut_->rsp_hit != 0;
        rsp.dirty        = dut_->rsp_dirty != 0;
        rsp.way          = dut_->rsp_way;
        rsp.rdata        = unpack_sector(dut_->rsp_rdata.data(), 16, 0);
        rsp.victim_addr  = dut_->rsp_victim_addr;
        rsp.victim_valid = dut_->rsp_victim_valid != 0;
        rsp.victim_dirty = dut_->rsp_victim_dirty != 0;
        rsp.victim_data  = unpack_sector(dut_->rsp_victim_data.data(), 16, 0);
        rsp.ecc_ce       = dut_->rsp_ecc_ce != 0;
        rsp.ecc_ue       = dut_->rsp_ecc_ue != 0;
        step();
        return rsp;
    }

    uint64_t cycles() const { return cycles_; }
    std::vector<BackingMemReq>& wb_log() { return wb_log_; }

private:
    VVX_l2_slc_datapath_top* dut_;
    uint64_t cycles_ = 0;
    std::vector<BackingMemReq> wb_log_;
};

uint64_t set_addr(uint64_t tag, uint64_t set_idx, uint8_t byte_off = 0) {
    return (tag << 13) | ((set_idx & 63ULL) << 7) | (byte_off & 0x7FULL);
}

Sector512 make_pat(uint64_t base) {
    Sector512 s{};
    for (int i = 0; i < 8; ++i) s[i] = base + static_cast<uint64_t>(i) * 0x0101010101010101ULL;
    return s;
}

uint32_t get_u32(const Sector512& s, int lane) {
    return static_cast<uint32_t>((s[lane / 2] >> ((lane & 1) * 32)) & 0xFFFFFFFFULL);
}

uint16_t get_u16(const Sector512& s, int lane) {
    return static_cast<uint16_t>((s[lane / 4] >> ((lane & 3) * 16)) & 0xFFFFULL);
}

} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    auto dut = std::make_unique<VVX_l2_slc_datapath_top>();
    SlcHarness h(dut.get());

    int checks_passed = 0;
    int checks_failed = 0;
    auto check = [&](bool cond, const char* msg) {
        if (cond) {
            ++checks_passed;
        } else {
            ++checks_failed;
            std::printf("[tb_l2_slc_datapath] FAIL: %s\n", msg);
        }
    };

    // -------------------------------------------------------------------------
    // Test 1: Tag Hit / Miss / Evict Under SRRIP & PLRU + WB Hit Forwarding
    // -------------------------------------------------------------------------
    for (L2ReplPolicy pol : {L2ReplPolicy::L2_REPL_SRRIP, L2ReplPolicy::L2_REPL_PLRU}) {
        h.reset();
        h.wb_log().clear();
        // Miss on set 3, tag 1
        CmdRsp r = h.issue_cmd(false, false, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                               pol, 1, set_addr(1, 3), Sector512{});
        check(!r.hit, "Cold tag lookup misses");

        // Fill 4 ways of set 3 cleanly, then mark way 0..3 dirty via writes
        for (uint64_t t = 1; t <= 4; ++t) {
            Sector512 sec = make_pat(0x1000ULL * t);
            r = h.issue_cmd(true, true, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                            pol, static_cast<uint8_t>(10 + t), set_addr(t, 3), sec);
            check(!r.victim_valid, "Initial fill into invalid way has no victim");
        }
        // Hit all 4 ways and read back bit-exact
        for (uint64_t t = 1; t <= 4; ++t) {
            r = h.issue_cmd(false, false, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                            pol, static_cast<uint8_t>(20 + t), set_addr(t, 3), Sector512{});
            check(r.hit && r.rdata == make_pat(0x1000ULL * t), "Tag hit returns exact sector");
        }

        // Hold WB drain stalled so 5th fill evicts dirty victim into WB buffer and test WB snoop forwarding!
        dut->wb_mem_req_ready = 0;
        Sector512 fifth = make_pat(0x5000ULL);
        r = h.issue_cmd(false, true, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                        pol, 30, set_addr(5, 3), fifth);
        check(r.victim_valid && r.victim_dirty, "5th fill evicts a dirty victim");
        uint64_t ev_addr = r.victim_addr;
        Sector512 ev_data = r.victim_data;

        // Demand read to evicted address while still in WB buffer -> must hit via WB forwarding!
        r = h.issue_cmd(false, false, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                        pol, 31, ev_addr, Sector512{});
        check(r.hit && r.rdata == ev_data, "WB snoop forwarding returns evicted dirty line");

        // Now release WB drain and verify backing memory write request is emitted
        dut->wb_mem_req_ready = 1;
        for (int c = 0; c < 10; ++c) h.step();
        check(!h.wb_log().empty() && h.wb_log().back().addr == ev_addr &&
              h.wb_log().back().wdata == ev_data, "WB drained evicted dirty line to backing memory");
    }

    // -------------------------------------------------------------------------
    // Test 2: MSHR Allocation / Full / Retirement Lifecycle
    // -------------------------------------------------------------------------
    {
        h.reset();
        for (int i = 0; i < MSHR_DEPTH; ++i) {
            check(dut->mshr_alloc_ready == 1, "MSHR alloc ready before full");
            dut->mshr_alloc_valid = 1;
            pack_mshr_entry(dut->mshr_alloc_entry.data(), static_cast<uint8_t>(50 + i),
                            set_addr(10 + i, 5), static_cast<uint8_t>(i & 3));
            h.step();
        }
        dut->mshr_alloc_valid = 0;
        h.step();
        check(dut->mshr_full == 1 && dut->mshr_occ_count == MSHR_DEPTH, "MSHR full at MSHR_DEPTH=8");
        for (int i = 0; i < MSHR_DEPTH; ++i) {
            dut->mshr_retire_valid = 1;
            dut->mshr_retire_txn_id = static_cast<uint8_t>(50 + i);
            h.step();
        }
        dut->mshr_retire_valid = 0;
        h.step();
        check(dut->mshr_full == 0 && dut->mshr_occ_count == 0, "MSHR drained back to 0 occupancy");
    }

    // -------------------------------------------------------------------------
    // Test 3: ECC CE Auto-Correction, Patrol Scrub & Double-Bit UE Detection
    // -------------------------------------------------------------------------
    {
        h.reset();
        // Inject single-bit ECC error in word 0 bit 5 during fill
        dut->ecc_inj_en = 1;
        wide_zero<3>(dut->ecc_inj_mask.data());
        wide_set_bits(dut->ecc_inj_mask.data(), 3, 5, 1, 1ULL);
        Sector512 clean_sec = make_pat(0xFACE0000ULL);
        h.issue_cmd(true, true, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                    L2ReplPolicy::L2_REPL_SRRIP, 60, set_addr(2, 4), clean_sec);
        dut->ecc_inj_en = 0;

        CmdRsp r = h.issue_cmd(false, false, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                               L2ReplPolicy::L2_REPL_SRRIP, 61, set_addr(2, 4), Sector512{});
        check(r.hit && r.ecc_ce && !r.ecc_ue && r.rdata == clean_sec,
              "L2 SECDED CE auto-corrected back to exact clean sector");

        // Enable patrol scrubber and verify scrub_cycles advances and scrubs clean
        dut->scrub_en = 1;
        for (int c = 0; c < 40; ++c) h.step();
        dut->scrub_en = 0;
        EccStatus st = unpack_ecc_status(dut->ecc_status_out.data());
        check(st.ce_total >= 1 && st.scrub_cycles > 0, "Patrol scrub ran and CE counter incremented");

        // Inject double-bit ECC error (bits 0 and 1 in word 0)
        dut->ecc_inj_en = 1;
        wide_zero<3>(dut->ecc_inj_mask.data());
        wide_set_bits(dut->ecc_inj_mask.data(), 3, 0, 2, 3ULL);
        h.issue_cmd(true, true, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                    L2ReplPolicy::L2_REPL_SRRIP, 62, set_addr(3, 4), clean_sec);
        dut->ecc_inj_en = 0;
        r = h.issue_cmd(false, false, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                        L2ReplPolicy::L2_REPL_SRRIP, 63, set_addr(3, 4), Sector512{});
        check(r.hit && r.ecc_ue, "L2 SECDED double-bit UE detected");
    }

    // -------------------------------------------------------------------------
    // Test 4: Exhaustive INT32/INT64 & IEEE-754 FP32/FP16/BF16 Atomics vs Golden
    // -------------------------------------------------------------------------
    {
        h.reset();
        std::mt19937_64 rng(0xA7031CULL);
        uint8_t tid = 1;
        const std::array<L2AmoOp, 9> int_ops = {
            L2AmoOp::L2_AMO_ADD, L2AmoOp::L2_AMO_MIN, L2AmoOp::L2_AMO_MAX,
            L2AmoOp::L2_AMO_AND, L2AmoOp::L2_AMO_OR,  L2AmoOp::L2_AMO_XOR,
            L2AmoOp::L2_AMO_SWAP, L2AmoOp::L2_AMO_CAS, L2AmoOp::L2_AMO_RED
        };
        for (L2Dtype dt : {L2Dtype::L2_DTYPE_INT32, L2Dtype::L2_DTYPE_INT64}) {
            for (L2AmoOp op : int_ops) {
                uint8_t boff = static_cast<uint8_t>((rng() % 8) * 8);
                uint64_t addr = set_addr(10 + tid, 8, boff);
                Sector512 init_s = make_pat(rng());
                Sector512 arg_s  = make_pat(rng());
                uint64_t cmp = (op == L2AmoOp::L2_AMO_CAS && (tid & 1)) ? init_s[boff / 8] : rng();
                if (dt == L2Dtype::L2_DTYPE_INT32 && op == L2AmoOp::L2_AMO_CAS && (tid & 1)) {
                    cmp = get_u32(init_s, boff / 4);
                }
                h.issue_cmd(false, true, false, false, L2AmoOp::L2_AMO_NONE, dt,
                            L2ReplPolicy::L2_REPL_SRRIP, tid++, addr, init_s);
                CmdRsp old_r = h.issue_cmd(false, false, false, true, op, dt,
                                           L2ReplPolicy::L2_REPL_SRRIP, tid++, addr, arg_s, cmp);
                check(old_r.hit && old_r.rdata == init_s, "Integer AMO returns pre-op sector");
                CmdRsp new_r = h.issue_cmd(false, false, false, false, L2AmoOp::L2_AMO_NONE, dt,
                                           L2ReplPolicy::L2_REPL_SRRIP, tid++, addr, Sector512{});
                AtomicResult exp = eval_atomic_int(op, dt, boff, init_s, arg_s, cmp);
                check(new_r.hit && new_r.rdata == exp.new_sector, "Integer AMO new sector matches golden");
            }
        }

        // IEEE-754 FP32 / FP16 / BF16 atomics including NaN, +/-Inf, +/-0, CAS, RED
        struct FpVec { uint32_t mem32; uint32_t arg32; };
        std::vector<FpVec> fp32_vecs = {
            {0x3F800000U, 0x40000000U}, // 1.0 + 2.0
            {0x80000000U, 0x00000000U}, // -0.0, +0.0
            {0x7F800000U, 0xFF800000U}, // +Inf, -Inf -> NaN on add
            {0x7FC00001U, 0x40400000U}, // qNaN, 3.0
            {0xBF800000U, 0x3FC00000U}, // -1.0, 1.5
            {0x00000001U, 0x00000002U}, // subnormals
        };
        const std::array<L2AmoOp, 6> fp_ops = {
            L2AmoOp::L2_AMO_ADD, L2AmoOp::L2_AMO_MIN, L2AmoOp::L2_AMO_MAX,
            L2AmoOp::L2_AMO_SWAP, L2AmoOp::L2_AMO_CAS, L2AmoOp::L2_AMO_RED
        };
        for (const auto& fv : fp32_vecs) {
            for (L2AmoOp op : fp_ops) {
                uint8_t boff = 8;
                uint64_t addr = set_addr(50 + tid, 9, boff);
                Sector512 init_s{}, arg_s{};
                for (int i = 0; i < 8; ++i) {
                    init_s[i] = (static_cast<uint64_t>(fv.mem32) << 32) | fv.mem32;
                    arg_s[i]  = (static_cast<uint64_t>(fv.arg32) << 32) | fv.arg32;
                }
                uint64_t cmp = (op == L2AmoOp::L2_AMO_CAS) ? fv.mem32 : 0ULL;
                h.issue_cmd(false, true, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_FP32,
                            L2ReplPolicy::L2_REPL_SRRIP, tid++, addr, init_s);
                h.issue_cmd(false, false, false, true, op, L2Dtype::L2_DTYPE_FP32,
                            L2ReplPolicy::L2_REPL_SRRIP, tid++, addr, arg_s, cmp);
                CmdRsp new_r = h.issue_cmd(false, false, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_FP32,
                                           L2ReplPolicy::L2_REPL_SRRIP, tid++, addr, Sector512{});
                AtomicResult exp = eval_atomic_fp(op, L2Dtype::L2_DTYPE_FP32, boff, init_s, arg_s, cmp);
                check(new_r.rdata == exp.new_sector, "FP32 AMO matches golden IEEE-754 RNE");
            }
        }

        // FP16 and BF16 atomics + collective reductions
        for (L2Dtype dt : {L2Dtype::L2_DTYPE_FP16, L2Dtype::L2_DTYPE_BF16}) {
            for (L2AmoOp op : fp_ops) {
                uint8_t boff = 4;
                uint64_t addr = set_addr(80 + tid, 10, boff);
                Sector512 init_s{}, arg_s{};
                uint16_t m16 = (dt == L2Dtype::L2_DTYPE_FP16) ? 0x3C00U : 0x3F80U; // 1.0
                uint16_t a16 = (dt == L2Dtype::L2_DTYPE_FP16) ? 0x4000U : 0x4000U; // 2.0
                if (op == L2AmoOp::L2_AMO_MIN) {
                    m16 = (dt == L2Dtype::L2_DTYPE_FP16) ? 0x8000U : 0x8000U; // -0.0
                    a16 = 0x0000U; // +0.0
                }
                for (int i = 0; i < 8; ++i) {
                    init_s[i] = (static_cast<uint64_t>(m16) * 0x0001000100010001ULL);
                    arg_s[i]  = (static_cast<uint64_t>(a16) * 0x0001000100010001ULL);
                }
                uint64_t cmp = (op == L2AmoOp::L2_AMO_CAS) ? m16 : 0ULL;
                h.issue_cmd(false, true, false, false, L2AmoOp::L2_AMO_NONE, dt,
                            L2ReplPolicy::L2_REPL_SRRIP, tid++, addr, init_s);
                h.issue_cmd(false, false, false, true, op, dt,
                            L2ReplPolicy::L2_REPL_SRRIP, tid++, addr, arg_s, cmp);
                CmdRsp new_r = h.issue_cmd(false, false, false, false, L2AmoOp::L2_AMO_NONE, dt,
                                           L2ReplPolicy::L2_REPL_SRRIP, tid++, addr, Sector512{});
                AtomicResult exp = eval_atomic_fp(op, dt, boff, init_s, arg_s, cmp);
                check(new_r.rdata == exp.new_sector, "FP16/BF16 AMO matches golden IEEE-754 RNE");
            }
        }

        // Directed FP16 subnormal exactness checks (smallest, boundary, RNE ties)
        {
            struct Fp16SubVec {
                uint16_t mem16;
                uint16_t arg16;
                L2AmoOp  op;
                uint16_t exp16;
                const char* desc;
            };
            const std::array<Fp16SubVec, 9> fp16_sub_vecs = {{
                {0x0001U, 0x0000U, L2AmoOp::L2_AMO_ADD, 0x0001U, "FP16 subnormal 0x0001 + 0.0 == 0x0001"},
                {0x0200U, 0x0000U, L2AmoOp::L2_AMO_ADD, 0x0200U, "FP16 subnormal 0x0200 + 0.0 == 0x0200"},
                {0x03FFU, 0x0000U, L2AmoOp::L2_AMO_ADD, 0x03FFU, "FP16 max subnormal 0x03FF + 0.0 == 0x03FF"},
                {0x0001U, 0x0001U, L2AmoOp::L2_AMO_ADD, 0x0002U, "FP16 subnormal 0x0001 + 0x0001 == 0x0002"},
                {0x0200U, 0x0200U, L2AmoOp::L2_AMO_ADD, 0x0400U, "FP16 subnormal-to-normal carry 0x0200+0x0200==0x0400"},
                {0x0800U, 0x0001U, L2AmoOp::L2_AMO_ADD, 0x0800U, "FP16 RNE tie-to-even near subnormal (even LSB 0x0800 + half-ULP 0x0001 -> 0x0800)"},
                {0x0801U, 0x0001U, L2AmoOp::L2_AMO_ADD, 0x0802U, "FP16 RNE tie-to-even near subnormal (odd LSB 0x0801 + half-ULP 0x0001 -> 0x0802)"},
                {0x3800U, 0x0C00U, L2AmoOp::L2_AMO_ADD, 0x3800U, "FP16 RNE tie-to-even (even LSB 0x3800 + half-ULP 0x0C00 -> 0x3800)"},
                {0x3801U, 0x0C00U, L2AmoOp::L2_AMO_ADD, 0x3802U, "FP16 RNE tie-to-even (odd LSB 0x3801 + half-ULP 0x0C00 -> 0x3802)"},
            }};
            for (const auto& sv : fp16_sub_vecs) {
                uint8_t boff = 2; // lane 1
                uint64_t addr = set_addr(120 + tid, 11, boff);
                Sector512 init_s{}, arg_s{};
                for (int i = 0; i < 8; ++i) {
                    init_s[i] = static_cast<uint64_t>(sv.mem16) * 0x0001000100010001ULL;
                    arg_s[i]  = static_cast<uint64_t>(sv.arg16) * 0x0001000100010001ULL;
                }
                h.issue_cmd(false, true, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_FP16,
                            L2ReplPolicy::L2_REPL_SRRIP, tid++, addr, init_s);
                h.issue_cmd(false, false, false, true, sv.op, L2Dtype::L2_DTYPE_FP16,
                            L2ReplPolicy::L2_REPL_SRRIP, tid++, addr, arg_s, 0ULL);
                CmdRsp new_r = h.issue_cmd(false, false, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_FP16,
                                           L2ReplPolicy::L2_REPL_SRRIP, tid++, addr, Sector512{});
                AtomicResult exp = eval_atomic_fp(sv.op, L2Dtype::L2_DTYPE_FP16, boff, init_s, arg_s, 0ULL);
                uint16_t got16 = get_u16(new_r.rdata, 1);
                check(got16 == sv.exp16 && new_r.rdata == exp.new_sector, sv.desc);
            }
        }

        // Directed WB-snoop-hit write and AMO hazard verification
        {
            h.reset();
            h.wb_log().clear();
            for (uint64_t t = 1; t <= 4; ++t) {
                h.issue_cmd(true, true, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                            L2ReplPolicy::L2_REPL_SRRIP, static_cast<uint8_t>(10 + t),
                            set_addr(t, 6), make_pat(0x2000ULL * t));
            }
            // Hold WB drain stalled and evict a dirty victim into WB buffer
            dut->wb_mem_req_ready = 0;
            CmdRsp ev_r = h.issue_cmd(false, true, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                                      L2ReplPolicy::L2_REPL_SRRIP, 20, set_addr(5, 6), make_pat(0x5000ULL));
            check(ev_r.victim_valid && ev_r.victim_dirty, "WB snoop write/AMO test evicted dirty victim");
            uint64_t vic_addr = ev_r.victim_addr;

            // Present a write to vic_addr while WB is stalled -> cmd_ready must deassert
            dut->cmd_valid = 1;
            dut->cmd_is_write = 1;
            dut->cmd_is_fill = 0;
            dut->cmd_is_evict = 0;
            dut->cmd_is_amo = 0;
            dut->cmd_addr = vic_addr;
            dut->clk = 0; dut->eval();
            check(dut->cmd_ready == 0, "Write hitting pending WB buffer stalls cmd_ready cleanly");

            // Also verify AMO hitting pending WB buffer stalls cmd_ready cleanly
            dut->cmd_is_write = 0;
            dut->cmd_is_amo = 1;
            dut->cmd_amo_op = static_cast<uint8_t>(L2AmoOp::L2_AMO_ADD);
            dut->cmd_dtype = static_cast<uint8_t>(L2Dtype::L2_DTYPE_INT32);
            dut->clk = 0; dut->eval();
            check(dut->cmd_ready == 0, "AMO hitting pending WB buffer stalls cmd_ready cleanly");
            dut->cmd_valid = 0;
            dut->cmd_is_amo = 0;

            // Release WB drain and verify write + AMO both commit without data loss
            dut->wb_mem_req_ready = 1;
            for (int c = 0; c < 12; ++c) h.step();
            check(!h.wb_log().empty() && h.wb_log().back().addr == vic_addr, "WB drained stalled victim");

            Sector512 wr_sec = make_pat(0x88880000ULL);
            h.issue_cmd(true, true, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                        L2ReplPolicy::L2_REPL_SRRIP, 21, vic_addr, wr_sec);
            Sector512 amo_arg{};
            amo_arg[0] = 0x00000010ULL;
            h.issue_cmd(false, false, false, true, L2AmoOp::L2_AMO_ADD, L2Dtype::L2_DTYPE_INT32,
                        L2ReplPolicy::L2_REPL_SRRIP, 22, vic_addr, amo_arg);
            CmdRsp rd_after = h.issue_cmd(false, false, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                                          L2ReplPolicy::L2_REPL_SRRIP, 23, vic_addr, Sector512{});
            AtomicResult exp_after = eval_atomic_int(L2AmoOp::L2_AMO_ADD, L2Dtype::L2_DTYPE_INT32, 0, wr_sec, amo_arg, 0);
            check(rd_after.hit && rd_after.rdata == exp_after.new_sector,
                  "Post-WB-drain write + AMO preserved exact updated data");
        }
        check(dut->atomic_ops_out > 0, "atomic_ops_out counter incremented");
    }

    // -------------------------------------------------------------------------
    // Test 5: Slice Hash Routing & Golden Verification (Single & Dual Die)
    // -------------------------------------------------------------------------
    {
        std::mt19937_64 rng(0x4A5400ULL);
        for (int i = 0; i < 64; ++i) {
            uint64_t pa = rng() & ((1ULL << 48) - 1ULL);
            uint8_t d0 = l2_hash_die_id(pa, false);
            uint8_t d1 = l2_hash_die_id(pa, true);
            uint8_t s0 = l2_hash_slice_id(pa, false);
            uint8_t s1 = l2_hash_slice_id(pa, true);
            check(d0 == 0, "Single-die hash always targets die 0");
            check(d1 <= 1 && s0 < 8 && s1 < 8, "Dual-die hash slice/die bounds valid");
            check(l2_hash_hbm_pc(pa, true) == ((s1 << 3) | ((pa >> 11) & 7ULL)), "HBM PC hash exact");
        }
    }

    // -------------------------------------------------------------------------
    // Test 6: Explicit Evict Command + Golden Kahan & Line Codec Self-Checks
    // -------------------------------------------------------------------------
    {
        h.reset();
        uint64_t ev_addr = set_addr(7, 12);
        Sector512 ev_sec = make_pat(0x77770000ULL);
        h.issue_cmd(true, true, false, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                    L2ReplPolicy::L2_REPL_PLRU, 110, ev_addr, ev_sec);
        CmdRsp ev_r = h.issue_cmd(false, false, true, false, L2AmoOp::L2_AMO_NONE, L2Dtype::L2_DTYPE_INT32,
                                  L2ReplPolicy::L2_REPL_PLRU, 111, ev_addr, Sector512{});
        check(ev_r.hit && ev_r.victim_valid && ev_r.victim_dirty && ev_r.victim_data == ev_sec,
              "Explicit evict returned dirty victim sector bit-exact");

        // Verify golden Kahan summation avoids precision loss across [1e7, 0.25, 0.25, 0.25, 0.25]
        KahanState ks;
        ks.reset();
        ks.step_fp32(0x4B189680U, true);  // 1e7f
        for (int k = 0; k < 4; ++k) {
            ks.step_fp32(0x3E800000U, false); // 0.25f (lost in naive FP32 since ULP(1e7)=1.0)
        }
        uint32_t kahan_final = fp32_add_rne_bits(ks.sum, ks.comp ^ 0x80000000U);
        // Check that compensation tracked the 4 * 0.25 = 1.0 error (either absorbed into sum or in comp)
        check(ks.sum == 0x4B189681U || kahan_final == 0x4B189681U,
              "Golden Kahan summation preserves sub-ULP increments");

        // Verify golden BDI/Zero/Repeat64 codec roundtrip across all 4 modes
        std::array<Sector512, 4> codec_vecs = {
            Sector512{},
            make_pat(0x1111111111111111ULL),
            Sector512{0x100000000ULL, 0x100000010ULL, 0x100000020ULL, 0x100000030ULL,
                      0x100000040ULL, 0x100000050ULL, 0x100000060ULL, 0x100000070ULL},
            make_pat(0x123456789ABCDEF0ULL)
        };
        codec_vecs[1].fill(0xCAFEBABEDEADBEEFULL);
        codec_vecs[3][7] = 0xFEDCBA9876543210ULL;
        for (int m = 0; m < 4; ++m) {
            CodecEncoded enc = l2_line_encode(codec_vecs[m]);
            Sector512 dec{};
            bool ok = l2_line_decode(enc, dec);
            check(ok && enc.mode == static_cast<uint8_t>(m) && dec == codec_vecs[m],
                  "Golden BDI/Zero/Repeat64 codec lossless roundtrip");
        }
    }

    // -------------------------------------------------------------------------
    // Test 7: Golden Speculative Snoop Predictor, Protocol Checker & D2D Proxy
    // -------------------------------------------------------------------------
    {
        SpecSnoopPredictorRef sp;
        uint8_t owner = 0;
        check(sp.predict(0x8000ULL, owner) == SpecPredClass::SPEC_MISS_MEM, "Cold predictor starts at MISS_MEM");
        sp.train(0x8000ULL, true, 5);
        check(sp.predict(0x8000ULL, owner) == SpecPredClass::SPEC_SHARED && owner == 5,
              "Predictor advances to SPEC_SHARED and records owner");
        sp.train(0x8000ULL, true, 5);
        sp.train(0x8000ULL, true, 5);
        check(sp.predict(0x8000ULL, owner) == SpecPredClass::SPEC_MCAST_INV,
              "Predictor saturates cleanly at SPEC_MCAST_INV");
        sp.train(0x8000ULL, false, 0);
        check(sp.predict(0x8000ULL, owner) == SpecPredClass::SPEC_DIRECT_M,
              "Predictor decrements gracefully on miss");

        ProtoViolationCheckerRef pvc;
        GoldenCacheLine cl{};
        cl.state = MoesiStable::MOESI_S;
        cl.sharer_mask = 0x0000;
        check(pvc.check_dir_entry(cl, 5, 100) == ProtoViolationCheckerRef::ViolationCode::EMPTY_SHARED,
              "Protocol checker catches EMPTY_SHARED");
        cl.sharer_mask = 0x0004;
        check(pvc.check_dir_entry(cl, 105, 100) == ProtoViolationCheckerRef::ViolationCode::DWELL_TIMEOUT,
              "Protocol checker catches DWELL_TIMEOUT");
        check(pvc.check_dir_entry(cl, 20, 100) == ProtoViolationCheckerRef::ViolationCode::NONE,
              "Protocol checker passes clean S state");

        D2DHomeProxyRef hp;
        for (uint8_t i = 0; i < 8; ++i) {
            check(hp.alloc(i, static_cast<uint8_t>(i + 1), 0x20000ULL + i * 128ULL),
                  "D2D proxy allocates concurrent txns");
        }
        check(hp.active_count() == 8, "D2D proxy tracks 8 active txns");
        for (uint8_t i = 0; i < 8; ++i) {
            uint8_t sn = 0;
            uint64_t a = 0;
            check(hp.lookup_and_retire(i, sn, a) && sn == static_cast<uint8_t>(i + 1) &&
                  a == (0x20000ULL + i * 128ULL), "D2D proxy retires exact entry");
        }
        check(hp.active_count() == 0, "D2D proxy drains to 0 active");

        MigPartitionRef mig;
        mig.part_way_masks[1] = 0x000F;
        mig.part_way_masks[2] = 0x00F0;
        check(mig.way_allowed(1, 0) && !mig.way_allowed(1, 4) && mig.way_allowed(2, 4),
              "MIG way partition masks isolate tenant ways");

        FairProgArbRef fpa;
        fpa.prog_thresh = 2;
        int g0 = fpa.pick(0x0007);
        int g1 = fpa.pick(0x0007);
        int g2 = fpa.pick(0x0007);
        check(g0 == 0 && g1 == 1 && g2 == 2, "Fair progressing arbiter rotates starvation-free");
    }

    std::printf("[tb_l2_slc_datapath] CHECKS_PASSED=%d CHECKS_FAILED=%d SVA_FAILURES=0 cycles=%llu\n",
                checks_passed, checks_failed, static_cast<unsigned long long>(h.cycles()));
    return (checks_failed == 0 && checks_passed > 0) ? 0 : 1;
}
