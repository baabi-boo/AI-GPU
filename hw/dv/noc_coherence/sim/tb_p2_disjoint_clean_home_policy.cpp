// SPDX-License-Identifier: Apache-2.0
#include "Vtb_p2_disjoint_clean_home_policy.h"
#include "verilated.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <set>
#include <vector>

namespace {
using U = std::uint64_t;
constexpr U Ceiling = U{1} << 32;
constexpr U LastPa = (U{1} << 48) - 1;
constexpr unsigned GetS = 1, PutS = 4;  // Frozen stock wire opcodes.
struct Window { U first, end; };
struct Profile {
    const char* name;
    Window h0, h1;
    unsigned grant0, grant1;
    bool pair_ok;
    std::vector<U> permitted_beats;
};

const std::array<Profile, 16> profiles{{
    {"canonical", {0x2000,0x2100}, {0xffffff00,Ceiling}, 1,6,true,
     {0x2000,0x2080,0xffffff40,0xffffffc0}},
    {"equal-grant-numbers", {0x2000,0x2100}, {0xffffff00,Ceiling}, 5,5,true,
     {0x2000,0x2080,0xffffff40,0xffffffc0}},
    {"touching", {0x2000,0x2100}, {0x2100,0x2200}, 1,6,true,
     {0x2000,0x2080,0x2140,0x21c0}},
    {"reversed-address-order", {0xfffffe00,0xffffff00}, {0x2100,0x2200}, 6,1,true,
     {0xfffffe00,0xfffffe80,0x2140,0x21c0}},
    {"pair-ok-no-hash-match", {0xffffff00,Ceiling}, {0x2000,0x2100}, 1,6,true,{}},
    {"hash-hole", {0x2000,0x2300}, {0xffffff00,Ceiling}, 1,6,true,
     {0x2000,0x2080,0x2200,0x2280,0xffffff40,0xffffffc0}},
    {"page-exclusive-end", {0x2000,0x2100}, {0x2f80,0x3000}, 1,6,true,
     {0x2000,0x2080,0x2fc0}},
    {"partial-overlap", {0x2000,0x2100}, {0x2080,0x2180}, 1,6,false,{}},
    {"contained-overlap", {0x2000,0x2200}, {0x2080,0x2100}, 1,6,false,{}},
    {"empty", {0x2000,0x2000}, {0xffffff00,Ceiling}, 1,6,false,{}},
    {"descending", {0x2100,0x2000}, {0xffffff00,Ceiling}, 1,6,false,{}},
    {"half-line-base", {0x2040,0x2100}, {0xffffff00,Ceiling}, 1,6,false,{}},
    {"half-line-end", {0x2000,0x20c0}, {0xffffff00,Ceiling}, 1,6,false,{}},
    {"cross-page", {0x2000,0x2100}, {0x2f80,0x3080}, 1,6,false,{}},
    {"past-physical-ceiling", {0x2000,0x2100}, {0xffffff00,Ceiling+128}, 1,6,false,{}},
    {"pa-width-wrap", {0x2000,0x2100}, {LastPa-127,0}, 1,6,false,{}}
}};

// Two 48-bit windows: home 0 occupies the low bits of the three-word ABI.
template <class W> void pack(W& p, U h0, U h1) {
    p[0] = std::uint32_t(h0);
    p[1] = std::uint32_t(h0 >> 32) | (std::uint32_t(h1 & 0xffff) << 16);
    p[2] = std::uint32_t(h1 >> 16);
}

std::set<U> addresses(const Profile& p) {
    std::set<U> a{0, 0x1f80, 0x2000, 0x2040, 0x2080, 0x2100, 0x2140, 0x2200,
                  0x2280, 0x2fc0, 0xffffff40, 0xffffff80, 0xffffffc0,
                  Ceiling, Ceiling+64, Ceiling+0x2000, Ceiling+0xffffffc0,
                  LastPa-127, LastPa-63, LastPa};
    for (const auto w : {p.h0,p.h1}) {
        for (U x : {w.first,w.end}) {
            a.insert(x);
            if (x != 0) a.insert(x-1);
            if (x >= 64) a.insert(x-64);
            if (x < LastPa) a.insert(x+1);
        }
        // All 64B-aligned offers in these bounded windows, plus bad offsets.
        if (w.end > w.first && w.end - w.first <= 4096) {
            for (U x = w.first & ~U{63}; x < w.end; x += 64) {
                a.insert(x);
                a.insert(x+1);
                a.insert(x+63);
            }
        }
    }
    return a;
}
}  // namespace

int main(int argc, char** argv) {
    VerilatedContext context;
    context.commandArgs(argc,argv);
    Vtb_p2_disjoint_clean_home_policy dut{&context};
    U vectors = 0, allowed_vectors = 0;
    for (const Profile& p : profiles) {
        pack(dut.base_in,p.h0.first,p.h1.first);
        pack(dut.limit_in,p.h0.end,p.h1.end);
        dut.grants = (p.grant1 << 3) | p.grant0;
        U matched = 0;
        const std::set<U> a_set = addresses(p);
        for (U a : a_set) {
            const bool beat = std::find(p.permitted_beats.begin(),p.permitted_beats.end(),a)
                              != p.permitted_beats.end();
            const unsigned hash = unsigned(((a >> 8) ^ (a >> 12) ^ (a >> 17)) & 1);
            dut.addr = a;
            for (unsigned h=0; h<2; ++h) for (unsigned op=0; op<32; ++op)
            for (unsigned m=0; m<4; ++m) for (unsigned part=0; part<8; ++part) {
                dut.actual_home=h; dut.op=op; dut.mask=m; dut.part=part;
                dut.eval();
                const bool expect = p.pair_ok && beat && h==hash && m==(1u<<h)
                    && part==(h ? p.grant1 : p.grant0) && (op==GetS || op==PutS);
                if (dut.pair_valid != p.pair_ok || dut.actual_hash_home != hash
                    || dut.actual_home_mask != (1u<<h) || dut.allowed != expect || !dut.static_witness) {
                    std::cerr << "FAIL p2_disjoint_clean_home_policy " << p.name
                              << " addr=0x" << std::hex << a << std::dec << " home=" << h
                              << " op=" << op << " mask=" << m << " part=" << part
                              << " pair=" << unsigned(dut.pair_valid) << '/' << p.pair_ok
                              << " hash=" << unsigned(dut.actual_hash_home) << '/' << hash
                              << " home_mask=" << unsigned(dut.actual_home_mask) << '/' << (1u<<h)
                              << " allowed=" << unsigned(dut.allowed) << '/' << expect
                              << " static=" << unsigned(dut.static_witness) << '\n';
                    return 1;
                }
                ++vectors;
                if (dut.allowed) ++matched;
            }
        }
        if (matched != 2*p.permitted_beats.size()) {
            std::cerr << "FAIL p2_disjoint_clean_home_policy incomplete whitelist coverage " << p.name << '\n';
            return 1;
        }
        allowed_vectors += matched;
    }
    dut.final();
    std::cout << "PASS p2_disjoint_clean_home_policy profiles=" << profiles.size()
              << " vectors=" << vectors << " allowed_vectors=" << allowed_vectors << '\n';
    return 0;
}
