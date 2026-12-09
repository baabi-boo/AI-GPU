// SPDX-License-Identifier: Apache-2.0

// Host-only boundary coverage. These notifications model edges; no HBM,
// AXI slave, coherence flow or original stock queue is instantiated.
#include "dxa_third_post_client.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <variant>

namespace warm = vortex::dxa::warm_client;
namespace batch = vortex::dxa::guarded_batch;
namespace third = vortex::dxa::third_post_client;

namespace {

constexpr std::uint32_t cold_epoch = 0x3165, warm_epoch = 0x4165, third_epoch = 0x5165;
constexpr std::array<batch::Identity, 2> cold_ids{{{64, 0x124, 0xa7}, {128, 0x125, 0xa7}}};
constexpr std::array<batch::Identity, 2> warm_ids{{{192, 0x134, 0xa7}, {256, 0x135, 0xa7}}};
constexpr std::array<batch::Identity, 2> third_ids{{{320, 0x144, 0xa7}, {384, 0x145, 0xa7}}};
constexpr warm::ActivateReceipt activated{{warm_epoch, third_epoch}, 0, 15, true, true};
constexpr warm::PostReceipt posted{third_epoch, 0, 3, 0, 0};
constexpr warm::ActivePage warm_page{warm_epoch, true, true};
constexpr warm::Frontier warm_empty{256, 256, 256, 0, false};
constexpr warm::Frontier stage_a{320, 256, 256, 1, false}, stage_b{384, 256, 256, 3, false};
constexpr warm::Frontier host_a{384, 384, 256, 3, true}, host_b{384, 384, 320, 2, true};
constexpr warm::Frontier retired_a{384, 384, 320, 2, false}, retired_b{384, 384, 384, 0, false};

using third::Event;
using third::Phase;
using third::Preparation;
using third::StopReason;

const char* scenario = nullptr;
unsigned cases = 0, checks = 0;

void start_case(const char* name) {
    ++cases;
    scenario = name;
}

void check(bool predicate, const char* text, int line) {
    ++checks;
    if (!predicate) {
        std::fprintf(stderr, "%s:%d: %s\n", scenario, line, text);
        std::exit(EXIT_FAILURE);
    }
}
#define CHECK(e) check(static_cast<bool>(e), #e, __LINE__)

constexpr bool same(batch::Identity a, batch::Identity b) {
    return a.ticket == b.ticket && a.epoch == b.epoch && a.tag == b.tag;
}

warm::DetailedCompletion job(batch::Identity id, bool service_ok = true, std::uint8_t second_b = 0) {
    warm::DetailedCompletion report{};
    report.original = {id, service_ok && second_b == 0, 0, second_b};
    auto& s = report.service;
    s.publish_committed_bytes = 128;
    s.fetch_valid = true;
    s.fetch_meta_beats = 2;
    s.child_valid = true;
    s.aggregate_cta_mask = 5;
    s.aggregate_notified_mask = 5;
    s.aggregate_outcome = service_ok ? 0 : 2;
    s.aggregate_status = service_ok ? 0 : 3;
    const std::uint16_t bytes = service_ok ? 20 : 8;
    s.committed_bytes = {bytes, 0, bytes};
    return report;
}

bool equal_job(const warm::DetailedCompletion& l, const warm::DetailedCompletion& r) {
    const auto& a = l.service;
    const auto& b = r.service;
    return same(l.original.identity, r.original.identity) &&
        l.original.success == r.original.success &&
        l.original.first_response == r.original.first_response &&
        l.original.second_response == r.original.second_response &&
        a.publish_status == b.publish_status && a.publish_committed_bytes == b.publish_committed_bytes &&
        a.fetch_valid == b.fetch_valid && a.fetch_status == b.fetch_status &&
        a.fetch_meta_beats == b.fetch_meta_beats && a.fetch_corrected == b.fetch_corrected &&
        a.child_valid == b.child_valid && a.aggregate_cta_mask == b.aggregate_cta_mask &&
        a.aggregate_notified_mask == b.aggregate_notified_mask && a.aggregate_outcome == b.aggregate_outcome &&
        a.aggregate_status == b.aggregate_status && a.aggregate_codec_status == b.aggregate_codec_status &&
        a.committed_bytes == b.committed_bytes && a.lease_protocol_fault == b.lease_protocol_fault;
}

template<typename T>
void take_warm(warm::Session& actor, bool seed_ready = false) {
    const auto offer = actor.present(seed_ready);
    CHECK(offer && std::holds_alternative<T>(*offer));
    CHECK(actor.accept(*offer) == warm::Event::progressed);
}

void finish_warm(warm::Session& actor, bool service_ok) {
    warm::ColdEvidence cold{};
    cold.boot = {cold_epoch, 0, 15, true, true};
    std::array<batch::Job, 2> fresh{};
    for (std::size_t i = 0; i < fresh.size(); ++i) {
        cold.ingest[i] = {cold_ids[i], 0, 2, true};
        cold.completed[i] = job(cold_ids[i]);
        fresh[i].epoch = warm_ids[i].epoch;
        fresh[i].tag = warm_ids[i].tag;
        auto& d = fresh[i].descriptor;
        d.rank = 1;
        d.element_log2 = 2;
        d.source = i ? 0x4c0 : 0x240;
        d.axes[0] = {5, 5, 0, 4};
        d.expected_bytes = 20;
    }
    CHECK(actor.prepare(cold, {cold_epoch, true, true}, {128, 128, 128, 0, false},
                        warm_epoch, fresh).status == warm::Setup::prepared);
    take_warm<warm::Rotate>(actor);
    for (unsigned n = 0; n < 4; ++n) take_warm<warm::Seed>(actor, true);
    CHECK(actor.accept_activation({{cold_epoch, warm_epoch}, 0, 15, true, true}) == warm::Event::progressed);
    CHECK(actor.observe_page(warm_page) == warm::Event::progressed);
    for (const auto id : warm_ids) {
        take_warm<warm::Ingest>(actor);
        CHECK(actor.accept_ingest({id, 0, 2, true}) == warm::Event::progressed);
    }
    take_warm<warm::Post>(actor);
    const warm::Frontier before{256, 256, 128, 3, true};
    CHECK(actor.accept_post({warm_epoch, 0, 3, 0, 0}, before) == warm::Event::progressed);
    CHECK(actor.observe_host_allow(true, before) == warm::Event::progressed);
    CHECK(actor.accept_job(job(warm_ids[0], service_ok)) == warm::Event::progressed);
    CHECK(actor.observe_retirement({256, 256, 192, 2, false}) == warm::Event::progressed);
    CHECK(actor.accept_job(job(warm_ids[1])) == warm::Event::progressed);
    CHECK(actor.observe_retirement(warm_empty) == warm::Event::progressed);
    CHECK(actor.phase() == warm::Phase::finished && !actor.stopped());
}

constexpr third::LedgerWitness old_seal() {
    third::LedgerWitness w{};
    w.booked = w.drained = w.sealed = true;
    w.epoch = w.sealed_epoch = warm_epoch;
    w.base = 128; w.first = 192; w.last = w.sealed_end = 256;
    w.stage_seen = w.ingest_paid = w.host_paid = w.retire_seen = 3;
    w.metadata_paid = {2, 2};
    return w;
}

constexpr third::LiveEpisode live(unsigned checked = 2) {
    third::LiveEpisode e{};
    e.page = {third_epoch, true, true};
    e.repeat_released = e.writer_route = true;
    e.ledger.booked = e.ledger.sealed = true;
    e.ledger.epoch = third_epoch;
    e.ledger.base = e.ledger.sealed_end = 256;
    e.ledger.first = 320; e.ledger.last = 384;
    e.ledger.sealed_epoch = warm_epoch;
    if (checked > 0) {
        e.ledger.metadata_paid[0] = 2;
        e.ledger.stage_seen = e.ledger.ingest_paid = 1;
    }
    if (checked > 1) {
        e.ledger.metadata_paid[1] = 2;
        e.ledger.stage_seen = e.ledger.ingest_paid = 3;
    }
    return e;
}

void prepare(third::Session& a, const warm::Session& warm_actor) {
    CHECK(a.prepare(warm_actor, warm_page, warm_empty, old_seal(), third_epoch, third_ids)
        == Preparation::prepared);
    CHECK(a.phase() == Phase::activation && !a.activation() && !a.pending_post());
}

void allow_intake(third::Session& a, const warm::Session& warm_actor) {
    prepare(a, warm_actor);
    CHECK(a.accept_activation(activated) == Event::progressed);
    CHECK(a.observe_page(live(0)) == Event::progressed);
}

void handle_ingest(third::Session& a, std::size_t index) {
    const auto id = third_ids[index];
    CHECK(a.accept_ingest_capture({third_epoch, id}) == Event::progressed);
    CHECK(a.phase() == Phase::intake_receipt && !a.acquired()[index] && !a.pending_post());
    CHECK(a.accept_ingest({id, 0, 2, true}, index ? stage_b : stage_a) == Event::progressed);
}

void reach_prepared(third::Session& a, const warm::Session& warm_actor) {
    allow_intake(a, warm_actor);
    for (std::size_t i = 0; i < third_ids.size(); ++i) handle_ingest(a, i);
    CHECK(a.phase() == Phase::prepared && a.pending_post() && !a.post_result());
}

void capture_post(third::Session& a) {
    const auto offer = a.present_post(true, live(), stage_b);
    CHECK(offer && offer->page_epoch == third_epoch);
    CHECK(a.accept_post_capture(*offer) == Event::progressed && !a.post_result());
    CHECK(a.phase() == Phase::post_captured && !a.pending_post());
}

void admit_jobs(third::Session& a, const warm::Session& warm_actor) {
    reach_prepared(a, warm_actor);
    capture_post(a);
    CHECK(a.accept_post(posted, host_a) == Event::progressed);
    CHECK(a.observe_host_allow(true, live(), host_a) == Event::progressed);
}

void retire(third::Session& a, bool last, bool failed_service = false) {
    auto scope = live().ledger;
    scope.host_paid = scope.retire_seen = last ? 3 : 1;
    scope.fault = failed_service; // P189 may truthfully fault the page on a semantic failure.
    CHECK(a.observe_retirement(last ? retired_b : retired_a, scope) == Event::progressed);
}

void happy(const warm::Session& old) {
    start_case("distinct observed stages, preview/expose/capture/pay, and two immediate retirements");
    third::Session a;
    auto caller = third_ids;
    CHECK(a.prepare(old, warm_page, warm_empty, old_seal(), third_epoch, caller) == Preparation::prepared);
    caller[1] = {999, 0xff, 33};
    CHECK(!a.pending_post() && a.accept_activation(activated) == Event::progressed && a.activation());
    auto view = live(0);
    view.writer_route = false;
    CHECK(a.observe_page(view) == Event::waiting && !a.pending_post());
    view.writer_route = true;
    view.page.read_window_open = false;
    CHECK(a.observe_page(view) == Event::waiting && a.phase() == Phase::page);
    CHECK(a.observe_page(live(0)) == Event::progressed);
    handle_ingest(a, 0);
    CHECK(!a.pending_post() && a.acquired()[0] && !a.acquired()[1]);
    handle_ingest(a, 1);
    CHECK(a.acquired()[1] && same(a.acquired()[1]->identity, third_ids[1]));
    const auto preview = a.pending_post();
    CHECK(preview && preview->page_epoch == third_epoch);
    CHECK(!a.present_post(false, live(), stage_b) && a.phase() == Phase::prepared);
    auto exposed = a.present_post(true, live(), stage_b);
    CHECK(exposed && exposed->page_epoch == third_epoch && !a.post_result());
    exposed->page_epoch = warm_epoch;
    CHECK(a.present_post(false, {}, {})->page_epoch == third_epoch);
    CHECK(a.accept_post_capture(*a.pending_post()) == Event::progressed);
    CHECK(!a.pending_post() && !a.post_result() && a.phase() == Phase::post_captured);
    CHECK(a.observe_host_allow(false, live(), host_a) == Event::waiting && !a.jobs()[0]);
    CHECK(a.accept_post(posted, host_a) == Event::progressed && a.post_result());
    CHECK(a.phase() == Phase::host_enable && !a.jobs()[0] && !a.retirements()[0]);
    CHECK(a.observe_host_allow(false, live(), host_a) == Event::waiting);
    CHECK(a.observe_host_allow(true, live(), host_a) == Event::progressed);
    const auto first_report = job(third_ids[0]);
    CHECK(a.accept_job(first_report, host_a) == Event::progressed && a.jobs()[0]);
    CHECK(equal_job(*a.jobs()[0], first_report) && !a.retirements()[0] && !a.jobs()[1]);
    retire(a, false);
    CHECK(a.retirements()[0] && a.retirements()[0]->live_slots == 2 && a.retirements()[0]->retired == 320);
    const auto second_report = job(third_ids[1]);
    CHECK(a.accept_job(second_report, host_b) == Event::progressed && a.jobs()[1]);
    CHECK(equal_job(*a.jobs()[1], second_report) && !a.successful_pair());
    retire(a, true);
    CHECK(a.phase() == Phase::finished && a.successful_pair() && a.retirements()[1]->retired == 384);
    CHECK(!a.pending_post() && a.accept_job(second_report, host_b) == Event::foreign);
    CHECK(a.successful_pair() && equal_job(*a.jobs()[1], second_report));
}

} // namespace

