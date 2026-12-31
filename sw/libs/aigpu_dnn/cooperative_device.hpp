// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "cooperative_gradient.hpp"

#include <vx_intrinsics.h>

namespace aigpu::dnn::warp {

constexpr uint32_t width = VX_CFG_NUM_THREADS;
constexpr int clamp = width - 1;
constexpr int mask = (~clamp) & 0x3f;
static_assert(width && width <= 32 && !(width & clamp));

inline uint32_t exchange(uint32_t word, uint32_t distance) {
  return static_cast<uint32_t>(vx_shfl_bfly(word, distance, clamp, mask));
}

inline double exchange(double value, uint32_t distance) {
  uint32_t parts[2];
  __builtin_memcpy(parts, &value, sizeof(value));
  parts[0] = exchange(parts[0], distance);
  parts[1] = exchange(parts[1], distance);
  double result;
  __builtin_memcpy(&result, parts, sizeof(result));
  return result;
}

inline Moments exchange(const Moments& local, uint32_t distance) {
  Moments remote;
  // Row widths fit in 32 bits, including the final merged count.
  remote.count = exchange(static_cast<uint32_t>(local.count), distance);
  remote.mean = exchange(local.mean, distance);
  remote.centered = exchange(local.centered, distance);
  remote.squares = exchange(local.squares, distance);
  return remote;
}

inline ExponentialSum exchange(const ExponentialSum& local, uint32_t distance) {
  ExponentialSum remote;
  remote.maximum = exchange(local.maximum, distance);
  remote.mass = exchange(local.mass, distance);
  remote.tail = exchange(local.tail, distance);
  remote.count = exchange(local.count, distance);
  remote.argmax = exchange(local.argmax, distance);
  return remote;
}

inline Total exchange(const Total& local, uint32_t distance) {
  return {exchange(local.high, distance), exchange(local.low, distance)};
}

inline NormSums exchange(const NormSums& local, uint32_t distance) {
  return {exchange(local.weighted, distance), exchange(local.projection, distance)};
}

inline ScoreGradient exchange(const ScoreGradient& local, uint32_t distance) {
  ScoreGradient remote;
  remote.sum = exchange(local.sum, distance);
  remote.adjoint.rest = exchange(local.adjoint.rest, distance);
  remote.adjoint.direct = exchange(local.adjoint.direct, distance);
  remote.adjoint.anchor = exchange(local.adjoint.anchor, distance);
  uint32_t options = static_cast<uint32_t>(local.kind) | (uint32_t(local.fixed) << 8);
  options = exchange(options, distance);
  remote.kind = static_cast<Representation>(options & 255);
  remote.fixed = (options >> 8) != 0;
  return remote;
}

/// Merge left before right on both sides of a butterfly. Welford and
/// log-sum-exp merges are not bitwise commutative in floating point.
template <typename Accumulator>
Status reduce(uint32_t lane, Status status, Accumulator& value) {
  uint32_t code = static_cast<uint32_t>(status);
  for (uint32_t distance = width / 2; distance; distance >>= 1) {
    uint32_t incoming = exchange(code, distance);
    Accumulator other = exchange(value, distance);
    code = kernels::maximum(code, incoming);
    bool upper = (lane & distance) != 0;
    Accumulator lower = upper ? other : value;
    if (!code) {
      code = static_cast<uint32_t>(lower.merge(upper ? value : other));
    }
    value = lower;
  }
  return static_cast<Status>(code);
}

} // namespace aigpu::dnn::warp
