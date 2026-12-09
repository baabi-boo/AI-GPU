// SPDX-License-Identifier: Apache-2.0
#include "dxa_scoped_post_client.h"

#include <array>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <optional>

namespace {

namespace actor = vortex::dxa::scoped_post_client;
using actor::Event;
using actor::Phase;
using actor::Preparation;
using actor::Session;
using actor::StopReason;

unsigned checks = 0;
unsigned cases = 0;
const char* current_case = nullptr;

void begin(const char* name) {
    current_case = name;
    ++cases;
}
void check(bool condition, const char* detail) {
    ++checks;
    if (!condition) {
        std::fprintf(stderr,"FAIL %s: %s\n",current_case,detail);
        std::exit(EXIT_FAILURE);
    }
}

struct Scenario {
    actor::Scope prior_scope, scope;
    std::array<actor::Identity, 2> jobs;

    explicit Scenario(std::uint64_t base = 384, std::uint64_t first = 448,
                      std::uint64_t last = 512)
        : prior_scope{41,base - 128,base - 64,base}, scope{85,base,first,last},
          jobs{actor::Identity{first,707,0x5d}, actor::Identity{last,708,0x5d}} {}

    actor::PriorDrain prior() const {
        const auto base = scope.base;
        actor::LedgerFacts l{};
        l.scope = prior_scope;
        l.booked = l.drained = l.sealed = true;
        l.sealed_epoch = prior_scope.epoch;
        l.sealed_end = base;
        l.ingress_seen = l.stage_seen = l.ingest_paid = l.host_paid = l.retire_seen = 3;
        l.metadata_paid = {2,2};
        return {prior_scope,{prior_scope.epoch,true,true},{base,base,base,0,false},l,true,true};
    }
    actor::LiveScope live(bool checked = false) const {
        actor::LedgerFacts l{};
        l.scope = scope;
        l.booked = l.sealed = true;
        l.sealed_epoch = prior_scope.epoch;
        l.sealed_end = scope.base;
        if (checked) {
            l.ingress_seen = l.stage_seen = l.ingest_paid = 3;
            l.metadata_paid = {2,2};
        }
        return {scope,{scope.epoch,true,true},l,true,true,true,prior_scope.epoch,scope.base};
    }

    actor::Frontier empty() const { return {scope.base,scope.base,scope.base,0,false}; }
    actor::Frontier staged_first() const { return {scope.first,scope.base,scope.base,1,false}; }
    actor::Frontier staged() const { return {scope.last,scope.base,scope.base,3,false}; }
    actor::Frontier posted() const { return {scope.last,scope.last,scope.base,3,true}; }
    actor::Frontier second_owed() const { return {scope.last,scope.last,scope.first,2,true}; }
    actor::Frontier retired_first() const { return {scope.last,scope.last,scope.first,2,false}; }
    actor::Frontier retired_both() const { return {scope.last,scope.last,scope.last,0,false}; }

