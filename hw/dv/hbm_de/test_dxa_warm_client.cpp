// SPDX-License-Identifier: Apache-2.0
// Independent host-only oracle. Callback notifications model accepted
// boundaries, not a run of the descriptor queue or the media model.
#include "dxa_warm_client.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <variant>

namespace warm = vortex::dxa::warm_client;
namespace cold = vortex::dxa::transport_client;
namespace batch = vortex::dxa::guarded_batch;
namespace wire = vortex::dxa::le128;

namespace {

using Event = warm::Event;
using Phase = warm::Phase;
using Reason = warm::StopReason;
using Setup = warm::Setup;
using Jobs = std::array<batch::Job, batch::slot_count>;

constexpr std::uint32_t old_page = 0x12f;
constexpr std::uint32_t new_page = 0x4165;
constexpr batch::Identity cold_a{64, 0x124, 0xa7}, cold_b{128, 0x125, 0xa7};
constexpr batch::Identity warm_a{192, 0x134, 0xa7}, warm_b{256, 0x135, 0xa7};
constexpr warm::ActivePage active_old{old_page, true, true};
constexpr warm::ActivePage active_new{new_page, true, true};
constexpr warm::Frontier drained_old{128, 128, 128, 0, false};
constexpr warm::Frontier staged_warm{256, 128, 128, 3, false};
constexpr warm::Frontier qualified_warm{256, 256, 128, 3, true};
constexpr warm::Frontier retired_a{256, 256, 192, 2, false};
constexpr warm::Frontier retired_b{256, 256, 256, 0, false};
constexpr warm::Rotate rotate{old_page, new_page};
constexpr warm::ActivateReceipt activation{rotate, 0, 0xf, true, true};
constexpr warm::PostReceipt posted{new_page, 0, 3, 0, 0};

unsigned checks = 0, cases = 0;
const char* current_case = nullptr;

void scenario(const char* name) {
    current_case = name;
    ++cases;
}

void check(bool condition, const char* expression, int line) {
    ++checks;
    if (!condition) {
        std::fprintf(stderr, "%s:%d: %s\n", current_case, line, expression);
        std::exit(EXIT_FAILURE);
    }
}
#define CHECK(e) check(static_cast<bool>(e), #e, __LINE__)

bool same(batch::Identity a, batch::Identity b) {
    return a.ticket == b.ticket && a.epoch == b.epoch && a.tag == b.tag;
}

bool same(const cold::DetailedCompletion& a, const cold::DetailedCompletion& b) {
    const auto& l = a.service;
    const auto& r = b.service;
    return same(a.original.identity, b.original.identity) &&
        a.original.success == b.original.success &&
        a.original.first_response == b.original.first_response &&
        a.original.second_response == b.original.second_response &&
        l.publish_status == r.publish_status &&
        l.publish_committed_bytes == r.publish_committed_bytes &&
        l.fetch_valid == r.fetch_valid && l.fetch_status == r.fetch_status &&
        l.fetch_meta_beats == r.fetch_meta_beats && l.fetch_corrected == r.fetch_corrected &&
        l.child_valid == r.child_valid && l.aggregate_cta_mask == r.aggregate_cta_mask &&
        l.aggregate_notified_mask == r.aggregate_notified_mask &&
        l.aggregate_outcome == r.aggregate_outcome && l.aggregate_status == r.aggregate_status &&
        l.aggregate_codec_status == r.aggregate_codec_status && l.committed_bytes == r.committed_bytes &&
        l.lease_protocol_fault == r.lease_protocol_fault;
}

Jobs descriptors(bool replacement) {
    wire::Descriptor a{};
    a.source = replacement ? 0x241 : 0x23d;
    a.rank = 1;
    a.element_log2 = 2;
    a.axes[0] = {6, 5, 1, 4};
    a.out_of_bounds_fill = 0x1122334455667788ULL;
    a.expected_bytes = 20;
    auto b = a;
    b.source = replacement ? 0x4c1 : 0x4bd;
    b.axes[0] = {5, 5, replacement ? -2 : 0, 4};
    b.out_of_bounds_fill = 0xf1e2d3c4b5a69788ULL;
    const auto x = replacement ? warm_a : cold_a;
    const auto y = replacement ? warm_b : cold_b;
    return {{{x.epoch, x.tag, a}, {y.epoch, y.tag, b}}};
}

batch::SeedBytes golden_seed(unsigned index) {
    // Independent complete literal records, including zero reserved bytes.
    const bool b = index >= 2;
    batch::SeedBytes out{};
    if ((index & 1u) == 0) {
        out = {0x44, 0x58, 0x41, 0x32, 1, 1, 2, 0};
        out[8] = b ? 0xc1 : 0x41;
        out[9] = b ? 0x04 : 0x02;
        out[16] = b ? 5 : 6;
        out[26] = 5;
        out[36] = b ? 0xfe : 1;
        if (b) out[37] = out[38] = out[39] = 0xff;
        out[56] = 4;
    } else {
        constexpr std::array<std::uint8_t, 8> a_fill{0x88, 0x77, 0x66, 0x55, 0x44, 0x33, 0x22, 0x11};
        constexpr std::array<std::uint8_t, 8> b_fill{0x88, 0x97, 0xa6, 0xb5, 0xc4, 0xd3, 0xe2, 0xf1};
        for (unsigned i = 0; i < a_fill.size(); ++i) out[22 + i] = b ? b_fill[i] : a_fill[i];
        out[30] = 20;
    }
    return out;
}

cold::DetailedCompletion completion(batch::Identity id, bool child_ok = true, std::uint8_t b1 = 0) {
    cold::ServiceReport service{};
    service.publish_committed_bytes = 128;
    service.fetch_valid = true;
    service.fetch_meta_beats = 2;
    service.child_valid = true;
    service.aggregate_cta_mask = service.aggregate_notified_mask = 5;
    service.aggregate_outcome = child_ok ? 0 : 2;
    service.aggregate_status = child_ok ? 0 : 3;
    const std::uint16_t bytes = child_ok ? 20 : 8;
    service.committed_bytes = {bytes, 0, bytes};
    return {{id, child_ok && b1 == 0, 0, b1}, service};
}

void cold_capture(cold::Client& c, cold::CommandKind kind, std::uint16_t token) {
    const auto offer = c.pending_command();
    CHECK(offer && offer->token == token && offer->kind == kind);
    const auto before = c.session().phase();
    CHECK(c.accept_capture(*offer) == batch::Event::advanced);
    CHECK(c.session().phase() == before && !c.pending_command());
}

void cold_take(cold::Client& c, cold::CommandKind kind, std::uint16_t token) {
    cold_capture(c, kind, token);
    CHECK(c.accept_disposition({cold::Disposition::lower_taken, kind, token}) == batch::Event::advanced);
}

void cold_through_post(cold::Client& c) {
    using Kind = cold::CommandKind;
    CHECK(c.prepare(old_page, descriptors(false)).status == batch::Preparation::ready);
    cold_capture(c, Kind::initialize, 1);
    CHECK(c.accept_initialization({1, 0xf, 0, false}) == batch::Event::advanced);
    cold_take(c, Kind::boot, 2);
    for (std::uint16_t i = 0; i < 4; ++i)
        cold_take(c, Kind::seed, static_cast<std::uint16_t>(3u + i));
    CHECK(c.accept_boot({2, {old_page, 0, 0xf, true, true}}) == batch::Event::advanced);
    CHECK(!c.pending_command());
    CHECK(c.observe_activation() == batch::Event::advanced);
    constexpr std::array ids{cold_a, cold_b};
    for (std::size_t i = 0; i < ids.size(); ++i) {
        const auto token = static_cast<std::uint16_t>(7u + i);
        cold_take(c, Kind::ingest, token);
        CHECK(c.accept_ingest({token, {ids[i], 0, 2, true}}) == batch::Event::advanced);
    }
    cold_take(c, Kind::post_low, 9);
    CHECK(c.accept_post({9, false, 0}) == batch::Event::advanced);
    cold_take(c, Kind::post_high, 10);
    CHECK(c.accept_post({10, true, 0}) == batch::Event::advanced);
    CHECK(c.session().phase() == batch::Phase::completion && !c.completed()[0] && !c.completed()[1]);
}

template<class T>
T present(warm::Session& c, bool seed_ready = false) {
    const auto offer = c.present(seed_ready);
    CHECK(offer && std::holds_alternative<T>(*offer) && c.offered());
    return std::get<T>(*offer);
}

void prepare(warm::Session& c, const cold::Client& original) {
    CHECK(c.prepare(original, active_old, drained_old, new_page, descriptors(true)).status == Setup::prepared);
    CHECK(c.phase() == Phase::rotate && !c.offered());
}

void take_rotate(warm::Session& c) {
    const auto op = present<warm::Rotate>(c);
    CHECK(op.from_epoch == old_page && op.to_epoch == new_page && !c.activation());
    CHECK(c.accept(op) == Event::progressed);
    CHECK(c.phase() == Phase::seed && !c.offered());
}

void take_seeds(warm::Session& c, unsigned n) {
    for (unsigned i = 0; i < n; ++i) {
        CHECK(!c.present(false) && !c.activation());
        auto seed = present<warm::Seed>(c, true);
        CHECK(seed.page_epoch == new_page && seed.index == i && seed.bytes == golden_seed(i));
        seed.bytes.back() ^= 0xff;
        seed.page_epoch = old_page;
        const auto held = present<warm::Seed>(c);  // Irrevocable once presented, not yet taken.
        CHECK(held.page_epoch == new_page && held.index == i && held.bytes == golden_seed(i));
        CHECK(c.accept(held) == Event::progressed && !c.offered());
    }
}

void open_replacement(warm::Session& c) {
    take_rotate(c);
    take_seeds(c, 4);
    CHECK(!c.present(true) && !c.activation() && c.phase() == Phase::activate);
    CHECK(c.accept_activation(activation) == Event::progressed && c.activation());
    CHECK(c.phase() == Phase::observe_page && !c.present(true));
    CHECK(c.observe_page(active_new) == Event::progressed);
}

void take_ingest(warm::Session& c, batch::Identity id) {
    const auto op = present<warm::Ingest>(c);
    CHECK(op.page_epoch == new_page && same(op.job, id));
    CHECK(!c.acquired()[id.ticket == warm_b.ticket ? 1 : 0]);
    CHECK(c.accept(op) == Event::progressed);
    CHECK(c.phase() == Phase::ingest_receipt && !c.present(true));
}

void through_stage(warm::Session& c) {
    open_replacement(c);
    take_ingest(c, warm_a);
    CHECK(c.accept_ingest({warm_a, 0, 2, true}) == Event::progressed);
    CHECK(c.acquired()[0] && same(c.acquired()[0]->identity, warm_a) && !c.acquired()[1]);
    take_ingest(c, warm_b);
    CHECK(c.accept_ingest({warm_b, 0, 2, true}) == Event::progressed);
    CHECK(c.acquired()[1] && same(c.acquired()[1]->identity, warm_b));
}

void take_post(warm::Session& c) {
    const auto op = present<warm::Post>(c);
    CHECK(op.page_epoch == new_page && !c.post_result() && !c.jobs()[0]);
    CHECK(c.accept(op) == Event::progressed);
    CHECK(c.phase() == Phase::post_receipt && !c.present(true));
}

void permit_jobs(warm::Session& c) {
    through_stage(c);
    take_post(c);
    CHECK(c.accept_post(posted, qualified_warm) == Event::progressed && c.post_result());
    CHECK(c.phase() == Phase::observe_post_enable && !c.jobs()[0] && !c.jobs()[1]);
    CHECK(c.observe_host_allow(true, qualified_warm) == Event::progressed && c.phase() == Phase::jobs);
}

void setup_denials() {
    scenario("paid cold history and atomic prepare");
    cold::Client c;
    warm::Session s;
    const auto jobs = descriptors(true);
    CHECK(s.prepare(c, active_old, drained_old, new_page, jobs).status == Setup::cold_incomplete);
    cold_through_post(c);
    CHECK(c.accept_completion(completion(cold_a)) == batch::Event::advanced);
    CHECK(s.prepare(c, active_old, drained_old, new_page, jobs).status == Setup::cold_incomplete);
    CHECK(c.accept_completion(completion(cold_b)) == batch::Event::advanced);
    CHECK(c.session().phase() == batch::Phase::finished && !c.stopped() && !c.protocol_fault());
    for (auto f : std::array{warm::Frontier{128, 128, 64, 2, false},
                            warm::Frontier{128, 128, 128, 0, true},
                            warm::Frontier{192, 128, 128, 1, false},
                            warm::Frontier{128, 64, 128, 0, false}}) {
        CHECK(s.prepare(c, active_old, f, new_page, jobs).status == Setup::wrong_frontier);
    }
    for (auto p : std::array{warm::ActivePage{old_page, false, true},
                            warm::ActivePage{old_page, true, false},
                            warm::ActivePage{new_page, true, true}}) {
        CHECK(s.prepare(c, p, drained_old, new_page, jobs).status == Setup::wrong_generation);
    }
    CHECK(s.prepare(c, active_old, drained_old, old_page, jobs).status == Setup::wrong_generation);
    for (const auto epoch : std::array{0u, old_page, new_page, warm_a.epoch, cold_b.epoch}) {
        auto bad_jobs = jobs;
        bad_jobs[1].epoch = epoch;
        const auto p = s.prepare(c, active_old, drained_old, new_page, bad_jobs);
        CHECK(p.status == Setup::wrong_generation && p.slot == 1);
    }
    auto bad_jobs = jobs;
    bad_jobs[1].descriptor.source = std::uint64_t{1} << 32;
    const auto bad = s.prepare(c, active_old, drained_old, new_page, bad_jobs);
    CHECK(bad.status == Setup::invalid_record && bad.slot == 1 && bad.record_status == wire::WireStatus::field_width);
    CHECK(s.phase() == Phase::idle && !s.offered() && !s.present(true) && !s.stopped());
    prepare(s, c);
    CHECK(s.prepare(c, active_old, drained_old, new_page, jobs).status == Setup::not_idle);

    scenario("cold service denial with clean Bs is not warm authority");
    cold::Client denied;
    cold_through_post(denied);
    CHECK(denied.accept_completion(completion(cold_a)) == batch::Event::advanced);
    CHECK(denied.accept_completion(completion(cold_b, false)) == batch::Event::advanced);
    CHECK(denied.session().phase() == batch::Phase::finished && denied.completed()[1] &&
          !denied.completed()[1]->original.success && !denied.stopped());
    warm::Session isolated;
    const auto p = isolated.prepare(denied, active_old, drained_old, new_page, jobs);
    CHECK(p.status == Setup::cold_incomplete && p.slot == 1 && !isolated.present(true));
}

void healthy(const cold::Client& old) {
    scenario("frozen LE128 halves, earned permits and separate original retirements");
    warm::Session c;
    auto jobs = descriptors(true);
    CHECK(c.prepare(old, active_old, drained_old, new_page, jobs).status == Setup::prepared);
    jobs = {};
    permit_jobs(c);
    // A clean typed inner failure with both transport Bs paid still has its
    // actual stock retirement. It must not be replaced by a success summary.
    const auto first = completion(warm_a, false);
    CHECK(c.accept_job(first) == Event::progressed && c.jobs()[0] && same(*c.jobs()[0], first));
    CHECK(!c.jobs()[1] && c.phase() == Phase::retirement);
    CHECK(c.observe_retirement(retired_a) == Event::progressed && c.phase() != Phase::finished);
    const auto last = completion(warm_b);
    CHECK(c.accept_job(last) == Event::progressed && c.jobs()[1] && same(*c.jobs()[1], last));
    CHECK(c.phase() == Phase::retirement && c.observe_retirement(retired_b) == Event::progressed);
    CHECK(c.phase() == Phase::finished && !c.present(true) && !c.stopped());
    CHECK(c.accept_job(last) == Event::foreign && c.phase() == Phase::finished && !c.stopped());
}

void held_seed_terminal(const cold::Client& old) {
    scenario("matched transport failure pays while the third seed remains unaccepted");
    {
        warm::Session c;
        prepare(c, old);
        take_rotate(c);
        take_seeds(c, 2);
        const auto pending = present<warm::Seed>(c, true);
        CHECK(pending.page_epoch == new_page && pending.index == 2 && pending.bytes == golden_seed(2));
        // No call to accept(pending): the sampled independent READY was
        // withdrawn before the edge, but the older rotate is still owed.
        CHECK(c.phase() == Phase::seed && !c.activation());
        CHECK(c.accept_activation({rotate, 7, 3, true, false}) == Event::stopped);
        const auto& receipt = c.activation();
        CHECK(receipt && receipt->generation.from_epoch == old_page && receipt->generation.to_epoch == new_page);
        CHECK(receipt->status == 7 && receipt->seed_paid_mask == 3 && receipt->revoke_paid &&
              !receipt->reader_install_paid && c.stop_reason() == Reason::reload_denied);
        CHECK(c.phase() == Phase::parked && !c.acquired()[0] && !c.post_result());
        for (const bool ready : std::array{false, true}) {
            const auto held = present<warm::Seed>(c, ready);
            CHECK(held.page_epoch == pending.page_epoch && held.index == pending.index && held.bytes == pending.bytes);
        }
        CHECK(c.observe_page(active_new) == Event::foreign && c.phase() == Phase::parked);
        CHECK(c.activation() && c.activation()->seed_paid_mask == 3 && !c.acquired()[0]);
    }

    scenario("unaccepted final seed cannot authorize success or an impossible prefix");
    {
        warm::Session c;
        prepare(c, old);
        take_rotate(c);
        take_seeds(c, 3);
        const auto pending = present<warm::Seed>(c, true);
        CHECK(pending.page_epoch == new_page && pending.index == 3 && pending.bytes == golden_seed(3));
        CHECK(c.accept_activation(activation) == Event::foreign && !c.activation());
        // Seeing real FEED READY for seed3 implies all of seeds0..2 paid.
        CHECK(c.accept_activation({rotate, 7, 3, true, false}) == Event::foreign && !c.activation());
        CHECK(c.accept_activation({rotate, 3, 3, true, false}) == Event::foreign && !c.activation());
        CHECK(c.phase() == Phase::seed && c.stop_reason() == Reason::protocol && !c.acquired()[0]);
        const auto held = present<warm::Seed>(c);
        CHECK(held.page_epoch == pending.page_epoch && held.index == pending.index && held.bytes == pending.bytes);
    }
}

void denials(const cold::Client& old) {
    scenario("matched third warm write failure retains only its paid prefix");
    {
        warm::Session c;
        prepare(c, old);
        take_rotate(c);
        take_seeds(c, 3);
        CHECK(!c.present(false) && !c.activation());
        CHECK(c.accept_activation({rotate, 3, 3, true, false}) == Event::stopped);
        CHECK(c.activation() && c.activation()->status == 3 && c.activation()->seed_paid_mask == 3);
        CHECK(c.activation()->revoke_paid && !c.activation()->reader_install_paid);
        CHECK(c.stop_reason() == Reason::reload_denied && !c.present(true) && !c.acquired()[0]);
    }

    scenario("impossible late warm prefix is not a paid failure");
    {
        warm::Session c;
        prepare(c, old);
        take_rotate(c);
        take_seeds(c, 4);
        CHECK(c.accept_activation({rotate, 7, 0, true, false}) == Event::foreign);
        CHECK(c.stop_reason() == Reason::protocol && !c.activation() && !c.present(true));
        CHECK(c.accept_activation({rotate, 7, 7, true, false}) == Event::stopped);
        CHECK(c.activation() && c.activation()->seed_paid_mask == 7 && c.stop_reason() == Reason::protocol);
    }

    scenario("checked intake denial retains the original approved slot only");
    {
        warm::Session c;
        prepare(c, old);
        open_replacement(c);
        take_ingest(c, warm_a);
        CHECK(c.accept_ingest({warm_a, 0, 2, true}) == Event::progressed);
        take_ingest(c, warm_b);
        CHECK(c.accept_ingest({warm_b, 4, 2, false}) == Event::stopped);
        CHECK(c.acquired()[0] && c.acquired()[0]->stage_paid && c.acquired()[1] &&
              c.acquired()[1]->status == 4 && !c.acquired()[1]->stage_paid);
        CHECK(c.stop_reason() == Reason::ingest_denied && !c.present(true) && !c.post_result());
    }

    scenario("authentic split POST denial retains both owned raw Bs");
    {
        warm::Session c;
        prepare(c, old);
        through_stage(c);
        take_post(c);
        CHECK(c.accept_post({new_page, 2, 3, 0, 2}, qualified_warm) == Event::stopped);
        CHECK(c.post_result() && c.post_result()->b_paid_mask == 3 && c.post_result()->high_response == 2);
        CHECK(c.stop_reason() == Reason::post_denied && !c.jobs()[0] && !c.present(true));
    }

    scenario("accepted failed completion B preserves real successful inner service without retirement");
    {
        warm::Session c;
        prepare(c, old);
        permit_jobs(c);
        const auto broken = completion(warm_a, true, 2);
        CHECK(c.accept_job(broken) == Event::stopped && c.jobs()[0] && same(*c.jobs()[0], broken));
        CHECK(c.stop_reason() == Reason::host_transport && c.phase() == Phase::parked);
        CHECK(!c.jobs()[1] && !c.present(true));
        CHECK(c.observe_retirement(retired_b) == Event::foreign && c.stop_reason() == Reason::host_transport);
    }
}

void foreign(const cold::Client& old) {
    scenario("stale generation cannot consume a held rotate or its true result");
    {
        warm::Session c;
        prepare(c, old);
        const auto r = present<warm::Rotate>(c);
        CHECK(c.accept(warm::Rotate{old_page - 1, new_page}) == Event::foreign && c.offered());
        CHECK(c.accept(r) == Event::stopped);
        CHECK(c.accept_activation({{old_page, new_page + 1}, 7, 0, false, false}) == Event::foreign);
        CHECK(!c.activation() && !c.present(true));
        CHECK(c.accept_activation({rotate, 7, 0, false, false}) == Event::stopped);
        CHECK(c.activation() && c.activation()->status == 7 && !c.activation()->revoke_paid);
    }

    scenario("early job and old POST echo cannot pay the held original");
    {
        warm::Session c;
        prepare(c, old);
        through_stage(c);
        take_post(c);
        CHECK(c.accept_job(completion(warm_a)) == Event::foreign && !c.jobs()[0]);
        CHECK(c.accept_post({old_page, 0, 3, 0, 0}, qualified_warm) == Event::foreign);
        CHECK(c.accept_post({new_page, 4, 2, 0, 2}, staged_warm) == Event::foreign);
        CHECK(c.accept_post(posted, staged_warm) == Event::foreign);
        CHECK(!c.post_result() && c.stop_reason() == Reason::protocol);
        CHECK(c.accept_post(posted, qualified_warm) == Event::stopped && c.post_result());
        CHECK(c.phase() == Phase::observe_post_enable);
        CHECK(c.accept_job(completion(warm_a)) == Event::foreign && !c.jobs()[0]);
        CHECK(c.observe_host_allow(false, qualified_warm) == Event::foreign && !c.jobs()[0]);
        CHECK(c.observe_host_allow(true, qualified_warm) == Event::stopped);
        const auto first = completion(warm_a);
        CHECK(c.accept_job(first) == Event::stopped && c.jobs()[0] && same(*c.jobs()[0], first));
    }

    scenario("same-tag wrong identity, malformed detail and wrong retirement cannot buy progress");
    {
        warm::Session c;
        prepare(c, old);
        permit_jobs(c);
        CHECK(c.accept_job(completion(warm_b)) == Event::foreign && !c.jobs()[0]);
        auto ill = completion(warm_a);
        ill.service.committed_bytes[2] = 0x4000;
        CHECK(c.accept_job(ill) == Event::foreign && !c.jobs()[0]);
        CHECK(c.accept_job(completion(warm_a)) == Event::stopped && c.jobs()[0]);
        CHECK(c.observe_retirement(qualified_warm) == Event::foreign && !c.jobs()[1]);
        CHECK(c.accept_job(completion(warm_b)) == Event::foreign && !c.jobs()[1]);
        CHECK(c.observe_retirement(retired_a) == Event::stopped);
        CHECK(c.accept_job(completion(warm_b)) == Event::stopped && c.jobs()[1]);
        CHECK(c.observe_retirement(retired_a) == Event::foreign && c.phase() == Phase::retirement);
        CHECK(c.observe_retirement(retired_b) == Event::stopped && c.phase() == Phase::finished);
        CHECK(c.stop_reason() == Reason::protocol && !c.present(true));
    }
}

void lost(const cold::Client& old) {
    scenario("stop preserves an irrevocable offer and both already-bound original debts");
    warm::Session c;
    prepare(c, old);
    through_stage(c);
    const auto op = present<warm::Post>(c);
    c.transport_lost();
    CHECK(c.stop_reason() == Reason::transport_loss && present<warm::Post>(c).page_epoch == op.page_epoch);
    CHECK(c.accept(op) == Event::stopped && !c.present(true) && !c.post_result());
    CHECK(c.accept_post(posted, qualified_warm) == Event::stopped && c.post_result());
    CHECK(c.observe_host_allow(true, qualified_warm) == Event::stopped);
    CHECK(c.accept_job(completion(warm_a)) == Event::stopped && c.observe_retirement(retired_a) == Event::stopped);
    CHECK(c.accept_job(completion(warm_b)) == Event::stopped && c.observe_retirement(retired_b) == Event::stopped);
    CHECK(c.jobs()[0] && c.jobs()[1] && c.phase() == Phase::finished && !c.present(true));
}

} // namespace

int main() {
    setup_denials();
    scenario("established independent cold client");
    cold::Client original;
    cold_through_post(original);
    CHECK(original.accept_completion(completion(cold_a)) == batch::Event::advanced);
    CHECK(original.accept_completion(completion(cold_b)) == batch::Event::advanced);
    CHECK(original.session().phase() == batch::Phase::finished);
    healthy(original);
    held_seed_terminal(original);
    denials(original);
    foreign(original);
    lost(original);
    CHECK(original.completed()[0] && original.completed()[1] &&
          same(original.completed()[0]->original.identity, cold_a) &&
          same(original.completed()[1]->original.identity, cold_b));
    std::printf("PASS dxa_warm_client checks=%u cases=%u\n", checks, cases);
}
