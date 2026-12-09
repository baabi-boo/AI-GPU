// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "dxa_hbm_phy_media.h"
#include "dxa_transport_client.h"

#include <array>
#include <cstdint>
#include <optional>

namespace vortex::dxa::sim {

inline constexpr std::size_t payload_width = 384;
#ifdef VX_DXA_WIDE_LMEM_WINDOW
inline constexpr std::size_t max_result_bytes = 96;
#else
inline constexpr std::size_t max_result_bytes = 36;
#endif
using Payload = std::array<std::uint8_t, payload_width>;
struct Readback {
    std::array<std::uint8_t, max_result_bytes> bytes{};
    std::size_t size = 0;
};

enum class SimulationStatus : std::uint8_t {
    complete, rejected, malformed_input, poisoned, cycle_limit
};
struct SimulationInput {
    std::array<le128::WireRecord, 2> records;
    std::array<Payload, 2> payloads;
    // Optional, exact modeled payload beat address. Not a host or device address.
    std::optional<std::uint32_t> model_read_error{};
    // Optional, one-based modeled host-completion B, not a command or slot number.
    std::optional<unsigned> model_completion_error{};
    std::optional<CodewordUpset> model_codeword_upset{};
};
struct SimulationResult {
    SimulationStatus status = SimulationStatus::poisoned;
    std::uint64_t cycles = 0;
    std::array<std::optional<transport_client::DetailedCompletion>, 2> reports{};
    std::array<std::optional<guarded_batch::IngestReceipt>, 2> ingress{};
    // First index is the recorded job, second is actual stock CTA0 or CTA2.
    std::array<std::array<std::optional<Readback>, 2>, 2> load{};
    MediaStats metadata{}, device{};
    unsigned paid_completion_writes = 0;
    unsigned paid_injected_completion_errors = 0;
    unsigned paid_lsu_rows = 0;
    unsigned paid_payload_corrections = 0;
    unsigned paid_payload_guard_errors = 0;
    std::uint64_t staged_tail = 0, qualified_tail = 0, retired_tail = 0;
    std::uint8_t live_slots = 0;
};

// A reset-delimited standalone simulation. This link has no authority over
// the host OS or a device; files are only initial data for the bounded model.
[[nodiscard]] SimulationResult simulate_guarded(const SimulationInput& input);

} // namespace vortex::dxa::sim
