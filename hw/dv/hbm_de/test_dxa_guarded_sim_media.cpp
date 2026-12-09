// SPDX-License-Identifier: Apache-2.0
// Standalone helper contracts; this is not the Verilated DXA device.
#include "dxa_guarded_completion_store.h"
#include "dxa_hbm_phy_media.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <limits>

namespace sim = vortex::dxa::sim;
namespace {

using Op = sim::PhyOp;
using Media = sim::PhyMedia;
using Host = sim::CompletionStore;

const char* scene = "";
unsigned checks = 0;
unsigned cases = 0;
void scenario(const char* name) {
    scene = name;
    ++cases;
}
void expect(bool ok, const char* predicate, int line) {
    ++checks;
    if (!ok) {
        std::fprintf(stderr, "%s:%d: %s\n", scene, line, predicate);
        std::exit(EXIT_FAILURE);
    }
}
#define CHECK(expr) expect((expr), #expr, __LINE__)

template <std::size_t N>
std::array<std::uint8_t, N> bytes(std::uint8_t seed) {
    std::array<std::uint8_t, N> out{};
    for (std::size_t i = 0; i < N; ++i)
        out[i] = static_cast<std::uint8_t>(seed + i * 37u);
    return out;
}

sim::MediaConfig four_lanes() {
    sim::MediaConfig c{};
    c.lanes = 4;
    c.latency = 2;
    c.windows[0] = {0x8000, 0x8100, false, true};
    c.windows[1] = {0x8400, 0x8480, true, false};
    return c;
}

template <class Clock>
void tick(Clock& clock, unsigned n = 1) {
    for (unsigned i = 0; i < n; ++i)
        CHECK(clock.advance());
}

void phy_result(const Media& m, std::size_t lane, std::uint8_t token,
                const sim::Codeword& expected, bool error = false) {
    const auto offered = m.completion(lane);
    CHECK(offered && offered->token == token && offered->media_error == error);
    CHECK(offered->read_codeword == expected);
}

void paid_codewords() {
    scenario("same lane-local token across true independent lanes and media objects");
    auto two_config = four_lanes();
    two_config.lanes = 2;
    Media four(four_lanes()), two(two_config);
    const auto a = bytes<72>(0x11), b = bytes<72>(0x62), c = bytes<72>(0xdb);

    // For byte address 0x8040, the four-lane tuple is bank2/col0/lane1;
    // the two-lane tuple is bank4/col0/lane1. Domain is not part of token.
    CHECK(four.good() && two.good() && four.idle() && two.idle());
    CHECK(four.accept(1, {Op::activate, 2, 0, 0, 0}));
    CHECK(four.accept(2, {Op::activate, 2, 0, 0, 0}));
    CHECK(two.accept(1, {Op::activate, 4, 0, 0, 0}));
    CHECK(!four.completion(1) && !four.completion(2) && !two.completion(1));
    CHECK(!four.ready(1) && four.ready(0) && !two.ready(1));
    tick(four);
    tick(two);

    sim::PhyCommand write{Op::write, 2, 0, 0, 0x2b, a};
    CHECK(four.accept(1, write));
    write.write_codeword = b;
    CHECK(four.accept(2, write));
    write.bank = 4;
    write.write_codeword = c;
    CHECK(two.accept(1, write));
    write.write_codeword.fill(0);

    CHECK(!four.ready(1) && !four.ready(2) && !two.ready(1));
    CHECK(!four.completion(1) && !four.completion(2) && !two.completion(1));
    tick(four);
    tick(two);
    CHECK(!four.completion(1) && !four.completion(2) && !two.completion(1));
    tick(four);
    tick(two);

    phy_result(four, 1, 0x2b, {});
    phy_result(four, 2, 0x2b, {});
    phy_result(two, 1, 0x2b, {});
    CHECK(four.stats().committed_writes == 0 && two.stats().committed_writes == 0);
    CHECK(four.pay(2, 0x2b) && two.pay(1, 0x2b));
    CHECK(four.stats().committed_writes == 1 && two.stats().committed_writes == 1
          && !four.ready(2) && !two.ready(1));
    tick(four, 4);
    tick(two);
    phy_result(four, 1, 0x2b, {});
    CHECK(four.stats().paid_completions == 1 && !four.idle() && two.idle());
    CHECK(four.accept(2, {Op::read, 2, 0, 0, 0x2b}));
    CHECK(two.accept(1, {Op::read, 4, 0, 0, 0x2b}));
    CHECK(four.pay(1, 0x2b) && four.stats().committed_writes == 2);
    tick(four);
    tick(two);
    CHECK(four.accept(1, {Op::read, 2, 0, 0, 0x2b}));
    tick(four);
    tick(two);
    phy_result(four, 2, 0x2b, b);
    phy_result(two, 1, 0x2b, c);
    CHECK(!four.completion(1));
    tick(four);
    phy_result(four, 1, 0x2b, a);
    CHECK(four.pay(1, 0x2b) && four.pay(2, 0x2b) && two.pay(1, 0x2b));
    CHECK(four.idle() && two.idle() && four.good() && two.good());
    CHECK(four.stats().read_commands == 2 && four.stats().write_commands == 2
          && four.stats().paid_completions == 4 && four.stats().committed_writes == 2
          && two.stats().paid_completions == 2 && two.stats().committed_writes == 1);
}

void media_faults() {
    scenario("typed media error is a held result, not a permission or a store");
    Media m(four_lanes());
    const auto a = bytes<72>(0x2a), b = bytes<72>(0x74);
    CHECK(!m.preload(0x8000, a) && !m.preload(0x8401, a));
    CHECK(m.preload(0x8400, a) && m.preload(0x8440, b) && !m.preload(0x8400, b));
    CHECK(m.accept(0, {Op::activate, 2, 0, 4, 0}));
    CHECK(m.accept(1, {Op::activate, 2, 0, 4, 0}));
    CHECK(m.accept(2, {Op::activate, 2, 0, 0, 0}));
    tick(m);
    CHECK(!m.preload(0x8440, a));
    CHECK(m.accept(0, {Op::write, 2, 0, 4, 0x21, b})); // Preload-only 0x8400.
    CHECK(m.accept(1, {Op::read, 2, 0, 4, 0x21}));
    CHECK(m.accept(2, {Op::read, 2, 0, 0, 0x21})); // Writable, not yet populated 0x8080.
    CHECK(!m.completion(0) && !m.completion(1) && !m.completion(2));
    tick(m, 2);
    phy_result(m, 0, 0x21, {}, true);
    phy_result(m, 1, 0x21, b);
    phy_result(m, 2, 0x21, {}, true);
    CHECK(m.stats().paid_completions == 0 && m.stats().paid_media_errors == 0);
    CHECK(m.pay(0, 0x21) && m.good());
    CHECK(m.stats().paid_media_errors == 1 && m.stats().committed_writes == 0);

    tick(m);
    CHECK(m.accept(0, {Op::read, 2, 0, 4, 0x35}));
    tick(m, 2);
    phy_result(m, 0, 0x35, a); // Rejected write did not replace any code bytes.
    // Same slot portion, foreign generation; neither typed error nor other
    // owed result can be spent or changed by the wrong callback.
    CHECK(!m.pay(2, 0x29) && !m.good() && !m.ready(3));
    CHECK(m.stats().paid_completions == 1 && m.stats().paid_media_errors == 1);
    for (unsigned i = 0; i < 3; ++i) {
        phy_result(m, 2, 0x21, {}, true);
        phy_result(m, 1, 0x21, b);
        phy_result(m, 0, 0x35, a);
        tick(m);
    }
    CHECK(m.pay(1, 0x21) && m.pay(0, 0x35) && !m.idle());
    CHECK(m.pay(2, 0x21) && m.idle() && !m.good());
    CHECK(m.stats().read_commands == 3 && m.stats().write_commands == 1
          && m.stats().committed_writes == 0 && m.stats().paid_completions == 4
          && m.stats().paid_media_errors == 2);
    CHECK(!m.pay(2, 0x21) && !m.completion(2) && m.stats().paid_completions == 4);
}

void stock_row_shape() {
    scenario("bank maintenance has no terminal and PRE may name its next row");
    Media m(four_lanes());
    CHECK(m.accept(0, {Op::activate, 2, 0, 63, 0}));
    tick(m);
    CHECK(m.accept(0, {Op::precharge, 2, 1, 63, 0}));
    tick(m);
    CHECK(m.accept(0, {Op::refresh, 2, 0, 0, 0}));
    tick(m);
    CHECK(m.accept(0, {Op::activate, 2, 1, 63, 0}));
    CHECK(m.stats().activated == 2 && m.stats().precharged == 1 && m.stats().refreshes == 1);
    CHECK(m.idle() && !m.completion(0) && m.stats().paid_completions == 0);
    tick(m);
    CHECK(!m.accept(0, {Op::read, 2, 0, 63, 1})); // Stale row, not a media miss.
    CHECK(!m.good() && m.idle() && !m.completion(0) && m.stats().read_commands == 0);
}

void address_bound() {
    scenario("high lane offset cannot wrap into another aperture");
    auto c = four_lanes();
    c.windows = {{{0xffffff40u, 0xffffff80u, true, false},
                  {0xffffff80u, 0xffffffc0u, true, false}, {}, {}}};
    Media high(c);
    const auto a = bytes<72>(0x25), b = bytes<72>(0x69);
    CHECK(high.good() && high.preload(0xffffff40u, a) && high.preload(0xffffff80u, b)
          && !high.preload(0xffffffc0u, b));
    for (std::size_t i = 1; i < 4; ++i)
        CHECK(high.accept(i, {Op::activate, 7, 32767, 63, 0}));
    tick(high);
    for (std::size_t i = 1; i < 4; ++i)
        CHECK(high.accept(i, {Op::read, 7, 32767, 63, 63}));
    tick(high, 2);
    phy_result(high, 1, 63, a);
    phy_result(high, 2, 63, b);
    phy_result(high, 3, 63, {}, true);
    CHECK(high.pay(1, 63) && high.pay(2, 63) && high.pay(3, 63) && high.stats().paid_media_errors == 1);
    c.lanes = 2;
    Media too_wide(c);
    CHECK(!too_wide.good() && !too_wide.ready(0) && !too_wide.advance());

    scenario("invalid layout is inert; exactly 32 beats are allowed");
    for (unsigned i = 0; i < 6; ++i) {
        auto bad = four_lanes();
        switch (i) {
            case 0: bad.lanes = 3; break;
            case 1: bad.latency = 0; break;
            case 2: bad.windows[1].begin = 0x8401; break;
            case 3: bad.windows[1] = {0x8080, 0x8100, true, false}; break;
            case 4: bad.windows = {}; break;
            default: bad.windows = {{{0x8000, 0x8840, false, true}, {}, {}, {}}}; break;
        }
        Media denied(bad);
        CHECK(!denied.good() && !denied.ready(0) && !denied.preload(0x8400, a) && !denied.completion(0));
    }
    auto full = four_lanes();
    full.windows = {{{0x8000, 0x8800, true, false}, {}, {}, {}}};
    Media exact_capacity(full);
    CHECK(exact_capacity.good() && exact_capacity.preload(0x87c0, b) && !exact_capacity.preload(0x8800, b));
}

constexpr Host::Address addr(std::uint64_t byte) noexcept { return {byte, 0, 0, 6, 1}; }
Host::Write data(std::uint8_t seed = 0x64) {
    return {bytes<64>(seed), std::numeric_limits<std::uint64_t>::max(), true};
}
void b_result(const Host& host) {
    const auto b = host.response();
    CHECK(b && b->id == 0 && b->code == 0);
}
void b_due(Host& host, unsigned already_paid) {
    CHECK(!host.response() && !host.aw_ready() && !host.w_ready());
    for (unsigned n = 0; n < 2; ++n) {
        tick(host);
        CHECK(!host.response() && host.paid() == already_paid);
    }
    tick(host);
    b_result(host);
    CHECK(host.paid() == already_paid && !host.idle());
}

void host_pairs() {
    scenario("independent AW/W in either order, held then four exact B payments");
    Host host;
    CHECK(host.good() && host.idle() && host.aw_ready() && host.w_ready() && !host.response());
    for (unsigned i = 0; i < 4; ++i) {
        const auto a = addr((i & 1u) != 0 ? 0x1040 : 0x1000);
        const auto w = data(static_cast<std::uint8_t>(0x30u + i));
        if ((i & 1u) == 0) {
            CHECK(host.accept_address(a) && !host.aw_ready() && host.w_ready());
            tick(host, 6); // Time alone never makes an address payable.
            CHECK(!host.response() && host.paid() == i);
            CHECK(host.accept_write(w));
        } else {
            CHECK(host.accept_write(w) && host.aw_ready() && !host.w_ready());
            tick(host, 7);
            CHECK(!host.response() && host.paid() == i);
            CHECK(host.accept_address(a));
        }
        b_due(host, i); // Delay starts at the join, not the first half.
        for (unsigned n = 0; n < 4; ++n) {
            tick(host);
            b_result(host);
            CHECK(host.paid() == i && !host.aw_ready() && !host.w_ready());
        }
        CHECK(host.pay(0) && host.paid() == i + 1 && host.idle() && !host.response());
        tick(host);
        CHECK(host.good());
    }
    CHECK(!host.aw_ready() && !host.w_ready() && !host.response());
    CHECK(!host.accept_address(addr(0x1000)) && !host.good() && host.idle() && host.paid() == 4);
    CHECK(!host.accept_write(data()) && !host.pay(0) && !host.response() && host.paid() == 4);
}

void host_rejections() {
    for (const auto bad : std::array<Host::Address, 5>{{
             {0x1'0000'1000ULL, 0, 0, 6, 1}, {0x1000, 0x20, 0, 6, 1},
             {0x1000, 0, 1, 6, 1}, {0x1000, 0, 0, 3, 1}, {0x1000, 0, 0, 6, 0}}}) {
        scenario("wrong complete AW cannot join an existing correct W");
        Host h;
        CHECK(h.accept_write(data()) && h.aw_ready() && !h.w_ready());
        CHECK(!h.accept_address(bad) && !h.good() && !h.idle());
        tick(h, 6);
        CHECK(!h.response() && !h.aw_ready() && !h.w_ready() && h.paid() == 0);
        CHECK(!h.accept_address(addr(0x1000))); // No replacement-based recovery.
    }
    for (unsigned shape = 0; shape < 2; ++shape) {
        scenario("wrong strobes or missing LAST cannot complete an accepted AW");
        Host h;
        CHECK(h.accept_address(addr(0x1000)) && !h.aw_ready());
        auto bad = data();
        if (shape == 0) bad.strobe ^= 1;
        else bad.last = false;
        CHECK(!h.accept_write(bad) && !h.good() && !h.idle());
        tick(h, 6);
        CHECK(!h.response() && !h.accept_write(data()) && h.paid() == 0);
    }
    scenario("after first B, stale first-line address cannot masquerade as the next line");
    Host h;
    CHECK(h.accept_address(addr(0x1000)) && h.accept_write(data()));
    b_due(h, 0);
    CHECK(h.pay(0) && h.paid() == 1);
    tick(h);
    CHECK(h.aw_ready() && !h.accept_address(addr(0x1000)) && !h.good() && h.idle());
    tick(h, 5);
    CHECK(!h.response() && h.paid() == 1 && !h.accept_address(addr(0x1040)));
}

void host_bound_fault() {
    scenario("rejected speculative younger AW does not revoke the joined old B");
    {
        Host h;
        CHECK(h.accept_address(addr(0x1000)) && h.accept_write(data()));
        CHECK(!h.accept_address(addr(0x1040)) && !h.good()); // Abstract misuse: READY was low.
        b_due(h, 0);
        CHECK(!h.pay(0x20) && h.paid() == 0);
        b_result(h);
        CHECK(h.pay(0) && h.paid() == 1 && h.idle() && !h.good() && !h.response());
        CHECK(!h.aw_ready() && !h.w_ready());
    }
    scenario("early forged B leaves the genuine old pair intact");
    {
        Host h;
        CHECK(h.accept_write(data()) && h.accept_address(addr(0x1000)));
        CHECK(!h.pay(0) && !h.good() && h.paid() == 0);
        b_due(h, 0);
        CHECK(h.pay(0) && h.paid() == 1 && h.idle() && !h.response());
        CHECK(!h.pay(0) && h.paid() == 1);
    }
    scenario("unowned B with no halves creates no outcome");
    {
        Host h;
        CHECK(!h.pay(0) && !h.good() && h.idle() && !h.response() && h.paid() == 0);
        tick(h, 4);
        CHECK(!h.response() && !h.aw_ready() && !h.w_ready() && h.paid() == 0);
    }
}

} // namespace

int main() {
    paid_codewords();
    media_faults();
    stock_row_shape();
    address_bound();
    host_pairs();
    host_rejections();
    host_bound_fault();
    std::printf("P170_GUARDED_SIM_MEDIA_PASS checks=%u cases=%u\n", checks, cases);
}
