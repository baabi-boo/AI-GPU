// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "dxa_guarded_batch.h"

#include <array>
#include <cstdint>
#include <optional>

namespace vortex::dxa::transport_client {

using guarded_batch::Event;
using guarded_batch::Job;
using guarded_batch::PrepareResult;

// Typed fields for an already trusted, reset-delimited P168 link.
enum class CommandKind : std::uint8_t { initialize, boot, seed, ingest, post_low, post_high };
enum class Disposition : std::uint8_t { lower_taken, not_issued, bad_command };
struct Command {
    CommandKind kind{};
    std::uint16_t token = 0;
    std::uint64_t ticket = 0;
    std::uint32_t epoch = 0;
    std::uint8_t tag = 0;
    std::uint8_t seed_index = 0;
    guarded_batch::SeedBytes seed{};
};
struct ManagementReceipt {
    Disposition status;
    CommandKind kind;
    std::uint16_t token;
};
struct InitializationReceipt {
    std::uint16_t token;
    std::uint8_t completed_mask;
    std::uint8_t bresp;
    bool interrupted;
};
struct BootReceipt {
    std::uint16_t token;
    guarded_batch::BootReceipt original;
};
struct IngestReceipt {
    std::uint16_t token;
    guarded_batch::IngestReceipt original;
};
struct PostReceipt {
    std::uint16_t token;
    bool high_word;
    std::uint8_t bresp;
};

// Named fields of the original stock service result. This is not a packed
// C++ ABI or an independent interpretation of what the device executed.
struct ServiceReport {
    std::uint8_t publish_status = 0;
    std::uint8_t publish_committed_bytes = 0;
    bool fetch_valid = false;
    std::uint8_t fetch_status = 0;
    std::uint8_t fetch_meta_beats = 0;
    bool fetch_corrected = false;
    bool child_valid = false;
    std::uint8_t aggregate_cta_mask = 0;
    std::uint8_t aggregate_notified_mask = 0;
    std::uint8_t aggregate_outcome = 0;
    std::uint8_t aggregate_status = 0;
    std::uint8_t aggregate_codec_status = 0;
    std::array<std::uint16_t, 3> committed_bytes{};
    bool lease_protocol_fault = false;
};
struct DetailedCompletion {
    guarded_batch::Completion original;
    ServiceReport service;
};

class Client {
public:
    Client() noexcept = default;
    Client(const Client&) = delete;
    Client& operator=(const Client&) = delete;

    [[nodiscard]] PrepareResult prepare(std::uint32_t boot_epoch,
                                        const std::array<Job, guarded_batch::slot_count>& jobs) noexcept;
    [[nodiscard]] std::optional<Command> pending_command() const noexcept;
    [[nodiscard]] bool stopped() const noexcept { return stopped_; }
    [[nodiscard]] bool protocol_fault() const noexcept { return fault_; }
    [[nodiscard]] const guarded_batch::Session& session() const noexcept { return session_; }
    [[nodiscard]] const std::optional<InitializationReceipt>& initialization() const noexcept { return initialization_; }
    [[nodiscard]] const std::optional<ManagementReceipt>& last_disposition() const noexcept { return disposition_; }
    [[nodiscard]] const std::array<std::optional<DetailedCompletion>, guarded_batch::slot_count>& completed() const noexcept {
        return completed_;
    }

    // Calls are notifications of actual paid boundary observations. A
    // captured command is escrow, not a notification of lower acceptance.
    [[nodiscard]] Event accept_capture(const Command& accepted) noexcept;
    [[nodiscard]] Event accept_disposition(const ManagementReceipt& received) noexcept;
    [[nodiscard]] Event accept_initialization(const InitializationReceipt& received) noexcept;
    [[nodiscard]] Event accept_boot(const BootReceipt& received) noexcept;
    [[nodiscard]] Event observe_activation() noexcept;
    [[nodiscard]] Event accept_ingest(const IngestReceipt& received) noexcept;
    [[nodiscard]] Event accept_post(const PostReceipt& received) noexcept;
    [[nodiscard]] Event accept_completion(const DetailedCompletion& received) noexcept;

    // Stops new work without inventing results or erasing independently
    // attributable older receipts. There is no local reset or retry.
    void observe_transport_loss() noexcept { stopped_ = true; }

private:
    struct Escrow {
        Command command;
        std::optional<guarded_batch::Offer> semantic;
    };
    struct PostDebt { std::uint16_t token; bool high_word; };

    [[nodiscard]] Event bad(bool& channel) noexcept;
    [[nodiscard]] Event record(Event outcome, bool& channel) noexcept;

    guarded_batch::Session session_{};
    bool prepared_ = false;
    bool stopped_ = false;
    bool fault_ = false;
    bool management_fault_ = false;
    bool boot_fault_ = false;
    bool activation_fault_ = false;
    bool ingest_fault_ = false;
    bool post_fault_ = false;
    bool completion_fault_ = false;
    std::uint16_t next_token_ = 1;
    std::uint8_t reported_ = 0;
    std::optional<Escrow> escrow_{};
    std::optional<std::uint16_t> boot_token_{};
    std::optional<std::uint16_t> ingest_token_{};
    std::optional<PostDebt> post_debt_{};
    std::optional<InitializationReceipt> initialization_{};
    std::optional<ManagementReceipt> disposition_{};
    std::array<std::optional<DetailedCompletion>, guarded_batch::slot_count> completed_{};
};

} // namespace vortex::dxa::transport_client
