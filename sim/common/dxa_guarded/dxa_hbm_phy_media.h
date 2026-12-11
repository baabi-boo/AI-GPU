// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>

namespace vortex::dxa::sim {

// Deterministic pin-level backing, not a DRAM scheduler or timing model.
inline constexpr std::size_t codeword_size = 72;
inline constexpr std::size_t max_lanes = 4;
inline constexpr std::size_t max_windows = 4;
inline constexpr std::size_t max_beats = 32;
using Codeword = std::array<std::uint8_t, codeword_size>;

enum class PhyOp : std::uint8_t { activate, precharge, read, write, refresh };

struct Window {
    std::uint32_t begin = 0;
    std::uint32_t end = 0; // Absolute exclusive byte address; both ends aligned.
    bool allow_preload = false;
    bool allow_write = false;
};
struct CodewordUpset {
    std::uint32_t address;
    std::uint8_t bit_count; // Exactly 1 or 2 fixed bits in SECDED word zero.
};
struct WriteError {
    std::uint32_t address;
    // Number of earlier matched writes to admit normally before firing once.
    std::uint8_t writes_before_error = 0;
};
struct MediaConfig {
    std::uint8_t lanes = 0;          // Exactly 2 or 4 for the mounted profiles.
    std::uint16_t latency = 0;       // Positive, bounded modeled payment delay.
    std::array<Window, max_windows> windows{};
    // Optional aligned absolute byte address in a read-only preload window.
    std::optional<std::uint32_t> one_shot_read_error{};
    // Same address policy as read_error; the two options are exclusive.
    std::optional<CodewordUpset> one_shot_codeword_upset = std::nullopt;
    // Optional aligned absolute address in a writable non-preload window.
    std::optional<WriteError> one_shot_write_error{};
    // Optional fault on the first populated READ of a writable, non-preload
    // slot. It follows a real committed WRITE and doesn't affect that WRITE.
    // Mutually exclusive with other injection scenarios.
    std::optional<std::uint32_t> one_shot_read_error_after_commit{};
};
struct PhyCommand {
    PhyOp op;
    std::uint8_t bank;
    std::uint16_t row;
    std::uint8_t column;
    std::uint8_t token;
    Codeword write_codeword{};
};
struct PhyCompletion {
    std::uint8_t token;
    Codeword read_codeword{};
    bool media_error = false;
};
struct WindowTraffic {
    std::uint64_t accepted_reads = 0;
    std::uint64_t accepted_writes = 0;
    std::uint64_t paid_reads = 0;
    std::uint64_t paid_writes = 0;
    std::uint64_t committed_writes = 0;
    std::uint64_t paid_errors = 0;
};
struct MediaStats {
    std::uint64_t activated = 0;
    std::uint64_t precharged = 0;
    std::uint64_t refreshes = 0;
    std::uint64_t read_commands = 0;
    std::uint64_t write_commands = 0;
    std::uint64_t paid_completions = 0;
    std::uint64_t committed_writes = 0;
    std::uint64_t paid_media_errors = 0;
    std::uint64_t paid_injected_read_errors = 0; // Subset of paid_media_errors.
    std::uint64_t paid_injected_codewords = 0; // Raw upset, not a PHY error.
    std::uint64_t paid_injected_write_errors = 0; // Subset of paid_media_errors.
    // The slot index is the caller's configured window, not a linear address.
    std::array<WindowTraffic,max_windows> window_traffic{};
};

// A clock owner samples visible commands and completions at actual bus
// handshakes, then advances exactly one modeled tick. Never call accept/pay
// merely because either VALID is offered.
class PhyMedia {
public:
    explicit PhyMedia(const MediaConfig& config) noexcept;
    [[nodiscard]] bool good() const noexcept { return configured_ && !fault_; }
    [[nodiscard]] bool ready(std::size_t lane) const noexcept;
    [[nodiscard]] std::optional<PhyCompletion> completion(std::size_t lane) const noexcept;
    [[nodiscard]] bool idle() const noexcept;
    [[nodiscard]] const MediaStats& stats() const noexcept { return stats_; }

    // Preload only configured caller-owned payload ranges, before any
    // simulated command or clock edge. Never use this to synthesize a
    // publication, metadata seed, or completion.
    [[nodiscard]] bool preload(std::uint32_t address, const Codeword& bytes) noexcept;

    [[nodiscard]] bool accept(std::size_t lane, const PhyCommand& command) noexcept;
    [[nodiscard]] bool pay(std::size_t lane, std::uint8_t exact_token) noexcept;
    [[nodiscard]] bool advance() noexcept;

private:
    struct Location {
        std::uint32_t address = 0;
        std::size_t window = 0;
        Codeword codeword{};
        bool populated = false;
        bool preloadable = false;
        bool writable = false;
    };
    struct Pending {
        PhyCompletion visible{};
        std::uint64_t due = 0;
        std::optional<std::size_t> window;
        bool is_write = false;
        std::optional<std::size_t> write_location;
        Codeword write_codeword{};
        bool read_error_injected = false;
        bool codeword_upset_injected = false;
        bool write_error_injected = false;
    };
    struct Lane {
        std::array<std::optional<std::uint16_t>, 8> open_rows{};
        std::optional<Pending> pending;
        std::optional<std::uint64_t> accepted_at;
    };

    [[nodiscard]] std::optional<std::size_t> location(std::uint32_t address) const noexcept;
    [[nodiscard]] bool reject() noexcept;
    MediaConfig config_{};
    bool configured_ = false;
    bool fault_ = false;
    bool started_ = false;
    std::uint64_t cycle_ = 0;
    std::size_t used_ = 0;
    std::optional<std::size_t> armed_read_target_;
    std::uint8_t armed_codeword_mask_ = 0;
    std::optional<std::size_t> armed_write_target_;
    std::uint8_t writes_before_error_ = 0;
    std::array<Location, max_beats> store_{};
    std::array<Lane, max_lanes> lanes_{};
    MediaStats stats_{};
};

} // namespace vortex::dxa::sim
