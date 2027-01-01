// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "noc/wires.h"
#include "router/intake.h"

#include <algorithm>
#include <type_traits>

namespace router_check {

using namespace vortex::b2::noc;

inline const Geometry geometry(3, 2, 8);
inline const Location site(geometry, 4);
constexpr size_t terminal = number(Direction::local);

template <typename Wire>
uint64_t field(const Wire& pin, unsigned position, unsigned width = 1) {
  uint64_t value;
  auto bit = position * width;
  if constexpr (std::is_integral_v<Wire>) {
    value = uint64_t{pin} >> bit;
  } else {
    unsigned offset = bit % 32;
    value = pin[bit / 32] >> offset;
    if (offset + width > 32) {
      value |= uint64_t{pin[bit / 32 + 1]} << (32 - offset);
    }
  }
  return value & ((uint64_t{1} << width) - 1);
}

template <typename Wire>
void write_heads(Wire& pin, const Fronts& heads) {
  Fields<Frame::bits * virtual_channels> bits;
  for (size_t v = 0; v < virtual_channels; ++v) {
    auto value = pack(heads[v]);
    for (size_t start = 0; start < Frame::bits; start += 32) {
      size_t count = std::min<size_t>(32, Frame::bits - start);
      bits.put(v * Frame::bits + start, count, value.get(start, count));
    }
  }
  wires::drive(pin, bits);
}

template <typename Wire>
void verify(const Wire& pin, size_t position, const Link& expected) {
  auto item = pack(expected);
  for (size_t i = 0; i < Frame::bits; i += 32) {
    size_t count = std::min<size_t>(32, Frame::bits - i);
    auto start = position * Frame::bits + i;
    auto offset = start % 32;
    uint64_t actual = pin[start / 32] >> offset;
    if (offset + count > 32) {
      actual |= uint64_t{pin[start / 32 + 1]} << (32 - offset);
    }
    actual &= (uint64_t{1} << count) - 1;
    REQUIRE(actual == item.get(i, count));
  }
}

template <typename Wire>
uint8_t mask(const Wire& values) {
  uint8_t bits = 0;
  for (size_t i = 0; i < values.size(); ++i) {
    if (values[i]) {
      bits |= 1u << i;
    }
  }
  return bits;
}

inline uint32_t flags(const Grid<bool>& grid) {
  uint32_t result = 0;
  for (size_t p = 0; p < directions; ++p) {
    result |= uint32_t{mask(grid[p])} << (p * virtual_channels);
  }
  return result;
}

void inputs();
void feedback();

} // namespace router_check
