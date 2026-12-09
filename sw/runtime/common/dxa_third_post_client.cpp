// SPDX-License-Identifier: Apache-2.0
#include "dxa_third_post_client.h"

namespace vortex::dxa::third_post_client {
namespace {

constexpr std::uint64_t warm_base = 128, warm_first = 192, base = 256, first = 320, last = 384;
constexpr std::uint8_t both = 3, slot_a = 1, slot_b = 2, all_seeds = 15, cta_mask = 5;
static_assert(slot_count == 2);

constexpr bool matches(Identity a, Identity b) noexcept {
    return a.ticket == b.ticket && a.epoch == b.epoch && a.tag == b.tag;
}

constexpr bool ledger_identity(const LedgerWitness& l, std::uint32_t epoch,
                               std::uint64_t b, std::uint64_t a, std::uint64_t z) noexcept {
    return l.booked && l.epoch == epoch && l.base == b && l.first == a && l.last == z;
}

constexpr bool frontier(Frontier f, std::uint64_t staged, std::uint64_t qualified,
                        std::uint64_t retired, std::uint8_t slots) noexcept {
    return f.staged == staged && f.qualified == qualified && f.retired == retired && f.live_slots == slots;
}

constexpr bool checked_pair(const LedgerWitness& l) noexcept {
    return l.stage_seen == both && l.ingest_paid == both &&
           l.metadata_paid[0] == 2 && l.metadata_paid[1] == 2;
}

constexpr bool activation_shape(const ActivateReceipt& r) noexcept {
    const unsigned mask = r.seed_paid_mask;
    if (mask > all_seeds || (mask & (mask + 1u)) ||
        (!r.revoke_paid && (mask || r.reader_install_paid)) ||
        (r.reader_install_paid && mask != all_seeds))
        return false;
    switch (r.status) {
    case 0: return r.revoke_paid && r.reader_install_paid && mask == all_seeds;
    case 1: case 3: case 4:
        return r.revoke_paid && !r.reader_install_paid && mask != all_seeds;
    case 5: return r.revoke_paid && !r.reader_install_paid && mask == all_seeds;
    case 6: case 7: return true;
    default: return false; // This later page never reinstalls the writer grant.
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

constexpr bool post_shape(const PostReceipt& r) noexcept {
    if (r.b_paid_mask > both || r.b_paid_mask == slot_b ||
        r.low_response > 3 || r.high_response > 3 ||
        (!(r.b_paid_mask & slot_a) && r.low_response) ||
        (!(r.b_paid_mask & slot_b) && r.high_response) ||
        ((r.b_paid_mask & slot_b) && r.low_response))
        return false;
    switch (r.status) {
    case 0: return r.b_paid_mask == both && !r.low_response && !r.high_response;
    case 1: return r.b_paid_mask == slot_a && r.low_response != 0;
    case 2: return r.b_paid_mask == both && r.high_response != 0;
    case 3: case 4: return true;
    default: return false;
    }
}

bool completion_shape(const DetailedCompletion& c) noexcept {
    const auto& h = c.original;
    const auto& r = c.service;
    if (h.first_response > 3 || h.second_response > 3 || r.lease_protocol_fault ||
        r.publish_status > 7 || r.fetch_status > 7 || r.fetch_meta_beats > 3 ||
        r.aggregate_outcome > 3 || r.aggregate_status > 15 || r.aggregate_codec_status > 7)
        return false;
    for (const auto n : r.committed_bytes)
        if (n > 0x3fffu) return false;
    if (r.child_valid) {
        if (r.aggregate_cta_mask != cta_mask || r.aggregate_notified_mask != cta_mask ||
            r.committed_bytes[1])
            return false;
    } else if (!r.publish_status || r.aggregate_cta_mask || r.aggregate_notified_mask ||
               r.committed_bytes != std::array<std::uint16_t, 3>{}) {
        return false;
    }
    // Keep the original service result, even on a non-OKAY transport.
    // Check only impossible public combinations, not application semantics.
    return !h.success || (!h.first_response && !h.second_response && !r.publish_status &&
        r.publish_committed_bytes == 128 && r.fetch_valid && !r.fetch_status &&
        r.fetch_meta_beats == 2 && r.child_valid && !r.aggregate_outcome && !r.aggregate_status);
}

} // namespace

Preparation Session::prepare(const warm_client::Session& prior, ActivePage old_page,
                             Frontier old_frontier, const LedgerWitness& old_ledger,
                             std::uint32_t third_page,
                             const std::array<Identity, slot_count>& jobs) noexcept {
    if (phase_ != Phase::idle || stopped()) return Preparation::not_idle;
    const auto& activation = prior.activation();
    const auto& post = prior.post_result();
    if (prior.phase() != warm_client::Phase::finished || prior.stopped() ||
        !activation || activation->status || !activation_shape(*activation) ||
        !post || post->status || !post_shape(*post) ||
        post->page_epoch != activation->generation.to_epoch)
        return Preparation::predecessor_incomplete;
    const auto& ingests = prior.acquired();
    const auto& completed = prior.jobs();
    for (std::size_t i = 0; i < slot_count; ++i) {
        const auto ticket = i ? base : warm_first;
        if (!ingests[i] || !completed[i] || !ingest_shape(*ingests[i]) || ingests[i]->status ||
            !completion_shape(*completed[i]) || !completed[i]->original.success ||
            ingests[i]->identity.ticket != ticket || !ingests[i]->identity.epoch ||
            !matches(ingests[i]->identity, completed[i]->original.identity))
            return Preparation::predecessor_incomplete;
    }
    const auto g = activation->generation;
    if (!old_page.active || !old_page.read_window_open || !g.from_epoch ||
        g.to_epoch <= g.from_epoch || old_page.epoch != g.to_epoch || third_page <= old_page.epoch)
        return Preparation::wrong_generation;
    if (!frontier(old_frontier, base, base, base, 0) || old_frontier.dispatch_owed ||
        !ledger_identity(old_ledger, old_page.epoch, warm_base, warm_first, base) ||
        !old_ledger.drained || !old_ledger.sealed || old_ledger.fault ||
        old_ledger.sealed_epoch != old_page.epoch || old_ledger.sealed_end != base ||
        old_ledger.host_paid != both || old_ledger.retire_seen != both || !checked_pair(old_ledger))
        return Preparation::wrong_frontier;
    for (std::size_t i = 0; i < slot_count; ++i) {
        const auto id = jobs[i];
        if (id.ticket != (i ? last : first) || !id.epoch || id.epoch == g.from_epoch ||
            id.epoch == old_page.epoch || id.epoch == third_page ||
            id.epoch == ingests[0]->identity.epoch || id.epoch == ingests[1]->identity.epoch ||
            (i && id.epoch == jobs[0].epoch))
            return Preparation::invalid_jobs;
    }
    from_epoch_ = old_page.epoch;
    epoch_ = third_page;
    identities_ = jobs;
    phase_ = Phase::activation;
    return Preparation::prepared;
}

Event Session::accept_activation(const ActivateReceipt& paid) noexcept {
    if (phase_ != Phase::activation || paid.generation.from_epoch != from_epoch_ ||
        paid.generation.to_epoch != epoch_ || !activation_shape(paid))
        return foreign();
    activation_ = paid;
    if (paid.status) return stop(StopReason::reload_denied);
    phase_ = Phase::page;
    return progress();
}

bool Session::live_identity(const LiveEpisode& episode) const noexcept {
    return episode.page.active && episode.page.read_window_open && episode.repeat_released &&
        episode.writer_route && episode.page.epoch == epoch_ &&
        ledger_identity(episode.ledger, epoch_, base, first, last);
}

Event Session::observe_page(const LiveEpisode& episode) noexcept {
    if (phase_ != Phase::page) return foreign();
    if (episode.ledger.fault) return stop(StopReason::transport_loss);
    if (!episode.page.active || !episode.page.read_window_open || !episode.repeat_released ||
        !episode.writer_route || !episode.ledger.booked)
        return waiting();
    if (!live_identity(episode) || !episode.ledger.sealed ||
        episode.ledger.sealed_epoch != from_epoch_ || episode.ledger.sealed_end != base)
        return foreign();
    phase_ = Phase::intake;
    return progress();
}

Event Session::accept_ingest_capture(const Ingest& accepted) noexcept {
    if (phase_ != Phase::intake || acquired_count_ >= slot_count ||
        accepted.page_epoch != epoch_ || !matches(accepted.job, identities_[acquired_count_]))
        return foreign();
    // External intake can genuinely pay an already exposed command after
    // this observer stopped. Record the exact debt but never rearm POST.
    phase_ = Phase::intake_receipt;
    return progress();
}

Event Session::accept_ingest(const IngestReceipt& paid, Frontier f) noexcept {
    if (phase_ != Phase::intake_receipt || acquired_count_ >= slot_count ||
        !matches(paid.identity, identities_[acquired_count_]) || !ingest_shape(paid))
        return foreign();
    const auto slot = acquired_count_++;
    acquired_[slot] = paid;
    if (paid.status) return stop(StopReason::ingest_denied);
    if (!frontier(f, paid.identity.ticket, base, base, slot ? both : slot_a) || f.dispatch_owed)
        return stop(StopReason::protocol);
    phase_ = acquired_count_ == slot_count ? Phase::prepared : Phase::intake;
    return progress();
}

std::optional<Post> Session::pending_post() const noexcept {
    if (offered_) return offered_;
    if (phase_ != Phase::prepared || stopped()) return std::nullopt;
    return Post{epoch_};
}

std::optional<Post> Session::present_post(bool independent_ready, const LiveEpisode& episode,
                                          Frontier f) noexcept {
    if (offered_) return offered_;
    if (!independent_ready || !pending_post()) return std::nullopt;
    if (!live_identity(episode) || episode.ledger.fault || !checked_pair(episode.ledger) ||
        episode.ledger.host_paid || episode.ledger.retire_seen ||
        !frontier(f, last, base, base, both) || f.dispatch_owed) {
        (void)foreign();
        return std::nullopt;
    }
    offered_ = Post{epoch_};
    return offered_;
}

Event Session::accept_post_capture(const Post& accepted) noexcept {
    if (phase_ != Phase::prepared || !offered_ || accepted.page_epoch != offered_->page_epoch)
        return foreign();
    offered_.reset();
    phase_ = Phase::post_captured;
    return progress();
}

Event Session::accept_post(const PostReceipt& paid, Frontier f) noexcept {
    if (phase_ != Phase::post_captured || paid.page_epoch != epoch_ || !post_shape(paid))
        return foreign();
    post_ = paid;
    if (paid.status) return stop(StopReason::post_denied);
    // The first job may have dispatched before the HI B/typed POST pay.
    if (!frontier(f, last, last, base, both)) return stop(StopReason::protocol);
    phase_ = Phase::host_enable;
    return progress();
}

Event Session::observe_host_allow(bool allow, const LiveEpisode& episode, Frontier f) noexcept {
    if (!allow) return waiting();
    if (phase_ != Phase::host_enable || !live_identity(episode) || episode.ledger.fault ||
        episode.ledger.host_paid || episode.ledger.retire_seen || !frontier(f, last, last, base, both))
        return foreign();
    phase_ = Phase::jobs;
    return progress();
}

Event Session::accept_job(const DetailedCompletion& paid, Frontier f) noexcept {
    if (phase_ != Phase::jobs || completion_count_ >= slot_count) return foreign();
    const auto slot = completion_count_;
    if (!matches(paid.original.identity, identities_[slot]) || !completion_shape(paid) ||
        !frontier(f, last, last, slot ? first : base, slot ? slot_b : both) || !f.dispatch_owed)
        return foreign();
    completions_[completion_count_++] = paid;
    if (paid.original.first_response || paid.original.second_response)
        return stop(StopReason::host_transport);
    phase_ = Phase::retirement;
    return progress();
}

Event Session::observe_retirement(Frontier f, const LedgerWitness& ledger) noexcept {
    if (phase_ != Phase::retirement) return foreign();
    const bool final = completion_count_ == slot_count;
    const auto mask = final ? both : slot_a;
    if (!ledger_identity(ledger, epoch_, base, first, last) ||
        ledger.host_paid != mask || ledger.retire_seen != mask ||
        !frontier(f, last, last, final ? last : first, final ? 0 : slot_b) || f.dispatch_owed) {
        // This callback is tied to the edge that just paid the host. A later
        // coincidentally equal tail cannot repair the missing observation.
        return stop(StopReason::protocol);
    }
    retirements_[completion_count_ - 1] = f;
    phase_ = final ? Phase::finished : Phase::jobs;
    return progress();
}

bool Session::successful_pair() const noexcept {
    return phase_ == Phase::finished && !stopped() && completions_[0]->original.success &&
        completions_[1]->original.success;
}

void Session::transport_lost() noexcept {
    if (!stopped() && phase_ != Phase::finished) stop_ = StopReason::transport_loss;
}

Event Session::foreign() noexcept {
    if (!stopped() && phase_ != Phase::finished) stop_ = StopReason::protocol;
    return Event::foreign;
}
Event Session::stop(StopReason reason) noexcept {
    if (!stopped()) stop_ = reason;
    phase_ = Phase::parked;
    return Event::stopped;
}
Event Session::progress() const noexcept { return stopped() ? Event::stopped : Event::progressed; }
Event Session::waiting() const noexcept { return stopped() ? Event::stopped : Event::waiting; }

} // namespace vortex::dxa::third_post_client
