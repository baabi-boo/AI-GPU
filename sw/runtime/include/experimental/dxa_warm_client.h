// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "dxa_transport_client.h"

#include <array>
#include <cstdint>
#include <optional>
#include <variant>

namespace vortex::dxa::warm_client {

// Opt-in C++17 session for one modeled replacement. The transport must
// supply observations of true accepted edges in the same queue context.
using guarded_batch::Identity;
using guarded_batch::Job;
using guarded_batch::SeedBytes;
using transport_client::DetailedCompletion;

struct Frontier {
    std::uint64_t staged;
    std::uint64_t qualified;
    std::uint64_t retired;
    std::uint8_t live_slots;
    bool dispatch_owed;
};
struct ActivePage {
    std::uint32_t epoch;
    bool active;
    bool read_window_open;
};
// Alternative evidence adapter for the same already-exclusive cold queue.
// Each entry is captured on its original accepted typed receipt.
struct ColdEvidence {
    guarded_batch::BootReceipt boot;
    std::array<guarded_batch::IngestReceipt, guarded_batch::slot_count> ingest;
    std::array<DetailedCompletion, guarded_batch::slot_count> completed;
};
struct Rotate {
    std::uint32_t from_epoch;
    std::uint32_t to_epoch;
};
struct Seed {
    std::uint32_t page_epoch;
    std::uint8_t index;
    SeedBytes bytes;
};
struct Ingest {
    std::uint32_t page_epoch;
    Identity job;
};
struct Post {
    std::uint32_t page_epoch;
};
using Offer = std::variant<Rotate, Seed, Ingest, Post>;

struct ActivateReceipt {
    Rotate generation;
    std::uint8_t status;
    std::uint8_t seed_paid_mask;
    bool revoke_paid;
    bool reader_install_paid;
};
struct PostReceipt {
    std::uint32_t page_epoch;
    std::uint8_t status;
    std::uint8_t b_paid_mask;
    std::uint8_t low_response;
    std::uint8_t high_response;
};

enum class Phase : std::uint8_t {
    idle, rotate, seed, activate, observe_page, ingest, ingest_receipt,
    post, post_receipt, observe_post_enable, jobs, retirement, finished, parked
};
enum class Setup : std::uint8_t {
    prepared, not_idle, cold_incomplete, wrong_frontier, wrong_generation, invalid_record
};
struct Preparation {
    Setup status;
    std::uint8_t slot;
    le128::WireStatus record_status;
};
enum class Event : std::uint8_t { progressed, stopped, foreign };
enum class StopReason : std::uint8_t {
    none, reload_denied, ingest_denied, post_denied, host_transport, protocol, transport_loss
};

class Session {
public:
    Session() noexcept = default;
    Session(const Session&) = delete;
    Session& operator=(const Session&) = delete;
    Session(Session&&) = delete;
    Session& operator=(Session&&) = delete;

    // Read the old typed client and the corresponding accepted hardware
    // frontier together. 'finished' in the original client is insufficient.
    [[nodiscard]] Preparation prepare(const transport_client::Client& cold,
                                      ActivePage current, Frontier frontier,
                                      std::uint32_t next_page,
                                      const std::array<Job, guarded_batch::slot_count>& jobs) noexcept;
    [[nodiscard]] Preparation prepare(const ColdEvidence& cold,
                                      ActivePage current, Frontier frontier,
                                      std::uint32_t next_page,
                                      const std::array<Job, guarded_batch::slot_count>& jobs) noexcept;
    [[nodiscard]] Phase phase() const noexcept { return phase_; }
    [[nodiscard]] StopReason stop_reason() const noexcept { return stop_reason_; }
    [[nodiscard]] bool stopped() const noexcept { return stop_reason_ != StopReason::none; }

    // Publish an immutable new offer in the current phase. The seed sink
    // can deny further words following a media error, so do not publish a
    // first seed VALID unless its independent READY is already observable.
    [[nodiscard]] std::optional<Offer> present(bool seed_ready) noexcept;
    [[nodiscard]] const std::optional<Offer>& offered() const noexcept { return offered_; }
    [[nodiscard]] Event accept(const Offer& offer) noexcept;
    [[nodiscard]] Event accept_activation(const ActivateReceipt& receipt) noexcept;
    [[nodiscard]] Event observe_page(ActivePage page) noexcept;
    [[nodiscard]] Event accept_ingest(const guarded_batch::IngestReceipt& receipt) noexcept;
    [[nodiscard]] Event accept_post(const PostReceipt& receipt, Frontier frontier) noexcept;
    [[nodiscard]] Event observe_host_allow(bool allow, Frontier frontier) noexcept;
    [[nodiscard]] Event accept_job(const DetailedCompletion& receipt) noexcept;
    [[nodiscard]] Event observe_retirement(Frontier frontier) noexcept;
    void transport_lost() noexcept;

    [[nodiscard]] const std::optional<ActivateReceipt>& activation() const noexcept { return activation_; }
    [[nodiscard]] const std::array<std::optional<guarded_batch::IngestReceipt>, guarded_batch::slot_count>& acquired() const noexcept {
        return acquired_;
    }
    [[nodiscard]] const std::optional<PostReceipt>& post_result() const noexcept { return post_; }
    [[nodiscard]] const std::array<std::optional<DetailedCompletion>, guarded_batch::slot_count>& jobs() const noexcept {
        return job_results_;
    }

private:
    Event bad() noexcept;
    Event stop(StopReason reason) noexcept;
    [[nodiscard]] Event progress() const noexcept;
    Phase phase_ = Phase::idle;
    StopReason stop_reason_ = StopReason::none;
    Rotate generation_{};
    std::array<Identity, guarded_batch::slot_count> ids_{};
    std::array<SeedBytes, guarded_batch::seed_count> seeds_{};
    std::uint8_t sent_ = 0;
    std::uint8_t acquired_count_ = 0;
    std::uint8_t reported_ = 0;
    std::optional<Offer> offered_{};
    std::optional<ActivateReceipt> activation_{};
    std::array<std::optional<guarded_batch::IngestReceipt>, guarded_batch::slot_count> acquired_{};
    std::optional<PostReceipt> post_{};
    std::array<std::optional<DetailedCompletion>, guarded_batch::slot_count> job_results_{};
};

} // namespace vortex::dxa::warm_client
