// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "hbm.h"

namespace vortex::b2::hbm {

/// Extended Hamming (72,64), little endian within each byte. Keep
/// the repaired code for a scrubber without committing a write here.
struct Decoded {
  Beat data{};
  Codeword repaired{};
  uint8_t corrected_lanes = 0;
  uint8_t failed_lanes = 0;
};

Codeword encode(const Beat& data);
Decoded decode(const Codeword& code);

} // namespace vortex::b2::hbm
