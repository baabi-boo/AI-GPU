// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "flit.h"

namespace vortex::b2::noc {

using Lanes = std::array<uint8_t, 8>;

struct Encoded {
  Flit flit;
  Lanes sideband{};
  bool injected = false;
  bool multiple = false;
};

struct Decoded {
  Flit flit;
  Lanes syndromes{};
  uint8_t folded = 0;
  uint8_t header = 0;
  bool corrected = false;
  bool uncorrectable = false;
  uint16_t location = 0;
};

uint8_t parity(uint64_t word);

/// The coherence formatter protects only the low word. The NIU
/// subsequently installs folded protection for the complete payload.
void stamp(Flit& flit);

/// Apply the deterministic 8-bit injection selector after computing
/// the check bits. A zero mask disables injection.
Encoded encode(const Flit& flit, uint8_t injection = 0);

/// Without a separate lane bus, unicast packets may carry a compact
/// lane syndrome in the otherwise unused multicast field.
Decoded decode(const Flit& flit, const std::optional<Lanes>& lanes = std::nullopt);

} // namespace vortex::b2::noc
