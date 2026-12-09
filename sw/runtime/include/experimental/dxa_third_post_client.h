// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "dxa_warm_client.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>

namespace vortex::dxa::third_post_client {

using guarded_batch::Identity;
using guarded_batch::IngestReceipt;
using transport_client::DetailedCompletion;
using warm_client::ActivateReceipt;
using warm_client::ActivePage;
using warm_client::Frontier;
using warm_client::Ingest;
using warm_client::Post;
using warm_client::PostReceipt;

inline constexpr std::size_t slot_count = guarded_batch::slot_count;

// Trusted observations of the existing P189 ledger, not a hardware grant.
// metadata_paid holds the numbers of clean metadata READs for slots A/B.
struct LedgerWitness {
    bool booked = false;
    std::uint32_t epoch = 0;
    std::uint64_t base = 0, first = 0, last = 0;
    bool drained = false, sealed = false;
    std::uint32_t sealed_epoch = 0;
    std::uint64_t sealed_end = 0;
    std::uint8_t stage_seen = 0, ingest_paid = 0;
    std::array<std::uint8_t, slot_count> metadata_paid{};
    std::uint8_t host_paid = 0, retire_seen = 0;
    bool fault = false;
};

struct LiveEpisode {
    ActivePage page{};
    bool repeat_released = false, writer_route = false;
    LedgerWitness ledger{};
};

enum class Phase : std::uint8_t {
    idle, activation, page, intake, intake_receipt, prepared, post_captured,
    host_enable, jobs, retirement, finished, parked
};

enum class Preparation : std::uint8_t {
    prepared, not_idle, predecessor_incomplete, wrong_frontier, wrong_generation, invalid_jobs
};

enum class Event : std::uint8_t { waiting, progressed, stopped, foreign };

enum class StopReason : std::uint8_t {
    none, reload_denied, ingest_denied, post_denied, host_transport, protocol, transport_loss
};

// One optional third-page POST over an already-exclusive QID0. Only POST
// is driven by the class. Rotation, seeding and intake remain owned by the
// original transport. Never call an acceptance method for a held VALID.
class Session {
public:
    Session() noexcept = default;
    Session(const Session&) = delete;
    Session& operator=(const Session&) = delete;
    Session(Session&&) = delete;
    Session& operator=(Session&&) = delete;

    [[nodiscard]] Preparation prepare(const warm_client::Session& prior, ActivePage old_page,
                                      Frontier old_frontier, const LedgerWitness& old_ledger,
                                      std::uint32_t third_page,
                                      const std::array<Identity, slot_count>& jobs) noexcept;

    // Paid original repeat report, then a separately observed installed
    // current page. The next callbacks observe externally checked intake.
    [[nodiscard]] Event accept_activation(const ActivateReceipt& paid) noexcept;
    [[nodiscard]] Event observe_page(const LiveEpisode& episode) noexcept;
    [[nodiscard]] Event accept_ingest_capture(const Ingest& accepted) noexcept;
    [[nodiscard]] Event accept_ingest(const IngestReceipt& paid, Frontier frontier) noexcept;

    // Preview the payload with VALID low before sampling independent READY.
    // Once exposed, the same offer remains present even on a later stop.
    [[nodiscard]] std::optional<Post> pending_post() const noexcept;
    [[nodiscard]] std::optional<Post> present_post(bool independent_ready, const LiveEpisode& episode,
                                                   Frontier frontier) noexcept;
    [[nodiscard]] Event accept_post_capture(const Post& accepted) noexcept;
    [[nodiscard]] Event accept_post(const PostReceipt& paid, Frontier frontier) noexcept;
    [[nodiscard]] Event observe_host_allow(bool allow, const LiveEpisode& episode,
                                           Frontier frontier) noexcept;
    // Observe the original host pay against the pre-edge frontier. Then
    // sample the actual queue retirement immediately after that same edge;
    // a CTA retire, a historical seal, or a later tail alone is insufficient.
    [[nodiscard]] Event accept_job(const DetailedCompletion& paid, Frontier preedge) noexcept;
    [[nodiscard]] Event observe_retirement(Frontier postedge, const LedgerWitness& ledger) noexcept;
    void transport_lost() noexcept;

    [[nodiscard]] Phase phase() const noexcept { return phase_; }
    [[nodiscard]] StopReason stop_reason() const noexcept { return stop_; }
    [[nodiscard]] bool stopped() const noexcept { return stop_ != StopReason::none; }
    // A completed transport may include a genuine non-successful service.
    // This query is neither a reusable page grant nor a new sealed witness.
    [[nodiscard]] bool successful_pair() const noexcept;
    [[nodiscard]] const std::optional<ActivateReceipt>& activation() const noexcept { return activation_; }
    [[nodiscard]] const std::array<std::optional<IngestReceipt>, slot_count>& acquired() const noexcept {
        return acquired_;
    }
    [[nodiscard]] const std::optional<PostReceipt>& post_result() const noexcept { return post_; }
    [[nodiscard]] const std::array<std::optional<DetailedCompletion>, slot_count>& jobs() const noexcept {
        return completions_;
    }
    [[nodiscard]] const std::array<std::optional<Frontier>, slot_count>& retirements() const noexcept {
        return retirements_;
    }

private:
    [[nodiscard]] Event foreign() noexcept;
    [[nodiscard]] Event stop(StopReason reason) noexcept;
    [[nodiscard]] Event progress() const noexcept;
    [[nodiscard]] Event waiting() const noexcept;
    [[nodiscard]] bool live_identity(const LiveEpisode& episode) const noexcept;

    Phase phase_ = Phase::idle;
    StopReason stop_ = StopReason::none;
    std::uint32_t from_epoch_ = 0, epoch_ = 0;
    std::size_t acquired_count_ = 0, completion_count_ = 0;
    std::array<Identity, slot_count> identities_{};
    std::optional<Post> offered_{};
    std::optional<ActivateReceipt> activation_{};
    std::array<std::optional<IngestReceipt>, slot_count> acquired_{};
    std::optional<PostReceipt> post_{};
    std::array<std::optional<DetailedCompletion>, slot_count> completions_{};
    std::array<std::optional<Frontier>, slot_count> retirements_{};
};

} // namespace vortex::dxa::third_post_client
