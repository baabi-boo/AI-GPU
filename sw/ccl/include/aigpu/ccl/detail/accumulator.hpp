// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/detail/value.hpp>

namespace aigpu::ccl::wire {

/// Two binary64 values in little-endian order. Sums use a correction,
/// products a separate exponent, extrema a zero tail.
struct Accumulator {
  static constexpr unsigned bytes = 16;

  double high = 0;
  double low = 0;

  static Accumulator read(const uint8_t* input) {
    return {from_bits(load(input, 8)), from_bits(load(input + 8, 8))};
  }

  void store_at(uint8_t* output) const {
    store(output, 8, bits(high));
    store(output + 8, 8, bits(low));
  }

  bool valid(Reduction reduction) const {
    if (!__builtin_isfinite(high) || !__builtin_isfinite(low)) {
      return false;
    }
    if (reduction == Reduction::product) {
      if (high == 0) {
        return low == 0;
      }
      return __builtin_fabs(high) >= 0.5 && __builtin_fabs(high) < 1
          && __builtin_fabs(low) <= max_ranks * 150 && static_cast<int>(low) == low;
    }
    constexpr double largest = 0x1.fffffep127;
    if (reduction == Reduction::minimum || reduction == Reduction::maximum) {
      return low == 0 && __builtin_fabs(high) <= largest;
    }
    return __builtin_fabs(high) <= max_ranks * largest
        && __builtin_fabs(low) <= max_ranks * largest;
  }

  static Accumulator lift(float value, Reduction reduction) {
    Accumulator result{value, 0};
    if (reduction == Reduction::product) {
      result.product(value, 0);
    }
    return result;
  }

  void merge(Reduction reduction, const Accumulator& incoming) {
    switch (reduction) {
    case Reduction::sum:
    case Reduction::mean:
      add(incoming.high);
      add(incoming.low);
      break;
    case Reduction::product:
      product(high * incoming.high, low + incoming.low);
      break;
    case Reduction::minimum:
      if (incoming.high < high || (incoming.high == high && __builtin_signbit(incoming.high))) {
        high = incoming.high;
      }
      break;
    case Reduction::maximum:
      if (incoming.high > high || (incoming.high == high && !__builtin_signbit(incoming.high))) {
        high = incoming.high;
      }
      break;
    }
  }

  double value(Reduction reduction, Rank ranks) const {
    switch (reduction) {
    case Reduction::sum:
      return high + low;
    case Reduction::mean:
      return (high + low) / ranks;
    case Reduction::product:
      // Only the final product is narrowed. A long prefix of tiny values
      // can cancel a later prefix of large values without early underflow.
      if (low > 128) {
        return __builtin_copysign(__builtin_huge_val(), high);
      }
      if (low < -149 || high == 0) {
        return __builtin_copysign(0.0, high);
      }
      // The remaining exponent range always denotes a normal binary64.
      return replace_exponent(high, 1022 + static_cast<int>(low));
    case Reduction::minimum:
    case Reduction::maximum:
      return high;
    }
    return __builtin_nan("");
  }

private:
  static double replace_exponent(double value, int biased) {
    const auto payload = bits(value) & UINT64_C(0x800fffffffffffff);
    return from_bits(payload | (static_cast<uint64_t>(biased) << 52));
  }

  void add(double value) {
    const auto combined = high + value;
    if (__builtin_fabs(high) >= __builtin_fabs(value)) {
      low += (high - combined) + value;
    } else {
      low += (value - combined) + high;
    }
    high = combined;
  }

  void product(double value, double exponent) {
    if (value == 0) {
      high = value;
      low = 0;
      return;
    }
    // A nonzero value is either a finite FP32 promoted to binary64
    // (including a subnormal FP32) or a product of normalized fractions.
    // Both are normal binary64. Scale to [0.5, 1) without device libm.
    const int biased = static_cast<int>((bits(value) >> 52) & 2047);
    high = replace_exponent(value, 1022);
    low = exponent + (biased - 1022);
  }
};

} // namespace aigpu::ccl::wire
