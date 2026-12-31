// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "core.hpp"

namespace aigpu::quant {

using kernels::Status;

static_assert(sizeof(float) == sizeof(uint32_t) && __FLT_RADIX__ == 2
              && __FLT_MANT_DIG__ == 24 && __FLT_MAX_EXP__ == 128);

enum class Format : uint8_t {
  f32,
  tf32,
  f16,
  bf16,
  e5m2,
  e4m3fn,
  e3m2,
  e2m3,
  e2m1,
  i8,
  i4
};

struct Encoding {
  uint8_t bits;
  uint8_t exponent;
  uint8_t fraction;
  uint8_t bias;
  uint8_t padding;
  uint32_t largest;
  float max_value;

  constexpr bool supported() const {
    return bits != 0;
  }

  constexpr bool integer() const {
    return exponent == 0 && supported();
  }

  constexpr uint32_t sign() const {
    return 1u << (bits - 1);
  }
};

/// Largest positive code excludes infinity and reserved NaN encodings.
constexpr Encoding encoding(Format type) {
  switch (type) {
  case Format::f32:
    return {32, 8, 23, 127, 0, 0x7f7fffff, 0x1.fffffep127f};
  case Format::tf32:
    return {32, 8, 10, 127, 13, 0x7f7fe000, 0x1.ffcp127f};
  case Format::f16:
    return {16, 5, 10, 15, 0, 0x7bff, 65504.0f};
  case Format::bf16:
    return {16, 8, 7, 127, 0, 0x7f7f, 0x1.fep127f};
  case Format::e5m2:
    return {8, 5, 2, 15, 0, 0x7b, 57344.0f};
  case Format::e4m3fn:
    return {8, 4, 3, 7, 0, 0x7e, 448.0f};
  case Format::e3m2:
    return {6, 3, 2, 3, 0, 0x1f, 28.0f};
  case Format::e2m3:
    return {6, 2, 3, 1, 0, 0x1f, 7.5f};
  case Format::e2m1:
    return {4, 2, 1, 1, 0, 7, 6.0f};
  case Format::i8:
    return {8, 0, 0, 0, 0, 127, 127.0f};
  case Format::i4:
    return {4, 0, 0, 0, 0, 7, 7.0f};
  }
  return {};
}

inline uint32_t bits_of(float value) {
  uint32_t bits;
  __builtin_memcpy(&bits, &value, sizeof(bits));
  return bits;
}

inline float from_bits(uint32_t bits) {
  float value;
  __builtin_memcpy(&value, &bits, sizeof(value));
  return value;
}

namespace detail {

inline uint32_t rounded_right(uint32_t value, unsigned distance) {
  if (distance == 0) {
    return value;
  }
  if (distance > 31) {
    return 0;
  }
  uint32_t half = 1u << (distance - 1);
  uint32_t quotient = value >> distance;
  uint32_t remainder = value & ((half - 1) | half);
  return quotient + (remainder > half || (remainder == half && (quotient & 1)));
}

inline uint32_t encode_integer(float value, Encoding code) {
  float limit = value < 0 ? static_cast<float>(code.sign()) : code.max_value;
  float positive = kernels::minimum(kernels::magnitude(value), limit);
  uint32_t integer = static_cast<uint32_t>(positive);
  float error = positive - static_cast<float>(integer);
  integer += (error > 0.5f || (error == 0.5f && (integer & 1)));
  return (value < 0 ? 0u - integer : integer) & (2u * code.sign() - 1);
}

inline uint32_t encode_finite(float value, Encoding code) {
  if (code.integer()) {
    return encode_integer(value, code);
  }
  uint32_t bits = bits_of(value);
  uint32_t sign = bits >> 31 ? code.sign() : 0;
  if (kernels::magnitude(value) >= code.max_value) {
    return sign | code.largest;
  }
  int exponent = static_cast<int>((bits >> 23) & 255);
  uint32_t mantissa = bits & 0x7fffff;
  if (exponent == 0) {
    exponent = 1;
  } else {
    mantissa |= 1u << 23;
  }
  int biased = exponent - 127 + code.bias;
  unsigned shift = 23 - code.fraction;
  if (biased <= 0) {
    shift += 1 - biased;
    biased = 1;
  }
  // Counting the implicit bit with the fraction also carries ties across bins.
  uint32_t encoded = (static_cast<uint32_t>(biased - 1) << code.fraction)
                   + rounded_right(mantissa, shift);
  return sign | (encoded << code.padding);
}

inline float decode_finite(uint32_t raw, Encoding code) {
  if (code.integer()) {
    int32_t value = static_cast<int32_t>(raw ^ code.sign())
                  - static_cast<int32_t>(code.sign());
    return static_cast<float>(value);
  }
  uint32_t sign = (raw & code.sign()) != 0 ? 0x80000000u : 0;
  uint32_t positive = (raw & (code.sign() - 1)) >> code.padding;
  if (code.bias == 127) {
    return from_bits(sign | (positive << (23 - code.fraction)));
  }
  uint32_t hidden = 1u << code.fraction;
  uint32_t fraction = positive & (hidden - 1);
  int exponent = static_cast<int>(positive >> code.fraction);
  if (exponent == 0) {
    if (fraction == 0) {
      return from_bits(sign);
    }
    int leading = 31 - __builtin_clz(fraction);
    int adjustment = code.fraction - leading;
    exponent = 1 - adjustment;
    fraction = (fraction << adjustment) - hidden;
  }
  uint32_t adjusted = static_cast<uint32_t>(exponent - code.bias + 127);
  return from_bits(sign | (adjusted << 23) | (fraction << (23 - code.fraction)));
}

inline Status check_code(uint32_t raw, Encoding code) {
  if (code.bits < 32 && raw >= (1u << code.bits)) {
    return Status::malformed;
  }
  if ((raw & ((1u << code.padding) - 1)) != 0) {
    return Status::malformed;
  }
  if ((raw & (code.sign() - 1)) > code.largest) {
    return Status::nonfinite;
  }
  return Status::ok;
}

/// Unbiased floor(log2(x)) for nonzero finite magnitudes.
inline int binary_exponent(float x) {
  uint32_t bits = bits_of(x) & 0x7fffffff;
  int stored = static_cast<int>(bits >> 23);
  if (stored == 0) {
    return -118 - __builtin_clz(bits);
  }
  return stored - 127;
}

} // namespace detail

/// Encode a finite value, saturating overflow and rounding ties to even.
inline Status encode(float value, Format format, uint32_t& raw) {
  Encoding code = encoding(format);
  if (!code.supported()) {
    return Status::unsupported;
  }
  if (!kernels::finite(value)) {
    return Status::nonfinite;
  }
  raw = detail::encode_finite(value, code);
  return Status::ok;
}

/// Reject unused bits and nonfinite encodings, preserving the output on error.
inline Status decode(uint32_t raw, Format format, float& value) {
  Encoding code = encoding(format);
  if (!code.supported()) {
    return Status::unsupported;
  }
  Status status = detail::check_code(raw, code);
  if (status == Status::ok) {
    value = detail::decode_finite(raw, code);
  }
  return status;
}

/// Decode E8M0 as 2^(raw-127), including its nonzero lowest value.
inline Status decode_scale(uint8_t raw, float& value) {
  if (raw == 255) {
    return Status::nonfinite;
  }
  value = raw == 0 ? from_bits(1u << 22) : from_bits(static_cast<uint32_t>(raw) << 23);
  return Status::ok;
}

/// Choose a shared exponent from the largest magnitude in an MX block.
inline Status shared_exponent(Format format, float absolute_max, uint8_t& scale) {
  Encoding code = encoding(format);
  if (!code.supported() || code.integer() || code.bits > 8) {
    return Status::unsupported;
  }
  if (!kernels::finite(absolute_max)) {
    return Status::nonfinite;
  }
  if (absolute_max < 0) {
    return Status::invalid_argument;
  }
  if (absolute_max == 0) {
    scale = 127;
    return Status::ok;
  }
  int exponent = detail::binary_exponent(absolute_max) - detail::binary_exponent(code.max_value);
  scale = static_cast<uint8_t>(kernels::maximum(0, kernels::minimum(254, exponent + 127)));
  return Status::ok;
}

} // namespace aigpu::quant