    actor::Ingest intake(std::size_t slot) const { return {scope.epoch,jobs[slot]}; }
    actor::IngestReceipt intake_ok(std::size_t slot) const { return {jobs[slot],0,2,true}; }
    actor::ActivateReceipt activation() const { return {{prior_scope.epoch,scope.epoch},0,15,true,true}; }
    actor::ScopedPost request() const { return {scope.epoch,scope.last}; }
    actor::ScopedPostReceipt post() const { return {scope.epoch,scope.base,scope.last,0,3,0,0}; }
    actor::OriginalRetire retire(std::size_t slot) const { return {jobs[slot].ticket,jobs[slot].epoch}; }
    actor::LedgerFacts retire_ledger(std::uint8_t host, std::uint8_t retired) const {
        auto l = live(true).ledger;
        l.host_paid = host;
        l.retire_seen = retired;
        return l;
    }
    actor::DetailedCompletion report(std::size_t slot) const {
        actor::DetailedCompletion d{};
        d.original = {jobs[slot],true,0,0};
        d.service.publish_committed_bytes = 128;
        d.service.fetch_valid = true;
        d.service.fetch_meta_beats = 2;
        d.service.child_valid = true;
        d.service.aggregate_cta_mask = d.service.aggregate_notified_mask = 5;
        d.service.committed_bytes = {20,0,20};
        return d;
    }
};

void prepare(Session& s, const Scenario& f) {
    check(s.prepare(f.prior(),f.scope.epoch,f.jobs) == Preparation::prepared,"prepare exact predecessor");
    check(s.scope().epoch == f.scope.epoch && s.scope().base == f.scope.base &&
          s.scope().first == f.scope.first && s.scope().last == f.scope.last,"owned full scope");
}
void bind(Session& s, const Scenario& f) {
    prepare(s,f);
    check(s.accept_activation(f.activation(),true) == Event::progressed,"original paid activation");
    check(s.actual_activation_observed(),"original activation edge stored");
    auto waiting = f.live();
    waiting.writer_route = false;
    check(s.observe_live(waiting,f.empty()) == Event::waiting,"unarmed writer is a wait");
    check(s.observe_live(f.live(),f.empty()) == Event::progressed,"separate live successor");
}
void stage(Session& s, const Scenario& f) {
    bind(s,f);
    check(s.observe_ingest_take(f.intake(0)) == Event::progressed,"first actual intake capture");
    check(s.accept_ingest_paid(f.intake_ok(0),f.staged_first()) == Event::progressed,"first checked result pays");
    check(!s.pending_post(),"first checked receipt is not a pair");
    check(s.observe_ingest_take(f.intake(1)) == Event::progressed,"second actual intake capture");
    check(!s.pending_post(),"second capture alone is not a paid check");
    check(s.accept_ingest_paid(f.intake_ok(1),f.staged()) == Event::progressed,"second checked result pays");
}
void capture(Session& s, const Scenario& f) {
    stage(s,f);
    const auto preview = s.pending_post();
    check(preview && preview->page_epoch == f.scope.epoch && preview->last == f.scope.last,
          "preview uses exact full scoped end");
    check(!s.present_post(false,f.live(),f.staged(),f.scope.base) && !s.stopped(),"not READY is a wait");
    const auto offer = s.present_post(true,f.live(true),f.staged(),f.scope.base);
    check(offer && offer->page_epoch == f.scope.epoch && offer->last == f.scope.last,"offer exact on independent READY");
    check(!s.post_result() && !s.host_grant_observed(),"offered does not pay");
    check(s.accept_post_capture(*offer) == Event::progressed,"true lower capture");
    check(!s.pending_post() && !s.post_result(),"capture isn't typed B pay");
}
void allow_host(Session& s, const Scenario& f) {
    capture(s,f);
    check(s.accept_post_paid(f.post(),f.posted(),f.scope.last) == Event::progressed,"actual typed POST receipt pay");
    check(!s.host_grant_observed(),"no inferred host grant at typed pay");
    check(s.observe_host_grant(false,f.live(true),f.posted(),f.scope.last) == Event::waiting,"independent absent grant");
    check(s.observe_host_grant(true,f.live(true),f.posted(),f.scope.last) == Event::progressed,"actual registered host grant");
}
void complete(Session& s, const Scenario& f) {
    check(s.accept_original_paid(f.report(0),f.posted()) == Event::progressed,"exact first original pay");
    check(!s.retirements()[0],"pay doesn't predict first retirement");
    check(s.observe_retirement(f.retire(0),f.retired_first(),f.retire_ledger(1,1)) == Event::progressed,
          "independently accepted first queue retire");
    check(s.accept_original_paid(f.report(1),f.second_owed()) == Event::progressed,"same-tag younger identity pays");
    check(s.observe_retirement(f.retire(1),f.retired_both(),f.retire_ledger(3,3)) == Event::progressed,
          "independently accepted second queue retire");
}

void geometry() {
    begin("full scope and two distinct original retires");
    const Scenario f{};
    Session s;
    allow_host(s,f);
    complete(s,f);
    check(s.phase() == Phase::finished && s.successful_pair(),"both exact successes finish");
    check(s.retirements()[0]->accepted->ticket == 448 &&
          s.retirements()[1]->accepted->ticket == 512,"distinct actual retirement receipts retained");
    check(s.accept_original_paid(f.report(0),f.posted()) == Event::foreign &&
          s.prepare(f.prior(),f.scope.epoch,f.jobs) == Preparation::not_idle &&
          s.successful_pair(),"no replay or post-terminal evidence rewrite");

    begin("not numbered and no high alias");
    const Scenario high{0x0000'0000'ffff'ff80ULL,0x0000'0000'ffff'ffc0ULL,0x0000'0001'0000'0000ULL};
    Session high_s;
    allow_host(high_s,high);
    complete(high_s,high);
    check(high_s.successful_pair() && high_s.post_result()->last == 0x0000'0001'0000'0000ULL &&
          high_s.retirements()[1]->accepted->ticket == 0x0000'0001'0000'0000ULL,
          "carry into high word survives full actor path");

    begin("prior evidence, overflow, and atomic setup");
    Session rejected;
    auto old = f.prior();
    old.routes_quiet = false;
    check(rejected.prepare(old,f.scope.epoch,f.jobs) == Preparation::wrong_prior,"old route still busy");
    old = f.prior();
    old.ledger.sealed_end = 256;
    check(rejected.prepare(old,f.scope.epoch,f.jobs) == Preparation::wrong_prior,"historical seal alone");
    old = f.prior();
    old.frontier.dispatch_owed = true;
    check(rejected.prepare(old,f.scope.epoch,f.jobs) == Preparation::wrong_prior,"old dispatch retained");
    old = f.prior();
    old.ledger.retire_seen = 1;
    check(rejected.prepare(old,f.scope.epoch,f.jobs) == Preparation::wrong_prior,"missing second old retire");
    check(rejected.prepare(f.prior(),f.prior_scope.epoch,f.jobs) == Preparation::wrong_scope,"nonmonotone page");
    const Scenario near{0xffff'ffff'ffff'ff80ULL,0xffff'ffff'ffff'ffc0ULL,0};
    check(rejected.prepare(near.prior(),near.scope.epoch,near.jobs) == Preparation::wrong_scope,"pair end wraps with first still representable");
    auto ids = f.jobs;
    ids[1].ticket ^= 0x0000'0001'0000'0000ULL;
    check(rejected.prepare(f.prior(),f.scope.epoch,ids) == Preparation::invalid_jobs,"reject high ticket alias");
    ids = f.jobs;
    ids[1].epoch = ids[0].epoch;
    check(rejected.prepare(f.prior(),f.scope.epoch,ids) == Preparation::invalid_jobs,"job epochs exact and distinct");
    check(rejected.phase() == Phase::idle && !rejected.scope().epoch && !rejected.pending_post(),
          "invalid preparation no state or offer");
    prepare(rejected,f);
}

void activation_and_ingress() {
    const Scenario f{};

    begin("paid OK without genuine activation");
    Session no_activate;
    prepare(no_activate,f);
    check(no_activate.accept_activation(f.activation(),false) == Event::stopped &&
          no_activate.stop_reason() == StopReason::activation_not_committed &&
          no_activate.activation()->seed_paid_mask == 15 && !no_activate.actual_activation_observed() &&
          !no_activate.pending_post(),"preserve paid report but do not book a page");

    begin("matched paid warm reload denial");
    Session denied;
    prepare(denied,f);
    auto failure = f.activation();
    failure.status = 3;
    failure.seed_paid_mask = 3;
    failure.reader_install_paid = false;
    check(denied.accept_activation(failure,false) == Event::stopped &&
          denied.stop_reason() == StopReason::activation_denied && denied.activation()->seed_paid_mask == 3 &&
          !denied.actual_activation_observed(),"retain true accepted prefix without reuse");

    begin("wrong new live predecessor cannot open even after activation");
    Session wrong_scope;
    prepare(wrong_scope,f);
    check(wrong_scope.accept_activation(f.activation(),true) == Event::progressed,"activation paid");
    auto stale = f.live();
    stale.previous_last = 256;
    check(wrong_scope.observe_live(stale,f.empty()) == Event::foreign &&
          wrong_scope.stop_reason() == StopReason::protocol && !wrong_scope.pending_post(),
          "wrong previous real scope");

    begin("checked ingress denial cannot publish");
    Session ingest_failure;
    bind(ingest_failure,f);
    check(ingest_failure.observe_ingest_take(f.intake(0)) == Event::progressed,"owned intake");
    auto failure_ingest = f.intake_ok(0);
    failure_ingest.status = 2;
    failure_ingest.beats = 1;
    failure_ingest.stage_paid = false;
    check(ingest_failure.accept_ingest_paid(failure_ingest,f.empty()) == Event::stopped &&
          ingest_failure.stop_reason() == StopReason::ingest_denied &&
          ingest_failure.ingests()[0]->beats == 1 && !ingest_failure.pending_post(),
          "real failing typed metadata prefix retained");

    begin("late external intake capture and paid old receipt");
    Session late;
    bind(late,f);
    late.transport_lost();
    check(late.observe_ingest_take(f.intake(0)) == Event::stopped &&
          late.accept_ingest_paid(f.intake_ok(0),f.staged_first()) == Event::stopped &&
          late.ingests()[0]->stage_paid,"exact externally paid older intake remains attributable");
    check(late.observe_ingest_take(f.intake(1)) == Event::stopped &&
          late.accept_ingest_paid(f.intake_ok(1),f.staged()) == Event::stopped &&
          late.ingests()[1]->stage_paid && !late.pending_post() &&
          late.stop_reason() == StopReason::transport_loss,"late intake can't rearm POST");
}

void publication() {
    const Scenario f{};

    begin("preview is not actual presented offer");
    Session preview_only;
    stage(preview_only,f);
    check(preview_only.pending_post() && preview_only.accept_post_capture(f.request()) == Event::foreign &&
          !preview_only.post_result() && !preview_only.host_grant_observed(),"no capture from preview");
    begin("raw tail and staged pair cannot replace checked ledger");
    Session unverified;
    stage(unverified,f);
    auto partial = f.live(true);
    partial.ledger.ingest_paid = 1;
    check(!unverified.present_post(false,partial,f.staged(),f.scope.base) && !unverified.stopped(),"ordinary withheld READY");
    check(!unverified.present_post(true,partial,f.staged(),f.scope.base) &&
          unverified.stop_reason() == StopReason::protocol && !unverified.pending_post(),
          "reject READY inconsistent with actual checked lease");

    begin("held offer and later matching capture/pay across local loss");
    Session held;
    stage(held,f);
    const auto offered = held.present_post(true,f.live(true),f.staged(),f.scope.base);
    check(offered.has_value(),"posted valid offered");
    held.transport_lost();
    const auto still = held.present_post(false,f.live(),f.empty(),0);
    check(still && still->page_epoch == offered->page_epoch && still->last == offered->last,
          "old offer stable with departed live context");
    check(held.accept_post_capture({f.scope.epoch,448}) == Event::foreign && held.pending_post(),
          "foreign capture cannot consume held exact offer");
    check(held.accept_post_capture(*offered) == Event::stopped &&
          held.accept_post_paid(f.post(),f.posted(),f.scope.last) == Event::stopped &&
          held.post_result()->b_paid_mask == 3,"later old matching typed receipt recorded");
    check(held.observe_host_grant(true,f.live(true),f.posted(),f.scope.last) == Event::stopped &&
          !held.host_grant_observed() && !held.pending_post() && held.stop_reason() == StopReason::transport_loss,
          "late actual grant cannot authorize fresh work after loss");

    begin("typed result must bind exact original full scope");
    Session malformed;
    capture(malformed,f);
    auto reply = f.post();
    reply.base = 256;
    check(malformed.accept_post_paid(reply,f.posted(),f.scope.last) == Event::foreign &&
          !malformed.post_result(),"foreign base cannot pay");
    reply = f.post();
    reply.b_paid_mask = 2;
    check(malformed.accept_post_paid(reply,f.posted(),f.scope.last) == Event::foreign &&
          !malformed.post_result(),"impossible HI-only mask");
    check(malformed.accept_post_paid(f.post(),f.posted(),f.scope.last) == Event::stopped &&
          malformed.post_result()->last == 512 && malformed.stop_reason() == StopReason::protocol &&
          !malformed.host_grant_observed(),"exact actual pay can still be recorded but no grant");

    begin("LO failure preserves unpaid HI");
    Session low;
    capture(low,f);
    auto error = f.post();
    error.status = 1;
    error.b_paid_mask = 1;
    error.low_response = 2;
    check(low.accept_post_paid(error,f.staged(),f.scope.base) == Event::stopped &&
          low.post_result()->low_response == 2 && low.post_result()->b_paid_mask == 1 &&
          low.stop_reason() == StopReason::post_denied && !low.host_grant_observed(),"only actual paid LO failure");

    begin("HI failure doesn't imply rollback");
    Session high;
    capture(high,f);
    error = f.post();
    error.status = 2;
    error.high_response = 3;
    check(high.accept_post_paid(error,f.posted(),f.scope.last) == Event::stopped &&
          high.post_result()->high_response == 3 && high.post_result()->b_paid_mask == 3 &&
          high.stop_reason() == StopReason::post_denied && !high.host_grant_observed(),"keep both paid B values without host grant");

    begin("cannot substitute qualified tail for actual stock tail");
    Session no_stock_end;
    capture(no_stock_end,f);
    check(no_stock_end.accept_post_paid(f.post(),f.posted(),f.scope.base) == Event::stopped &&
          no_stock_end.post_result().has_value() && no_stock_end.stop_reason() == StopReason::protocol &&
          !no_stock_end.host_grant_observed(),"paid report retained, independent tail wrong");

    begin("registered grant cannot be attributed before typed POST pay");
    Session early_grant;
    capture(early_grant,f);
    check(early_grant.observe_host_grant(true,f.live(true),f.posted(),f.scope.last) == Event::foreign &&
          !early_grant.host_grant_observed() && !early_grant.post_result(),"early grant has no authority");
    check(early_grant.accept_post_paid(f.post(),f.posted(),f.scope.last) == Event::stopped &&
          early_grant.post_result().has_value() && !early_grant.host_grant_observed(),"preserve later true POST pay only");
}

void original_completion() {
    const Scenario f{};

    begin("original service retained through matched completion-write B failure");
    Session error;
    allow_host(error,f);
    auto result = f.report(0);
    result.original.success = false;
    result.original.second_response = 2;
    check(error.accept_original_paid(result,f.posted()) == Event::stopped &&
          error.stop_reason() == StopReason::host_transport && error.phase() == Phase::retirement &&
          error.post_result()->status == 0,"successful old POST and original B error remain separate");
    check(error.completions()[0]->original.second_response == 2 &&
          error.completions()[0]->service.committed_bytes == std::array<std::uint16_t,3>{20,0,20},
          "known B failure must not erase paid service");
    auto failed_ledger = f.retire_ledger(1,0);
    failed_ledger.fault = true; // Expected attributable terminal fault, not an edge.
    check(error.observe_retirement(std::nullopt,f.posted(),failed_ledger,true) == Event::stopped &&
          error.stop_reason() == StopReason::host_transport && error.retirements()[0] &&
          !error.retirements()[0]->accepted && error.retirements()[0]->stock_nonreusable &&
          error.retirements()[0]->frontier.dispatch_owed && !error.completions()[1] &&
          !error.successful_pair(),"verify explicitly absent retire and old owed stock slot");

    begin("late stock nonreusable can retain an already-paid clean success");
    Session not_reused;
    allow_host(not_reused,f);
    check(not_reused.accept_original_paid(f.report(0),f.posted()) == Event::progressed,
          "original immutable clean header really pays");
    check(not_reused.observe_retirement(std::nullopt,f.posted(),f.retire_ledger(1,0),true) ==
          Event::stopped && not_reused.stop_reason() == StopReason::stock_nonreusable &&
          not_reused.completions()[0]->original.success && not_reused.retirements()[0] &&
          not_reused.retirements()[0]->stock_nonreusable && !not_reused.retirements()[0]->accepted &&
          not_reused.retirements()[0]->frontier.retired == f.scope.base &&
          !not_reused.completions()[1] && !not_reused.successful_pair(),
          "exact negative reuse witness preserves the paid original and unresolved physical debt");

    begin("no take and a ledger fault do not establish stock nonreusability");
    Session unexplained;
    allow_host(unexplained,f);
    check(unexplained.accept_original_paid(f.report(0),f.posted()) == Event::progressed,"matching clean pay");
    auto unexplained_ledger = f.retire_ledger(1,0);
    unexplained_ledger.fault = true;
    check(unexplained.observe_retirement(std::nullopt,f.posted(),unexplained_ledger) == Event::stopped &&
          unexplained.stop_reason() == StopReason::protocol && !unexplained.retirements()[0] &&
          unexplained.completions()[0]->original.success,"missing precise stock evidence is protocol, not reuse denial");

    begin("a nonreusable offer and real retire take cannot both be attributed");
    Session inconsistent;
    allow_host(inconsistent,f);
    check(inconsistent.accept_original_paid(f.report(0),f.posted()) == Event::progressed,"matching clean pay");
    check(inconsistent.observe_retirement(f.retire(0),f.retired_first(),f.retire_ledger(1,1),true) ==
          Event::stopped && inconsistent.stop_reason() == StopReason::protocol &&
          !inconsistent.retirements()[0],"contradictory transport observation never releases debt");

    begin("semantic service failure may still retire clean transport");
    Session service;
    allow_host(service,f);
    result = f.report(0);
    result.original.success = false;
    result.service.aggregate_outcome = 1;
    result.service.aggregate_status = 3;
    result.service.committed_bytes = {8,0,8};
    auto semantic_ledger = f.retire_ledger(1,1);
    semantic_ledger.fault = true; // Ledger reports original service failure.
    check(service.accept_original_paid(result,f.posted()) == Event::progressed &&
          service.observe_retirement(f.retire(0),f.retired_first(),semantic_ledger) == Event::progressed &&
          service.completions()[0]->service.committed_bytes == std::array<std::uint16_t,3>{8,0,8},
          "no fabricated transport error or fake discard of service prefix");
    check(service.accept_original_paid(f.report(1),f.second_owed()) == Event::progressed &&
          service.observe_retirement(f.retire(1),f.retired_both(),f.retire_ledger(3,3)) == Event::progressed &&
          service.phase() == Phase::finished && !service.successful_pair(),"owned retirement isn't successful service");

    begin("success header cannot authorize impossible CTA committed bytes");
    Session bad_bytes;
    allow_host(bad_bytes,f);
    result = f.report(0);
    result.service.committed_bytes = {0,0,0};
    check(bad_bytes.accept_original_paid(result,f.posted()) == Event::foreign && !bad_bytes.completions()[0],
          "impossible zero-committed stock success must not be recorded");
    result.service.committed_bytes = {20,0,19};
    check(bad_bytes.accept_original_paid(result,f.posted()) == Event::foreign && !bad_bytes.completions()[0],
          "impossible unequal selected committed bytes must not be recorded");
    check(bad_bytes.accept_original_paid(f.report(0),f.posted()) == Event::stopped &&
          bad_bytes.observe_retirement(f.retire(0),f.retired_first(),f.retire_ledger(1,1)) == Event::stopped &&
          bad_bytes.completions()[0]->service.committed_bytes == std::array<std::uint16_t,3>{20,0,20} &&
          bad_bytes.stop_reason() == StopReason::protocol,
          "later authentic old matching completion still records both selected bytes and actual retirement");

    begin("tail alone cannot repair missing or later retirement");
    Session missing;
    allow_host(missing,f);
    check(missing.accept_original_paid(f.report(0),f.posted()) == Event::progressed,"paid exact first");
    check(missing.observe_retirement(std::nullopt,f.retired_first(),f.retire_ledger(1,1)) == Event::stopped &&
          missing.stop_reason() == StopReason::protocol && !missing.retirements()[0],
          "postedge frontier without original stock retire is not a proof");
    check(missing.observe_retirement(f.retire(0),f.retired_first(),f.retire_ledger(1,1)) == Event::foreign &&
          !missing.retirements()[0] && missing.completions()[0],"later apparent match cannot repair missing edge");

    begin("wrong original job cannot erase previously granted debt across loss");
    Session late;
    allow_host(late,f);
    late.transport_lost();
    result = f.report(0);
    result.original.identity.ticket += 0x0000'0001'0000'0000ULL;
    check(late.accept_original_paid(result,f.posted()) == Event::foreign && !late.completions()[0],
          "full-width foreign original ticket cannot consume debt");
    check(late.accept_original_paid(f.report(0),f.posted()) == Event::stopped &&
          late.observe_retirement(f.retire(0),f.retired_first(),f.retire_ledger(1,1)) == Event::stopped &&
          late.retirements()[0]->accepted->ticket == 448 && late.host_grant_observed() &&
          late.stop_reason() == StopReason::transport_loss,"attribute genuinely older host and retire after stop");
}

} // namespace

int main() {
    geometry();
    activation_and_ingress();
    publication();
    original_completion();
    std::printf("PASS dxa_scoped_post_client checks=%u cases=%u\n",checks,cases);
    return EXIT_SUCCESS;
}
