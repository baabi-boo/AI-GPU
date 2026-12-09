// SPDX-License-Identifier: Apache-2.0
// Host-only receipt oracle. No simulated device action is credited here.
#include "dxa_transport_client.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <utility>
#include <variant>

namespace api = vortex::dxa::transport_client;
namespace batch = vortex::dxa::guarded_batch;
namespace wire = vortex::dxa::le128;

namespace {

using Kind = api::CommandKind;
using Disposition = api::Disposition;
using Phase = batch::Phase;
using Reason = batch::Reason;
using Event = batch::Event;
using Jobs = std::array<api::Job, batch::slot_count>;

constexpr std::uint32_t boot_epoch = 0x12f;
constexpr batch::Identity first{64, 0x124, 0xa7};
constexpr batch::Identity second{128, 0x125, 0xa7};
constexpr api::InitializationReceipt initialized{1, 0xf, 0, false};
constexpr api::BootReceipt good_boot{2, {boot_epoch, 0, 0xf, true, true}};
constexpr api::BootReceipt denied_boot{2, {boot_epoch, 3, 3, true, false}};

unsigned checks = 0;
unsigned cases = 0;
const char* scenario = "";
void start(const char* name) {
    scenario = name;
    ++cases;
}
void require(bool ok, const char* expression, int line) {
    ++checks;
    if (!ok) {
        std::fprintf(stderr, "%s:%d: %s\n", scenario, line, expression);
        std::exit(EXIT_FAILURE);
    }
}
#define CHECK(e) require((e), #e, __LINE__)

Jobs jobs() {
    wire::Descriptor a{};
    a.source = 0x23d;
    a.rank = 1;
    a.element_log2 = 2;
    a.axes[0] = {6, 5, 1, 4};
    a.out_of_bounds_fill = 0x0102030405060708ULL;
    a.expected_bytes = 20;
    auto b = a;
    b.source = 0x4bd;
    b.axes[0] = {5, 5, 0, 4};
    b.out_of_bounds_fill = 0xf1f2f3f4f5f6f7f8ULL;
    return {{{first.epoch, first.tag, a}, {second.epoch, second.tag, b}}};
}

batch::SeedBytes expected_seed(unsigned index) {
    // Independent wire literals: no call to the production codec.
    const bool slot_b = index >= 2;
    batch::SeedBytes data{};
    if ((index & 1u) == 0) {
        data = {0x44, 0x58, 0x41, 0x32, 1, 1, 2, 0};
        data[8] = slot_b ? 0xbd : 0x3d;
        data[9] = slot_b ? 4 : 2;
        data[16] = slot_b ? 5 : 6;
        data[26] = 5;
        data[36] = slot_b ? 0 : 1;
        data[56] = 4;
    } else {
        for (unsigned i = 0; i < 8; ++i)
            data[22 + i] = static_cast<std::uint8_t>((slot_b ? 0xf8u : 8u) - i);
        data[30] = 20;
    }
    return data;
}

bool same(batch::Identity a, batch::Identity b) {
    return a.ticket == b.ticket && a.epoch == b.epoch && a.tag == b.tag;
}
bool same(const api::Command& a, const api::Command& b) {
    return a.kind == b.kind && a.token == b.token && a.ticket == b.ticket
        && a.epoch == b.epoch && a.tag == b.tag && a.seed_index == b.seed_index && a.seed == b.seed;
}
bool same(api::ManagementReceipt a, api::ManagementReceipt b) {
    return a.status == b.status && a.kind == b.kind && a.token == b.token;
}
bool same(api::InitializationReceipt a, api::InitializationReceipt b) {
    return a.token == b.token && a.completed_mask == b.completed_mask
        && a.bresp == b.bresp && a.interrupted == b.interrupted;
}
bool same(batch::BootReceipt a, batch::BootReceipt b) {
    return a.epoch == b.epoch && a.status == b.status && a.paid_mask == b.paid_mask
        && a.writer_configured == b.writer_configured && a.reader_configured == b.reader_configured;
}
bool same(batch::IngestReceipt a, batch::IngestReceipt b) {
    return same(a.identity, b.identity) && a.status == b.status
        && a.beats == b.beats && a.stage_paid == b.stage_paid;
}
bool same(const batch::Completion& a, const batch::Completion& b) {
    return same(a.identity, b.identity) && a.success == b.success
        && a.first_response == b.first_response && a.second_response == b.second_response;
}
bool same(const api::ServiceReport& a, const api::ServiceReport& b) {
    return a.publish_status == b.publish_status && a.publish_committed_bytes == b.publish_committed_bytes
        && a.fetch_valid == b.fetch_valid && a.fetch_status == b.fetch_status
        && a.fetch_meta_beats == b.fetch_meta_beats && a.fetch_corrected == b.fetch_corrected
        && a.child_valid == b.child_valid && a.aggregate_cta_mask == b.aggregate_cta_mask
        && a.aggregate_notified_mask == b.aggregate_notified_mask
        && a.aggregate_outcome == b.aggregate_outcome && a.aggregate_status == b.aggregate_status
        && a.aggregate_codec_status == b.aggregate_codec_status && a.committed_bytes == b.committed_bytes
        && a.lease_protocol_fault == b.lease_protocol_fault;
}

class Driver {
public:
    api::Client client;
    void prepare() {
        auto source = jobs();
        CHECK(client.prepare(boot_epoch, source).status == batch::Preparation::ready);
        // Published seed offers must come from the prepared copy, not these values.
        source[0].descriptor.source = 0;
        source[1].descriptor.out_of_bounds_fill = 0;
        source[1].tag = 0;
        CHECK(client.session().phase() == Phase::boot);
        CHECK(!client.initialization());
        CHECK(!client.session().boot_result());
        CHECK(!client.stopped() && !client.protocol_fault());
    }
    void capture(const api::Command& expected, Phase before) {
        CHECK(client.session().phase() == before);
        const auto peek = client.pending_command();
        CHECK(peek && same(*peek, expected));
        auto unrelated_copy = *peek;
        unrelated_copy.seed.back() ^= 0xff;
        unrelated_copy.token ^= 0x100;
        CHECK(!same(unrelated_copy, expected));
        for (unsigned i = 0; i < 3; ++i) {
            const auto held = client.pending_command();
            CHECK(held && same(*held, expected));
        }
        const auto old = client.last_disposition();
        CHECK(client.accept_capture(*peek) == Event::advanced);
        CHECK(!client.pending_command());
        CHECK(client.session().phase() == before);
        const auto after = client.last_disposition();
        CHECK(old.has_value() == after.has_value());
        CHECK(!old || (after && same(*old, *after)));
    }
    void taken(Kind kind, std::uint16_t token, Phase after) {
        const api::ManagementReceipt report{Disposition::lower_taken, kind, token};
        CHECK(client.accept_disposition(report) == Event::advanced);
        CHECK(client.last_disposition() && same(*client.last_disposition(), report));
        CHECK(client.session().phase() == after);
    }
    void capture_initialization() {
        capture(api::Command{Kind::initialize, 1}, Phase::boot);
        CHECK(!client.initialization());
    }
    void initialize() {
        capture_initialization();
        CHECK(client.accept_initialization(initialized) == Event::advanced);
        CHECK(client.initialization() && same(*client.initialization(), initialized));
        CHECK(!client.last_disposition());
    }
    void boot_started() {
        initialize();
        capture({Kind::boot, 2, 0, boot_epoch}, Phase::boot);
        CHECK(!client.session().boot_result());
        taken(Kind::boot, 2, Phase::seed);
    }
    void capture_seed(unsigned i) {
        const auto token = static_cast<std::uint16_t>(3u + i);
        const auto index = static_cast<std::uint8_t>(i);
        capture({Kind::seed, token, 0, boot_epoch, 0, index, expected_seed(i)}, Phase::seed);
        const auto semantic = client.session().pending();
        CHECK(semantic.has_value());
        const auto* seed = std::get_if<batch::Seed>(&*semantic);
        CHECK(seed && seed->index == index && seed->epoch == boot_epoch && seed->data == expected_seed(i));
        CHECK(!client.session().boot_result());
    }
    void seed_through(unsigned n) {
        boot_started();
        for (unsigned i = 0; i < n; ++i) {
            capture_seed(i);
            taken(Kind::seed, static_cast<std::uint16_t>(3u + i), i == 3 ? Phase::boot_receipt : Phase::seed);
        }
    }
    void activate() {
        seed_through(4);
        CHECK(!client.pending_command() && !client.session().boot_result());
        CHECK(client.accept_boot(good_boot) == Event::advanced);
        CHECK(client.session().boot_result() && same(*client.session().boot_result(), good_boot.original));
        CHECK(client.session().phase() == Phase::activation);
        CHECK(!client.pending_command());
        CHECK(client.observe_activation() == Event::advanced);
        CHECK(client.session().phase() == Phase::ingest);
    }
    void capture_ingest(batch::Identity id, std::uint16_t token) {
        capture({Kind::ingest, token, id.ticket, id.epoch, id.tag}, Phase::ingest);
    }
    void stage(batch::Identity id, std::uint16_t token, std::size_t slot, Phase after) {
        capture_ingest(id, token);
        taken(Kind::ingest, token, Phase::ingest_receipt);
        const api::IngestReceipt report{token, {id, 0, 2, true}};
        CHECK(!client.pending_command() && !client.session().staged()[slot]);
        CHECK(client.accept_ingest(report) == Event::advanced);
        CHECK(client.session().staged()[slot] && same(*client.session().staged()[slot], report.original));
        CHECK(client.session().phase() == after);
    }
    void staged() {
        activate();
        stage(first, 7, 0, Phase::ingest);
        stage(second, 8, 1, Phase::low);
    }
    void capture_post(bool high) {
        capture({high ? Kind::post_high : Kind::post_low, static_cast<std::uint16_t>(high ? 10 : 9)},
                high ? Phase::high : Phase::low);
    }
    void post_takes(bool high) {
        capture_post(high);
        taken(high ? Kind::post_high : Kind::post_low, static_cast<std::uint16_t>(high ? 10 : 9),
              high ? Phase::high_receipt : Phase::low_receipt);
        CHECK(!client.pending_command());
        CHECK(!client.completed()[0] && !client.completed()[1]);
    }
    void post(bool high) {
        post_takes(high);
        CHECK(client.accept_post({static_cast<std::uint16_t>(high ? 10 : 9), high, 0}) == Event::advanced);
        CHECK(client.session().phase() == (high ? Phase::completion : Phase::high));
    }
    void high_due() {
        staged();
        post(false);
        post_takes(true);
    }
    void posted() {
        high_due();
        CHECK(client.accept_post({10, true, 0}) == Event::advanced);
        CHECK(client.session().phase() == Phase::completion);
        CHECK(empty(0) && empty(1));
    }
    bool empty(std::size_t slot) const {
        return !client.completed()[slot] && !client.session().completed()[slot];
    }
    void retained(std::size_t slot, const api::DetailedCompletion& expected) const {
        const auto& got = client.completed()[slot];
        const auto& nested = client.session().completed()[slot];
        CHECK(got && nested);
        CHECK(same(got->original, expected.original) && same(*nested, expected.original));
        CHECK(same(got->service, expected.service));
    }
};

api::DetailedCompletion report(batch::Identity id, bool partial,
                               std::uint8_t second_b = 0, bool corrected = false) {
    api::DetailedCompletion r{};
    r.original = {id, !partial && second_b == 0, 0, second_b};
    r.service.publish_committed_bytes = 128;
    r.service.fetch_valid = true;
    r.service.fetch_meta_beats = 2;
    r.service.fetch_corrected = corrected;
    r.service.child_valid = true;
    r.service.aggregate_cta_mask = r.service.aggregate_notified_mask = 5;
    r.service.aggregate_outcome = partial ? 2 : 0;
    r.service.aggregate_status = partial ? 3 : 0;
    r.service.committed_bytes = partial ? std::array<std::uint16_t, 3>{8, 0, 8}
                                       : std::array<std::uint16_t, 3>{20, 0, 20};
    return r;
}

void two_results() {
    start("atomic prepare, stable command, and distinct same-tag paid completions");
    Driver d;
    auto bad = jobs();
    bad[1].descriptor.source = 0x1'0000'04bdULL;
    const auto rejection = d.client.prepare(boot_epoch, bad);
    CHECK(rejection.status == batch::Preparation::invalid_record && rejection.slot == 1
          && rejection.record_status == wire::WireStatus::field_width);
    CHECK(!d.client.pending_command() && d.client.session().phase() == Phase::idle);
    CHECK(d.client.prepare(0, jobs()).status == batch::Preparation::invalid_epoch);
    auto unowned = jobs();
    unowned[1].epoch = 0;
    CHECK(d.client.prepare(boot_epoch, unowned).status == batch::Preparation::invalid_epoch);
    CHECK(!d.client.pending_command() && d.client.session().phase() == Phase::idle);
    d.prepare();
    d.posted();

    const auto a = report(first, true);
    const auto b = report(second, false, 0, true);
    for (unsigned i = 0; i < 5; ++i)
        CHECK(d.empty(0) && d.empty(1) && !d.client.pending_command()); // No paid callback.
    CHECK(d.client.accept_completion(a) == Event::advanced);
    d.retained(0, a);
    CHECK(d.empty(1) && d.client.session().phase() == Phase::completion);
    CHECK(!d.client.stopped() && !d.client.protocol_fault());
    CHECK(d.client.accept_completion(b) == Event::advanced);
    d.retained(0, a);
    d.retained(1, b);
    CHECK(d.client.session().phase() == Phase::finished && !d.client.pending_command());
    CHECK(d.client.prepare(boot_epoch, jobs()).status == batch::Preparation::not_idle);
    auto replay = b;
    replay.service.fetch_corrected = false;
    CHECK(d.client.accept_completion(replay) == Event::unexpected);
    d.retained(0, a);
    d.retained(1, b);
}

void transport_failure() {
    start("paid completion B failure retains successful inner report");
    Driver d;
    d.prepare();
    d.posted();
    const auto a = report(first, false, 2);
    CHECK(d.client.accept_completion(a) == Event::halted);
    d.retained(0, a);
    CHECK(d.client.stopped() && !d.client.protocol_fault());
    CHECK(d.client.session().phase() == Phase::parked
          && d.client.session().reason() == Reason::completion_transport);
    CHECK(d.empty(1) && !d.client.pending_command());
    CHECK(d.client.accept_completion(report(second, false)) == Event::unexpected);
    CHECK(d.empty(1));
    d.retained(0, a);
}

void seed_canceled(bool old_first) {
    // Each independent client models a different coordinated device reset.
    start(old_first ? "boot denial then unissued Seed3" : "unissued Seed3 then boot denial");
    Driver d;
    d.prepare();
    d.seed_through(3);
    d.capture_seed(3);
    const api::ManagementReceipt issued{Disposition::lower_taken, Kind::seed, 5};
    const api::ManagementReceipt canceled{Disposition::not_issued, Kind::seed, 6};
    auto pay_cancel = [&] {
        CHECK(d.client.accept_disposition(canceled) == Event::halted);
        CHECK(d.client.last_disposition() && same(*d.client.last_disposition(), canceled));
        CHECK(!d.client.pending_command() && d.client.stopped() && !d.client.protocol_fault());
    };
    auto pay_boot = [&] {
        CHECK(d.client.accept_boot(denied_boot) == Event::halted);
        CHECK(d.client.session().boot_result() && same(*d.client.session().boot_result(), denied_boot.original));
        CHECK(d.client.session().reason() == Reason::boot_denied);
        CHECK(!d.client.pending_command() && d.client.stopped() && !d.client.protocol_fault());
    };
    if (old_first) {
        pay_boot();
        CHECK(d.client.last_disposition() && same(*d.client.last_disposition(), issued));
        pay_cancel();
    } else {
        pay_cancel();
        CHECK(!d.client.session().boot_result());
        pay_boot();
    }
    CHECK(d.client.accept_disposition({Disposition::lower_taken, Kind::seed, 6}) == Event::unexpected);
    CHECK(d.client.session().boot_result() && same(*d.client.session().boot_result(), denied_boot.original));
    CHECK(!d.client.pending_command() && !d.client.session().staged()[0] && d.empty(0));
}

void initialization_cases() {
    for (const auto r : std::array<api::InitializationReceipt, 4>{{
             {1, 0, 3, false}, {1, 3, 2, false}, {1, 7, 0, true}, {1, 0xf, 0, true}}}) {
        start("authentic incomplete/interrupted setup is retained without BOOT");
        Driver d;
        d.prepare();
        d.capture_initialization();
        CHECK(d.client.accept_initialization(r) == Event::halted);
        CHECK(d.client.initialization() && same(*d.client.initialization(), r));
        CHECK(d.client.stopped() && !d.client.protocol_fault() && !d.client.pending_command());
        CHECK(!d.client.session().boot_result() && d.empty(0));
    }
    for (const auto r : std::array<api::InitializationReceipt, 6>{{
             {257, 0xf, 0, false}, {1, 5, 2, false}, {1, 3, 0, false},
             {1, 0, 0, true}, {1, 0xf, 2, false}, {1, 0xf, 4, false}}}) {
        start("unattributed or impossible setup does not get recorded");
        Driver d;
        d.prepare();
        d.capture_initialization();
        CHECK(d.client.accept_initialization(r) == Event::unexpected);
        CHECK(!d.client.initialization() && !d.client.session().boot_result());
        CHECK(d.client.stopped() && d.client.protocol_fault() && !d.client.pending_command());
    }
    start("unpaid upper initialization cannot establish a setup receipt");
    Driver d;
    d.prepare();
    CHECK(d.client.accept_initialization(initialized) == Event::unexpected);
    CHECK(!d.client.initialization() && !d.client.pending_command());
    CHECK(d.client.stopped() && d.client.protocol_fault());
}

void booking_cases() {
    start("wrong upper Seed payload is not captured");
    {
        Driver d;
        d.prepare();
        d.boot_started();
        auto bad = *d.client.pending_command();
        bad.seed.back() ^= 1;
        CHECK(d.client.accept_capture(bad) == Event::unexpected);
        CHECK(d.client.stopped() && d.client.protocol_fault() && !d.client.pending_command());
        CHECK(!d.client.session().boot_result());
    }
    for (const auto wrong : std::array<api::ManagementReceipt, 3>{{
             {Disposition::lower_taken, Kind::boot, 258},
             {Disposition::lower_taken, Kind::seed, 2},
             {static_cast<Disposition>(3), Kind::boot, 2}}}) {
        start("unmatched disposition cannot start lower Boot");
        Driver d;
        d.prepare();
        d.initialize();
        d.capture({Kind::boot, 2, 0, boot_epoch}, Phase::boot);
        CHECK(d.client.accept_disposition(wrong) == Event::unexpected);
        CHECK(!d.client.last_disposition() && !d.client.session().boot_result());
        CHECK(d.client.stopped() && d.client.protocol_fault() && !d.client.pending_command());
    }
    start("slot upper capture alone cannot pay a Boot terminal");
    {
        Driver d;
        d.prepare();
        d.initialize();
        d.capture({Kind::boot, 2, 0, boot_epoch}, Phase::boot);
        CHECK(d.client.accept_boot({2, {boot_epoch, 2, 0, false, false}}) == Event::unexpected);
        CHECK(!d.client.session().boot_result() && d.client.protocol_fault());
    }
    start("younger Seed token is not older Boot token");
    {
        Driver d;
        d.prepare();
        d.seed_through(4);
        auto bad = good_boot;
        bad.token = 6;
        CHECK(d.client.accept_boot(bad) == Event::unexpected);
        CHECK(!d.client.session().boot_result() && !d.client.pending_command() && d.client.protocol_fault());
        CHECK(d.client.accept_boot(good_boot) == Event::unexpected);
        CHECK(!d.client.session().boot_result());
    }
}

void activation_rejection() {
    start("premature activation leaves older escrowed Boot and actual denial attributable");
    {
        Driver d;
        d.prepare();
        d.initialize();
        d.capture({Kind::boot, 2, 0, boot_epoch}, Phase::boot);
        CHECK(d.client.observe_activation() == Event::unexpected);
        CHECK(d.client.session().phase() == Phase::boot && d.client.stopped() && d.client.protocol_fault());
        CHECK(!d.client.pending_command() && !d.client.session().boot_result());
        d.taken(Kind::boot, 2, Phase::seed);
        const api::BootReceipt denied{2, {boot_epoch, 2, 0, false, false}};
        CHECK(d.client.accept_boot(denied) == Event::halted);
        CHECK(d.client.session().boot_result() && same(*d.client.session().boot_result(), denied.original));
        CHECK(d.client.session().reason() == Reason::boot_denied && !d.client.pending_command());
    }
    start("activation quarantine does not spend or refuse old paid successful Boot");
    {
        Driver d;
        d.prepare();
        d.seed_through(4);
        CHECK(d.client.observe_activation() == Event::unexpected);
        CHECK(d.client.session().phase() == Phase::boot_receipt && !d.client.session().boot_result());
        CHECK(d.client.accept_boot(good_boot) == Event::advanced);
        CHECK(d.client.session().boot_result() && same(*d.client.session().boot_result(), good_boot.original));
        CHECK(d.client.observe_activation() == Event::unexpected);
        CHECK(d.client.session().phase() == Phase::activation && d.client.stopped() && d.client.protocol_fault());
        CHECK(!d.client.pending_command() && !d.client.session().staged()[0] && d.empty(0));
    }
}

void ingest_cases() {
    for (const auto r : std::array<api::IngestReceipt, 4>{{
             {263, {first, 0, 2, true}},
             {7, {{64 + (1ULL << 32), first.epoch, first.tag}, 0, 2, true}},
             {7, {{first.ticket, first.epoch + (1u << 24), first.tag}, 0, 2, true}},
             {7, {first, 0, 1, true}}}}) {
        start("wrong Ingest token/identity or incomplete Stage cannot pay");
        Driver d;
        d.prepare();
        d.activate();
        d.capture_ingest(first, 7);
        d.taken(Kind::ingest, 7, Phase::ingest_receipt);
        CHECK(d.client.accept_ingest(r) == Event::unexpected);
        CHECK(!d.client.session().staged()[0] && !d.client.session().staged()[1]);
        CHECK(!d.client.pending_command() && d.client.protocol_fault());
    }
    start("paid typed Ingest rejection retains original and never posts");
    {
        Driver d;
        d.prepare();
        d.activate();
        d.capture_ingest(first, 7);
        d.taken(Kind::ingest, 7, Phase::ingest_receipt);
        const api::IngestReceipt denied{7, {first, 3, 2, false}};
        CHECK(d.client.accept_ingest(denied) == Event::halted);
        CHECK(d.client.session().staged()[0] && same(*d.client.session().staged()[0], denied.original));
        CHECK(!d.client.session().staged()[1] && !d.client.pending_command());
        CHECK(d.client.stopped() && !d.client.protocol_fault() && d.client.session().reason() == Reason::ingest_denied);
    }
    start("older genuinely attributable Ingest may settle after a local stop");
    Driver d;
    d.prepare();
    d.activate();
    d.capture_ingest(first, 7);
    d.taken(Kind::ingest, 7, Phase::ingest_receipt);
    d.client.observe_transport_loss();
    CHECK(!d.client.pending_command() && !d.client.session().staged()[0] && d.client.stopped());
    const api::IngestReceipt exact{7, {first, 0, 2, true}};
    CHECK(d.client.accept_ingest(exact) != Event::unexpected);
    CHECK(d.client.session().staged()[0] && same(*d.client.session().staged()[0], exact.original));
    CHECK(!d.client.pending_command() && !d.client.session().staged()[1] && d.empty(0));
    CHECK(d.client.prepare(boot_epoch, jobs()).status == batch::Preparation::not_idle);
}

void post_cases() {
    for (const auto r : std::array<api::PostReceipt, 3>{{{9, true, 0}, {10, false, 0}, {10, true, 4}}}) {
        start("old LO token, wrong half or malformed BRESP is not owed HI");
        Driver d;
        d.prepare();
        d.high_due();
        CHECK(d.client.accept_post(r) == Event::unexpected);
        CHECK(d.client.protocol_fault() && !d.client.pending_command() && d.empty(0) && d.empty(1));
    }
    start("typed genuine HI denial is paid but opens no completion");
    {
        Driver d;
        d.prepare();
        d.high_due();
        CHECK(d.client.accept_post({10, true, 3}) == Event::halted);
        CHECK(d.client.session().reason() == Reason::doorbell_denied);
        CHECK(d.client.stopped() && !d.client.protocol_fault() && !d.client.pending_command());
        CHECK(d.empty(0) && d.empty(1));
        CHECK(d.client.accept_completion(report(first, false)) == Event::unexpected && d.empty(0));
    }
    start("neither upper booking nor held original HI B is a paid result");
    {
        Driver d;
        d.prepare();
        d.high_due();
        CHECK(d.client.accept_completion(report(first, true)) == Event::unexpected);
        CHECK(d.empty(0) && d.empty(1) && d.client.protocol_fault());
        // A different, genuinely owed channel can still finish.
        CHECK(d.client.accept_post({10, true, 0}) != Event::unexpected);
        CHECK(d.empty(0) && !d.client.pending_command());
    }
    start("a post B cannot pay before lower AW and W disposition");
    {
        Driver d;
        d.prepare();
        d.staged();
        d.capture_post(false);
        CHECK(d.client.accept_post({9, false, 0}) == Event::unexpected);
        CHECK(d.client.protocol_fault() && d.empty(0) && !d.client.pending_command());
    }
}

void completion_rejections() {
    constexpr auto overwidth = std::array<std::pair<std::uint8_t api::ServiceReport::*, std::uint8_t>, 8>{{
        {&api::ServiceReport::publish_status, 8}, {&api::ServiceReport::fetch_status, 8},
        {&api::ServiceReport::fetch_meta_beats, 4}, {&api::ServiceReport::aggregate_cta_mask, 8},
        {&api::ServiceReport::aggregate_notified_mask, 8}, {&api::ServiceReport::aggregate_outcome, 4},
        {&api::ServiceReport::aggregate_status, 16}, {&api::ServiceReport::aggregate_codec_status, 8}}};
    auto reject = [](const char* name, const api::DetailedCompletion& bad) {
        start(name);
        Driver d;
        d.prepare();
        d.posted();
        CHECK(d.client.accept_completion(bad) == Event::unexpected);
        CHECK(d.empty(0) && d.empty(1) && !d.client.pending_command());
        CHECK(d.client.protocol_fault() && d.client.stopped());
        CHECK(d.client.accept_completion(report(first, true)) == Event::unexpected);
        CHECK(d.empty(0) && d.empty(1));
    };
    for (const auto& field : overwidth) {
        auto bad = report(first, true);
        bad.service.*field.first = field.second;
        reject("over-width service report cannot spend original completion", bad);
    }
    for (std::size_t cta = 0; cta < 3; ++cta) {
        auto bad = report(first, true);
        bad.service.committed_bytes[cta] = 0x4000;
        reject("a widened per-CTA byte count must not truncate", bad);
    }
    for (const auto id : std::array<batch::Identity, 4>{{
             {first.ticket | (1ULL << 32), first.epoch, first.tag},
             {first.ticket, first.epoch | (1u << 24), first.tag},
             {first.ticket, first.epoch, 0x27}, second}}) {
        reject("complete foreign identity including equal tag never aliases", report(id, true));
    }
    auto bad = report(first, false, 2);
    bad.original.success = true;
    reject("successful header with failed original B is impossible", bad);
    bad = report(first, true);
    bad.original.first_response = 4;
    reject("malformed original first BRESP cannot reach detailed storage", bad);

    start("old epoch on correct younger ticket preserves older paid detail");
    Driver d;
    d.prepare();
    d.posted();
    const auto a = report(first, true);
    CHECK(d.client.accept_completion(a) == Event::advanced);
    auto late = report(second, false);
    late.original.identity.epoch = first.epoch;
    CHECK(d.client.accept_completion(late) == Event::unexpected);
    d.retained(0, a);
    CHECK(d.empty(1) && d.client.protocol_fault() && !d.client.pending_command());
}

} // namespace

int main() {
    two_results();
    transport_failure();
    seed_canceled(true);
    seed_canceled(false);
    initialization_cases();
    booking_cases();
    activation_rejection();
    ingest_cases();
    post_cases();
    completion_rejections();
    std::printf("P169_TRANSPORT_CLIENT_HOST_PASS checks=%u cases=%u\n", checks, cases);
}
