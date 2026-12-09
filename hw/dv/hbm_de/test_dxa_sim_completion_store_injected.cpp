// SPDX-License-Identifier: Apache-2.0
// Standalone host pairing contract; this does not drive RTL or a device.
#include "dxa_guarded_completion_store.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <optional>

namespace {

using Store = vortex::dxa::sim::CompletionStore;
using Lines = std::array<std::optional<Store::Beat>, 2>;

unsigned checks = 0, cases = 0, ordinal = 0;
const char* case_name = "";

void test(const char* name) {
    case_name = name;
    ordinal = 0;
    ++cases;
}

void check(bool ok, const char* predicate, int line) {
    ++checks;
    if (!ok) {
        std::fprintf(stderr, "%s, case %u, ordinal %u, line %d: %s\n",
                     case_name, cases, ordinal, line, predicate);
        std::exit(1);
    }
}
#define CHECK(x) check((x), #x, __LINE__)

Store::Address address(unsigned line) {
    return {0x1000u + std::uint64_t{line} * 64u, 0, 0, 6, 1};
}

Store::Beat bytes(unsigned seed) {
    Store::Beat b{};
    for (std::size_t i = 0; i < b.size(); ++i)
        b[i] = static_cast<std::uint8_t>(seed + 43u * i);
    return b;
}

constexpr auto all_bytes = std::numeric_limits<std::uint64_t>::max();

Store::Write word(unsigned seed) {
    return {bytes(seed), all_bytes, true};
}

void tick(Store& h, unsigned n = 1) {
    for (unsigned i = 0; i < n; ++i)
        CHECK(h.advance());
}

void expect_lines(const Store& h, const Lines& expected) {
    CHECK(h.diagnostic_line(0) == expected[0] && h.diagnostic_line(1) == expected[1]);
}

void expect_b(const Store& h, std::uint8_t code) {
    const auto b = h.response();
    CHECK(b && b->id == 0 && b->code == code);
}

void expect_owed_pair(Store& h, bool aw_first, unsigned line, unsigned seed) {
    auto aw = address(line);
    auto w = word(seed);
    if (aw_first) {
        CHECK(h.accept_address(aw));
        aw.id = 63; // Changing the caller's object cannot change saved AW.
    } else {
        CHECK(h.accept_write(w));
        w.bytes.fill(0); // Changing the caller's object cannot change saved W.
    }
    CHECK(h.aw_ready() == !aw_first && h.w_ready() == aw_first);
    tick(h,4);
    CHECK(!h.response() && !h.idle()); // A much older first half is still not B debt.
    if (aw_first) {
        CHECK(h.accept_write(w));
        w.bytes.fill(0);
    } else {
        CHECK(h.accept_address(aw));
        aw.id = 63;
    }
    CHECK(!h.aw_ready() && !h.w_ready() && !h.response());
}

void paid_sequence(std::optional<unsigned> selected, bool start_aw) {
    test(selected ? "one selected B among four real split pairs" : "default has no injected B");
    Store h(selected);
    Lines ref{};
    unsigned injected = 0;
    CHECK(h.good() && h.idle() && h.aw_ready() && h.w_ready());
    CHECK(!h.diagnostic_line(2) && !h.diagnostic_line(std::numeric_limits<unsigned>::max()));
    expect_lines(h,ref);
    for (ordinal=1; ordinal<=4; ++ordinal) {
        const auto line = (ordinal - 1u) & 1u;
        const auto seed = 15u * ordinal;
        const bool fail_this = selected && *selected == ordinal;
        const std::uint8_t code = fail_this ? 2 : 0;
        CHECK(h.paid() == ordinal - 1u && h.paid_injected_errors() == injected);
        expect_owed_pair(h, start_aw != (line != 0u), line, seed);
        for (unsigned i=0; i<2; ++i) {
            tick(h);
            CHECK(!h.response()); // due at +3, not +1 or +2
        }
        tick(h);
        expect_b(h,code);
        tick(h,4);
        expect_b(h,code);
        CHECK(h.paid() == ordinal - 1u && h.paid_injected_errors() == injected);
        expect_lines(h,ref); // Held response causes no install.
        CHECK(h.pay(0) && h.good() && h.idle() && !h.response());
        if (fail_this)
            ++injected; // Installation skipped: ref still has prior beat or vacancy.
        else
            ref[line] = bytes(seed);
        expect_lines(h,ref);
        CHECK(h.paid() == ordinal && h.paid_injected_errors() == injected);
        CHECK(h.aw_ready() == (ordinal < 4) && h.w_ready() == (ordinal < 4));
    }
    auto observed = h.diagnostic_line(0);
    CHECK(observed.has_value());
    observed->fill(0);
    expect_lines(h,ref); // Inspection is a copy, not a write path.
    CHECK(injected == (selected ? 1u : 0u));
    CHECK(!h.pay(0) && h.paid() == 4 && h.paid_injected_errors() == injected);
    expect_lines(h,ref);
}

void invalid_configuration() {
    for (unsigned invalid : std::array<unsigned,3>{0u,5u,std::numeric_limits<unsigned>::max()}) {
        test("invalid present ordinal fails closed");
        Store h(invalid);
        CHECK(!h.good() && h.idle() && !h.aw_ready() && !h.w_ready());
        CHECK(!h.accept_address(address(0)) && !h.accept_write(word(1)));
        tick(h,4);
        CHECK(!h.response() && !h.pay(0) && h.paid() == 0 && h.paid_injected_errors() == 0);
        expect_lines(h,{});
    }
}

void bad_halves() {
    test("wrong AW cannot turn a retained W into B debt");
    {
        Store h(1u);
        auto bad = address(0);
        bad.address += std::uint64_t{1} << 32;
        CHECK(h.accept_write(word(5)) && !h.accept_address(bad));
        tick(h,8);
        CHECK(!h.good() && !h.response() && !h.pay(0));
        CHECK(!h.idle() && h.paid() == 0 && h.paid_injected_errors() == 0);
        expect_lines(h,{});
    }
    test("wrong W can't join an accepted AW");
    {
        Store h(1u);
        auto bad = word(6);
        bad.last = false;
        CHECK(h.accept_address(address(0)) && !h.accept_write(bad));
        tick(h,8);
        CHECK(!h.good() && !h.response() && !h.pay(0));
        CHECK(!h.idle() && h.paid() == 0 && h.paid_injected_errors() == 0);
        expect_lines(h,{});
    }
}

void old_error_after_malformed_payment() {
    test("early and foreign B payment cannot retract or book a selected old pair");
    Store h(1u);
    expect_owed_pair(h,true,0,30);
    CHECK(!h.pay(0) && !h.good() && !h.response());
    tick(h,3);
    expect_b(h,2);
    CHECK(!h.pay(0x20) && h.paid() == 0 && h.paid_injected_errors() == 0);
    CHECK(!h.accept_address(address(0)) && !h.accept_write(word(42)));
    tick(h,3);
    expect_b(h,2);
    expect_lines(h,{});
    CHECK(h.pay(0) && !h.good() && h.idle() && !h.response());
    CHECK(!h.pay(0) && h.paid() == 1 && h.paid_injected_errors() == 1);
    CHECK(!h.aw_ready() && !h.w_ready());
    expect_lines(h,{});
}
} // namespace

int main() {
    paid_sequence(std::nullopt,true);
    for (unsigned selected=1; selected<=4; ++selected) {
        paid_sequence(selected,true);
        paid_sequence(selected,false);
    }
    invalid_configuration();
    bad_halves();
    old_error_after_malformed_payment();
    std::printf("P183_COMPLETION_STORE_ONE_SHOT_PASS checks=%u cases=%u\n", checks, cases);
}
