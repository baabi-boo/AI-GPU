// SPDX-License-Identifier: Apache-2.0
#include "dxa_scoped_post_client.h"

#include <limits>

namespace vortex::dxa::scoped_post_client {
namespace {

constexpr std::uint8_t a = 1, b = 2, both = a | b, seed_mask = 15, cta_mask = 5;
constexpr std::uint64_t stride = 64, span = 2 * stride;
static_assert(slot_count == 2);

constexpr bool same(Identity x, Identity y) noexcept {
    return x.ticket == y.ticket && x.epoch == y.epoch && x.tag == y.tag;
}
constexpr bool same(Scope x, Scope y) noexcept {
    return x.epoch == y.epoch && x.base == y.base && x.first == y.first && x.last == y.last;
}
constexpr bool pair_base(std::uint64_t base) noexcept {
    return base % span == 0 && base <= std::numeric_limits<std::uint64_t>::max() - span;
}
constexpr bool valid(Scope s) noexcept {
    return s.epoch && pair_base(s.base) && s.first == s.base + stride && s.last == s.base + span;
}
constexpr bool ledger_matches(const LedgerFacts& l, Scope s) noexcept {
    return l.booked && same(l.scope,s);
}
constexpr bool checked(const LedgerFacts& l) noexcept {
    return l.ingress_seen == both && l.stage_seen == both && l.ingest_paid == both &&
        l.metadata_paid[0] == 2 && l.metadata_paid[1] == 2;
}
constexpr bool sealed(const LedgerFacts& l, std::uint32_t epoch, std::uint64_t end) noexcept {
    return l.sealed && l.sealed_epoch == epoch && l.sealed_end == end;
}
constexpr bool at(Frontier f, std::uint64_t staged, std::uint64_t qualified,
                  std::uint64_t retired, std::uint8_t slots) noexcept {
    return f.staged == staged && f.qualified == qualified && f.retired == retired && f.live_slots == slots;
}
constexpr bool active(ActivePage p, std::uint32_t epoch) noexcept {
    return p.active && p.read_window_open && p.epoch == epoch;
}

constexpr bool activation_shape(const ActivateReceipt& r) noexcept {
    const unsigned mask = r.seed_paid_mask;
    if (mask > seed_mask || (mask & (mask + 1u)) ||
        (!r.revoke_paid && (mask || r.reader_install_paid)) ||
        (r.reader_install_paid && mask != seed_mask))
        return false;
    switch (r.status) {
    case 0: return r.revoke_paid && r.reader_install_paid && mask == seed_mask;
    case 1: case 3: case 4: return r.revoke_paid && !r.reader_install_paid && mask != seed_mask;
    case 5: return r.revoke_paid && !r.reader_install_paid && mask == seed_mask;
    case 6: case 7: return true;
    default: return false; // Warm reuse cannot reinstall the original writer grant.
    }
}
constexpr bool ingest_shape(const IngestReceipt& r) noexcept {
    if (r.stage_paid != (r.status == 0)) return false;
    switch (r.status) {
    case 0: case 3: case 4: return r.beats == 2;
    case 1: case 6: return r.beats == 0;
    case 2: case 5: return r.beats <= 1;
    default: return false;
    }
}
constexpr bool post_shape(const ScopedPostReceipt& r) noexcept {
    if ((r.b_paid_mask != 0 && r.b_paid_mask != a && r.b_paid_mask != both) ||
        r.low_response > 3 || r.high_response > 3 ||
        (!(r.b_paid_mask & a) && r.low_response) ||
        (!(r.b_paid_mask & b) && r.high_response) ||
        ((r.b_paid_mask & b) && r.low_response))
        return false;
    switch (r.status) {
    case 0: return r.b_paid_mask == both && !r.low_response && !r.high_response;
    case 1: return r.b_paid_mask == a && r.low_response;
    case 2: return r.b_paid_mask == both && r.high_response;
    case 3: case 4: return true;
    default: return false;
    }
}

constexpr bool transport_ok(const DetailedCompletion& c) noexcept {
    return !c.original.first_response && !c.original.second_response;
}
bool original_shape(const DetailedCompletion& c) noexcept {
    const auto& p = c.original;
    const auto& r = c.service;
    if (p.first_response > 3 || p.second_response > 3 || r.lease_protocol_fault ||
        r.publish_status > 7 || r.fetch_status > 7 || r.fetch_meta_beats > 3 ||
        r.aggregate_outcome > 3 || r.aggregate_status > 15 || r.aggregate_codec_status > 7)
        return false;
    for (const auto count : r.committed_bytes)
        if (count > 0x3fff) return false;
    if (r.child_valid) {
        if (r.aggregate_cta_mask != cta_mask || r.aggregate_notified_mask != cta_mask ||
            r.committed_bytes[1]) return false;
    } else if (!r.publish_status || r.aggregate_cta_mask || r.aggregate_notified_mask ||
               r.committed_bytes != std::array<std::uint16_t, 3>{}) {
        return false;
    }
    // Transport failure does not erase the originally accepted service.
    // Exact payload lengths remain the stock descriptor/lease's authority.
    return !p.success || (transport_ok(c) && !r.publish_status && r.publish_committed_bytes == 128 &&
        r.fetch_valid && !r.fetch_status && r.fetch_meta_beats == 2 &&
        r.child_valid && !r.aggregate_outcome && !r.aggregate_status &&
        r.committed_bytes[0] != 0 && r.committed_bytes[0] == r.committed_bytes[2]);
}

} // namespace

Preparation Session::prepare(const PriorDrain& prior, std::uint32_t next_epoch,
                             const std::array<Identity, slot_count>& jobs) noexcept {
    if (phase_ != Phase::idle || stopped()) return Preparation::not_idle;
    const auto s = prior.scope;
    const auto f = prior.frontier;
    const auto& l = prior.ledger;
    if (!valid(s) || !prior.current_live || !prior.routes_quiet || !active(prior.page,s.epoch) ||
        !ledger_matches(l,s) || !l.drained || l.fault || !sealed(l,s.epoch,s.last) ||
        !checked(l) || l.host_paid != both || l.retire_seen != both ||
        !at(f,s.last,s.last,s.last,0) || f.dispatch_owed)
        return Preparation::wrong_prior;
    if (next_epoch <= s.epoch || !pair_base(s.last)) return Preparation::wrong_scope;
    const Scope next{next_epoch,s.last,s.last + stride,s.last + span};
    if (jobs[0].ticket != next.first || jobs[1].ticket != next.last ||
        !jobs[0].epoch || !jobs[1].epoch || jobs[0].epoch == jobs[1].epoch)
        return Preparation::invalid_jobs;
    scope_ = next;
    from_epoch_ = s.epoch;
    jobs_ = jobs;
    phase_ = Phase::activation;
    return Preparation::prepared;
}

Event Session::accept_activation(const ActivateReceipt& paid, bool actual_activate) noexcept {
    if (phase_ != Phase::activation || paid.generation.from_epoch != from_epoch_ ||
        paid.generation.to_epoch != scope_.epoch || !activation_shape(paid) ||
        (paid.status && actual_activate))
        return foreign();
    activation_ = paid;
    activated_ = actual_activate;
    if (paid.status) return close(StopReason::activation_denied);
    if (!activated_) return close(StopReason::activation_not_committed);
    phase_ = Phase::live_scope;
    return progress();
}

bool Session::live_identity(const LiveScope& live) const noexcept {
    return live.current_live && live.writer_route && active(live.page,scope_.epoch) &&
        same(live.scope,scope_) && ledger_matches(live.ledger,scope_) &&
        live.previous_valid && live.previous_epoch == from_epoch_ && live.previous_last == scope_.base &&
        sealed(live.ledger,from_epoch_,scope_.base);
}

Event Session::observe_live(const LiveScope& live, Frontier f) noexcept {
    if (phase_ != Phase::live_scope) return foreign();
    if (stopped()) return Event::stopped;
    const auto& l = live.ledger;
    if (l.fault) return stop(StopReason::transport_loss);
    if (!live.current_live || !live.page.active || !live.page.read_window_open ||
        !live.writer_route || !l.booked)
        return waiting();
    const auto base = scope_.base;
    if (!live_identity(live) || !at(f,base,base,base,0) || f.dispatch_owed ||
        l.ingress_seen || l.stage_seen || l.ingest_paid || l.host_paid || l.retire_seen ||
        l.metadata_paid != std::array<std::uint8_t, slot_count>{})
        return foreign();
    phase_ = Phase::intake;
    return progress();
}

Event Session::observe_ingest_take(const Ingest& accepted) noexcept {
    if (phase_ != Phase::intake || ingested_ >= slot_count ||
        accepted.page_epoch != scope_.epoch || !same(accepted.job,jobs_[ingested_]))
        return foreign();
    // An externally exposed intake can take after a local stop. Its exact
    // matching paid result remains attributable; it cannot rearm POST.
    phase_ = Phase::intake_receipt;
    return progress();
}

Event Session::accept_ingest_paid(const IngestReceipt& paid, Frontier f) noexcept {
    if (phase_ != Phase::intake_receipt || ingested_ >= slot_count ||
        !same(paid.identity,jobs_[ingested_]) || !ingest_shape(paid))
        return foreign();
    ingests_[ingested_++] = paid;
    if (paid.status) return close(StopReason::ingest_denied);
    const auto base = scope_.base;
    if (!at(f,paid.identity.ticket,base,base,ingested_ == slot_count ? both : a) || f.dispatch_owed)
        return close(StopReason::protocol);
    phase_ = ingested_ == slot_count ? Phase::post_ready : Phase::intake;
    return progress();
}

std::optional<ScopedPost> Session::pending_post() const noexcept {
    if (offered_) return offered_;
    if (phase_ != Phase::post_ready || stopped()) return std::nullopt;
    return ScopedPost{scope_.epoch,scope_.last};
}

std::optional<ScopedPost> Session::present_post(bool independent_ready, const LiveScope& live,
                                                Frontier f, std::uint64_t stock_tail) noexcept {
    if (offered_) return offered_;
    if (!independent_ready || !pending_post()) return std::nullopt;
    const auto& l = live.ledger;
    const auto base = scope_.base;
    if (!live_identity(live) || l.fault || !checked(l) || l.host_paid || l.retire_seen ||
        !at(f,scope_.last,base,base,both) || f.dispatch_owed || stock_tail != base) {
        (void)foreign();
        return std::nullopt;
    }
    offered_ = ScopedPost{scope_.epoch,scope_.last};
    return offered_;
}

Event Session::accept_post_capture(ScopedPost accepted) noexcept {
    if (phase_ != Phase::post_ready || !offered_ || accepted.page_epoch != offered_->page_epoch ||
        accepted.last != offered_->last)
        return foreign();
    offered_.reset();
    phase_ = Phase::post_receipt;
    return progress();
}

Event Session::accept_post_paid(const ScopedPostReceipt& paid, Frontier f,
                                std::uint64_t stock_tail) noexcept {
    const auto end = scope_.last;
    if (phase_ != Phase::post_receipt || paid.page_epoch != scope_.epoch ||
        paid.base != scope_.base || paid.last != end || !post_shape(paid))
        return foreign();
    post_ = paid;
    if (paid.status) return close(StopReason::post_denied);
    // Stock can already have dispatched the first job on HI commit, but
    // cannot have paid an original host report or retired a slot yet.
    if (!at(f,end,end,scope_.base,both) || stock_tail != end)
        return close(StopReason::protocol);
    phase_ = Phase::host_grant;
    return progress();
}

Event Session::observe_host_grant(bool allow, const LiveScope& live, Frontier f,
                                  std::uint64_t stock_tail) noexcept {
    if (!allow) return waiting();
    if (stopped()) return Event::stopped;
    const auto end = scope_.last;
    if (phase_ != Phase::host_grant || !live_identity(live) || live.ledger.fault ||
        !checked(live.ledger) || live.ledger.host_paid || live.ledger.retire_seen ||
        !at(f,end,end,scope_.base,both) || stock_tail != end)
        return foreign();
    granted_ = true;
    phase_ = Phase::jobs;
    return progress();
}

Event Session::accept_original_paid(const DetailedCompletion& paid, Frontier f) noexcept {
    if (phase_ != Phase::jobs || !granted_ || paid_ >= slot_count ||
        !same(paid.original.identity,jobs_[paid_]) || !original_shape(paid) ||
        !at(f,scope_.last,scope_.last,paid_ ? scope_.first : scope_.base,paid_ ? b : both) ||
        !f.dispatch_owed)
        return foreign();
    completions_[paid_++] = paid;
    phase_ = Phase::retirement;
    return transport_ok(paid) ? progress() : stop(StopReason::host_transport);
}

Event Session::observe_retirement(std::optional<OriginalRetire> actual, Frontier f,
                                  const LedgerFacts& l, bool stock_nonreusable) noexcept {
    if (phase_ != Phase::retirement) return foreign();
    const bool last = paid_ == slot_count;
    const auto prior = last ? a : std::uint8_t{0};
    const auto completed = last ? both : a;
    const auto& job = *completions_[paid_ - 1];
    const bool clean_transport = transport_ok(job);
    const bool reuse = clean_transport && !stock_nonreusable;
    const auto& id = job.original.identity;
    const auto end = scope_.last;
    const bool edge_matches = reuse
        ? (actual && actual->ticket == id.ticket && actual->job_epoch == id.epoch)
        : !actual;
    const bool stock_matches = reuse
        ? at(f,end,end,id.ticket,last ? std::uint8_t{0} : b) && !f.dispatch_owed
        : at(f,end,end,last ? scope_.first : scope_.base,last ? b : both) && f.dispatch_owed;
    if (!edge_matches || !stock_matches || !ledger_matches(l,scope_) ||
        l.host_paid != completed || l.retire_seen != (reuse ? completed : prior)) {
        // This is evidence from the just-paid edge. A historically equal
        // tail or a retire sampled on an unrelated later edge cannot repair it.
        return close(StopReason::protocol);
    }
    retirements_[paid_ - 1] = RetirementObservation{actual,f,stock_nonreusable};
    if (!reuse) return close(clean_transport ? StopReason::stock_nonreusable : StopReason::host_transport);
    phase_ = last ? Phase::finished : Phase::jobs;
    return progress();
}

bool Session::successful_pair() const noexcept {
    return phase_ == Phase::finished && !stopped() && completions_[0]->original.success &&
        completions_[1]->original.success;
}

void Session::transport_lost() noexcept {
    if (phase_ != Phase::finished) (void)stop(StopReason::transport_loss);
}
Event Session::stop(StopReason reason) noexcept {
    if (!stopped()) stop_ = reason;
    return Event::stopped;
}
Event Session::close(StopReason reason) noexcept {
    phase_ = Phase::closed;
    return stop(reason);
}
Event Session::foreign() noexcept {
    if (phase_ != Phase::finished) (void)stop(StopReason::protocol);
    return Event::foreign;
}
Event Session::progress() const noexcept { return stopped() ? Event::stopped : Event::progressed; }
Event Session::waiting() const noexcept { return stopped() ? Event::stopped : Event::waiting; }

} // namespace vortex::dxa::scoped_post_client
