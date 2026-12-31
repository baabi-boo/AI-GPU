// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_CC_RV64_ABI_HPP
#define AIGPU_CC_RV64_ABI_HPP

#include <stdint.h>

namespace aigpu {

constexpr uint32_t kMagic = 0x32434341u;
constexpr uint32_t kVersion = 1;

enum class Fault : uint32_t {
  none = 0,
  integer_overflow = 1,
  division_by_zero = 2,
  index_bounds = 3,
  invalid_scale = 4,
  nonfinite_cast = 5,
  unordered = 6,
  invalid_packing = 7,
};

// The ordinal is one-based. An untouched zeroed completion cannot be valid.
struct Completion {
  uint32_t ordinal;
  Fault fault;
  uint32_t position;
  uint32_t work;
};

struct Arguments {
  uint64_t arena;
  uint64_t completions;
  uint32_t ordinal;
  uint32_t threads;
  uint32_t items;
  uint32_t arena_bytes;
};

static_assert(sizeof(Completion) == 16, "completion record ABI mismatch");
static_assert(sizeof(Arguments) == 32, "kernel argument ABI mismatch");

} // namespace aigpu

#endif
