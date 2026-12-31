// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/noc/flit.h"

namespace vortex::b2::noc {

enum class LaneType : uint8_t {
  int32,
  int64,
  fp32,
  fp16,
  bf16
};

enum class Reduction : uint8_t {
  add,
  minimum,
  maximum,
  bit_xor
};

/// Integer extrema are signed. A reserved three-bit type behaves as
/// int32. Narrow floating lanes are widened even for bitwise XOR.
Block reduce(LaneType type, Reduction op, const Block& left, const Block& right);

bool has_nan(LaneType type, const Block& data);

} // namespace vortex::b2::noc
