// SPDX-License-Identifier: Apache-2.0
#include "lanes.h"

#include <stdexcept>

namespace vortex::b2::tmem {

namespace {
struct Fields {
  unsigned width;
  unsigned pitch;
  unsigned offset;
  unsigned count;
};

Fields describe(Format format, bool wide) {
  if (uint8_t(format) > 7) {
    throw std::invalid_argument("element format exceeds three bits");
  }
  switch (format) {
  case Format::Fp4:
    return {4, wide ? 32u : 16u, 0, wide ? 2u : 4u};
  case Format::Fp6:
    return {6, wide ? 32u : 8u, 0, wide ? 2u : 4u};
  case Format::Fp8:
    return {8, wide ? 32u : 16u, 0, wide ? 2u : 4u};
  case Format::BFloat:
    if (wide) {
      return {16, 32, 16, 2};
    }
    break;
  default:
    break;
  }
  return {0, 0, 0, 0};
}

uint64_t rearrange(uint64_t data, Fields spec, bool packing) {
  if (!spec.width) {
    return data;
  }
  uint64_t result = 0;
  uint64_t mask = (uint64_t(1) << spec.width) - 1;
  for (unsigned i = 0; i < spec.count; ++i) {
    unsigned narrow = i * spec.width;
    unsigned wide = spec.offset + i * spec.pitch;
    unsigned from = packing ? wide : narrow;
    unsigned to = packing ? narrow : wide;
    result |= ((data >> from) & mask) << to;
  }
  return result;
}
} // namespace

void Layout::validate() const {
  if (uint8_t(operation) > 7 || uint8_t(format) > 7) {
    throw std::invalid_argument("tensor layout descriptor exceeds port width");
  }
}

uint64_t pack(uint64_t data, Format format, bool wide) {
  return rearrange(data, describe(format, wide), true);
}

uint64_t unpack(uint64_t data, Format format, bool wide) {
  return rearrange(data, describe(format, wide), false);
}

Vector transpose_pairs(const Vector& lanes) {
  Vector result;
  for (size_t group = 0; group < kLanes; group += 4) {
    for (size_t pair = 0; pair < 2; ++pair) {
      size_t base = group + pair * 2;
      for (unsigned half = 0; half < 2; ++half) {
        auto first = extract_cell(lanes[base], half);
        auto second = extract_cell(lanes[base + 1], half);
        result[group + pair + half * 2] = first | align_cell(second, true);
      }
    }
  }
  return result;
}

Output transform(const Input& input) {
  auto layout = input.layout;
  layout.validate();
  if (layout.tiled()) {
    throw std::invalid_argument("tile operation requires eight input rows");
  }
  Output result{input.tag, input.lanes};
  if (layout.operation == Operation::TransposePairs ||
      layout.operation == Operation::TransposeUnpack) {
    result.lanes = transpose_pairs(input.lanes);
  }
  if (layout.operation == Operation::Pack) {
    for (auto& value : result.lanes) {
      value = pack(value, layout.format, layout.wide);
    }
  } else if (layout.operation == Operation::Unpack ||
             layout.operation == Operation::TransposeUnpack) {
    for (auto& value : result.lanes) {
      value = unpack(value, layout.format, layout.wide);
    }
  }
  return result;
}

Output column(const Tile& tile, size_t index, Layout layout, uint8_t tag) {
  layout.validate();
  if (!layout.tiled() || index >= kLanes) {
    throw std::invalid_argument("invalid column request");
  }
  Output result;
  result.tag = tag;
  for (size_t lane = 0; lane < kLanes; ++lane) {
    auto value = tile[lane][index];
    result.lanes[lane] = layout.operation == Operation::TransposeUnpack
                       ? unpack(value, layout.format, layout.wide) : value;
  }
  return result;
}

} // namespace vortex::b2::tmem
