// SPDX-License-Identifier: Apache-2.0
//
// Unit test of the mixed profile dispatcher. m_* stimuli exercise the
// exact RTL handshakes at the original engine boundary; no stock AXI
// engine, HBM controller, PHY, or other mounted hardware is modeled here.
#include "VVX_hbm3e_axi_mixed_profile_dispatch.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
using Beat = std::array<uint32_t, 16>;
constexpr unsigned kBulk = 0, kScalar = 1;
constexpr unsigned kBulkSize = 6, kScalarSize = 3, kIncr = 1;
constexpr unsigned kOkay = 0, kSlverr = 2;
constexpr unsigned kA = 0xe2, kB = 0x21, kC = 0x62;

enum Channels { Aw, W, B, Ar, R, ChannelsCount };

Beat bytes(uint32_t seed) {
    Beat b{};
    for (unsigned i = 0; i < b.size(); ++i)
        b[i] = (seed * 0x1111u + 0x3815u * i) ^ 0x93ab5872u;
    return b;
}

Beat scalar(uint32_t seed) {
    Beat b{};
    b[14] = seed;
    b[15] = seed ^ 0x0e7242bdu;
    return b;
}

template<class T> void pack(T& bus, const Beat& b, unsigned profile = 0) {
    for (unsigned i = 0; i < b.size(); ++i)
        bus[profile * b.size() + i] = b[i];
}

template<class T> Beat unpack(const T& bus, unsigned profile = 0) {
    Beat b{};
    for (unsigned i = 0; i < b.size(); ++i)
        b[i] = bus[profile * b.size() + i];
    return b;
}

unsigned mask(unsigned profile) { return 1u << profile; }

unsigned field(unsigned packed, unsigned shift, unsigned width) {
    return (packed >> shift) & ((1u << width) - 1);
}

unsigned insert(unsigned packed, unsigned value, unsigned shift, unsigned width) {
    return (packed & ~(((1u << width) - 1) << shift)) | (value << shift);
}

struct Model {
    VerilatedContext context;
    VVX_hbm3e_axi_mixed_profile_dispatch dut{&context};
    std::array<std::array<unsigned, 2>, ChannelsCount> taken{};
    unsigned checks = 0, cycles = 0, cases = 0;
    std::string phase;

    void need(bool ok, const char* msg) {
        ++checks;
        if (!ok)
            throw std::runtime_error(phase + " cycle " + std::to_string(cycles) + ": " + msg);
    }

    void sample_edges() {
        const std::array<unsigned, ChannelsCount> actual{
            unsigned(dut.m_awvalid & dut.m_awready), unsigned(dut.m_wvalid & dut.m_wready),
            unsigned(dut.m_bvalid & dut.m_bready), unsigned(dut.m_arvalid & dut.m_arready),
            unsigned(dut.m_rvalid & dut.m_rready)
        };
        const std::array<bool, ChannelsCount> public_take{
            bool(dut.s_awvalid && dut.s_awready), bool(dut.s_wvalid && dut.s_wready),
            bool(dut.s_bvalid && dut.s_bready), bool(dut.s_arvalid && dut.s_arready),
            bool(dut.s_rvalid && dut.s_rready)
        };
        for (unsigned ch = 0; ch < ChannelsCount; ++ch) {
            need(actual[ch] != 3 && bool(actual[ch]) == public_take[ch],
                 "public handshake did not equal exactly one private engine handshake");
            for (unsigned p = 0; p < 2; ++p)
                taken[ch][p] += (actual[ch] & mask(p)) != 0;
        }
        if (dut.m_awvalid)
            need(dut.m_awaddr == dut.s_awaddr && dut.m_awid == dut.s_awid && dut.m_awlen == dut.s_awlen
                 && dut.m_awsize == dut.s_awsize && dut.m_awburst == dut.s_awburst
                 && dut.m_awlock == dut.s_awlock, "original AW payload changed");
        if (dut.m_arvalid)
            need(dut.m_araddr == dut.s_araddr && dut.m_arid == dut.s_arid && dut.m_arlen == dut.s_arlen
                 && dut.m_arsize == dut.s_arsize && dut.m_arburst == dut.s_arburst
                 && dut.m_arlock == dut.s_arlock, "original AR payload changed");
        if (dut.m_wvalid)
            need(unpack(dut.m_wdata) == unpack(dut.s_wdata) && dut.m_wstrb == dut.s_wstrb
                 && dut.m_wlast == dut.s_wlast, "original W strobe, WLAST or data was filtered");
        if (public_take[B]) {
            const unsigned p = actual[B] == 2;
            need(dut.s_bid == field(dut.m_bid, p * 8, 8)
                 && dut.s_bresp == field(dut.m_bresp, p * 2, 2), "B was not the original paid tuple");
        }
        if (public_take[R]) {
            const unsigned p = actual[R] == 2;
            need(dut.s_rid == field(dut.m_rid, p * 8, 8)
                 && dut.s_rresp == field(dut.m_rresp, p * 2, 2)
                 && !!dut.s_rlast == !!(dut.m_rlast & mask(p))
                 && unpack(dut.s_rdata) == unpack(dut.m_rdata, p), "R was not the original paid tuple");
        }
    }

