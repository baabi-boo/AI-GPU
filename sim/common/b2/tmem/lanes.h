// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "location.h"

namespace vortex::b2::tmem {

using Vector = std::array<uint64_t, kLanes>;
using Tile = std::array<std::array<uint32_t, kLanes>, kLanes>;

enum class Format : uint8_t {
  Float,
  BFloat,
  Fp8,
  Fp6,
  Fp4,
};

enum class Operation : uint8_t {
  Copy,
  TransposePairs,
  TransposeTile,
  Pack,
  Unpack,
  TransposeUnpack,
};

struct Layout {
  Operation operation = Operation::Copy;
  Format format = Format::Float;
  bool tile = false;
  bool wide = false;

  bool tiled() const {
    return tile || operation == Operation::TransposeTile;
  }

  void validate() const;
};

struct Input {
  Layout layout;
  uint8_t tag = 0;
  Vector lanes{};
};

struct Output {
  uint8_t tag = 0;
  Vector lanes{};

  bool operator==(const Output& other) const {
    return tag == other.tag && lanes == other.lanes;
  }
};

/// Rearrange raw element bits without floating-point rounding.
uint64_t pack(uint64_t data, Format format, bool wide);
uint64_t unpack(uint64_t data, Format format, bool wide);

/// Pair low halves and high halves independently in each group of four lanes.
Vector transpose_pairs(const Vector& lanes);

/// Evaluate a single-beat operation outside the timed interface.
Output transform(const Input& input);

/// Select a column from a collected 8 by 8 tile of low halves.
Output column(const Tile& tile, size_t index, Layout layout, uint8_t tag);

} // namespace vortex::b2::tmem
