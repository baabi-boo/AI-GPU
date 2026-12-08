// SPDX-License-Identifier: Apache-2.0
//
// Exercising actual leaf edge handshakes with driven existing-engine
// boundary pins only. This is not a mounted HBM or stock test.
#include "VVX_hbm3e_axi_mixed_profile_write_pair.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Beat = std::array<uint32_t, 16>;
constexpr unsigned kA = 0xe2, kB = 0x62, kC = 0x92;
constexpr unsigned kBulk = 0, kScalar = 1, kIncr = 1;
constexpr unsigned kOkay = 0, kSlverr = 2, kDecerr = 3;

unsigned bit(unsigned p) { return 1u << p; }

Beat data(unsigned seed) {
    Beat payload{};
    for (unsigned i = 0; i < payload.size(); ++i)
        payload[i] = (0x643cac39u ^ (0x1245u * i + seed * 0x717u));
    return payload;
}

template<class T> void pack(T& out, const Beat& payload) {
    for (unsigned i = 0; i < payload.size(); ++i)
        out[i] = payload[i];
}

template<class T> Beat unpack(const T& in) {
    Beat payload{};
    for (unsigned i = 0; i < payload.size(); ++i)
        payload[i] = in[i];
    return payload;
}

unsigned field(unsigned packed, unsigned shift, unsigned width) {
    return (packed >> shift) & ((1u << width) - 1);
}

unsigned put(unsigned packed, unsigned value, unsigned shift, unsigned width) {
    return (packed & ~(((1u << width) - 1) << shift)) | (value << shift);
}

struct Claim {
    bool live = false;
    unsigned id = 0, words = 0;
};

struct BHold {
    unsigned id, resp;
};

struct Model {
    VerilatedContext ctx;
    VVX_hbm3e_axi_mixed_profile_write_pair dut{&ctx};
    std::deque<unsigned> order;
    std::array<Claim, 2> claims{};
    std::array<unsigned, 2> aw_paid{}, w_paid{}, b_paid{};
    std::optional<BHold> held_b;
    unsigned refused = 0;
    unsigned checks = 0, cycles = 0, cases = 0;
    std::string phase;

    void need(bool ok, const char* what) {
        ++checks;
        if (!ok)
            throw std::runtime_error(phase + " cycle " + std::to_string(cycles) + ": " + what);
    }

    void monitor() {
        const unsigned a = dut.m_awvalid & dut.m_awready;
        const unsigned w = dut.m_wvalid & dut.m_wready;
        const unsigned b = dut.m_bvalid & dut.m_bready;
        need(a != 3 && w != 3 && b != 3 && bool(a) == bool(dut.s_awvalid && dut.s_awready)
             && bool(w) == bool(dut.s_wvalid && dut.s_wready)
             && bool(b) == bool(dut.s_bvalid && dut.s_bready),
             "a public edge was not exactly one original-engine edge");
        need(dut.write_owned == (unsigned(claims[0].live) | (unsigned(claims[1].live) << 1))
             && bool(dut.w_head_valid) == !order.empty()
             && (order.empty() || dut.w_head_profile == order.front()),
             "RTL owner or data order disagrees with independent accepted-edge ledger");
        if (dut.m_awvalid)
            need(dut.m_awaddr == dut.s_awaddr && dut.m_awid == dut.s_awid
                 && dut.m_awlen == dut.s_awlen && dut.m_awsize == dut.s_awsize
                 && dut.m_awburst == dut.s_awburst && dut.m_awlock == dut.s_awlock,
                 "original AW payload was changed");
        if (dut.m_wvalid)
            need(dut.m_wdata[0] == dut.s_wdata[0] && unpack(dut.m_wdata) == unpack(dut.s_wdata)
                 && dut.m_wstrb == dut.s_wstrb && dut.m_wlast == dut.s_wlast
                 && !order.empty() && dut.m_wvalid == bit(order.front()),
                 "original W envelope did not stay on its real AW-order head");
        unsigned bad = 0;
        for (unsigned p = 0; p < claims.size(); ++p) {
            const auto& c = claims[p];
            if ((dut.m_bvalid & bit(p)) && (!c.live || c.words || field(dut.m_bid, p * 8, 8) != c.id))
                bad |= bit(p);
        }
        need(bool(dut.write_fault_now) == bool(bad)
             && bool(dut.write_protocol_fault) == bool(refused) && !(b & (bad | refused)),
             "bad-head old-state observation paid or lost its sticky phase");
        if (held_b)
            need(dut.s_bvalid && dut.s_bid == held_b->id && dut.s_bresp == held_b->resp,
                 "authentic held B changed after peer pressure");
        if (dut.s_bvalid && !dut.s_bready)
            held_b = BHold{unsigned(dut.s_bid), unsigned(dut.s_bresp)};
        if (a) {
            const unsigned p = a == 2;
            need(!claims[p].live && !(claims[!p].live && claims[!p].id == dut.s_awid)
                 && p == unsigned(dut.s_awsize == 3),
                 "same profile or full ID reused on old edge");
        }
        if (b) {
            const unsigned p = b == 2;
            const auto& c = claims[p];
            need(c.live && !c.words && dut.s_bid == c.id && field(dut.m_bid, p * 8, 8) == c.id
                 && dut.s_bresp == field(dut.m_bresp, p * 2, 2),
                 "B was not the original paid tuple with no old W debt");
        }

        // Apply W and B to old records only; an actual simultaneous
        // address appends behind those old records and cannot spend W.
        if (w) {
            const unsigned p = w == 2;
            need(!order.empty() && order.front() == p && claims[p].words,
                 "accepted W had no previously issued FIFO owner");
            ++w_paid[p];
            if (--claims[p].words == 0)
                order.pop_front();
        }
        if (b) {
            const unsigned p = b == 2;
            ++b_paid[p];
            claims[p] = Claim{};
            held_b.reset();
        }
        if (a) {
            const unsigned p = a == 2;
            ++aw_paid[p];
            claims[p] = Claim{true, unsigned(dut.s_awid), unsigned(dut.s_awlen) + 1};
            order.push_back(p);
        }
        refused |= bad;
    }

