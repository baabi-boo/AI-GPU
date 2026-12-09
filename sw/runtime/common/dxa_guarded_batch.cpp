// SPDX-License-Identifier: Apache-2.0
#include "dxa_guarded_batch.h"

#include <algorithm>
#include <type_traits>

namespace vortex::dxa::guarded_batch {
namespace {

constexpr std::uint64_t entry_stride = 64;
constexpr std::uint32_t low_address = 0x120;
constexpr std::uint32_t high_address = 0x124;
constexpr std::uint8_t full_strobe = 0xf;
constexpr std::uint8_t all_seeds = 0xf;
constexpr std::uint8_t okay = 0;
static_assert(le128::wire_size == 2 * seed_width);
static_assert(seed_count == slot_count * 2);

constexpr bool same(Identity a, Identity b) noexcept {
    return a.ticket == b.ticket && a.epoch == b.epoch && a.tag == b.tag;
}
constexpr bool same(Boot a, Boot b) noexcept {
    return a.epoch == b.epoch;
}
bool same(const Seed& a, const Seed& b) noexcept {
    return a.epoch == b.epoch && a.index == b.index && a.data == b.data;
}
constexpr bool same(Ingest a, Ingest b) noexcept {
    return same(a.identity, b.identity);
}
constexpr bool same(Doorbell a, Doorbell b) noexcept {
    return a.address == b.address && a.data == b.data && a.strobe == b.strobe;
}
bool same(const Offer& expected, const Offer& received) noexcept {
    return std::visit([&received](const auto& first) noexcept {
        using T = std::decay_t<decltype(first)>;
        const auto* second = std::get_if<T>(&received);
        return second && same(first, *second);
    }, expected);
}
constexpr bool valid_prefix(std::uint8_t mask, std::uint8_t offers) noexcept {
    return (mask & (static_cast<unsigned>(mask) + 1u)) == 0u
        && static_cast<unsigned>(mask) < (1u << offers);
}
constexpr bool boot_status_shape(const BootReceipt& r, std::uint8_t offered) noexcept {
    if (r.status > 7 || !valid_prefix(r.paid_mask, offered)
        || (offered > 0 && (!r.writer_configured || r.paid_mask < (1u << (offered - 1u)) - 1u))
        || (r.reader_configured && r.paid_mask != all_seeds))
        return false;
    switch (r.status) {
        case 0: // Installed writer, all four writes, installed reader.
            return offered == seed_count && r.paid_mask == all_seeds && r.reader_configured;
        case 1: case 3: case 4: // Bad seed or last accepted write did not pay.
            return offered > 0 && r.paid_mask == (1u << (offered - 1u)) - 1u
                && r.writer_configured && !r.reader_configured;
        case 2: // Writer configuration failed before any seed could transfer.
            return offered == 0 && !r.writer_configured && !r.reader_configured;
        case 5: // Reader configuration was attempted only after all writes.
            return r.paid_mask == all_seeds && !r.reader_configured;
        default: // Protocol/transport faults can arrive at several phases.
            return true;
    }
}
constexpr bool ingest_status_shape(const IngestReceipt& r) noexcept {
    if (r.stage_paid != (r.status == okay))
        return false;
    switch (r.status) {
        case 0: case 3: case 4: return r.beats == 2;
        case 1: case 6: return r.beats == 0;
        case 2: case 5: return r.beats <= 1;
        default: return false;
    }
}
constexpr bool axi_response(std::uint8_t v) noexcept { return v <= 3; }

} // namespace

PrepareResult Session::prepare(std::uint32_t boot_epoch,
                               const std::array<Job, slot_count>& jobs) noexcept {
    if (phase_ != Phase::idle)
        return {Preparation::not_idle, 0, le128::WireStatus::ok};
    if (boot_epoch == 0 || jobs[0].epoch == 0 || jobs[1].epoch == 0)
        return {Preparation::invalid_epoch, 0, le128::WireStatus::ok};

    std::array<SeedBytes, seed_count> next_seeds{};
    std::array<Identity, slot_count> next_ids{};
    for (std::size_t slot = 0; slot < slot_count; ++slot) {
        const auto& job = jobs[slot];
        le128::WireRecord record{};
        const auto status = le128::encode(job.descriptor, record);
        if (status != le128::WireStatus::ok)
            return {Preparation::invalid_record, static_cast<std::uint8_t>(slot), status};
        std::copy_n(record.data(), seed_width, next_seeds[slot * 2].begin());
        std::copy_n(record.data() + seed_width, seed_width, next_seeds[slot * 2 + 1].begin());
        next_ids[slot] = {entry_stride * (slot + 1), job.epoch, job.tag};
    }
    boot_epoch_ = boot_epoch;
    identities_ = next_ids;
    seeds_ = next_seeds;
    phase_ = Phase::boot;
    return {Preparation::ready, 0, le128::WireStatus::ok};
}

std::optional<Offer> Session::pending() const noexcept {
    switch (phase_) {
        case Phase::boot: return Boot{boot_epoch_};
        case Phase::seed: return Seed{boot_epoch_, seeds_sent_, seeds_[seeds_sent_]};
        case Phase::ingest: return Ingest{identities_[ingested_]};
        case Phase::low: return Doorbell{low_address, static_cast<std::uint32_t>(entry_stride * slot_count), full_strobe};
        case Phase::high: return Doorbell{high_address, 0, full_strobe};
        default: return std::nullopt;
    }
}

Event Session::stop(Reason why, Event outcome) noexcept {
    if (phase_ != Phase::finished && phase_ != Phase::parked) {
        reason_ = why;
        phase_ = Phase::parked;
    }
    return outcome;
}

Event Session::unexpected() noexcept {
    return stop(Reason::protocol, Event::unexpected);
}

Event Session::accept_offer(const Offer& accepted) noexcept {
    const auto offer = pending();
    if (!offer || !same(*offer, accepted))
        return unexpected();
    switch (phase_) {
        case Phase::boot: phase_ = Phase::seed; break;
        case Phase::seed:
            if (++seeds_sent_ == seed_count)
                phase_ = Phase::boot_receipt;
            break;
        case Phase::ingest: phase_ = Phase::ingest_receipt; break;
        case Phase::low: phase_ = Phase::low_receipt; break;
        case Phase::high: phase_ = Phase::high_receipt; break;
        default: return unexpected();
    }
    return Event::advanced;
}

Event Session::accept_boot(const BootReceipt& r) noexcept {
    // Writer/config failures may surface before the next seed is accepted.
    if ((phase_ != Phase::seed && phase_ != Phase::boot_receipt)
        || r.epoch != boot_epoch_ || !boot_status_shape(r, seeds_sent_)
        || (r.status == okay && phase_ != Phase::boot_receipt))
        return unexpected();
    boot_result_ = r;
    if (r.status != okay)
        return stop(Reason::boot_denied, Event::halted);
    phase_ = Phase::activation;
    return Event::advanced;
}

Event Session::observe_activation() noexcept {
    if (phase_ != Phase::activation)
        return unexpected();
    phase_ = Phase::ingest;
    return Event::advanced;
}

Event Session::accept_ingest(const IngestReceipt& r) noexcept {
    if (phase_ != Phase::ingest_receipt || !same(identities_[ingested_], r.identity)
        || !ingest_status_shape(r))
        return unexpected();

    staged_[ingested_] = r;
    if (r.status != okay)
        return stop(Reason::ingest_denied, Event::halted);
    phase_ = ++ingested_ == slot_count ? Phase::low : Phase::ingest;
    return Event::advanced;
}

Event Session::accept_doorbell(const DoorbellReceipt& r) noexcept {
    if ((phase_ != Phase::low_receipt && phase_ != Phase::high_receipt)
        || r.address != (phase_ == Phase::low_receipt ? low_address : high_address)
        || !axi_response(r.response))
        return unexpected();
    if (r.response != okay)
        return stop(Reason::doorbell_denied, Event::halted);
    phase_ = phase_ == Phase::low_receipt ? Phase::high : Phase::completion;
    return Event::advanced;
}

Event Session::accept_completion(const Completion& r) noexcept {
    if (phase_ != Phase::completion || !same(identities_[reported_], r.identity)
        || !axi_response(r.first_response) || !axi_response(r.second_response))
        return unexpected();

    const bool transport_ok = r.first_response == okay && r.second_response == okay;
    if (r.success && !transport_ok)
        return unexpected();
    completed_[reported_] = r;
    if (!transport_ok)
        return stop(Reason::completion_transport, Event::halted);
    if (++reported_ == slot_count)
        phase_ = Phase::finished;
    return Event::advanced;
}

void Session::observe_transport_loss() noexcept {
    (void)stop(Reason::transport_lost, Event::halted);
}

} // namespace vortex::dxa::guarded_batch
