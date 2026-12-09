// SPDX-License-Identifier: Apache-2.0
#include "dxa_transport_client.h"

#include <type_traits>

namespace vortex::dxa::transport_client {
namespace {

constexpr std::uint16_t max_token = 1 + 1 + guarded_batch::seed_count + guarded_batch::slot_count + 2;

bool same_command(const Command& a, const Command& b) noexcept {
    return a.kind == b.kind && a.token == b.token && a.ticket == b.ticket
        && a.epoch == b.epoch && a.tag == b.tag && a.seed_index == b.seed_index
        && a.seed == b.seed;
}

Command project(const guarded_batch::Offer& offer, std::uint16_t token) noexcept {
    return std::visit([token](const auto& lower) noexcept {
        using T = std::decay_t<decltype(lower)>;
        Command command{};
        command.token = token;
        if constexpr (std::is_same_v<T, guarded_batch::Boot>) {
            command.kind = CommandKind::boot;
            command.epoch = lower.epoch;
        } else if constexpr (std::is_same_v<T, guarded_batch::Seed>) {
            command.kind = CommandKind::seed;
            command.epoch = lower.epoch;
            command.seed_index = lower.index;
            command.seed = lower.data;
        } else if constexpr (std::is_same_v<T, guarded_batch::Ingest>) {
            command.kind = CommandKind::ingest;
            command.ticket = lower.identity.ticket;
            command.epoch = lower.identity.epoch;
            command.tag = lower.identity.tag;
        } else {
            static_assert(std::is_same_v<T, guarded_batch::Doorbell>);
            command.kind = lower.address == 0x120 ? CommandKind::post_low : CommandKind::post_high;
        }
        return command;
    }, offer);
}

bool real_init_shape(const InitializationReceipt& r) noexcept {
    const unsigned mask = r.completed_mask;
    if (mask > 15u || (mask & (mask + 1u)) != 0u || r.bresp > 3)
        return false;
    if (r.bresp != 0)
        return mask != 15u;
    return mask == 15u || (mask != 0u && r.interrupted);
}

bool service_widths(const ServiceReport& r) noexcept {
    if (r.publish_status > 7 || r.fetch_status > 7 || r.fetch_meta_beats > 3
        || r.aggregate_cta_mask > 7 || r.aggregate_notified_mask > 7
        || r.aggregate_outcome > 3 || r.aggregate_status > 15 || r.aggregate_codec_status > 7)
        return false;
    for (const auto bytes : r.committed_bytes)
        if (bytes > 0x3fff)
            return false;
    return true;
}

} // namespace

PrepareResult Client::prepare(std::uint32_t boot_epoch,
                              const std::array<Job, guarded_batch::slot_count>& jobs) noexcept {
    if (prepared_ || stopped_)
        return {guarded_batch::Preparation::not_idle, 0, le128::WireStatus::ok};
    const auto result = session_.prepare(boot_epoch, jobs);
    prepared_ = result.status == guarded_batch::Preparation::ready;
    return result;
}

std::optional<Command> Client::pending_command() const noexcept {
    if (!prepared_ || stopped_ || escrow_ || next_token_ > max_token)
        return std::nullopt;
    if (!initialization_) {
        Command init{};
        init.kind = CommandKind::initialize;
        init.token = next_token_;
        return init;
    }
    const auto offer = session_.pending();
    return offer ? std::optional<Command>{project(*offer, next_token_)} : std::nullopt;
}

Event Client::bad(bool& channel) noexcept {
    channel = true;
    fault_ = true;
    stopped_ = true;
    return Event::unexpected;
}

Event Client::record(Event outcome, bool& channel) noexcept {
    if (outcome == Event::unexpected)
        return bad(channel);
    if (outcome == Event::halted)
        stopped_ = true;
    return outcome;
}

Event Client::accept_capture(const Command& accepted) noexcept {
    const auto expected = pending_command();
    if (!expected || !same_command(*expected, accepted))
        return bad(management_fault_);
    // Do not send this to the nested Session. No original lower bus
    // accepted the operation merely because this trusted link copied it.
    escrow_ = Escrow{*expected, initialization_ ? session_.pending() : std::nullopt};
    ++next_token_;
    return Event::advanced;
}

Event Client::accept_disposition(const ManagementReceipt& received) noexcept {
    if (management_fault_ || !escrow_ || received.token != escrow_->command.token
        || received.kind != escrow_->command.kind)
        return bad(management_fault_);
    if (received.status == Disposition::not_issued || received.status == Disposition::bad_command) {
        // The primary case is a little newer than the outstanding BOOT.
        // Do not manufacture a lower take or discard BOOT's own token.
        disposition_ = received;
        escrow_.reset();
        stopped_ = true;
        return Event::halted;
    }
    if (received.status != Disposition::lower_taken || !escrow_->semantic)
        return bad(management_fault_);
    switch (received.kind) {
        case CommandKind::boot: if (boot_token_) return bad(management_fault_); break;
        case CommandKind::ingest: if (ingest_token_) return bad(management_fault_); break;
        case CommandKind::post_low: case CommandKind::post_high:
            if (post_debt_) return bad(management_fault_);
            break;
        case CommandKind::seed: break;
        default: return bad(management_fault_);
    }
    const auto outcome = session_.accept_offer(*escrow_->semantic);
    if (outcome != Event::advanced)
        return record(outcome, management_fault_);

    switch (received.kind) {
        case CommandKind::boot: boot_token_ = received.token; break;
        case CommandKind::ingest: ingest_token_ = received.token; break;
        case CommandKind::post_low: case CommandKind::post_high:
            post_debt_ = PostDebt{received.token, received.kind == CommandKind::post_high};
            break;
        default: break;
    }
    disposition_ = received;
    escrow_.reset();
    return Event::advanced;
}

Event Client::accept_initialization(const InitializationReceipt& received) noexcept {
    if (management_fault_ || initialization_ || !escrow_ || escrow_->semantic
        || escrow_->command.kind != CommandKind::initialize || received.token != escrow_->command.token
        || !real_init_shape(received))
        return bad(management_fault_);
    initialization_ = received;
    escrow_.reset();
    if (received.bresp != 0 || received.interrupted) {
        stopped_ = true;
        return Event::halted;
    }
    return Event::advanced;
}

Event Client::accept_boot(const BootReceipt& received) noexcept {
    if (boot_fault_ || !boot_token_ || received.token != *boot_token_)
        return bad(boot_fault_);
    const auto outcome = session_.accept_boot(received.original);
    if (outcome != Event::unexpected)
        boot_token_.reset();
    return record(outcome, boot_fault_);
}

Event Client::observe_activation() noexcept {
    if (activation_fault_ || boot_fault_ || boot_token_
        || session_.phase() != guarded_batch::Phase::activation)
        return bad(activation_fault_);
    return record(session_.observe_activation(), activation_fault_);
}

Event Client::accept_ingest(const IngestReceipt& received) noexcept {
    if (ingest_fault_ || !ingest_token_ || received.token != *ingest_token_)
        return bad(ingest_fault_);
    const auto outcome = session_.accept_ingest(received.original);
    if (outcome != Event::unexpected)
        ingest_token_.reset();
    return record(outcome, ingest_fault_);
}

Event Client::accept_post(const PostReceipt& received) noexcept {
    if (post_fault_ || !post_debt_ || received.token != post_debt_->token
        || received.high_word != post_debt_->high_word)
        return bad(post_fault_);
    const auto outcome = session_.accept_doorbell({received.high_word ? 0x124u : 0x120u, received.bresp});
    if (outcome != Event::unexpected)
        post_debt_.reset();
    return record(outcome, post_fault_);
}

Event Client::accept_completion(const DetailedCompletion& received) noexcept {
    // Check the independent completion channel before calling Session:
    // an early HOST event must not make an older, already-owed HI B unpayable.
    if (completion_fault_ || session_.phase() != guarded_batch::Phase::completion
        || reported_ >= completed_.size() || !service_widths(received.service))
        return bad(completion_fault_);
    const auto outcome = session_.accept_completion(received.original);
    if (outcome != Event::unexpected)
        completed_[reported_++] = received;
    return record(outcome, completion_fault_);
}

} // namespace vortex::dxa::transport_client
