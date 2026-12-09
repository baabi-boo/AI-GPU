// SPDX-License-Identifier: Apache-2.0
// Host PHY-media pin model only. No stock ECC or physical-media claim here.
#include "dxa_hbm_phy_media.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

namespace sim = vortex::dxa::sim;
namespace {

using Media = sim::PhyMedia;
using Op = sim::PhyOp;
unsigned checks = 0, cases = 0;
const char* subject = "";

void test(const char* name) {
    subject = name;
    ++cases;
}

void expect(bool ok, const char* statement, int line) {
    ++checks;
    if (!ok) {
        std::fprintf(stderr, "%s:%d: %s\n", subject, line, statement);
        std::exit(1);
    }
}
#define CHECK(x) expect((x), #x, __LINE__)

sim::Codeword bytes(std::uint8_t seed) {
    sim::Codeword b{};
    for (std::size_t i=0; i<b.size(); ++i)
        b[i]=static_cast<std::uint8_t>(seed+43u*i);
    return b;
}

sim::MediaConfig layout() {
    sim::MediaConfig cfg{};
    cfg.lanes=2;
    cfg.latency=3;
    cfg.windows={{{0x200,0x380,true,false},{0x180,0x200,false,true},
                  {0x400,0x480,true,true},{0x480,0x500,false,false}}};
    return cfg;
}

void tick(Media& m, unsigned n=1) {
    for (unsigned i=0; i<n; ++i)
        CHECK(m.advance());
}

void activate(Media& m, std::size_t lane, std::uint8_t bank=0, std::uint16_t row=0) {
    CHECK(m.accept(lane,{Op::activate,bank,row,0,0}));
    CHECK(!m.completion(lane) && !m.ready(lane));
}

void read(Media& m, std::size_t lane, std::uint8_t token, std::uint8_t col=4,
          std::uint8_t bank=0, std::uint16_t row=0) {
    CHECK(m.ready(lane) && m.accept(lane,{Op::read,bank,row,col,token}));
    CHECK(!m.ready(lane) && !m.completion(lane));
}

void result(const Media& m, std::size_t lane, std::uint8_t token, bool error,
            const sim::Codeword& data) {
    const auto c=m.completion(lane);
    CHECK(c && c->token==token && c->media_error==error);
    CHECK(c->read_codeword==data);
}

void invalid() {
    constexpr std::array<sim::CodewordUpset,11> bad{{
        {0x240,0},{0x240,3},{0x240,255},{0x241,1},{0x23f,2},
        {0x180,1},{0x400,1},{0x480,2},{0x380,1},{0x500,2},{0xffffffc0u,2}}};
    for (const auto& item : bad) {
        test("unsupported count, alignment, range, or preload/write permissions");
        auto cfg=layout();
        cfg.one_shot_codeword_upset=item;
        Media m(cfg);
        CHECK(!m.good() && !m.ready(0) && !m.ready(1));
        CHECK(!m.preload(0x240,bytes(3)) && !m.accept(1,{Op::activate,0,0,0,0}));
        CHECK(!m.completion(0) && !m.completion(1));
        CHECK(m.stats().read_commands==0 && m.stats().paid_injected_codewords==0);
    }
    test("different exact target cannot circumvent exclusivity with native media error");
    auto cfg=layout();
    cfg.one_shot_read_error=0x200;
    cfg.one_shot_codeword_upset=sim::CodewordUpset{0x240,2};
    Media m(cfg);
    CHECK(!m.good() && !m.ready(0) && !m.ready(1));
    CHECK(!m.preload(0x240,bytes(7)) && !m.completion(0) && !m.completion(1));
    CHECK(m.stats().paid_injected_read_errors==0 && m.stats().paid_injected_codewords==0);
}

void one_corrupted_receipt(std::uint8_t count, std::uint8_t mask) {
    test(count==1 ? "single bit on selected read copy" : "two bits in the same raw SECDED word");
    auto cfg=layout();
    cfg.one_shot_codeword_upset=sim::CodewordUpset{0x240,count};
    Media m(cfg);
    const auto adjacent_lane=bytes(0x91), original=bytes(0x1b), adjacent_column=bytes(0x6f);
    auto changed=original;
    changed[0]^=mask;
    CHECK(m.good() && m.idle());
    CHECK(m.preload(0x200,adjacent_lane) && m.preload(0x240,original)
          && m.preload(0x2c0,adjacent_column));
    activate(m,0);
    activate(m,1);
    tick(m);
    constexpr std::uint8_t token=45;
    read(m,1,token,5);
    tick(m,3);
    result(m,1,token,false,adjacent_column);
    CHECK(m.pay(1,token) && m.stats().paid_injected_codewords==0);
    tick(m);

    // Same CAS row/bank/column and six-bit token on both physical lanes.
    read(m,0,token);
    read(m,1,token);
    tick(m,2);
    CHECK(!m.completion(0) && !m.completion(1));
    tick(m);
    result(m,0,token,false,adjacent_lane);
    result(m,1,token,false,changed);
    tick(m,5);
    result(m,0,token,false,adjacent_lane);
    result(m,1,token,false,changed);
    CHECK(m.stats().paid_injected_codewords==0 && m.stats().paid_completions==1);
    CHECK(m.pay(0,token) && m.stats().paid_injected_codewords==0);
    tick(m);
    result(m,1,token,false,changed);
    CHECK(m.pay(1,token) && m.stats().paid_injected_codewords==1);
    CHECK(m.idle() && !m.ready(1) && m.stats().paid_completions==3);

    tick(m);
    read(m,1,token);
    tick(m,3);
    result(m,1,token,false,original);
    CHECK(m.pay(1,token) && m.stats().paid_injected_codewords==1 && m.good());
    CHECK(m.stats().paid_completions==4 && m.stats().write_commands==0
          && m.stats().committed_writes==0 && m.stats().paid_media_errors==0
          && m.stats().paid_injected_read_errors==0);
}

void prior_ordinary_failures() {
    test("matching unpopulated address is ordinary media error, no codeword");
    auto cfg=layout();
    cfg.one_shot_codeword_upset=sim::CodewordUpset{0x240,2};
    {
        Media m(cfg);
        activate(m,1);
        tick(m);
        read(m,1,7);
        tick(m,3);
        result(m,1,7,true,{});
        CHECK(m.pay(1,7) && m.stats().paid_injected_codewords==0);
        CHECK(m.stats().paid_media_errors==1 && m.stats().paid_injected_read_errors==0);
    }
    test("typed read-only WRITE failure cannot spend pending upset");
    Media m(cfg);
    const auto saved=bytes(0x67);
    auto changed=saved;
    changed[0]^=0x14;
    CHECK(m.preload(0x240,saved));
    activate(m,1);
    tick(m);
    CHECK(m.accept(1,{Op::write,0,0,4,8,bytes(0x14)}));
    tick(m,3);
    result(m,1,8,true,{});
    CHECK(m.pay(1,8) && m.stats().paid_media_errors==1
          && m.stats().paid_injected_read_errors==0 && m.stats().paid_injected_codewords==0);
    tick(m);
    read(m,1,9);
    tick(m,3);
    result(m,1,9,false,changed);
    CHECK(m.pay(1,9) && m.stats().paid_injected_codewords==1);
    CHECK(m.stats().paid_media_errors==1 && m.stats().committed_writes==0);
}

void receipt_identity() {
    test("premature, foreign generation or lane, and replay do not count");
    auto cfg=layout();
    cfg.one_shot_codeword_upset=sim::CodewordUpset{0x240,2};
    Media m(cfg);
    auto changed=bytes(0x38);
    CHECK(m.preload(0x240,changed));
    changed[0]^=0x14;
    activate(m,1);
    tick(m);
    read(m,1,45);
    CHECK(!m.pay(1,45) && !m.good() && !m.completion(1));
    tick(m,3);
    result(m,1,45,false,changed);
    CHECK(!m.pay(1,13) && !m.pay(0,45));
    CHECK(m.stats().paid_injected_codewords==0 && m.stats().paid_completions==0);
    tick(m,2);
    result(m,1,45,false,changed);
    CHECK(m.pay(1,45) && m.stats().paid_injected_codewords==1 && !m.good());
    CHECK(!m.pay(1,45) && m.stats().paid_injected_codewords==1 && m.stats().paid_completions==1);
    CHECK(m.idle() && !m.completion(1) && m.stats().paid_media_errors==0);
}

void unhit_and_zero() {
    test("allowed but unhit target changes nothing");
    auto cfg=layout();
    cfg.one_shot_codeword_upset=sim::CodewordUpset{0x300,1};
    Media unhit(cfg);
    const auto saved=bytes(0x58);
    CHECK(unhit.preload(0x240,saved) && unhit.preload(0x300,bytes(0x9a)));
    activate(unhit,1);
    tick(unhit);
    read(unhit,1,63);
    tick(unhit,3);
    result(unhit,1,63,false,saved);
    CHECK(unhit.pay(1,63) && unhit.stats().paid_injected_codewords==0 && unhit.good());

    test("aligned populated address zero is not treated as absent");
    sim::MediaConfig low{};
    low.lanes=2;
    low.latency=3;
    low.windows[0]={0,64,true,false};
    low.one_shot_codeword_upset=sim::CodewordUpset{0,1};
    Media m(low);
    auto changed=bytes(0x7a);
    CHECK(m.good() && m.preload(0,changed));
    changed[0]^=0x04;
    activate(m,0);
    tick(m);
    read(m,0,63,0);
    tick(m,3);
    result(m,0,63,false,changed);
    CHECK(m.pay(0,63) && m.stats().paid_injected_codewords==1 && m.stats().paid_media_errors==0);
}
} // namespace

int main() {
    invalid();
    one_corrupted_receipt(1,0x04);
    one_corrupted_receipt(2,0x14);
    prior_ordinary_failures();
    receipt_identity();
    unhit_and_zero();
    std::printf("P184_MEDIA_CODEWORD_UPSET_PASS checks=%u cases=%u\n", checks, cases);
}