int main() {
    start_case("unloaded or apparently finished but semantically failed warm predecessor");
    warm::Session missing, bad_prior, old;
    third::Session a;
    CHECK(a.prepare(missing, warm_page, warm_empty, old_seal(), third_epoch, third_ids)
        == Preparation::predecessor_incomplete);
    finish_warm(bad_prior, false);
    CHECK(bad_prior.jobs()[0] && !bad_prior.jobs()[0]->original.success && bad_prior.phase() == warm::Phase::finished);
    CHECK(a.prepare(bad_prior, warm_page, warm_empty, old_seal(), third_epoch, third_ids)
        == Preparation::predecessor_incomplete);
    finish_warm(old, true);

    start_case("empty-looking tail and stale historical seals cannot substitute for prior paid scope");
    auto l = old_seal();
    l.drained = false;
    CHECK(a.prepare(old, warm_page, warm_empty, l, third_epoch, third_ids) == Preparation::wrong_frontier);
    l = old_seal(); l.sealed_end = 128;
    CHECK(a.prepare(old, warm_page, warm_empty, l, third_epoch, third_ids) == Preparation::wrong_frontier);
    l = old_seal(); l.retire_seen = 1;
    CHECK(a.prepare(old, warm_page, warm_empty, l, third_epoch, third_ids) == Preparation::wrong_frontier);
    CHECK(a.prepare(old, warm_page, {256, 256, 256, 0, true}, old_seal(), third_epoch, third_ids)
        == Preparation::wrong_frontier);
    CHECK(a.prepare(old, {cold_epoch, true, true}, warm_empty, old_seal(), third_epoch, third_ids)
        == Preparation::wrong_generation);
    CHECK(a.prepare(old, warm_page, warm_empty, old_seal(), warm_epoch, third_ids)
        == Preparation::wrong_generation);
    for (const auto e : {0u,cold_epoch,warm_epoch,third_epoch,warm_ids[0].epoch,third_ids[0].epoch}) {
        auto bad = third_ids; bad[1].epoch = e;
        CHECK(a.prepare(old, warm_page, warm_empty, old_seal(), third_epoch, bad) == Preparation::invalid_jobs);
    }
    auto wrong_ticket = third_ids; wrong_ticket[1].ticket = 320;
    CHECK(a.prepare(old, warm_page, warm_empty, old_seal(), third_epoch, wrong_ticket) == Preparation::invalid_jobs);
    CHECK(a.phase() == Phase::idle && !a.stopped() && !a.pending_post());

    happy(old);

    start_case("actual partial reload error remains original and cannot authorize third intake");
    {
        third::Session p; prepare(p, old);
        CHECK(p.accept_activation({{warm_epoch,third_epoch},3,3,true,false}) == Event::stopped);
        CHECK(p.stop_reason() == StopReason::reload_denied && p.activation()->seed_paid_mask == 3);
        CHECK(p.observe_page(live()) == Event::foreign && !p.pending_post());
    }
    start_case("wrong live activation identity or counterfeit reinstall status");
    {
        third::Session p; prepare(p, old);
        CHECK(p.accept_activation({{warm_epoch,third_epoch},2,0,false,false}) == Event::foreign);
        CHECK(!p.activation() && p.accept_activation(activated) == Event::stopped && p.activation());
        auto wrong = live(); wrong.ledger.epoch = warm_epoch;
        CHECK(p.observe_page(wrong) == Event::foreign && !p.pending_post());
    }
    start_case("externally captured checked READ failure and no fabricated stage");
    {
        third::Session p; allow_intake(p, old);
        CHECK(p.accept_ingest_capture({third_epoch,third_ids[0]}) == Event::progressed);
        CHECK(!p.acquired()[0] && !p.pending_post());
        CHECK(p.accept_ingest({third_ids[0],2,1,false},warm_empty) == Event::stopped);
        CHECK(p.stop_reason() == StopReason::ingest_denied && p.acquired()[0]->beats == 1 &&
            !p.acquired()[0]->stage_paid && !p.pending_post());
    }
    start_case("unpaid second checked report and prospective READY never replace real READ evidence");
    {
        third::Session p; allow_intake(p, old); handle_ingest(p, 0);
        CHECK(p.accept_ingest_capture({third_epoch,third_ids[1]}) == Event::progressed);
        CHECK(!p.pending_post() && !p.present_post(true,live(),stage_b));
        CHECK(p.accept_ingest({third_ids[1],0,2,true},stage_b) == Event::progressed);
        auto incomplete = live(); incomplete.ledger.metadata_paid[1] = 1;
        CHECK(!p.present_post(true,incomplete,stage_b) && p.stop_reason() == StopReason::protocol);
        CHECK(!p.pending_post() && !p.post_result());
    }
    start_case("externally accepted intake after local stop remains independently attributable");
    {
        third::Session p; allow_intake(p, old);
        p.transport_lost();
        CHECK(!p.pending_post() && !p.acquired()[0]);
        CHECK(p.accept_ingest_capture({third_epoch,third_ids[0]}) == Event::stopped);
        CHECK(!p.acquired()[0]);   // The external capture itself earned no stage.
        CHECK(p.accept_ingest({third_ids[0],0,2,true},stage_a) == Event::stopped);
        CHECK(p.acquired()[0] && p.acquired()[0]->stage_paid && p.acquired()[0]->beats == 2 &&
            same(p.acquired()[0]->identity,third_ids[0]) && !p.acquired()[1]);
        CHECK(p.stop_reason() == StopReason::transport_loss && !p.pending_post() &&
            !p.present_post(true,live(1),stage_a) && !p.post_result());
    }
    start_case("loss before exposure cannot manufacture a captured POST");
    {
        third::Session p; reach_prepared(p, old);
        CHECK(p.pending_post() && !p.present_post(false,live(),stage_b));
        p.transport_lost();
        CHECK(!p.pending_post() && !p.present_post(true,live(),stage_b));
        CHECK(p.accept_post_capture({third_epoch}) == Event::foreign && !p.post_result());
        CHECK(p.stop_reason() == StopReason::transport_loss);
    }
    start_case("captured lower obligation remains accountable after lost transport");
    {
        third::Session p; reach_prepared(p, old);
        const auto original = p.present_post(true, live(), stage_b);
        CHECK(original);
        p.transport_lost();
        CHECK(p.present_post(false, {}, {})->page_epoch == original->page_epoch);
        CHECK(p.accept_post_capture(*original) == Event::stopped && !p.pending_post());
        CHECK(p.accept_post({third_epoch,1,1,3,0},stage_b) == Event::stopped);
        CHECK(p.post_result() && p.post_result()->low_response == 3 &&
            p.stop_reason() == StopReason::transport_loss && !p.jobs()[0]);
    }
    start_case("foreign or altered POST before true payment cannot buy the grant");
    {
        third::Session p; reach_prepared(p, old); capture_post(p);
        CHECK(p.accept_post({warm_epoch,0,3,0,0},host_a) == Event::foreign && !p.post_result());
        CHECK(p.accept_post({third_epoch,1,3,3,0},host_a) == Event::foreign && !p.post_result());
        CHECK(p.accept_post({third_epoch,2,3,0,3},stage_b) == Event::stopped);
        CHECK(p.post_result() && p.post_result()->high_response == 3 && !p.pending_post());
    }
    start_case("actual paid nominal result contradictory to committed frontier retains only receipt");
    {
        third::Session p; reach_prepared(p, old); capture_post(p);
        CHECK(p.accept_post(posted,stage_b) == Event::stopped && p.post_result());
        CHECK(p.stop_reason() == StopReason::protocol && p.observe_host_allow(true,live(),host_a) == Event::foreign);
        CHECK(!p.jobs()[0] && !p.retirements()[0]);
    }
    start_case("matching second-B error preserves original service and no neighboring credit");
    {
        third::Session p; admit_jobs(p, old);
        auto failed = job(third_ids[0],true,2);
        failed.service.fetch_corrected = true;  // This remains original copied telemetry.
        CHECK(p.accept_job(failed,host_a) == Event::stopped);
        CHECK(p.stop_reason() == StopReason::host_transport && p.jobs()[0] &&
            equal_job(*p.jobs()[0],failed) && p.jobs()[0]->service.committed_bytes[2] == 20);
        CHECK(p.observe_retirement(retired_a,live().ledger) == Event::foreign && !p.retirements()[0]);
        CHECK(p.accept_job(job(third_ids[1]),host_b) == Event::foreign && !p.jobs()[1]);
    }
    start_case("genuine service failure with clean transport has a distinct exact retirement");
    {
        third::Session p; admit_jobs(p, old);
        const auto partial = job(third_ids[0],false);
        CHECK(p.accept_job(partial,host_a) == Event::progressed && equal_job(*p.jobs()[0],partial));
        retire(p,false,true);
        CHECK(p.accept_job(job(third_ids[1]),host_b) == Event::progressed);
        retire(p,true,true);
        CHECK(p.phase() == Phase::finished && !p.successful_pair() && !p.stopped());
    }
    start_case("same-tag foreign job and impossible B-success tuple are not original payments");
    {
        third::Session p; admit_jobs(p, old);
        CHECK(p.accept_job(job({320,third_ids[1].epoch,third_ids[0].tag}),host_a) == Event::foreign);
        auto forged = job(third_ids[0],true,2); forged.original.success = true;
        CHECK(p.accept_job(forged,host_a) == Event::foreign && !p.jobs()[0]);
        CHECK(p.accept_job(job(third_ids[0]),host_a) == Event::stopped && p.jobs()[0]);
        CHECK(!p.successful_pair() && !p.retirements()[0]);
    }
    start_case("real head pay without same-edge queue-retirement witness cannot be replayed");
    {
        third::Session p; admit_jobs(p, old);
        CHECK(p.accept_job(job(third_ids[0]),host_a) == Event::progressed);
        auto witness = live().ledger; witness.host_paid = 1;
        CHECK(p.observe_retirement(retired_a,witness) == Event::stopped && !p.retirements()[0]);
        witness.retire_seen = 1;
        CHECK(p.observe_retirement(retired_a,witness) == Event::foreign && !p.retirements()[0]);
        CHECK(p.stop_reason() == StopReason::protocol && p.jobs()[0] && !p.pending_post());
    }
    std::printf("P192_THIRD_POST_CLIENT_PASS checks=%u cases=%u\n",checks,cases);
    return EXIT_SUCCESS;
}