    void tick() {
        dut.clk = 0;
        dut.eval();
        if (!dut.reset)
            sample_edges();
        context.timeInc(1);
        dut.clk = 1;
        dut.eval();
        context.timeInc(1);
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    void reset(const char* name, bool mounted = true) {
        phase = name;
        ++cases;
        taken = {};
        dut.reset = 1;
        dut.media_open = 0;
        dut.s_awvalid = dut.s_arvalid = dut.s_wvalid = 0;
        dut.s_awaddr = dut.s_araddr = 0;
        dut.s_awid = dut.s_awlen = dut.s_awsize = dut.s_awburst = dut.s_awlock = 0;
        dut.s_arid = dut.s_arlen = dut.s_arsize = dut.s_arburst = dut.s_arlock = 0;
        pack(dut.s_wdata, Beat{});
        dut.s_wstrb = dut.s_wlast = dut.s_bready = dut.s_rready = 0;
        dut.m_awready = dut.m_wready = dut.m_arready = 0;
        dut.m_bvalid = dut.m_bid = dut.m_bresp = 0;
        dut.m_rvalid = dut.m_rid = dut.m_rlast = dut.m_rresp = 0;
        pack(dut.m_rdata, Beat{}, kBulk);
        pack(dut.m_rdata, Beat{}, kScalar);
        tick();
        tick();
        dut.reset = 0;
        dut.media_open = mounted;
        dut.eval();
        need(!dut.write_owned && !dut.read_owned && !dut.dispatch_protocol_fault, "old ownership after reset");
    }

    void ar(unsigned id, unsigned size, unsigned len, uint64_t addr) {
        dut.s_arid = id;
        dut.s_arsize = size;
        dut.s_arlen = len;
        dut.s_araddr = addr;
        dut.s_arburst = kIncr;
        dut.s_arvalid = 1;
        dut.eval();
    }

    void take_ar(unsigned profile) {
        dut.eval();
        need(dut.s_arvalid && dut.s_arready && dut.m_arvalid == mask(profile)
             && (dut.m_arready & mask(profile)), "requested original AR was not jointly accepted");
        tick();
        dut.s_arvalid = 0;
        dut.eval();
    }

    void put_r(unsigned p, unsigned id, bool last, const Beat& payload, unsigned resp = kOkay) {
        dut.m_rvalid |= mask(p);
        dut.m_rid = insert(dut.m_rid, id, p * 8, 8);
        dut.m_rresp = insert(dut.m_rresp, resp, p * 2, 2);
        dut.m_rlast = insert(dut.m_rlast, last, p, 1);
        pack(dut.m_rdata, payload, p);
        dut.eval();
    }

    void check_r(unsigned id, bool last, const Beat& payload, unsigned resp = kOkay) {
        need(dut.s_rvalid && dut.s_rid == id && bool(dut.s_rlast) == last
             && dut.s_rresp == resp && unpack(dut.s_rdata) == payload,
             "selected original R changed data/status/ID/LAST");
    }

    void take_r(unsigned p, unsigned id, bool last, const Beat& payload, unsigned resp = kOkay) {
        dut.s_rready = 1;
        dut.eval();
        check_r(id, last, payload, resp);
        need(dut.m_rready == mask(p), "wrong original R port took credit");
        tick();
        dut.m_rvalid &= ~mask(p);
        dut.s_rready = 0;
        dut.eval();
    }

    void aw(unsigned id, unsigned size, unsigned len, uint64_t addr) {
        dut.s_awid = id;
        dut.s_awsize = size;
        dut.s_awlen = len;
        dut.s_awaddr = addr;
        dut.s_awburst = kIncr;
        dut.s_awvalid = 1;
        dut.eval();
    }

    void take_aw(unsigned profile) {
        dut.eval();
        need(dut.s_awvalid && dut.s_awready && dut.m_awvalid == mask(profile)
             && (dut.m_awready & mask(profile)), "requested original AW was not jointly accepted");
        tick();
        dut.s_awvalid = 0;
        dut.eval();
        need(dut.write_owned && dut.write_profile == profile, "write route not booked from original AW");
    }

    void w(const Beat& data, uint64_t enables, bool last) {
        dut.s_wvalid = 1;
        pack(dut.s_wdata, data);
        dut.s_wstrb = enables;
        dut.s_wlast = last;
        dut.eval();
    }

    void take_w(unsigned profile) {
        dut.eval();
        need(dut.s_wvalid && dut.s_wready && dut.m_wvalid == mask(profile)
             && (dut.m_wready & mask(profile)), "owned original W did not use AW-selected profile");
        tick();
        dut.s_wvalid = 0;
        dut.eval();
    }

    void put_b(unsigned p, unsigned id, unsigned resp) {
        dut.m_bvalid |= mask(p);
        dut.m_bid = insert(dut.m_bid, id, p * 8, 8);
        dut.m_bresp = insert(dut.m_bresp, resp, p * 2, 2);
        dut.eval();
    }

    void take_b(unsigned p, unsigned id, unsigned resp) {
        dut.s_bready = 1;
        dut.eval();
        need(dut.s_bvalid && dut.s_bid == id && dut.s_bresp == resp
             && dut.m_bready == mask(p) && !dut.s_awready && !dut.m_awvalid,
             "wrong B or new AW used prior original B edge");
        tick();
        dut.m_bvalid &= ~mask(p);
        dut.s_bready = 0;
        dut.eval();
        need(!dut.write_owned && !dut.s_bvalid, "accepted original B did not clear exactly one owner");
    }

    void cold() {
        reset("closed mount with real valid offers", false);
        dut.m_awready = dut.m_wready = dut.m_arready = 3;
        aw(kA, kBulkSize, 0, 0x2000);
        ar(kB, kScalarSize, 0, 0x2200);
        w(bytes(3), UINT64_MAX, true);
        for (unsigned i = 0; i < 5; ++i) {
            need(!dut.s_awready && !dut.s_wready && !dut.s_arready && !dut.m_awvalid
                 && !dut.m_wvalid && !dut.m_arvalid && !dut.s_bvalid && !dut.s_rvalid,
                 "closed mount paid or exposed host traffic");
            tick();
        }
        need(taken == decltype(taken){}, "cold traffic reached a private engine");
    }

    void read_mixed() {
        reset("two bulk owners, genuine scalar R hold and cross-profile RID fence");
        const Beat a0 = bytes(3), a1 = bytes(7), b = bytes(33), c = scalar(391), later = scalar(0x47);
        dut.m_arready = 3;
        ar(kA, kBulkSize, 1, 0x2000);
        take_ar(kBulk);
        ar(kB, kBulkSize, 0, 0x2080);
        take_ar(kBulk);
        ar(kC, kScalarSize, 0, 0x20f8);
        take_ar(kScalar);
        need(dut.read_owned == 7 && taken[Ar] == std::array<unsigned, 2>{2, 1},
             "two independently live original bulk IDs and a scalar were not booked");
        dut.m_arready = 0;
        put_r(kScalar, kC, true, c);
        check_r(kC, true, c);
        tick();
        put_r(kBulk, kA, false, a0); // preferred actual contender after scalar was exposed
        for (unsigned i = 0; i < 4; ++i) {
            check_r(kC, true, c);
            need(!dut.m_rready && taken[R] == std::array<unsigned, 2>{}, "held scalar response paid early");
            tick();
        }
        ar(kA, kScalarSize, 0, 0x2178);
        take_r(kScalar, kC, true, c);
        dut.m_arready = mask(kScalar);
        dut.eval();
        need(dut.read_owned == 3 && !dut.s_arready && !dut.m_arvalid,
             "same full RID bypassed older bulk with a free scalar engine");
        take_r(kBulk, kA, false, a0);
        need(dut.read_owned == 3 && !dut.s_arready && !dut.m_arvalid,
             "nonfinal bulk beat released cross-profile RID");
        put_r(kBulk, kA, true, a1);
        dut.s_rready = 1;
        dut.eval();
        need(!dut.s_arready && !dut.m_arvalid && dut.m_rready == mask(kBulk),
             "same RID reused the accepted old RLAST edge");
        take_r(kBulk, kA, true, a1);
        need(dut.read_owned == 2 && dut.s_arready && dut.m_arvalid == 2,
             "old RLAST failed to permit actual later scalar same-RID AR");
        take_ar(kScalar);
        need(dut.read_owned == 6, "scalar reused wrong reservation");
        put_r(kScalar, kA, true, later);
        take_r(kScalar, kA, true, later);
        put_r(kBulk, kB, true, b);
        take_r(kBulk, kB, true, b);
        need(!dut.read_owned && !dut.dispatch_protocol_fault
             && taken[Ar] == std::array<unsigned, 2>{2, 2} && taken[R] == std::array<unsigned, 2>{3, 2},
             "mixed original read ownership or exact beat totals did not reconcile");
    }

    void write_mixed() {
        reset("early W denied; scalar original B holds same-ID later bulk AW");
        dut.m_awready = dut.m_wready = 3;
        w(scalar(239), 0x5500000000000000ULL, true);
        for (unsigned i = 0; i < 4; ++i) {
            need(!dut.s_wready && !dut.m_wvalid && !dut.write_owned,
                 "early W spilled into ready scalar or bulk slot before AW");
            tick();
        }
        aw(kA, kScalarSize, 0, 0x2238);
        need(!dut.s_wready && !dut.m_wvalid, "original AW same edge gave early W a route");
        take_aw(kScalar);
        take_w(kScalar);
        put_b(kScalar, kA, kOkay);
        aw(kA, kBulkSize, 1, 0x2280);
        w(bytes(7), UINT64_MAX, true); // deliberately early WLAST on 2-beat AW
        for (unsigned i = 0; i < 4; ++i) {
            need(dut.s_bvalid && dut.s_bid == kA && dut.s_bresp == kOkay
                 && !dut.m_bready && !dut.s_awready && !dut.m_awvalid && !dut.s_wready && !dut.m_wvalid,
                 "held original scalar B changed or gave late bulk AW/W an owner");
            tick();
        }
        take_b(kScalar, kA, kOkay);
        need(!dut.s_wready && !dut.m_wvalid, "held bulk W accepted before its actual AW");
        take_aw(kBulk);
        take_w(kBulk);
        w(bytes(19), UINT64_MAX, false); // drain original declared packet, do not repair WLAST
        take_w(kBulk);
        put_b(kBulk, kA, kSlverr);
        take_b(kBulk, kA, kSlverr);
        need(taken[Aw] == std::array<unsigned, 2>{1, 1} && taken[W] == std::array<unsigned, 2>{2, 1}
             && taken[B] == std::array<unsigned, 2>{1, 1} && !dut.dispatch_protocol_fault,
             "genuine original write receipt totals were not preserved");
    }

    void maximum_reject_train() {
        reset("maximum inherited scalar rejected read train");
        dut.m_arready = 3;
        ar(kC, kScalarSize, 255, 0x2ff8);
        take_ar(kScalar);
        for (unsigned i = 0; i < 256; ++i) {
            put_r(kScalar, kC, i == 255, Beat{}, kSlverr);
            take_r(kScalar, kC, i == 255, Beat{}, kSlverr);
            need(dut.read_owned == (i == 255 ? 0 : 4), "9-bit ARLEN+1 count truncated or released early");
        }
        need(taken[R][kScalar] == 256 && !dut.dispatch_protocol_fault, "reject-train response count changed");
    }

    void bad_last(bool early) {
        reset(early ? "early LAST refuses real returned head" : "late LAST refuses real returned head");
        dut.m_arready = 3;
        ar(kA, kBulkSize, early ? 1 : 0, 0x2000);
        take_ar(kBulk);
        ar(kC, kScalarSize, 0, 0x20f8);
        take_ar(kScalar);
        if (early) {
            put_r(kScalar, kC, true, scalar(91));
            check_r(kC, true, scalar(91));
            tick(); // expose and hold this honest peer BEFORE new malformed bulk LAST
        } else {
            dut.s_rready = 1;
        }
        put_r(kBulk, kA, early, bytes(71));
        need((early ? dut.s_rvalid && dut.s_rid == kC : !dut.s_rvalid)
             && !dut.m_rready && dut.read_owned == 5, "bad LAST reached either transfer edge");
        tick();
        need(dut.dispatch_protocol_fault && !dut.m_rready, "bad LAST did not retain and diagnose debt");
        if (early)
            check_r(kC, true, scalar(91));
        else
            put_r(kScalar, kC, true, scalar(91));
        take_r(kScalar, kC, true, scalar(91));
        need(dut.read_owned == 1 && taken[R][kBulk] == 0 && !dut.s_rvalid && !dut.m_rready,
             "uncorrupted peer could not settle, or old bad head spent debt");
        ar(kB, kBulkSize, 0, 0x2080);
        for (unsigned i = 0; i < 3; ++i) {
            need(!dut.s_arready && !dut.m_arvalid && dut.read_owned == 1,
                 "sticky diagnostic did not defer new addresses");
            tick();
        }
    }

    void held_b_peer_fault() {
        reset("foreign peer B never retracts an authentic held scalar B");
        dut.m_awready = dut.m_wready = 3;
        aw(kA, kScalarSize, 0, 0x2238);
        take_aw(kScalar);
        w(scalar(8), 0xff00000000000000ULL, true);
        take_w(kScalar);
        put_b(kScalar, kA, kOkay);
        need(dut.s_bvalid && !dut.m_bready, "real scalar B was not first held");
        tick();
        put_b(kBulk, kA, kSlverr);
        for (unsigned i = 0; i < 3; ++i) {
            need(dut.s_bvalid && dut.s_bid == kA && dut.s_bresp == kOkay && !dut.m_bready,
                 "foreign peer changed actual older scalar B");
            tick();
        }
        need(dut.dispatch_protocol_fault, "foreign peer was not diagnosed");
        take_b(kScalar, kA, kOkay);
        need(taken[B][kScalar] == 1 && taken[B][kBulk] == 0, "foreign peer B spent older write");
    }

    void premature_b() {
        reset("invalid held B must not acquire authority after W");
        dut.m_awready = dut.m_wready = 3;
        aw(kA, kScalarSize, 0, 0x2238);
        take_aw(kScalar);
        dut.s_bready = 1;
        put_b(kScalar, kA, kOkay);
        need(!dut.s_bvalid && !dut.m_bready, "premature B initially consumed");
        tick();
        need(dut.dispatch_protocol_fault && dut.write_owned, "premature B not diagnosed");
        w(scalar(8), 0xff00000000000000ULL, true);
        take_w(kScalar);
        need(dut.write_owned && !dut.s_bvalid && !dut.m_bready && taken[B][kScalar] == 0,
             "premature held B acquired authority after owed W");
    }

    void prior_unowned_r() {
        reset("unowned held R must not acquire authority after an irrevocable AR");
        ar(kA, kScalarSize, 0, 0x2238);
        need(dut.m_arvalid == 2 && !dut.s_arready, "old AR offer was not first held");
        tick();
        dut.s_rready = 1;
        put_r(kScalar, kA, true, scalar(98));
        need(!dut.s_rvalid && !dut.m_rready, "unowned R initially consumed");
        tick();
        need(dut.dispatch_protocol_fault && dut.m_arvalid == 2, "old held AR withdrawn on R diagnostic");
        dut.m_arready = 2;
        take_ar(kScalar);
        need(dut.read_owned == 4 && !dut.s_rvalid && !dut.m_rready && taken[R][kScalar] == 0,
             "unowned held R acquired authority after owed AR");
    }
};
} // namespace

int main(int argc, char** argv) {
    try {
        Model t;
        t.context.commandArgs(argc, argv);
        t.context.assertOn(true);
        const std::string mode = argc == 2 ? argv[1] : "";
        if (mode == "--premature-b")
            t.premature_b();
        else if (mode == "--prior-unowned-r")
            t.prior_unowned_r();
        else if (argc == 1) {
            t.cold();
            t.read_mixed();
            t.write_mixed();
            t.maximum_reject_train();
            t.bad_last(true);
            t.bad_last(false);
            t.held_b_peer_fault();
            t.premature_b();
            t.prior_unowned_r();
        } else
            throw std::runtime_error("unknown unit mode");
        t.dut.final();
        std::cout << "P107_MIXED_DISPATCH_UNIT PASS checks=" << t.checks
                  << " cycles=" << t.cycles << " cases=" << t.cases << '\n';
    } catch (const std::exception& e) {
        std::cerr << "P107_MIXED_DISPATCH_UNIT FAIL " << e.what() << '\n';
        return 1;
    }
    return 0;
}
