// SPDX-License-Identifier: Apache-2.0
#include "dxa_guarded_batch.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

namespace {
namespace q = vortex::dxa::guarded_batch;
namespace le = vortex::dxa::le128;
using q::Event;
using q::Phase;
using q::Reason;
using q::Session;

constexpr std::uint32_t boot_epoch = 0x3165;
constexpr q::Identity a{64, 0x124, 0xa7}, b{128, 0x125, 0xa7};
constexpr q::BootReceipt boot_ok{boot_epoch, 0, 0xf, true, true};

unsigned checks = 0, scenarios = 0;
const char* scenario = "";

void select(const char* name) {
    scenario = name;
    ++scenarios;
}

void require(bool pass, const char* condition, int line) {
    ++checks;
    if (!pass) {
        std::fprintf(stderr, "dxa_guarded_batch_host:%d [%s] %s failed (check %u)\n",
                     line, scenario, condition, checks);
        std::exit(EXIT_FAILURE);
    }
}

#define CHECK(condition) require((condition), #condition, __LINE__)

constexpr unsigned nibble(char c) {
    return c >= 'a' ? 10u + unsigned(c - 'a') : unsigned(c - '0');
}
constexpr le::WireRecord literal(const char (&s)[257]) {
    le::WireRecord r{};
    for (std::size_t i = 0; i < r.size(); ++i)
        r[i] = static_cast<std::uint8_t>(16u * nibble(s[2 * i]) + nibble(s[2 * i + 1]));
    return r;
}

// Independent exact bytes in ascending address order, not output from encode().
constexpr std::array<le::WireRecord, 2> records{
    literal("44584132010102003d02000000000000"
            "05000000000000000000050000000000"
            "00000000000000000000000000000000"
            "00000000000000000400000000000000"
            "00000000000000000000000000000000"
            "00000000000008070605040302011400"
            "00000000000000000000000000000000"
            "00000000000000000000000000000000"),
    literal("4458413201020200bd04000000000000"
            "03000200000000000000020002000000"
            "00000000ffffffff0100000000000000"
            "00000000000000000400000000001100"
            "00000000000000000000000000000000"
            "0000000000009b57310df0efcdab1000"
            "00000000000000000000000000000000"
            "00000000000000000000000000000000"),
};

std::array<q::Job, 2> jobs() {
    le::Descriptor x{}, y{};
    x.rank = 1;
    x.element_log2 = 2;
    x.source = 0x23d;
    x.axes[0] = {5, 5, 0, 4};
    x.out_of_bounds_fill = 0x0102030405060708ull;
    x.expected_bytes = 20;
    y.rank = 2;
    y.element_log2 = 2;
    y.source = 0x4bd;
    y.axes[0] = {3, 2, -1, 4};
    y.axes[1] = {2, 2, 1, 0x11};
    y.out_of_bounds_fill = 0xabcdeff00d31579bull;
    y.expected_bytes = 16;
    return {q::Job{a.epoch, a.tag, x}, q::Job{b.epoch, b.tag, y}};
}

bool same(q::Identity l, q::Identity r) {
    return l.ticket == r.ticket && l.epoch == r.epoch && l.tag == r.tag;
}
bool same(q::BootReceipt l, q::BootReceipt r) {
    return l.epoch == r.epoch && l.status == r.status && l.paid_mask == r.paid_mask
        && l.writer_configured == r.writer_configured && l.reader_configured == r.reader_configured;
}
bool same(q::IngestReceipt l, q::IngestReceipt r) {
    return same(l.identity, r.identity) && l.status == r.status && l.beats == r.beats
        && l.stage_paid == r.stage_paid;
}
bool same(q::Completion l, q::Completion r) {
    return same(l.identity, r.identity) && l.success == r.success
        && l.first_response == r.first_response && l.second_response == r.second_response;
}

constexpr q::IngestReceipt stage_ok(q::Identity id) { return {id, 0, 2, true}; }

template<class T>
T offer(const Session& s, Phase phase) {
    CHECK(s.phase() == phase);
    const auto current = s.pending();
    CHECK(current && std::holds_alternative<T>(*current));
    return std::get<T>(*current);
}

void no_offer(const Session& s, Phase phase) {
    CHECK(s.phase() == phase);
    CHECK(!s.pending());
}

void no_results(const Session& s) {
    CHECK(!s.boot_result());
    CHECK(!s.staged()[0] && !s.staged()[1]);
    CHECK(!s.completed()[0] && !s.completed()[1]);
}

void no_completions(const Session& s) { CHECK(!s.completed()[0] && !s.completed()[1]); }

void parked(const Session& s, Reason reason) {
    no_offer(s, Phase::parked);
    CHECK(s.reason() == reason);
}

void prepare(Session& s) {
    CHECK(s.prepare(boot_epoch, jobs()).status == q::Preparation::ready);
}

void book_boot(Session& s) {
    CHECK(offer<q::Boot>(s, Phase::boot).epoch == boot_epoch);
    no_results(s);
    CHECK(s.accept_offer(q::Boot{boot_epoch}) == Event::advanced);
}

q::Seed expected_seed(std::size_t index) {
    q::Seed s{boot_epoch, static_cast<std::uint8_t>(index), {}};
    for (std::size_t i = 0; i < 64; ++i)
        s.data[i] = records[index / 2][(index % 2) * 64 + i];
    return s;
}

void compare_seed(const Session& s, const q::Seed& expected) {
    const auto y = offer<q::Seed>(s, Phase::seed);
    CHECK(y.epoch == expected.epoch && y.index == expected.index);
    // Compare each accepted seed to independent complete bytes, not roundtrip.
    CHECK(y.data == expected.data);
}

void book_seeds(Session& s, std::size_t n) {
    for (std::size_t i = 0; i < n; ++i) {
        const auto e = expected_seed(i);
        compare_seed(s, e);
        CHECK(s.accept_offer(e) == Event::advanced);
    }
}

void through_boot(Session& s) {
    prepare(s);
    book_boot(s);
    book_seeds(s, 4);
    no_offer(s, Phase::boot_receipt);
}

void pay_and_activate(Session& s) {
    CHECK(s.accept_boot(boot_ok) == Event::advanced);
    CHECK(s.boot_result() && same(*s.boot_result(), boot_ok));
    no_offer(s, Phase::activation);
    CHECK(s.observe_activation() == Event::advanced);
}

void book_ingest(Session& s, q::Identity who) {
    CHECK(same(offer<q::Ingest>(s, Phase::ingest).identity, who));
    CHECK(s.accept_offer(q::Ingest{who}) == Event::advanced);
    no_offer(s, Phase::ingest_receipt);
}

void through_stages(Session& s) {
    through_boot(s);
    pay_and_activate(s);
    book_ingest(s, a);
    CHECK(s.accept_ingest(stage_ok(a)) == Event::advanced);
    book_ingest(s, b);
    CHECK(s.accept_ingest(stage_ok(b)) == Event::advanced);
}

void both_staged(const Session& s) {
    CHECK(s.staged()[0] && same(*s.staged()[0], stage_ok(a)));
    CHECK(s.staged()[1] && same(*s.staged()[1], stage_ok(b)));
}

void check_word(const Session& s, Phase p, std::uint32_t address, std::uint32_t data) {
    const auto got = offer<q::Doorbell>(s, p);
    CHECK(got.address == address && got.data == data && got.strobe == 0xf);
}

void book_word(Session& s, Phase p, Phase wait, std::uint32_t address, std::uint32_t data) {
    check_word(s, p, address, data);
    CHECK(s.accept_offer(q::Doorbell{address, data, 0xf}) == Event::advanced);
    no_offer(s, wait);
}

void through_doorbell(Session& s) {
    through_stages(s);
    book_word(s, Phase::low, Phase::low_receipt, 0x120, 128);
    CHECK(s.accept_doorbell({0x120, 0}) == Event::advanced);
    book_word(s, Phase::high, Phase::high_receipt, 0x124, 0);
    CHECK(s.accept_doorbell({0x124, 0}) == Event::advanced);
    no_offer(s, Phase::completion);
    no_completions(s);
}

void atomic_preparation_and_paid_normal() {
    select("atomic preparation and separately paid complete batch");
    Session s;
    auto source = jobs();
    no_offer(s, Phase::idle);
    no_results(s);
    CHECK(s.prepare(0, source).status == q::Preparation::invalid_epoch);
    source[1].epoch = 0;
    CHECK(s.prepare(boot_epoch, source).status == q::Preparation::invalid_epoch);
    source[1] = jobs()[1];
    source[0].epoch = 0;
    CHECK(s.prepare(boot_epoch, source).status == q::Preparation::invalid_epoch);
    source[0] = jobs()[0];
    source[1].descriptor.source |= 1ull << 32;  // Same low address, illegal host width.
    const auto malformed = s.prepare(boot_epoch, source);
    CHECK(malformed.status == q::Preparation::invalid_record && malformed.slot == 1
          && malformed.record_status == le::WireStatus::field_width);
    no_offer(s, Phase::idle);
    no_results(s);
    source = jobs();
    CHECK(s.prepare(boot_epoch, source).status == q::Preparation::ready);

    // Alter all borrowed inputs before progress and a returned offer copy
    // while stalled. Original four seed payloads and both IDs must survive.
    source[0].descriptor = {};
    source[0].epoch = 0xffffffffu;
    source[0].tag = 0xff;
    source[1].descriptor.axes[1].origin = -257;
    source[1].descriptor.out_of_bounds_fill = 0;
    source[1].epoch = 999;
    source[1].tag = 1;
    CHECK(s.prepare(9, source).status == q::Preparation::not_idle);
    book_boot(s);
    auto detached = offer<q::Seed>(s, Phase::seed);
    detached.data[0] ^= 0xff;
    CHECK(detached.data != expected_seed(0).data);
    for (unsigned sample = 0; sample < 3; ++sample)
        compare_seed(s, expected_seed(0));
    book_seeds(s, 4);

    // A hypothetical visible but unaccepted transport report is no callback.
    for (unsigned sample = 0; sample < 3; ++sample) {
        no_offer(s, Phase::boot_receipt);
        no_results(s);
    }
    pay_and_activate(s);
    book_ingest(s, a);
    CHECK(!s.staged()[0]);
    CHECK(s.accept_ingest(stage_ok(a)) == Event::advanced);
    book_ingest(s, b);
    for (unsigned sample = 0; sample < 3; ++sample) {
        no_offer(s, Phase::ingest_receipt);
        CHECK(s.staged()[0] && !s.staged()[1]);
    }
    CHECK(s.accept_ingest(stage_ok(b)) == Event::advanced);
    both_staged(s);

    // Without the adapter's joint AW/W notification, the original LO is
    // still offered; after that notification independently wait for its B.
    check_word(s, Phase::low, 0x120, 128);
    check_word(s, Phase::low, 0x120, 128);
    book_word(s, Phase::low, Phase::low_receipt, 0x120, 128);
    no_completions(s);
    no_offer(s, Phase::low_receipt);
    CHECK(s.accept_doorbell({0x120, 0}) == Event::advanced);
    book_word(s, Phase::high, Phase::high_receipt, 0x124, 0);
    no_completions(s);
    no_offer(s, Phase::high_receipt);
    CHECK(s.accept_doorbell({0x124, 0}) == Event::advanced);
    no_offer(s, Phase::completion);
    no_completions(s);

    const q::Completion first{a, true, 0, 0}, second{b, true, 0, 0};
    CHECK(s.accept_completion(first) == Event::advanced);
    CHECK(s.completed()[0] && same(*s.completed()[0], first) && !s.completed()[1]);
    no_offer(s, Phase::completion);
    CHECK(s.accept_completion(second) == Event::advanced);
    no_offer(s, Phase::finished);
    CHECK(s.reason() == Reason::none);
    CHECK(s.completed()[0] && same(*s.completed()[0], first));
    CHECK(s.completed()[1] && same(*s.completed()[1], second));
    CHECK(s.accept_completion(second) == Event::unexpected);
    s.observe_transport_loss();
    no_offer(s, Phase::finished);
    CHECK(s.reason() == Reason::none);
    CHECK(s.prepare(boot_epoch, jobs()).status == q::Preparation::not_idle);
    CHECK(s.completed()[0] && same(*s.completed()[0], first));
    CHECK(s.completed()[1] && same(*s.completed()[1], second));
}

void check_boot_denial(std::size_t sent, q::BootReceipt result) {
    Session s;
    prepare(s);
    book_boot(s);
    book_seeds(s, sent);
    if (sent < 4)
        compare_seed(s, expected_seed(sent));
    CHECK(!s.boot_result());
    CHECK(s.accept_boot(result) == Event::halted);
    parked(s, Reason::boot_denied);
    CHECK(s.boot_result() && same(*s.boot_result(), result));
    CHECK(!s.staged()[0] && !s.staged()[1]);
    no_completions(s);
    CHECK(s.observe_activation() == Event::unexpected);
    parked(s, Reason::boot_denied);
}

void boot_failures() {
    select("writer configuration denied before any seed");
    check_boot_denial(0, {boot_epoch, 2, 0, false, false});
    select("matched third write failed after exactly two paid");
    check_boot_denial(3, {boot_epoch, 3, 3, true, false});
    select("reader configuration denied after all four paid");
    check_boot_denial(4, {boot_epoch, 5, 0xf, true, false});
    select("attributed late transport report retains earned proof, never activates");
    check_boot_denial(4, {boot_epoch, 7, 0xf, true, true});
}

void reject_boot(q::BootReceipt r, std::size_t sent) {
    Session s;
    prepare(s);
    book_boot(s);
    book_seeds(s, sent);
    CHECK(s.accept_boot(r) == Event::unexpected);
    parked(s, Reason::protocol);
    no_results(s);
    CHECK(s.accept_boot(boot_ok) == Event::unexpected);
    parked(s, Reason::protocol);
    no_results(s);
}

void boot_protocol() {
    select("boot success cannot outrun the final accepted seed");
    reject_boot(boot_ok, 3);
    select("paid failure cannot claim unaccepted seeds");
    reject_boot({boot_epoch, 3, 3, true, false}, 1);
    select("paid seed prefix cannot have holes");
    reject_boot({boot_epoch, 3, 5, true, false}, 3);
    select("wrong full boot epoch");
    reject_boot({boot_epoch | 0x80000000u, 0, 0xf, true, true}, 4);
    select("matched media failure cannot also credit its failing write");
    reject_boot({boot_epoch, 3, 7, true, false}, 3);
    select("writer cfg failure needs to predate the first seed");
    reject_boot({boot_epoch, 2, 0, false, false}, 1);
    select("reader cfg failure requires prior four payments");
    reject_boot({boot_epoch, 5, 7, true, false}, 3);
    select("reader cfg cannot be both failed and installed");
    reject_boot({boot_epoch, 5, 0xf, true, true}, 4);
    select("generic late fault cannot discard earlier earned seed payments");
    reject_boot({boot_epoch, 7, 1, true, false}, 3);
    select("a generic fault cannot undo installed writer proof after seed accept");
    reject_boot({boot_epoch, 6, 0, false, false}, 1);

    select("premature activation is not the prior boot receipt");
    Session early;
    through_boot(early);
    CHECK(early.observe_activation() == Event::unexpected);
    parked(early, Reason::protocol);
    no_results(early);

    select("transport lost after exact boot receipt, before actual activation");
    Session lost;
    through_boot(lost);
    CHECK(lost.accept_boot(boot_ok) == Event::advanced);
    no_offer(lost, Phase::activation);
    lost.observe_transport_loss();
    parked(lost, Reason::transport_lost);
    CHECK(lost.observe_activation() == Event::unexpected);
    parked(lost, Reason::transport_lost);
    CHECK(lost.boot_result() && same(*lost.boot_result(), boot_ok));
    CHECK(!lost.staged()[0] && !lost.staged()[1]);
}

void wrong_producer_offer() {
    select("seed acceptance with one modified byte is not the old offer");
    Session s;
    prepare(s);
    book_boot(s);
    auto changed = expected_seed(0);
    changed.data.back() ^= 1;
    CHECK(s.accept_offer(changed) == Event::unexpected);
    parked(s, Reason::protocol);
    CHECK(s.accept_offer(expected_seed(0)) == Event::unexpected);
    no_results(s);

    select("duplicate previously accepted seed cannot consume next index");
    Session dup;
    prepare(dup);
    book_boot(dup);
    book_seeds(dup, 1);
    compare_seed(dup, expected_seed(1));
    CHECK(dup.accept_offer(expected_seed(0)) == Event::unexpected);
    parked(dup, Reason::protocol);
    no_results(dup);
}

void ingest_cases() {
    select("upper metadata error after older slot actually staged");
    {
        Session s;
        through_boot(s);
        pay_and_activate(s);
        book_ingest(s, a);
        CHECK(s.accept_ingest(stage_ok(a)) == Event::advanced);
        book_ingest(s, b);
        const q::IngestReceipt denied{b, 2, 1, false};
        CHECK(s.accept_ingest(denied) == Event::halted);
        parked(s, Reason::ingest_denied);
        CHECK(s.staged()[0] && same(*s.staged()[0], stage_ok(a)));
        CHECK(s.staged()[1] && same(*s.staged()[1], denied));
        no_completions(s);
    }
    select("foreign slot epoch cannot stage even with original ticket and equal tag");
    {
        Session s;
        through_boot(s);
        pay_and_activate(s);
        book_ingest(s, a);
        CHECK(s.accept_ingest(stage_ok(a)) == Event::advanced);
        book_ingest(s, b);
        CHECK(s.accept_ingest(stage_ok({b.ticket, a.epoch, b.tag})) == Event::unexpected);
        parked(s, Reason::protocol);
        CHECK(s.staged()[0] && same(*s.staged()[0], stage_ok(a)));
        CHECK(!s.staged()[1]);
    }
    select("matching ingest response before accepted request is unowned");
    {
        Session s;
        through_boot(s);
        pay_and_activate(s);
        CHECK(same(offer<q::Ingest>(s, Phase::ingest).identity, a));
        CHECK(s.accept_ingest(stage_ok(a)) == Event::unexpected);
        parked(s, Reason::protocol);
        CHECK(!s.staged()[0] && !s.staged()[1]);
    }
    struct Invalid {
        const char* name;
        q::IngestReceipt receipt;
    };
    constexpr std::array<Invalid, 6> invalids{{
        {"OK ingest without paid stage is malformed", {a, 0, 2, false}},
        {"OK ingest without two received beats is malformed", {a, 0, 1, true}},
        {"a failed metadata read cannot pay the full beat count", {a, 2, 2, false}},
        {"span validation follows both successful reads", {a, 4, 1, false}},
        {"bad context is denied before any read", {a, 1, 1, false}},
        {"rejected wire record cannot also stage", {a, 3, 2, true}},
    }};
    for (const auto& invalid : invalids) {
        select(invalid.name);
        Session s;
        through_boot(s);
        pay_and_activate(s);
        book_ingest(s, a);
        CHECK(s.accept_ingest(invalid.receipt) == Event::unexpected);
        parked(s, Reason::protocol);
        CHECK(!s.staged()[0] && !s.staged()[1]);
    }
}

void doorbell_cases() {
    select("correct apparent LO response is unowned before actual AW/W acceptance");
    {
        Session s;
        through_stages(s);
        check_word(s, Phase::low, 0x120, 128);
        CHECK(s.accept_doorbell({0x120, 0}) == Event::unexpected);
        parked(s, Reason::protocol);
        both_staged(s);
        no_completions(s);
    }
    select("matched LO bus denial does not post HI or retire");
    {
        Session s;
        through_stages(s);
        book_word(s, Phase::low, Phase::low_receipt, 0x120, 128);
        CHECK(s.accept_doorbell({0x120, 2}) == Event::halted);
        parked(s, Reason::doorbell_denied);
        CHECK(s.accept_doorbell({0x120, 0}) == Event::unexpected);
        parked(s, Reason::doorbell_denied);
        both_staged(s);
        no_completions(s);
    }
    select("an accepted partial-strobe write cannot masquerade as LO");
    {
        Session s;
        through_stages(s);
        check_word(s, Phase::low, 0x120, 128);
        CHECK(s.accept_offer(q::Doorbell{0x120, 128, 0x7}) == Event::unexpected);
        parked(s, Reason::protocol);
        both_staged(s);
        no_completions(s);
    }
    select("stale accepted LO receipt cannot pay the original HI");
    {
        Session s;
        through_stages(s);
        book_word(s, Phase::low, Phase::low_receipt, 0x120, 128);
        CHECK(s.accept_doorbell({0x120, 0}) == Event::advanced);
        book_word(s, Phase::high, Phase::high_receipt, 0x124, 0);
        CHECK(s.accept_doorbell({0x120, 0}) == Event::unexpected);
        parked(s, Reason::protocol);
        both_staged(s);
        no_completions(s);
    }
    select("ambiguous HI transport loss cannot retry or synthesize payment");
    {
        Session s;
        through_stages(s);
        book_word(s, Phase::low, Phase::low_receipt, 0x120, 128);
        CHECK(s.accept_doorbell({0x120, 0}) == Event::advanced);
        book_word(s, Phase::high, Phase::high_receipt, 0x124, 0);
        s.observe_transport_loss();
        parked(s, Reason::transport_lost);
        CHECK(s.accept_doorbell({0x124, 0}) == Event::unexpected);
        CHECK(s.accept_offer(q::Doorbell{0x124, 0, 0xf}) == Event::unexpected);
        CHECK(s.prepare(boot_epoch, jobs()).status == q::Preparation::not_idle);
        parked(s, Reason::transport_lost);
        both_staged(s);
        no_completions(s);
    }
}

void reject_wrong_completion(const char* name, q::Identity suspect) {
    select(name);
    Session s;
    through_doorbell(s);
    const q::Completion first{a, true, 0, 0};
    CHECK(s.accept_completion(first) == Event::advanced);
    CHECK(s.accept_completion({suspect, true, 0, 0}) == Event::unexpected);
    parked(s, Reason::protocol);
    CHECK(s.completed()[0] && same(*s.completed()[0], first));
    CHECK(!s.completed()[1]);
    CHECK(s.accept_completion({b, true, 0, 0}) == Event::unexpected);
    parked(s, Reason::protocol);
    CHECK(!s.completed()[1]);
}

void completion_cases() {
    reject_wrong_completion("same A tag cannot pay B", a);
    reject_wrong_completion("low ticket alias rejected", {b.ticket | (1ull << 32), b.epoch, b.tag});
    reject_wrong_completion("low epoch alias rejected", {b.ticket, b.epoch | 0x80000000u, b.tag});
    reject_wrong_completion("other tag rejected", {b.ticket, b.epoch, 0xa6});
    select("paid service failure with two legitimate OK B can continue");
    {
        Session s;
        through_doorbell(s);
        const q::Completion failed{a, false, 0, 0}, good{b, true, 0, 0};
        CHECK(s.accept_completion(failed) == Event::advanced);
        no_offer(s, Phase::completion);
        CHECK(s.completed()[0] && same(*s.completed()[0], failed) && !s.completed()[1]);
        CHECK(s.accept_completion(good) == Event::advanced);
        no_offer(s, Phase::finished);
        CHECK(s.reason() == Reason::none);
        CHECK(s.completed()[0] && same(*s.completed()[0], failed));
        CHECK(s.completed()[1] && same(*s.completed()[1], good));
    }
    select("matching reported second B error halts despite paid typed report");
    {
        Session s;
        through_doorbell(s);
        const q::Completion failed{a, false, 0, 2};
        CHECK(s.accept_completion(failed) == Event::halted);
        parked(s, Reason::completion_transport);
        CHECK(s.completed()[0] && same(*s.completed()[0], failed));
        CHECK(!s.completed()[1]);
        CHECK(s.accept_completion({b, true, 0, 0}) == Event::unexpected);
        parked(s, Reason::completion_transport);
        both_staged(s);
        CHECK(s.completed()[0] && same(*s.completed()[0], failed));
    }
    select("transport error cannot coexist with an outward success");
    {
        Session s;
        through_doorbell(s);
        CHECK(s.accept_completion({a, true, 0, 2}) == Event::unexpected);
        parked(s, Reason::protocol);
        no_completions(s);
    }
}

} // namespace

int main() {
    atomic_preparation_and_paid_normal();
    boot_failures();
    boot_protocol();
    wrong_producer_offer();
    ingest_cases();
    doorbell_cases();
    completion_cases();
    std::printf("PASS dxa_guarded_batch_host checks=%u scenarios=%u\n", checks, scenarios);
}
