// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_CC_RV64_NUMERIC_HPP
#define AIGPU_CC_RV64_NUMERIC_HPP

#include <math.h>
#include <stdint.h>
#include "abi.hpp"

// A product rounded to FP32 and then added is observable in TensorIR.
#ifdef __clang__
#pragma clang fp contract(off)
#endif

namespace aigpu {

inline void fail(Completion& done, uint32_t index, Fault cause) {
  if (done.fault == Fault::none) {
    done.fault = cause;
    done.position = index;
  }
}

// All memory traffic uses the physical element size. This also allows an
// arena slot to be reused by the next definition with a different C++ type.
template <typename T>
inline T read(const uint8_t* base, uint32_t element) {
  T value;
  __builtin_memcpy(&value, base + sizeof(T) * element, sizeof(T));
  return value;
}

template <typename T>
inline void write(uint8_t* base, uint32_t element, T value) {
  __builtin_memcpy(base + sizeof(T) * element, &value, sizeof(T));
}

inline uint32_t bits(float value) {
  uint32_t word;
  __builtin_memcpy(&word, &value, sizeof(word));
  return word;
}

inline float as_float(uint32_t word) {
  float value;
  __builtin_memcpy(&value, &word, sizeof(value));
  return value;
}

inline bool nan32(float value) {
  return (bits(value) & 0x7fffffffu) > 0x7f800000u;
}

inline bool finite32(float value) {
  return (bits(value) & 0x7fffffffu) < 0x7f800000u;
}

enum class Direction { down, up, nearest_even };

inline float integral_float(float value, Direction direction) {
  // Round the explicit significand so the result is independent of frm.
  // A result with zero magnitude retains the input sign.
  const auto word = bits(value);
  const auto magnitude = word & 0x7fffffffu;
  const auto sign = word & 0x80000000u;
  const auto exponent = magnitude >> 23;
  if (exponent >= 150u || magnitude == 0) {
    return value;
  }
  const bool nearest = direction == Direction::nearest_even;
  const bool away = (direction == Direction::down && sign)
                 || (direction == Direction::up && !sign);
  if (exponent < 127u) {
    const bool one = away || (nearest && magnitude > 0x3f000000u);
    return as_float(sign | (one ? 0x3f800000u : 0u));
  }
  const uint32_t unit = 1u << (150u - exponent);
  const uint32_t remainder = magnitude & (unit - 1);
  const uint32_t whole = word - remainder;
  const uint32_t halfway = unit >> 1;
  const bool round_up = remainder > halfway || (remainder == halfway && (whole & unit));
  const bool increment = nearest ? round_up : (away && remainder != 0);
  return as_float(whole + (increment ? unit : 0u));
}

inline float from_bf16(uint16_t value) {
  return as_float(uint32_t(value) << 16);
}

inline uint16_t to_bf16(float value) {
  const auto word = bits(value);
  if (nan32(value)) {
    return uint16_t((word >> 16) | 0x40u);
  }
  return uint16_t((word + 0x7fffu + ((word >> 16) & 1u)) >> 16);
}

inline float from_fp16(uint16_t value) {
  const uint32_t sign = uint32_t(value & 0x8000u) << 16;
  const uint32_t exponent = (value >> 10) & 31u;
  const uint32_t mantissa = value & 1023u;
  if (!exponent) {
    // Even the smallest nonzero binary16 subnormal is normal in binary32.
    const auto magnitude = float(mantissa) * 0x1p-24f;
    return as_float(sign | bits(magnitude));
  }
  const uint32_t biased = exponent == 31 ? 255u : exponent + 112u;
  return as_float(sign | (biased << 23) | (mantissa << 13));
}

inline uint32_t narrow_rne(uint32_t value, uint32_t shift) {
  const uint32_t low_bit = (value >> shift) & 1u;
  const uint32_t bias = (1u << (shift - 1)) - 1u;
  return (value + bias + low_bit) >> shift;
}

inline uint16_t to_fp16(float value) {
  const auto word = bits(value);
  const auto sign = (word >> 16) & 0x8000u;
  const auto exponent = (word >> 23) & 255u;
  const auto mantissa = word & 0x7fffffu;
  if (exponent == 255 && mantissa) {
    return uint16_t(sign | 0x7e00u | (mantissa >> 13));
  }
  if (exponent > 142) {
    return uint16_t(sign | 0x7c00u);
  }
  if (exponent >= 113) {
    // Rounding a full mantissa can carry into the exponent, or to infinity.
    const uint32_t packed = ((exponent - 112u) << 23) | mantissa;
    return uint16_t(sign | narrow_rne(packed, 13));
  }
  if (exponent < 102) {
    return uint16_t(sign);
  }
  return uint16_t(sign | narrow_rne(mantissa | 0x800000u, 126u - exponent));
}

inline int64_t clip(int64_t value, int64_t lower, int64_t upper) {
  return value < lower ? lower : (value > upper ? upper : value);
}

inline int64_t checked(int64_t value, int64_t lower, int64_t upper,
                       Completion& done, uint32_t position) {
  if (value < lower || value > upper) {
    fail(done, position, Fault::integer_overflow);
    return 0;
  }
  return value;
}

inline int64_t from_float(float value, int64_t lower, int64_t upper, bool saturate,
                          Completion& done, uint32_t position) {
  if (!finite32(value)) {
    fail(done, position, Fault::nonfinite_cast);
    return 0;
  }
  // Widen first so 2147483647 and 2147483648 are distinguishable at the edge.
  const double precise = double(value);
  if (precise <= double(lower - 1) || precise >= double(upper + 1)) {
    if (saturate) {
      return precise < 0.0 ? lower : upper;
    }
    fail(done, position, Fault::integer_overflow);
    return 0;
  }
  return int64_t(value);
}

inline uint32_t index_of(int64_t index, uint32_t count, Completion& done, uint32_t position) {
  if (index < 0 || index >= int64_t(count)) {
    fail(done, position, Fault::index_bounds);
    return 0;
  }
  return uint32_t(index);
}

inline int64_t floor_divide(int64_t numerator, int64_t denominator,
                            Completion& done, uint32_t position) {
  if (!denominator) {
    fail(done, position, Fault::division_by_zero);
    return 0;
  }
  const auto quotient = numerator / denominator;
  const auto remainder = numerator % denominator;
  return quotient - (remainder != 0 && (remainder < 0) != (denominator < 0));
}

inline int64_t modulo(int64_t numerator, int64_t denominator,
                      Completion& done, uint32_t position) {
  return numerator - floor_divide(numerator, denominator, done, position) * denominator;
}

inline int64_t requantize(int64_t value, int64_t multiplier, uint32_t shift,
                          bool nearest_even, int64_t zero, int64_t lower, int64_t upper) {
  const auto product = value * multiplier;
  // Arithmetic shift gives the floor. The low bits form a nonnegative
  // remainder even when the original product is negative.
  auto quotient = product >> shift;
  if (nearest_even && shift > 0) {
    const auto half = int64_t(1) << (shift - 1);
    const auto remainder = product & ((int64_t(1) << shift) - 1);
    quotient += remainder > half || (remainder == half && (quotient & 1));
  }
  return clip(quotient + zero, lower, upper);
}

inline float check_scale(float scale, Completion& done, uint32_t position) {
  if (!finite32(scale) || scale <= 0.0f) {
    fail(done, position, Fault::invalid_scale);
    return 1.0f;
  }
  return scale;
}

inline int64_t quantize(float value, float scale, int64_t zero, int64_t lower, int64_t upper,
                        Completion& done, uint32_t position) {
  if (!finite32(value)) {
    fail(done, position, Fault::nonfinite_cast);
    return 0;
  }
  const auto rounded = integral_float(value / scale, Direction::nearest_even) + float(zero);
  if (rounded <= float(lower)) {
    return lower;
  }
  if (rounded >= float(upper)) {
    return upper;
  }
  return int64_t(rounded);
}

inline float lesser(float left, float right) {
  return nan32(left) || left < right ? left : right;
}

inline float greater(float left, float right) {
  return nan32(left) || left > right ? left : right;
}

inline int64_t lesser(int64_t left, int64_t right) {
  return left < right ? left : right;
}

inline int64_t greater(int64_t left, int64_t right) {
  return left > right ? left : right;
}

inline float sigmoid(float value) {
  const auto exponential = expf(-fabsf(value));
  const auto denominator = 1.0f + exponential;
  return value >= 0.0f ? 1.0f / denominator : exponential / denominator;
}

inline float silu(float value) {
  return value * sigmoid(value);
}

inline float gelu(float value) {
  return value * (0.5f * (1.0f + erff(value * 0x1.6a09e6p-1f)));
}

} // namespace aigpu

#endif
