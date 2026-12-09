// SPDX-License-Identifier: Apache-2.0
#include "dxa_warm_client.h"

#include <algorithm>
#include <type_traits>

namespace vortex::dxa::warm_client {
namespace {

constexpr std::uint64_t old_tail = 128, next_tail = 256, stride = 64;
constexpr std::uint8_t all_writes = 15, all_posts = 3;
constexpr le128::WireStatus record_ok = le128::WireStatus::ok;
static_assert(guarded_batch::slot_count == 2);
static_assert(guarded_batch::seed_count == 4);
static_assert(le128::wire_size == 2 * guarded_batch::seed_width);

constexpr bool matches(Identity a, Identity b) noexcept {
    return a.ticket == b.ticket && a.epoch == b.epoch && a.tag == b.tag;
}
constexpr bool matches(Rotate a, Rotate b) noexcept {
    return a.from_epoch == b.from_epoch && a.to_epoch == b.to_epoch;
}
bool matches(const Seed& a, const Seed& b) noexcept {
    return a.page_epoch == b.page_epoch && a.index == b.index && a.bytes == b.bytes;
}
constexpr bool matches(Ingest a, Ingest b) noexcept {
    return a.page_epoch == b.page_epoch && matches(a.job, b.job);
}
constexpr bool matches(Post a, Post b) noexcept {
    return a.page_epoch == b.page_epoch;
}
bool matches(const Offer& a, const Offer& b) noexcept {
    return std::visit([&b](const auto& lhs) noexcept {
        using Type = std::decay_t<decltype(lhs)>;
        const auto* rhs = std::get_if<Type>(&b);
        return rhs && matches(lhs, *rhs);
    }, a);
}
constexpr bool quiescent(Frontier f, std::uint64_t tail) noexcept {
    return f.staged == tail && f.qualified == tail && f.retired == tail &&
           f.live_slots == 0 && !f.dispatch_owed;
}
constexpr bool prefix(std::uint8_t mask) noexcept {
    return mask <= all_writes && (mask & (static_cast<unsigned>(mask) + 1u)) == 0;
}
constexpr bool activation_shape(const ActivateReceipt& r, unsigned sent) noexcept {
    if (!prefix(r.seed_paid_mask) ||
        r.seed_paid_mask >= (1u << sent) ||
        (sent && r.seed_paid_mask < (1u << (sent - 1u)) - 1u) ||
        (!r.revoke_paid && (sent || r.seed_paid_mask || r.reader_install_paid)) ||
        (r.reader_install_paid && r.seed_paid_mask != all_writes))
        return false;
    switch (r.status) {
    case 0: return sent == guarded_batch::seed_count && r.revoke_paid &&
                   r.reader_install_paid && r.seed_paid_mask == all_writes;
    case 1: case 3: case 4: return sent > 0 && !r.reader_install_paid &&
                                 r.seed_paid_mask == (1u << (sent - 1u)) - 1u;
    case 5: return r.seed_paid_mask == all_writes && !r.reader_install_paid;
    case 6: case 7: return true;
    default: return false;
    }
}
constexpr bool ingest_shape(const guarded_batch::IngestReceipt& r) noexcept {
    if (r.stage_paid != (r.status == 0)) return false;
    switch (r.status) {
    case 0: case 3: case 4: return r.beats == 2;
    case 1: case 6: return r.beats == 0;
    case 2: case 5: return r.beats <= 1;
    default: return false;
    }
}
constexpr bool post_shape(const PostReceipt& p) noexcept {
    if (p.b_paid_mask > all_posts || p.b_paid_mask == 2 ||
        p.low_response > 3 || p.high_response > 3 ||
        (!(p.b_paid_mask & 1) && p.low_response) ||
        (!(p.b_paid_mask & 2) && p.high_response) ||
        ((p.b_paid_mask & 2) && p.low_response))
        return false;
    switch (p.status) {
    case 0: return p.b_paid_mask == all_posts && p.low_response == 0 && p.high_response == 0;
    case 1: return p.b_paid_mask == 1 && p.low_response != 0;
    case 2: return p.b_paid_mask == all_posts && p.high_response != 0;
    case 3: case 4: return true;
    default: return false;
    }
}
bool completion_shape(const DetailedCompletion& c) noexcept {
    const auto& r = c.service;
    if (c.original.first_response > 3 || c.original.second_response > 3 ||
        (c.original.success && (c.original.first_response || c.original.second_response)) ||
        r.publish_status > 7 || r.fetch_status > 7 || r.fetch_meta_beats > 3 ||
        r.aggregate_cta_mask > 7 || r.aggregate_notified_mask > 7 || r.aggregate_outcome > 3 ||
        r.aggregate_status > 15 || r.aggregate_codec_status > 7)
        return false;
    return std::all_of(r.committed_bytes.begin(), r.committed_bytes.end(),
                       [](std::uint16_t n) { return n <= 0x3fffu; });
}

} // namespace

Preparation Session::prepare(const transport_client::Client& cold, ActivePage page,
                             Frontier frontier, std::uint32_t next_page,
                             const std::array<Job, guarded_batch::slot_count>& jobs) noexcept {
    if (phase_ != Phase::idle || stopped()) return {Setup::not_idle, 0, record_ok};
    const auto& prior = cold.session();
    const auto& boot = prior.boot_result();
    if (cold.stopped() || cold.protocol_fault() || prior.phase() != guarded_batch::Phase::finished || !boot)
        return {Setup::cold_incomplete, 0, record_ok};
    ColdEvidence evidence{};
    evidence.boot = *boot;
    for (std::size_t i = 0; i < cold.completed().size(); ++i) {
        const auto& service = cold.completed()[i];
        const auto& host = prior.completed()[i];
        const auto& ingest = prior.staged()[i];
        if (!host || !service || !ingest || !matches(host->identity, service->original.identity) ||
            host->success != service->original.success ||
            host->first_response != service->original.first_response ||
            host->second_response != service->original.second_response)
            return {Setup::cold_incomplete, static_cast<std::uint8_t>(i), record_ok};
        evidence.ingest[i] = *ingest;
        evidence.completed[i] = *service;
    }
    return prepare(evidence, page, frontier, next_page, jobs);
}

Preparation Session::prepare(const ColdEvidence& cold, ActivePage page, Frontier frontier,
                             std::uint32_t next_page,
                             const std::array<Job, guarded_batch::slot_count>& jobs) noexcept {
    if (phase_ != Phase::idle || stopped()) return {Setup::not_idle, 0, record_ok};
    const auto& boot = cold.boot;
    if (boot.status || boot.paid_mask != all_writes || !boot.writer_configured || !boot.reader_configured)
        return {Setup::cold_incomplete, 0, record_ok};
    for (std::size_t i = 0; i < cold.completed.size(); ++i) {
        const auto& service = cold.completed[i];
        const auto& host = service.original;
        const auto& ingest = cold.ingest[i];
        if (!ingest_shape(ingest) || ingest.status || !completion_shape(service) ||
            !matches(host.identity, ingest.identity) || !host.success ||
            host.first_response || host.second_response || !host.identity.epoch ||
            host.identity.ticket != stride * (i + 1) || service.service.lease_protocol_fault)
            return {Setup::cold_incomplete, static_cast<std::uint8_t>(i), record_ok};
    }
    if (!quiescent(frontier, old_tail)) return {Setup::wrong_frontier, 0, record_ok};
    if (!page.active || !page.read_window_open || !page.epoch ||
        page.epoch != boot.epoch || next_page <= page.epoch)
        return {Setup::wrong_generation, 0, record_ok};

    std::array<Identity, guarded_batch::slot_count> staged_ids{};
    std::array<SeedBytes, guarded_batch::seed_count> staged_bytes{};
    for (std::size_t i = 0; i < jobs.size(); ++i) {
        const auto& job = jobs[i];
        if (!job.epoch || job.epoch == page.epoch || job.epoch == next_page ||
            (i != 0 && job.epoch == staged_ids[0].epoch) ||
            job.epoch == cold.completed[0].original.identity.epoch ||
            job.epoch == cold.completed[1].original.identity.epoch)
            return {Setup::wrong_generation, static_cast<std::uint8_t>(i), record_ok};
        le128::WireRecord wire{};
        const auto status = le128::encode(job.descriptor, wire);
        if (status != record_ok) return {Setup::invalid_record, static_cast<std::uint8_t>(i), status};
        const auto width = guarded_batch::seed_width;
        std::copy_n(wire.data(), width, staged_bytes[2 * i].begin());
        std::copy_n(wire.data() + width, width, staged_bytes[2 * i + 1].begin());
        staged_ids[i] = {old_tail + stride * (i + 1), job.epoch, job.tag};
    }
    ids_ = staged_ids;
    seeds_ = staged_bytes;
    generation_ = {page.epoch, next_page};
    phase_ = Phase::rotate;
    return {Setup::prepared, 0, record_ok};
}

std::optional<Offer> Session::present(bool seed_ready) noexcept {
    if (offered_) return offered_;
    if (stopped()) return std::nullopt;
    switch (phase_) {
    case Phase::rotate: offered_ = generation_; break;
    case Phase::seed:
        if (seed_ready && sent_ < seeds_.size()) offered_ = Seed{generation_.to_epoch, sent_, seeds_[sent_]};
        break;
    case Phase::ingest:
        if (acquired_count_ < ids_.size()) offered_ = Ingest{generation_.to_epoch, ids_[acquired_count_]};
        break;
    case Phase::post: offered_ = Post{generation_.to_epoch}; break;
    default: break;
    }
    return offered_;
}

Event Session::accept(const Offer& offer) noexcept {
    if (!offered_ || !matches(*offered_, offer)) return bad();
    switch (phase_) {
    case Phase::rotate: phase_ = Phase::seed; break;
    case Phase::seed: if (++sent_ == seeds_.size()) phase_ = Phase::activate; break;
    case Phase::ingest: phase_ = Phase::ingest_receipt; break;
    case Phase::post: phase_ = Phase::post_receipt; break;
    default: return bad();
    }
    offered_.reset();
    return progress();
}

Event Session::accept_activation(const ActivateReceipt& receipt) noexcept {
    // A fault can withdraw the independently sampled READY after a seed
    // was exposed but before it took. Preserve the booked rotate's actual
    // failed terminal and the unaccepted seed snapshot as distinct facts.
    const bool closed_unaccepted_seed = offered_ && std::holds_alternative<Seed>(*offered_) &&
        (receipt.status == 6 || receipt.status == 7) && receipt.revoke_paid &&
        receipt.seed_paid_mask == (1u << sent_) - 1u && !receipt.reader_install_paid;
    if ((phase_ != Phase::seed && phase_ != Phase::activate) ||
        (offered_ && !closed_unaccepted_seed) || !matches(generation_, receipt.generation) ||
        !activation_shape(receipt, sent_))
        return bad();
    activation_ = receipt;
    if (receipt.status) return stop(StopReason::reload_denied);
    phase_ = Phase::observe_page;
    return progress();
}

Event Session::observe_page(ActivePage page) noexcept {
    if (phase_ != Phase::observe_page || !page.active || !page.read_window_open ||
        page.epoch != generation_.to_epoch)
        return bad();
    phase_ = Phase::ingest;
    return progress();
}

Event Session::accept_ingest(const guarded_batch::IngestReceipt& receipt) noexcept {
    if (phase_ != Phase::ingest_receipt || acquired_count_ >= ids_.size() ||
        !matches(ids_[acquired_count_], receipt.identity) || !ingest_shape(receipt))
        return bad();
    acquired_[acquired_count_++] = receipt;
    if (receipt.status) return stop(StopReason::ingest_denied);
    phase_ = acquired_count_ == ids_.size() ? Phase::post : Phase::ingest;
    return progress();
}

Event Session::accept_post(const PostReceipt& receipt, Frontier frontier) noexcept {
    if (phase_ != Phase::post_receipt || receipt.page_epoch != generation_.to_epoch ||
        !post_shape(receipt) ||
        (!receipt.status && (frontier.qualified != next_tail || frontier.staged != next_tail ||
                             frontier.retired != old_tail || frontier.live_slots != 3)))
        return bad();
    post_ = receipt;
    if (receipt.status) return stop(StopReason::post_denied);
    phase_ = Phase::observe_post_enable;
    return progress();
}

Event Session::observe_host_allow(bool allow, Frontier frontier) noexcept {
    if (phase_ != Phase::observe_post_enable || !allow ||
        frontier.qualified != next_tail || frontier.staged != next_tail ||
        frontier.retired != old_tail || frontier.live_slots != 3)
        return bad();
    phase_ = Phase::jobs;
    return progress();
}

Event Session::accept_job(const DetailedCompletion& receipt) noexcept {
    if (phase_ != Phase::jobs || reported_ >= ids_.size() ||
        !matches(receipt.original.identity, ids_[reported_]) || !completion_shape(receipt))
        return bad();
    job_results_[reported_++] = receipt;
    if (receipt.original.first_response || receipt.original.second_response)
        return stop(StopReason::host_transport);
    phase_ = Phase::retirement;
    return progress();
}

Event Session::observe_retirement(Frontier frontier) noexcept {
    if (phase_ != Phase::retirement ||
        (reported_ == 1 && (frontier.retired != old_tail + stride ||
                            frontier.staged != next_tail || frontier.qualified != next_tail ||
                            frontier.live_slots != 2 || frontier.dispatch_owed)) ||
        (reported_ == 2 && !quiescent(frontier, next_tail)))
        return bad();
    phase_ = reported_ == 2 ? Phase::finished : Phase::jobs;
    return progress();
}

void Session::transport_lost() noexcept {
    if (!stopped() && phase_ != Phase::finished) stop_reason_ = StopReason::transport_loss;
}

Event Session::bad() noexcept {
    if (!stopped() && phase_ != Phase::finished) stop_reason_ = StopReason::protocol;
    return Event::foreign;
}
Event Session::stop(StopReason reason) noexcept {
    if (!stopped()) stop_reason_ = reason;
    phase_ = Phase::parked;
    return Event::stopped;
}
Event Session::progress() const noexcept { return stopped() ? Event::stopped : Event::progressed; }

} // namespace vortex::dxa::warm_client
