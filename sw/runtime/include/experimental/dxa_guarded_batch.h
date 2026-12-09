// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "dxa_le128.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <variant>

namespace vortex::dxa::guarded_batch {

// One P165 reset-delimited session, on an externally configured, exclusive
// QID0. This library neither owns a device nor grants memory access.
inline constexpr std::size_t slot_count = 2;
inline constexpr std::size_t seed_width = 64;
inline constexpr std::size_t seed_count = 4;
using SeedBytes = std::array<std::uint8_t, seed_width>;

struct Identity {
    std::uint64_t ticket;
    std::uint32_t epoch;
    std::uint8_t tag;
};
struct Job {
    std::uint32_t epoch;
    std::uint8_t tag;
    le128::Descriptor descriptor;
};
struct Boot { std::uint32_t epoch; };
struct Seed { std::uint32_t epoch; std::uint8_t index; SeedBytes data; };
struct Ingest { Identity identity; };
struct Doorbell { std::uint32_t address, data; std::uint8_t strobe; };
using Offer = std::variant<Boot, Seed, Ingest, Doorbell>;

struct BootReceipt {
    std::uint32_t epoch;
    std::uint8_t status, paid_mask;
    bool writer_configured, reader_configured;
};
struct IngestReceipt {
    Identity identity;
    std::uint8_t status, beats;
    bool stage_paid;
};
struct DoorbellReceipt { std::uint32_t address; std::uint8_t response; };
// This is the typed completion header, not the full per-CTA service result.
struct Completion {
    Identity identity;
    bool success;
    std::uint8_t first_response, second_response;
};

enum class Phase : std::uint8_t {
    idle, boot, seed, boot_receipt, activation, ingest, ingest_receipt,
    // finished means both matching summaries were accepted with OKAY BRESPs,
    // not that work succeeded, a slot was freed, or hardware can be reused.
    low, low_receipt, high, high_receipt, completion, finished, parked,
};
enum class Preparation : std::uint8_t { ready, not_idle, invalid_epoch, invalid_record };
struct PrepareResult {
    Preparation status;
    // Slot/record status are diagnostic only when status is invalid_record.
    std::uint8_t slot;
    le128::WireStatus record_status;
};
enum class Event : std::uint8_t { advanced, halted, unexpected };
enum class Reason : std::uint8_t {
    none, boot_denied, ingest_denied, doorbell_denied, completion_transport,
    protocol, transport_lost,
};

class Session {
public:
    Session() noexcept = default;
    Session(const Session&) = delete;
    Session& operator=(const Session&) = delete;
    Session(Session&&) = delete;
    Session& operator=(Session&&) = delete;

    // Encode/copy both descriptors atomically before issuing any effect.
    [[nodiscard]] PrepareResult prepare(std::uint32_t boot_epoch,
                                        const std::array<Job, slot_count>& jobs) noexcept;
    [[nodiscard]] Phase phase() const noexcept { return phase_; }
    [[nodiscard]] Reason reason() const noexcept { return reason_; }
    [[nodiscard]] std::optional<Offer> pending() const noexcept;
    [[nodiscard]] const std::optional<BootReceipt>& boot_result() const noexcept { return boot_result_; }
    [[nodiscard]] const std::array<std::optional<IngestReceipt>, slot_count>& staged() const noexcept { return staged_; }
    [[nodiscard]] const std::array<std::optional<Completion>, slot_count>& completed() const noexcept { return completed_; }

    // A producer callback is for the actual accepted offer, never an
    // attempted send. For Doorbell it follows both matching AW and W; the
    // actual B is then a separate required receipt. P165 seed READY is
    // independent of VALID: bind an unstarted seed to a ready edge only,
    // so a predecessor failure cannot leave younger VALID stranded.
    [[nodiscard]] Event accept_offer(const Offer& accepted) noexcept;

    // Supply only actual accepted typed receipts from this exclusive
    // transport, never a held VALID or an interpolation from a raw B.
    [[nodiscard]] Event accept_boot(const BootReceipt& received) noexcept;
    [[nodiscard]] Event observe_activation() noexcept;
    [[nodiscard]] Event accept_ingest(const IngestReceipt& received) noexcept;
    [[nodiscard]] Event accept_doorbell(const DoorbellReceipt& received) noexcept;
    [[nodiscard]] Event accept_completion(const Completion& received) noexcept;

    // A timeout/park/link loss is not a completion. Do not reuse, clear,
    // replay or construct a replacement session until coordinated reset.
    void observe_transport_loss() noexcept;

private:
    [[nodiscard]] Event stop(Reason why, Event outcome) noexcept;
    [[nodiscard]] Event unexpected() noexcept;

    Phase phase_ = Phase::idle;
    Reason reason_ = Reason::none;
    std::uint32_t boot_epoch_ = 0;
    std::uint8_t seeds_sent_ = 0;
    std::uint8_t ingested_ = 0;
    std::uint8_t reported_ = 0;
    std::array<Identity, slot_count> identities_{};
    std::array<SeedBytes, seed_count> seeds_{};
    std::optional<BootReceipt> boot_result_{};
    std::array<std::optional<IngestReceipt>, slot_count> staged_{};
    std::array<std::optional<Completion>, slot_count> completed_{};
};

} // namespace vortex::dxa::guarded_batch
