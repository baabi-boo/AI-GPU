// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_CC_RV64_LOWP_HPP
#define AIGPU_CC_RV64_LOWP_HPP

#include "numeric.hpp"

namespace aigpu {
namespace lowp {

// Binary32 is exact for the complete unscaled element and scale alphabets.
// A binary64 comparison also preserves the midpoint between adjacent
// scaled levels, including the boundary at which binary32 overflows.
constexpr double kLargest = 0x1.fffffep127;

template <uint32_t Fraction, uint32_t Bias>
inline float magnitude(uint32_t code) {
  const uint32_t field = code >> Fraction;
  const uint32_t tail = code & ((1u << Fraction) - 1u);
  if (!field) {
    return float(tail) * as_float((128u - Bias - Fraction) << 23);
  }
  return as_float(((field + 127u - Bias) << 23) | (tail << (23u - Fraction)));
}

template <uint32_t Bits, uint32_t Fraction, uint32_t Bias, uint32_t Last, bool TinyScale>
struct Codec {
  static_assert(Bits == 4 || Bits == 6 || Bits == 8, "unsupported bit packing");
  static_assert(Last < (1u << (Bits - 1)), "invalid sign position");
  static_assert(Bits > Fraction + 1 && Bias < 127, "invalid field widths");
  static constexpr uint32_t sign = 1u << (Bits - 1);
  static constexpr uint32_t group = TinyScale ? 16u : 32u;
  static constexpr uint32_t ceiling = TinyScale ? 126u : 254u;

  static float factor(uint32_t code) {
    if (TinyScale) {
      return magnitude<3, 7>(code);
    }
    return as_float(code ? code << 23 : 0x00400000u);
  }

  static uint8_t choose(float maximum) {
    if (maximum == 0.0f) {
      return TinyScale ? 56 : 127;
    }
    uint32_t lower = TinyScale ? 1u : 0u;
    uint32_t upper = ceiling;
    const double limit = magnitude<Fraction, Bias>(Last);
    while (lower < upper) {
      const uint32_t mid = (lower + upper) >> 1;
      if (double(maximum) > double(factor(mid)) * limit) {
        lower = mid + 1;
      } else {
        upper = mid;
      }
    }
    return uint8_t(lower);
  }

  static uint32_t encode(float value, uint32_t scale, Completion& done, uint32_t item) {
    if (!finite32(value)) {
      fail(done, item, Fault::nonfinite_cast);
      return 0;
    }
    if (scale > ceiling || (TinyScale && !scale && value != 0.0f)) {
      fail(done, item, Fault::invalid_scale);
      return 0;
    }
    const uint32_t polarity = bits(value) >> 31 ? sign : 0u;
    if (value == 0.0f) {
      return polarity;
    }
    const double target = as_float(bits(value) & 0x7fffffffu);
    const double multiplier = factor(scale);
    uint32_t lower = 0;
    uint32_t upper = Last;
    while (lower < upper) {
      const uint32_t mid = (lower + upper) >> 1;
      const double a = magnitude<Fraction, Bias>(mid);
      const double b = magnitude<Fraction, Bias>(mid + 1);
      const double threshold = (a + b) * 0.5 * multiplier;
      if (target > threshold || (target == threshold && (mid & 1u))) {
        lower = mid + 1;
      } else {
        upper = mid;
      }
    }
    if (double(magnitude<Fraction, Bias>(lower)) * multiplier > kLargest) {
      --lower;
    }
    return polarity | lower;
  }

  static float decode(uint32_t code, uint32_t scale, Completion& done, uint32_t item) {
    const uint32_t level = code & (sign - 1u);
    if (level > Last) {
      fail(done, item, Fault::nonfinite_cast);
      return 0.0f;
    }
    if (scale > ceiling) {
      fail(done, item, Fault::invalid_scale);
      return 0.0f;
    }
    const double value = double(magnitude<Fraction, Bias>(level)) * double(factor(scale));
    if (value > kLargest) {
      fail(done, item, Fault::nonfinite_cast);
      return 0.0f;
    }
    const uint32_t raw = bits(float(value));
    return as_float(code & sign ? raw | 0x80000000u : raw);
  }

  // The logical K dimension can have any physical stride. The second
  // byte is fetched only when this element straddles a byte boundary.
  static float load(const uint8_t* data, uint32_t step, const uint8_t* scales, uint32_t scale_step,
                    uint32_t k, uint32_t length, Completion& done, uint32_t item) {
    const uint64_t position = uint64_t(k) * Bits;
    const uint32_t offset = uint32_t(position >> 3) * step;
    const uint32_t shift = uint32_t(position & 7u);
    uint32_t word = data[offset];
    if (shift + Bits > 8u) {
      word |= uint32_t(data[offset + step]) << 8;
    }
    if (k + 1 == length && (word >> (shift + Bits))) {
      fail(done, item, Fault::invalid_packing);
      return 0.0f;
    }
    const uint32_t code = (word >> shift) & (sign * 2u - 1u);
    return decode(code, scales[(k / group) * scale_step], done, item);
  }
};

} // namespace lowp
} // namespace aigpu

#endif
