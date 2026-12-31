// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../../aigpu_quant/formats.hpp"

namespace aigpu::blas::weights {

using Shape = aigpu_weight_shape;
using Sizes = aigpu_weight_sizes;
using kernels::Status;
using kernels::Span;

inline bool matching(const Shape& a, const Shape& b) {
  return a.rows == b.rows && a.cols == b.cols && a.group == b.group
      && a.bits == b.bits && a.encoding == b.encoding && a.outliers == b.outliers
      && a.flags == b.flags && a.reserved == b.reserved;
}

constexpr uint32_t override_limit = 32;
constexpr size_t header_bytes = 64;

inline bool ordered(const Shape& s) {
  return s.flags & AIGPU_WEIGHT_ORDER;
}

inline uint32_t levels(const Shape& s) {
  return (1U << s.bits) - 1;
}

inline size_t group_size(const Shape& s, size_t group) {
  return kernels::minimum<size_t>(s.group, s.cols - group * s.group);
}

/// The same checked layout is used on import, upload and inside each
/// projection. No stored offset or stride is trusted for addressing.
inline Status requirements(const Shape& shape, Sizes& result) {
  if (!shape.rows || !shape.cols || !shape.group || shape.group > shape.cols
      || shape.outliers > kernels::minimum(shape.group, override_limit)) {
    return Status::invalid_shape;
  }
  if (shape.reserved || (shape.flags & ~AIGPU_WEIGHT_ORDER)
      || shape.encoding > AIGPU_WEIGHT_E2M1 || shape.bits < 2 || shape.bits > 8
      || (shape.encoding >= AIGPU_WEIGHT_NF4 && shape.bits != 4)) {
    return Status::unsupported;
  }
  size_t groups = kernels::ceil_div(shape.cols, shape.group);
  size_t bits;
  size_t overrides;
  size_t record;
  size_t maps = 0;
  size_t offset;
  size_t bytes;
  if (!kernels::checked_mul(shape.group, shape.bits, bits)
      || !kernels::checked_align(8 + kernels::ceil_div(bits, 8), 4, overrides)
      || !kernels::checked_add(overrides, 8 * shape.outliers, record)
      || (ordered(shape) && !kernels::checked_mul(shape.cols, 8, maps))
      || !kernels::checked_add(header_bytes, maps, offset)
      || !kernels::checked_mul(groups, shape.rows, bytes)
      || !kernels::checked_mul(record, bytes, bytes)
      || !kernels::checked_add(offset, bytes, bytes) || bytes > PTRDIFF_MAX) {
    return Status::overflow;
  }
  result = {groups, bytes, offset, record, kernels::ceil_div(bits, 8), overrides};
  return Status::ok;
}

namespace detail {

/// Layout accesses allow byte-aligned host addresses and avoid any
/// reliance on bitfield order, struct padding or strict aliasing.
inline uint32_t read32(const uint8_t* p) {
  return uint32_t(p[0]) | (uint32_t(p[1]) << 8)
       | (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
}

inline uint64_t read64(const uint8_t* p) {
  return read32(p) | (uint64_t(read32(p + 4)) << 32);
}

inline float read_float(const uint8_t* p) {
  return quant::from_bits(read32(p));
}

inline uint32_t extract(const uint8_t* codes, size_t local, const Shape& s) {
  size_t bit = local * s.bits;
  unsigned shift = bit % 8;
  uint32_t value = codes[bit / 8];
  if (shift + s.bits > 8) {
    value |= uint32_t(codes[bit / 8 + 1]) << 8;
  }
  return (value >> shift) & levels(s);
}

inline size_t offset(const Sizes& sizes, size_t row, size_t group) {
  return sizes.record_offset + (row * sizes.groups + group) * sizes.record_bytes;
}

inline uint32_t canonical_zero(const Shape& s) {
  switch (s.encoding) {
  case AIGPU_WEIGHT_SIGNED:
    return 1U << (s.bits - 1);
  case AIGPU_WEIGHT_NF4:
    return 7;
  default:
    return 0;
  }
}

inline float unit(uint32_t encoding, uint32_t code, uint32_t zero) {
  if (encoding == AIGPU_WEIGHT_NF4) {
    // FP32 quantiles used by normalized NF4, with a separate exact zero.
    static constexpr float table[] = {
      -1.f, -.6961928009986877f, -.5250730514526367f, -.39491748809814453f,
      -.28444138169288635f, -.18477343022823334f, -.09105003625154495f, 0.f,
      .07958029955625534f, .16093020141124725f, .24611230194568634f, .33791524171829224f,
      .44070982933044434f, .5626170039176941f, .7229568362236023f, 1.f
    };
    return table[code];
  }
  if (encoding == AIGPU_WEIGHT_E2M1) {
    float value = 0;
    quant::decode(code, quant::Format::e2m1, value);
    return value;
  }
  return static_cast<float>(int32_t(code) - int32_t(zero));
}

} // namespace detail
} // namespace aigpu::blas::weights
