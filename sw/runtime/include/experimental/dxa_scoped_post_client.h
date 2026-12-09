// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "dxa_warm_client.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>

namespace vortex::dxa::scoped_post_client {

using guarded_batch::Identity;
using guarded_batch::IngestReceipt;
using transport_client::DetailedCompletion;
using warm_client::ActivateReceipt;
using warm_client::ActivePage;
using warm_client::Frontier;
using warm_client::Ingest;

inline constexpr std::size_t slot_count = guarded_batch::slot_count;

struct Scope {
    std::uint32_t epoch = 0;
    std::uint64_t base = 0, first = 0, last = 0;
};

// The original allocator and drain ledger, sampled in the same trusted
// queue context. These fields record observations, not caller grants.
struct LedgerFacts {
    Scope scope{};
    bool booked = false, drained = false, sealed = false, fault = false;
    std::uint32_t sealed_epoch = 0;
    std::uint64_t sealed_end = 0;
    std::uint8_t ingress_seen = 0, stage_seen = 0, ingest_paid = 0,
                 host_paid = 0, retire_seen = 0;
    std::array<std::uint8_t, slot_count> metadata_paid{};
};

struct PriorDrain {
    Scope scope{};
    ActivePage page{};
    Frontier frontier{};
    LedgerFacts ledger{};
    bool current_live = false, routes_quiet = false;
};

struct LiveScope {
    Scope scope{};
    ActivePage page{};
    LedgerFacts ledger{};
    bool current_live = false, writer_route = false, previous_valid = false;
    std::uint32_t previous_epoch = 0;
    std::uint64_t previous_last = 0;
};

struct ScopedPost {
    std::uint32_t page_epoch = 0;
    std::uint64_t last = 0;
};
struct ScopedPostReceipt {
    std::uint32_t page_epoch = 0;
    std::uint64_t base = 0, last = 0;
    std::uint8_t status = 0, b_paid_mask = 0, low_response = 0, high_response = 0;
};
struct OriginalRetire {
    std::uint64_t ticket = 0;
    std::uint32_t job_epoch = 0;
};
struct RetirementObservation {
    std::optional<OriginalRetire> accepted;
    Frontier frontier;
    bool stock_nonreusable = false;
};

enum class Phase : std::uint8_t {
    idle, activation, live_scope, intake, intake_receipt, post_ready,
    post_receipt, host_grant, jobs, retirement, finished, closed
};
enum class Preparation : std::uint8_t {
    prepared, not_idle, wrong_prior, wrong_scope, invalid_jobs
};
enum class Event : std::uint8_t { waiting, progressed, stopped, foreign };
enum class StopReason : std::uint8_t {
    none, activation_denied, activation_not_committed, ingest_denied, post_denied,
    host_transport, protocol, transport_loss, stock_nonreusable
};

// One opt-in POST for a distinct live, already-exclusive two-slot scope.
// This actor drives neither rotation nor intake. The transport adapter must
// report only original accepted edges, not visible VALID or inferred events.
class Session {
public:
    Session() noexcept = default;
    Session(const Session&) = delete;
    Session& operator=(const Session&) = delete;
    Session(Session&&) = delete;
    Session& operator=(Session&&) = delete;

    [[nodiscard]] Preparation prepare(const PriorDrain& prior, std::uint32_t next_epoch,
                                      const std::array<Identity, slot_count>& jobs) noexcept;

    // actual_activate is the original activation edge paired with the paid
    // receipt. A held OK may pay without activating after a live veto.
    [[nodiscard]] Event accept_activation(const ActivateReceipt& paid, bool actual_activate) noexcept;
    [[nodiscard]] Event observe_live(const LiveScope& live, Frontier frontier) noexcept;
    [[nodiscard]] Event observe_ingest_take(const Ingest& accepted) noexcept;
    [[nodiscard]] Event accept_ingest_paid(const IngestReceipt& paid, Frontier frontier) noexcept;

