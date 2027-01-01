// SPDX-License-Identifier: Apache-2.0
#include "mapper.h"

#include <bitset>

namespace vortex::b2::tmem {

Mapped Mapper::evaluate(const AddressBatch& input) {
  Mapped result;
  result.valid = input.valid;
  for (size_t lane = 0; lane < kLanes; ++lane) {
    const auto cell = input.cells[lane];
    const auto location = locate(cell, input.mode);
    result.physical[lane] = location;
    auto inverse = unpack_address(location, input.mode);
    if (inverse == cell) {
      result.bijective |= 1u << lane;
    }
    result.inverse[lane] = input.invert ? unpack_address(input.physical[lane], input.mode) : inverse;
  }
  return result;
}

void Mapper::reset() {
  previous_ = {};
  operations_ = 0;
}

void Mapper::advance(const AddressBatch& input) {
  previous_ = evaluate(input);
  operations_ += std::bitset<kLanes>(input.valid).count();
}

} // namespace vortex::b2::tmem
