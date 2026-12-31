// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <stdint.h>

// Shared with freestanding RV64 kernels. Keep these enum values stable
// across the C API, tensor manifests and the resident kernel arguments.
namespace aigpu::ccl {

using Rank = uint32_t;
constexpr Rank every_rank = UINT32_MAX;
constexpr Rank max_ranks = 128;

/// Multi-byte storage and wire scalars use little endian order. Non-reducing
/// operations are bit-preserving and accept arbitrary element encodings.
enum class Type : uint8_t {
  f32,
  f16,
  bf16,
  e4m3fn,
  e5m2,
  i8
};

enum class Reduction : uint8_t {
  sum,
  product,
  minimum,
  maximum,
  mean
};

enum class Overflow : uint8_t {
  saturate,
  reject
};

} // namespace aigpu::ccl
