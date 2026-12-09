// SPDX-License-Identifier: Apache-2.0
// Private host pin test. No RTL, HBM hardware, scheduler, or timing claim.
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
unsigned cases = 0, checks = 0;
const char* subject = "";

void test(const char* name) {
    subject = name;
    ++cases;
}

void check(bool ok, const char* condition, int line) {
    ++checks;
    if (!ok) {
        std::fprintf(stderr, "%s:%d %s\n", subject, line, condition);
        std::exit(1);
    }
}
#define CHECK(x) check((x), #x, __LINE__)

sim::Codeword code(std::uint8_t seed) {
    sim::Codeword bytes{};
    for (std::size_t j = 0; j < bytes.size(); ++j)
        bytes[j] = static_cast<std::uint8_t>(seed + 37u * j);
    return bytes;
}

sim::MediaConfig layout() {
    sim::MediaConfig cfg{};
    cfg.lanes = 2;
    cfg.latency = 3;
    cfg.windows = {{{0x200,0x380,true,false}, {0x180,0x200,false,true},
                    {0x400,0x480,true,true}, {0x480,0x500,false,false}}};
    return cfg;
}

void tick(Media& m, unsigned n = 1) {
    for (unsigned i = 0; i < n; ++i)
        CHECK(m.advance());
}

void activate(Media& m, std::size_t lane, std::uint8_t bank = 0, std::uint16_t row = 0) {
    CHECK(m.accept(lane, {Op::activate,bank,row,0,0}));
    CHECK(!m.completion(lane) && !m.ready(lane));
}

void read(Media& m, std::size_t lane, std::uint8_t token, std::uint8_t column = 4,
          std::uint8_t bank = 0, std::uint16_t row = 0) {
    CHECK(m.ready(lane) && m.accept(lane, {Op::read,bank,row,column,token}));
    CHECK(!m.ready(lane) && !m.completion(lane));
}

void result(const Media& m, std::size_t lane, std::uint8_t token, bool error,
            const sim::Codeword& data) {
    const auto r = m.completion(lane);
    CHECK(r && r->token == token && r->media_error == error);
    CHECK(r->read_codeword == data);
}

void invalid_config() {
    // All fail before any accepted command, independent of preload contents.
    for (const auto bad : std::array<std::uint32_t,9>{
         0x241,0x23f,0x180,0x400,0x480,0x380,0x500,0xffffffc0u,0u}) {
        test("unaligned, unavailable, writeable, non-preload, exclusive, or aliased target");
        auto cfg = layout();
        cfg.one_shot_read_error = bad;
        Media m(cfg);
        CHECK(!m.good() && !m.ready(0) && !m.ready(1) && !m.idle());
        CHECK(!m.completion(0) && !m.completion(1));
        CHECK(!m.preload(0x240,code(1)));
        CHECK(!m.accept(0,{Op::activate,0,0,0,0}));
        CHECK(m.stats().read_commands == 0 && m.stats().paid_injected_read_errors == 0);
    }
}

void lane_and_delay() {
    test("populated exact read, same numeric token and CAS coordinates on distinct lanes");
    auto cfg = layout();
    cfg.one_shot_read_error = 0x240;
    Media m(cfg);
    constexpr std::uint8_t token = 0x2d;
    const auto a=code(0x91), b=code(0x1b), c=code(0x6f);
    CHECK(m.good() && m.idle());
    // Physical tuple row0/bank0/col4 selects 0x200 on lane0 or 0x240 on lane1.
    CHECK(m.preload(0x200,a) && m.preload(0x240,b) && m.preload(0x2c0,c));
    activate(m,0);
    activate(m,1);
    tick(m);
    read(m,1,token,5);
    tick(m,3);
    result(m,1,token,false,c);
    CHECK(m.pay(1,token) && m.stats().paid_injected_read_errors == 0);
    tick(m);

    read(m,0,token);
    read(m,1,token);
    tick(m,2);
    CHECK(!m.completion(0) && !m.completion(1));
    CHECK(m.stats().paid_completions == 1 && m.stats().paid_media_errors == 0);
    tick(m);
    result(m,0,token,false,a);
    result(m,1,token,true,{});
    tick(m,5);
    result(m,0,token,false,a);
    result(m,1,token,true,{});
    CHECK(!m.ready(0) && !m.ready(1) && !m.idle());
    CHECK(m.stats().paid_injected_read_errors == 0);
    CHECK(m.pay(0,token) && m.stats().paid_injected_read_errors == 0);
    tick(m);
    result(m,1,token,true,{});
    CHECK(m.pay(1,token) && m.idle() && !m.ready(1));
    CHECK(m.stats().paid_media_errors == 1 && m.stats().paid_injected_read_errors == 1);

    tick(m);
    read(m,1,token);
    tick(m,3);
    result(m,1,token,false,b);
    CHECK(m.pay(1,token));
    CHECK(m.stats().read_commands == 4 && m.stats().paid_completions == 4);
    CHECK(m.stats().paid_media_errors == 1 && m.stats().paid_injected_read_errors == 1);
    CHECK(m.stats().write_commands == 0 && m.stats().committed_writes == 0 && m.good());
}