    // Drive the preview's payload with VALID low and sample independent
    // READY before presenting. A previously exposed offer is immutable
    // through backpressure and transport loss until its actual capture.
    [[nodiscard]] std::optional<ScopedPost> pending_post() const noexcept;
    [[nodiscard]] std::optional<ScopedPost> present_post(bool independent_ready, const LiveScope& live,
                                                        Frontier frontier,
                                                        std::uint64_t actual_stock_tail) noexcept;
    [[nodiscard]] Event accept_post_capture(ScopedPost accepted) noexcept;
    [[nodiscard]] Event accept_post_paid(const ScopedPostReceipt& paid, Frontier frontier,
                                         std::uint64_t actual_stock_tail) noexcept;
    [[nodiscard]] Event observe_host_grant(bool actual_registered_allow, const LiveScope& live,
                                           Frontier frontier, std::uint64_t actual_stock_tail) noexcept;

    // After observing the registered grant, record the original paid report.
    // Pair it with the same stock edge's independently sampled retirement
    // and immediate postedge state. stock_nonreusable is the sampled original
    // retire offer's explicit negative reuse bit, not an inference from no
    // take or from a ledger fault.
    [[nodiscard]] Event accept_original_paid(const DetailedCompletion& paid, Frontier preedge) noexcept;
    [[nodiscard]] Event observe_retirement(std::optional<OriginalRetire> actual_preedge,
                                           Frontier immediately_after, const LedgerFacts& ledger,
                                           bool stock_nonreusable = false) noexcept;
    void transport_lost() noexcept;

    [[nodiscard]] Phase phase() const noexcept { return phase_; }
    [[nodiscard]] StopReason stop_reason() const noexcept { return stop_; }
    [[nodiscard]] bool stopped() const noexcept { return stop_ != StopReason::none; }
    [[nodiscard]] Scope scope() const noexcept { return scope_; }
    [[nodiscard]] const std::optional<ActivateReceipt>& activation() const noexcept { return activation_; }
    [[nodiscard]] bool actual_activation_observed() const noexcept { return activated_; }
    [[nodiscard]] const std::array<std::optional<IngestReceipt>, slot_count>& ingests() const noexcept {
        return ingests_;
    }
    [[nodiscard]] const std::optional<ScopedPostReceipt>& post_result() const noexcept { return post_; }
    // Historical observation, not authority to replay or start more work.
    [[nodiscard]] bool host_grant_observed() const noexcept { return granted_; }
    [[nodiscard]] const std::array<std::optional<DetailedCompletion>, slot_count>& completions() const noexcept {
        return completions_;
    }
    [[nodiscard]] const std::array<std::optional<RetirementObservation>, slot_count>& retirements() const noexcept {
        return retirements_;
    }
    // Neither finished nor a successful pair substitutes for the subsequent
    // physical drain and seal required by an independently activated scope.
    [[nodiscard]] bool successful_pair() const noexcept;

private:
    [[nodiscard]] Event stop(StopReason reason) noexcept;
    [[nodiscard]] Event close(StopReason reason) noexcept;
    [[nodiscard]] Event foreign() noexcept;
    [[nodiscard]] Event progress() const noexcept;
    [[nodiscard]] Event waiting() const noexcept;
    [[nodiscard]] bool live_identity(const LiveScope& live) const noexcept;

    Phase phase_ = Phase::idle;
    StopReason stop_ = StopReason::none;
    std::uint32_t from_epoch_ = 0;
    Scope scope_{};
    std::array<Identity, slot_count> jobs_{};
    std::size_t ingested_ = 0, paid_ = 0;
    bool activated_ = false, granted_ = false;
    std::optional<ActivateReceipt> activation_{};
    std::array<std::optional<IngestReceipt>, slot_count> ingests_{};
    std::optional<ScopedPost> offered_{};
    std::optional<ScopedPostReceipt> post_{};
    std::array<std::optional<DetailedCompletion>, slot_count> completions_{};
    std::array<std::optional<RetirementObservation>, slot_count> retirements_{};
};

} // namespace vortex::dxa::scoped_post_client