    void tick() {
        dut.clk = 0;
        dut.eval();
        if (!dut.reset)
            monitor();
        ctx.timeInc(1);
        dut.clk = 1;
        dut.eval();
        ctx.timeInc(1);
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    void reset(const char* name, bool allow = true) {
        phase = name;
        ++cases;
        order.clear();
        claims = {};
        aw_paid = w_paid = b_paid = {};
        held_b.reset();
        refused = 0;
        dut.reset = 1;
        dut.fresh_allow = 0;
        dut.s_awvalid = dut.s_awlen = dut.s_awsize = dut.s_awburst = dut.s_awlock = 0;
        dut.s_awaddr = dut.s_awid = 0;
        dut.s_wvalid = dut.s_wlast = dut.s_bready = 0;
        pack(dut.s_wdata, Beat{});
        dut.s_wstrb = 0;
        dut.m_awready = dut.m_wready = dut.m_bvalid = dut.m_bid = dut.m_bresp = 0;
        tick();
        tick();
        dut.reset = 0;
        dut.fresh_allow = allow;
        dut.eval();
        need(!dut.write_owned && !dut.w_head_valid && !dut.write_fault_now && !dut.write_protocol_fault,
             "reset did not clear exact ownership and diagnostics");
    }

    void aw(unsigned profile, unsigned id, unsigned len, uint64_t addr) {
        dut.s_awaddr = addr;
        dut.s_awid = id;
        dut.s_awlen = len;
        dut.s_awsize = profile ? 3 : 6;
        dut.s_awburst = kIncr;
        dut.s_awvalid = 1;
        dut.eval();
    }

    void take_aw(unsigned p) {
        dut.eval();
        need(dut.s_awvalid && dut.s_awready && dut.m_awvalid == bit(p)
             && (dut.m_awready & bit(p)), "wanted original AW did not pay");
        tick();
        dut.s_awvalid = 0;
        dut.eval();
        need(dut.write_owned & bit(p), "accepted original AW lacked an owner");
    }

    void w(const Beat& payload, uint64_t strobe, bool last) {
        pack(dut.s_wdata, payload);
        dut.s_wstrb = strobe;
        dut.s_wlast = last;
        dut.s_wvalid = 1;
        dut.eval();
    }

    void take_w(unsigned p) {
        dut.eval();
        need(dut.s_wvalid && dut.s_wready && dut.m_wvalid == bit(p)
             && (dut.m_wready & bit(p)), "wanted original W did not pay");
        tick();
        dut.s_wvalid = 0;
        dut.eval();
    }

    void b(unsigned p, unsigned id, unsigned resp) {
        dut.m_bid = put(dut.m_bid, id, 8 * p, 8);
        dut.m_bresp = put(dut.m_bresp, resp, 2 * p, 2);
        dut.m_bvalid |= bit(p);
        dut.eval();
    }

    void expect_b(unsigned id, unsigned resp) {
        need(dut.s_bvalid && dut.s_bid == id && dut.s_bresp == resp, "wrong held original B");
    }

    void take_b(unsigned p, unsigned id, unsigned resp) {
        dut.s_bready = 1;
        dut.eval();
        expect_b(id, resp);
        need(dut.m_bready == bit(p), "public B paid wrong engine");
        tick();
        dut.m_bvalid &= ~bit(p);
        dut.s_bready = 0;
        dut.eval();
        need(!(dut.write_owned & bit(p)), "old B did not free the precise original ID");
    }

    void ordered_overlap() {
        reset("two original AW owners, FIFO W, earlier held genuine B", false);
        dut.m_awready = dut.m_wready = 3;
        aw(kBulk, kA, 1, 0x2400);
        w(data(10), UINT64_MAX, true); // deliberately early WLAST for a 2-record AW
        for (unsigned i = 0; i < 4; ++i) {
            need(!dut.s_awready && !dut.m_awvalid && !dut.s_wready && !dut.m_wvalid,
                 "closed mount or early W leaked into a private engine");
            tick();
        }
        dut.fresh_allow = 1;
        take_aw(kBulk);
        dut.m_wready = 2; // independent younger scalar is already writable
        aw(kScalar, kB, 0, 0x25f8);
        take_aw(kScalar);
        for (unsigned i = 0; i < 5; ++i) {
            need(dut.write_owned == 3 && dut.m_wvalid == 1 && !dut.s_wready && !dut.w_head_profile,
                 "younger ready scalar engine took older stalled W");
            tick();
        }
        dut.m_wready = 3;
        take_w(kBulk);
        need(dut.write_owned == 3 && dut.w_head_valid && !dut.w_head_profile,
             "early WLAST popped ownership");
        w(data(30), 0xf0f0aa555a5affffULL, false);
        take_w(kBulk);
        need(dut.write_owned == 3 && dut.w_head_profile, "real second bulk W did not advance FIFO");
        w(data(47), 0x5300000000000000ULL, true);
        take_w(kScalar);
        need(!dut.w_head_valid && dut.write_owned == 3, "W completion incorrectly released original B IDs");
        b(kScalar, kB, kOkay);
        expect_b(kB, kOkay);
        tick();
        b(kBulk, kA, kSlverr); // preferred older B appears after host already sees scalar
        for (unsigned i = 0; i < 5; ++i) {
            expect_b(kB, kOkay);
            need(!dut.m_bready, "older engine bypassed the held original scalar B");
            tick();
        }
        take_b(kScalar, kB, kOkay);
        aw(kScalar, kA, 0, 0x2678);
        for (unsigned i = 0; i < 4; ++i) {
            expect_b(kA, kSlverr);
            need(!dut.s_awready && !dut.m_awvalid && dut.write_owned == 1,
                 "same full ID renewed through alternate free profile");
            tick();
        }
        dut.s_bready = 1;
        dut.eval();
        need(!dut.s_awready && !dut.m_awvalid && dut.m_bready == 1,
             "same full ID reused its original B edge");
        take_b(kBulk, kA, kSlverr);
        take_aw(kScalar);
        w(data(81), 0, true);
        take_w(kScalar);
        b(kScalar, kA, kDecerr);
        take_b(kScalar, kA, kDecerr);
        need(aw_paid == std::array<unsigned, 2>{1, 2} && w_paid == std::array<unsigned, 2>{2, 2}
             && b_paid == std::array<unsigned, 2>{1, 2} && !dut.write_protocol_fault,
             "AW/W/B observed private totals or original error semantics changed");
    }

    void simultaneous_edges() {
        reset("last old W plus different AW; later old B plus different AW");
        dut.m_awready = dut.m_wready = 3;
        aw(kScalar, kB, 0, 0x2000);
        take_aw(kScalar);
        aw(kBulk, kA, 0, 0x2200);
        w(data(2), 0xff, true);
        need(dut.s_awready && dut.s_wready && dut.m_awvalid == 1 && dut.m_wvalid == 2,
             "true simultaneous old W and new AW selected wrong profiles");
        tick();
        dut.s_wvalid = dut.s_awvalid = 0;
        dut.eval();
        need(dut.write_owned == 3 && dut.w_head_valid && !dut.w_head_profile,
             "simultaneous append/pop lost the correct next head");
        w(data(3), UINT64_MAX, true);
        take_w(kBulk);
        b(kBulk, kA, kOkay);
        take_b(kBulk, kA, kOkay);
        aw(kBulk, kC, 0, 0x2240);
        b(kScalar, kB, kOkay);
        dut.s_bready = 1;
        dut.eval();
        need(dut.s_awready && dut.m_awvalid == 1 && dut.m_bready == 2 && !dut.m_wvalid,
             "different AW and actual old B cannot independently settle");
        tick();
        dut.s_bready = dut.s_awvalid = dut.m_bvalid = 0;
        dut.eval();
        need(dut.write_owned == 1 && dut.w_head_valid && !dut.w_head_profile,
             "simultaneous different B and AW reused wrong ownership");
        w(data(4), UINT64_MAX, true);
        take_w(kBulk);
        b(kBulk, kC, kOkay);
        take_b(kBulk, kC, kOkay);
        need(!dut.write_owned && !dut.w_head_valid && !dut.write_protocol_fault,
             "simultaneous sequences did not retire cleanly");
    }

    void maximum_declared_w() {
        reset("full 9-bit retained count through original reject");
        dut.m_awready = dut.m_wready = 3;
        aw(kScalar, kB, 255, 0x2178);
        take_aw(kScalar);
        dut.fresh_allow = 0; // old accepted W must still drain
        for (unsigned i = 0; i < 256; ++i) {
            w(data(i), i % 2 ? 0 : 0x5500000000000000ULL, i == 0);
            take_w(kScalar);
            need(dut.write_owned == 2 && bool(dut.w_head_valid) == (i != 255),
                 "declared AWLEN+1 count truncated or used arbitrary WLAST");
        }
        b(kScalar, kB, kSlverr);
        take_b(kScalar, kB, kSlverr);
        need(w_paid[kScalar] == 256 && !dut.write_protocol_fault, "original reject drain mutated");
    }

    void early_b() {
        reset("same-edge final W plus premature exact B; genuine peer stays held");
        dut.m_awready = dut.m_wready = 3;
        aw(kBulk, kA, 0, 0x2000);
        take_aw(kBulk);
        aw(kScalar, kB, 0, 0x21f8);
        take_aw(kScalar);
        w(data(8), UINT64_MAX, true);
        take_w(kBulk);
        b(kBulk, kA, kOkay);
        expect_b(kA, kOkay);
        tick(); // actual original B is held before the peer's malformed offer
        w(data(9), 0x7100000000000000ULL, true);
        b(kScalar, kB, kOkay);
        expect_b(kA, kOkay);
        need(dut.write_fault_now && !dut.write_protocol_fault && !dut.m_bready && dut.s_wready,
             "pre-edge unowned B did not diagnose while allowing old final W");
        take_w(kScalar);
        expect_b(kA, kOkay);
        need(!dut.write_fault_now && dut.write_protocol_fault && dut.write_owned == 3,
             "bad previously refused head was not sticky after real last W");
        take_b(kBulk, kA, kOkay);
        dut.s_bready = 1;
        dut.eval();
        need(!dut.s_bvalid && !dut.m_bready && dut.write_owned == 2 && !dut.w_head_valid,
             "same older premature B became payable after W");
        tick();
    }

    void orphan_b() {
        reset("current purely unowned B stops previously unoffered AW");
        dut.m_awready = 3;
        aw(kScalar, kB, 0, 0x2178);
        b(kScalar, kB, kOkay);
        need(dut.write_fault_now && !dut.m_awvalid && !dut.s_awready && !dut.m_bready,
             "current unissued B allowed a fresh new AW");
        tick();

        reset("actual held AW survives current orphan B; bad head cannot upgrade");
        aw(kScalar, kB, 0, 0x2178);
        need(dut.m_awvalid == 2 && !dut.s_awready, "first true original AW wasn't exposed and held");
        tick();
        dut.fresh_allow = 0;
        dut.m_awready = 2;
        b(kScalar, kB, kOkay);
        need(dut.write_fault_now && dut.m_awvalid == 2 && dut.s_awready && !dut.s_wready,
             "held AW withdrawn or B from its same actual edge considered owned");
        take_aw(kScalar);
        dut.m_wready = 2;
        w(data(9), 0x7100000000000000ULL, true);
        take_w(kScalar);
        dut.s_bready = 1;
        dut.eval();
        need(dut.write_protocol_fault && dut.write_owned == 2 && !dut.s_bvalid && !dut.m_bready,
             "same held orphan B upgraded after real AW and W");
        tick();
    }
};
} // namespace

int main(int argc, char** argv) {
    try {
        Model m;
        m.ctx.commandArgs(argc, argv);
        m.ctx.assertOn(true);
        const std::string mode = argc == 2 ? argv[1] : "";
        if (mode == "--early-b")
            m.early_b();
        else if (mode == "--orphan-b")
            m.orphan_b();
        else if (argc == 1) {
            m.ordered_overlap();
            m.simultaneous_edges();
            m.maximum_declared_w();
            m.early_b();
            m.orphan_b();
        } else
            throw std::runtime_error("unknown unit mode");
        m.dut.final();
        std::cout << "P108_WRITE_PAIR_UNIT PASS checks=" << m.checks << " cycles=" << m.cycles
                  << " cases=" << m.cases << '\n';
    } catch (const std::exception& e) {
        std::cerr << "P108_WRITE_PAIR_UNIT FAIL " << e.what() << '\n';
        return 1;
    }
    return 0;
}
