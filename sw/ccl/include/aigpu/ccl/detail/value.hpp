// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/scalars.hpp>
#include <aigpu_quant/formats.hpp>

namespace aigpu::ccl::wire {

static_assert(sizeof(double) == 8 && __DBL_MANT_DIG__ == 53 && __DBL_MAX_EXP__ == 1024);

inline uint64_t load(const uint8_t* bytes, unsigned width) {
  uint64_t value = 0;
  for (unsigned i = 0; i < width; ++i) {
    value |= uint64_t(bytes[i]) << (8 * i);
  }
  return value;
}

inline void store(uint8_t* bytes, unsigned width, uint64_t value) {
  for (unsigned i = 0; i < width; ++i) {
    bytes[i] = static_cast<uint8_t>(value >> (8 * i));
  }
}

inline double from_bits(uint64_t raw) {
  double value;
  __builtin_memcpy(&value, &raw, sizeof(value));
  return value;
}

inline uint64_t bits(double value) {
  uint64_t encoded;
  __builtin_memcpy(&encoded, &value, sizeof(encoded));
  return encoded;
}

inline quant::Format format(Type type) {
  switch (type) {
  case Type::f32:
    return quant::Format::f32;
  case Type::f16:
    return quant::Format::f16;
  case Type::bf16:
    return quant::Format::bf16;
  case Type::e4m3fn:
    return quant::Format::e4m3fn;
  case Type::e5m2:
    return quant::Format::e5m2;
  case Type::i8:
    return quant::Format::i8;
  }
  return static_cast<quant::Format>(UINT8_MAX);
}

// Binary64 to the requested encoding in a single rounding step. Passing
// an accumulator through binary32 first can move a result onto a midpoint.
inline uint32_t rounded(uint64_t significand, unsigned shift) {
  if (shift > 53) {
    return 0;
  }
  const uint64_t half = uint64_t(1) << (shift - 1);
  const auto remainder = significand & ((half << 1) - 1);
  const auto quotient = significand >> shift;
  const bool up = remainder > half || (remainder == half && (quotient & 1));
  return static_cast<uint32_t>(quotient + up);
}

inline uint32_t finite_code(double value, quant::Encoding code) {
  if (code.integer()) {
    const auto magnitude = __builtin_fabs(value);
    auto integer = static_cast<uint32_t>(magnitude);
    const auto fraction = magnitude - integer;
    integer += fraction > 0.5 || (fraction == 0.5 && (integer & 1));
    return (value < 0 ? 0u - integer : integer) & 255;
  }
  const auto raw = bits(value);
  const auto sign = (raw >> 63) ? code.sign() : 0;
  const int exponent = static_cast<int>((raw >> 52) & 2047);
  if (exponent == 0) {
    return sign;
  }
  constexpr uint64_t implicit = uint64_t(1) << 52;
  const auto mantissa = (raw & (implicit - 1)) | implicit;
  int biased = exponent - 1023 + code.bias;
  unsigned shift = 52 - code.fraction;
  if (biased < 1) {
    shift += 1 - biased;
    biased = 1;
  }
  const auto leading = static_cast<uint32_t>(biased - 1) << code.fraction;
  return sign | (leading + rounded(mantissa, shift));
}

enum class Conversion : uint8_t {
  exact_range,
  saturated,
  non_finite,
  overflow
};

class Scalar final {
public:
  explicit Scalar(Type type)
      : format_(format(type))
      , encoding_(quant::encoding(format_)) {}

  bool read(const uint8_t* bytes, float& value) const {
    const auto encoded = static_cast<uint32_t>(load(bytes, width()));
    return quant::decode(encoded, format_, value) == kernels::Status::ok;
  }

  Conversion write(double value, Overflow overflow, uint8_t* output) const {
    if (__builtin_isnan(value)) {
      return Conversion::non_finite;
    }
    const double limit = encoding_.integer() && value < 0 ? 128 : encoding_.max_value;
    const bool saturated = __builtin_fabs(value) > limit;
    if (saturated) {
      if (overflow != Overflow::saturate) {
        return Conversion::overflow;
      }
      value = __builtin_copysign(limit, value);
    }
    store(output, width(), finite_code(value, encoding_));
    return saturated ? Conversion::saturated : Conversion::exact_range;
  }

  unsigned width() const {
    return encoding_.bits / 8;
  }

private:
  quant::Format format_;
  quant::Encoding encoding_;
};

} // namespace aigpu::ccl::wire
