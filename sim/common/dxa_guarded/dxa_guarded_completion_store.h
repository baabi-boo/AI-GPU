// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <array>
#include <cstdint>
#include <optional>

namespace vortex::dxa::sim {

// The fixed modeled host completion aperture. Only accepted stock AW/W
// events create B debt. Stored bytes are diagnostic, not retirement authority.
class CompletionStore {
public:
    using Beat = std::array<std::uint8_t, 64>;
    struct Address {
        std::uint64_t address;
        std::uint8_t id, length, size, burst;
    };
    struct Write {
        Beat bytes;
        std::uint64_t strobe;
        bool last;
    };
    struct Response { std::uint8_t id; std::uint8_t code; };

    // One-based paid-pair order, not a slot/address or configurable payload.
    explicit CompletionStore(std::optional<unsigned> one_shot_error = std::nullopt) noexcept;

    [[nodiscard]] bool aw_ready() const noexcept { return !fault_ && paid_<4u && !address_; }
    [[nodiscard]] bool w_ready() const noexcept { return !fault_ && paid_<4u && !write_; }
    [[nodiscard]] bool good() const noexcept { return !fault_; }
    [[nodiscard]] bool idle() const noexcept { return !address_ && !write_; }
    [[nodiscard]] unsigned paid() const noexcept { return paid_; }
    [[nodiscard]] unsigned paid_injected_errors() const noexcept { return paid_injected_errors_; }
    // An installed diagnostic beat, if any, at index 0 or 1. Not an ACK.
    [[nodiscard]] std::optional<Beat> diagnostic_line(unsigned index) const noexcept {
        return index < memory_.size() ? memory_[index] : std::nullopt;
    }
    [[nodiscard]] std::optional<Response> response() const noexcept;

    [[nodiscard]] bool accept_address(const Address& event) noexcept;
    [[nodiscard]] bool accept_write(const Write& event) noexcept;
    [[nodiscard]] bool pay(std::uint8_t exact_id) noexcept;
    [[nodiscard]] bool advance() noexcept;

private:
    [[nodiscard]] bool reject() noexcept;
    void join() noexcept;

    bool fault_ = false;
    unsigned paid_ = 0;
    unsigned paid_injected_errors_ = 0;
    std::optional<unsigned> one_shot_error_;
    bool joined_error_ = false;
    std::uint64_t clock_ = 0;
    std::optional<std::uint64_t> due_{};
    std::optional<Address> address_{};
    std::optional<Write> write_{};
    std::array<std::optional<Beat>, 2> memory_{};
};

} // namespace vortex::dxa::sim