void ordinary_errors() {
    test("read-only write failure does not consume the read injection or replace payload");
    auto cfg = layout();
    cfg.one_shot_read_error = 0x240;
    Media m(cfg);
    const auto saved=code(0x3b);
    CHECK(m.preload(0x240,saved));
    activate(m,1);
    tick(m);
    CHECK(m.accept(1,{Op::write,0,0,4,8,code(0xf3)}));
    tick(m,3);
    result(m,1,8,true,{});
    CHECK(m.pay(1,8) && m.stats().paid_media_errors == 1 && m.stats().paid_injected_read_errors == 0);
    tick(m);
    read(m,1,9);
    tick(m,3);
    result(m,1,9,true,{});
    CHECK(m.pay(1,9) && m.stats().paid_media_errors == 2 && m.stats().paid_injected_read_errors == 1);
    tick(m);
    read(m,1,10);
    tick(m,3);
    result(m,1,10,false,saved);
    CHECK(m.pay(1,10) && m.stats().committed_writes == 0 && m.stats().paid_injected_read_errors == 1);

    test("a matching but unpopulated cell reports ordinary media error only");
    Media empty(cfg);
    activate(empty,1);
    tick(empty);
    read(empty,1,11);
    tick(empty,3);
    result(empty,1,11,true,{});
    CHECK(empty.pay(1,11) && empty.stats().paid_media_errors == 1);
    CHECK(!empty.preload(0x240,saved) && empty.stats().paid_injected_read_errors == 0);

    test("absence of override preserves the clean read");
    Media normal(layout());
    CHECK(normal.preload(0x240,saved));
    activate(normal,1);
    tick(normal);
    read(normal,1,9);
    tick(normal,3);
    result(normal,1,9,false,saved);
    CHECK(normal.pay(1,9) && normal.stats().paid_media_errors == 0 && normal.stats().paid_injected_read_errors == 0);
}

void payment() {
    test("early and foreign token never pay or erase the same owed CAS result");
    auto cfg = layout();
    cfg.one_shot_read_error = 0x240;
    Media m(cfg);
    CHECK(m.preload(0x240,code(0x20)));
    activate(m,1);
    tick(m);
    read(m,1,45);
    CHECK(!m.pay(1,45) && !m.good() && !m.completion(1));
    tick(m,3);
    result(m,1,45,true,{});
    CHECK(!m.pay(1,13) && !m.pay(0,45));
    CHECK(m.stats().paid_completions == 0 && m.stats().paid_injected_read_errors == 0);
    tick(m,2);
    result(m,1,45,true,{});
    CHECK(m.pay(1,45) && m.stats().paid_completions == 1);
    CHECK(!m.pay(1,45) && !m.completion(1) && m.idle() && !m.ready(1));
    CHECK(m.stats().paid_media_errors == 1 && m.stats().paid_injected_read_errors == 1);
}

void address_edges() {
    test("engaged zero address is different from no configured error");
    sim::MediaConfig low{};
    low.lanes=2;
    low.latency=3;
    low.windows[0]={0,64,true,false};
    low.one_shot_read_error=0;
    Media m(low);
    CHECK(m.good() && m.preload(0,code(0x48)));
    activate(m,0);
    tick(m);
    read(m,0,63,0);
    tick(m,3);
    result(m,0,63,true,{});
    CHECK(m.pay(0,63) && m.stats().paid_injected_read_errors == 1);

    test("wide four-lane geometry keeps highest configured cell distinct from peer");
    sim::MediaConfig high{};
    high.lanes=4;
    high.latency=3;
    high.windows[0]={0xffffff00u,0xffffffc0u,true,false};
    high.one_shot_read_error=0xffffff80u;
    Media h(high);
    const auto a=code(0x55), b=code(0xa5);
    CHECK(h.good() && h.preload(0xffffff40u,a) && h.preload(0xffffff80u,b));
    activate(h,1,7,32767);
    activate(h,2,7,32767);
    tick(h);
    read(h,1,63,63,7,32767);
    read(h,2,63,63,7,32767);
    tick(h,3);
    result(h,1,63,false,a);
    result(h,2,63,true,{});
    CHECK(h.pay(1,63) && h.stats().paid_injected_read_errors == 0);
    CHECK(h.pay(2,63) && h.stats().paid_injected_read_errors == 1);
}
} // namespace

int main() {
    invalid_config();
    lane_and_delay();
    ordinary_errors();
    payment();
    address_edges();
    std::printf("P182_MEDIA_ONE_SHOT_PASS checks=%u cases=%u\n", checks, cases);
}
