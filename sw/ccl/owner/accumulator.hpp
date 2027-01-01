// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <stdint.h>

namespace aigpu::ccl::owner::arithmetic {

inline uint32_t word(float value) {
  uint32_t bits;
  __builtin_memcpy(&bits, &value, sizeof(bits));
  return bits;
}

inline uint64_t word(double value) {
  uint64_t bits;
  __builtin_memcpy(&bits, &value, sizeof(bits));
  return bits;
}

inline double unpack(uint64_t bits) {
  double result;
  __builtin_memcpy(&result, &bits, sizeof(result));
  return result;
}

inline bool finite(uint32_t bits) {
  return (bits & 0x7f800000u) != 0x7f800000u;
}

// Every product is an integer in units of 2^-298. A finite product
// uses at most 554 bits. Even UINT32_MAX products fit in ten words.
class Magnitude {
public:
  void add(uint64_t product, unsigned offset) {
    unsigned index = offset / 64;
    unsigned shift = offset % 64;
    uint64_t low = product << shift;
    uint64_t high = shift ? product >> (64 - shift) : 0;
    auto prior = limbs_[index];
    limbs_[index] += low;
    high += limbs_[index] < prior;
    while (high) {
      ++index;
      prior = limbs_[index];
      limbs_[index] += high;
      high = limbs_[index] < prior;
    }
  }

  bool less(const Magnitude& other) const {
    for (unsigned i = words; i; --i) {
      if (limbs_[i - 1] != other.limbs_[i - 1]) {
        return limbs_[i - 1] < other.limbs_[i - 1];
      }
    }
    return false;
  }

  void subtract(const Magnitude& other) {
    uint64_t borrow = 0;
    for (unsigned i = 0; i < words; ++i) {
      auto left = limbs_[i];
      auto right = other.limbs_[i];
      limbs_[i] = left - right - borrow;
      borrow = (left < right) || ((left == right) && borrow);
    }
  }

  double rounded(bool negative = false) const {
    unsigned count = words;
    while (count && !limbs_[count - 1]) {
      --count;
    }
    if (!count) {
      return 0.0;
    }

    // No nonzero multiple is subnormal in binary64. The leading
    // hidden bit is kept until after the rounding increment so a
    // carry out of the significand advances the exponent as well.
    const unsigned top = count * 64 - 1 - __builtin_clzll(limbs_[count - 1]);
    uint64_t significand;
    if (top <= 52) {
      significand = limbs_[0] << (52 - top);
    } else {
      unsigned drop = top - 52;
      significand = leading(drop);
      if (round_up(drop, significand & 1)) {
        ++significand;
      }
    }
    const uint64_t biased = top + 1023 - 298;
    const uint64_t bits = ((biased - 1) << 52) + significand;
    return unpack(bits | (uint64_t{negative} << 63));
  }

private:
  static constexpr unsigned words = 10;
  uint64_t limbs_[words]{};

  uint64_t leading(unsigned drop) const {
    unsigned first = drop / 64;
    unsigned shift = drop % 64;
    uint64_t result = limbs_[first] >> shift;
    if (shift && first + 1 < words) {
      result |= limbs_[first + 1] << (64 - shift);
    }
    return result;
  }

  bool round_up(unsigned drop, bool odd) const {
    unsigned index = (drop - 1) / 64;
    uint64_t guard = uint64_t{1} << ((drop - 1) % 64);
    if (!(limbs_[index] & guard)) {
      return false;
    }
    if (odd || (limbs_[index] & (guard - 1))) {
      return true;
    }
    for (unsigned i = 0; i < index; ++i) {
      if (limbs_[i]) {
        return true;
      }
    }
    return false;
  }
};

struct Component {
  uint32_t significand;
  unsigned shift;

  explicit Component(uint32_t bits) {
    unsigned exponent = (bits >> 23) & 255;
    significand = bits & 0x7fffffu;
    shift = 0;
    if (exponent) {
      significand |= 1u << 23;
      shift = exponent - 1;
    }
  }

  void multiply(const Component& other, Magnitude& result) const {
    result.add(uint64_t{significand} * other.significand, shift + other.shift);
  }
};

class Sum {
public:
  void add(uint32_t left, uint32_t right) {
    auto& accumulator = ((left ^ right) >> 31) ? negative_ : positive_;
    Component(left).multiply(Component(right), accumulator);
  }

  double finish() {
    if (positive_.less(negative_)) {
      negative_.subtract(positive_);
      return negative_.rounded(true);
    }
    positive_.subtract(negative_);
    return positive_.rounded();
  }

private:
  Magnitude positive_;
  Magnitude negative_;
};

template <typename Vector>
inline double length(const Vector& query, uint32_t width) {
  Magnitude squares;
  for (uint32_t column = 0; column < width; ++column) {
    Component value(word(query[column]));
    value.multiply(value, squares);
  }
  return __builtin_sqrt(squares.rounded());
}

template <typename Left, typename Right>
inline double dot(const Left& query, const Right& row, uint32_t width) {
  Sum value;
  for (uint32_t column = 0; column < width; ++column) {
    value.add(word(query[column]), word(row[column]));
  }
  return value.finish();
}

template <typename Left, typename Right>
inline double cosine(const Left& query, const Right& row, uint32_t width, double norm) {
  // Read and decode each table coordinate once, using its exact
  // binary32 representation for both the norm and the product.
  Sum products;
  Magnitude squares;
  for (uint32_t column = 0; column < width; ++column) {
    auto bits = word(row[column]);
    Component value(bits);
    value.multiply(value, squares);
    products.add(word(query[column]), bits);
  }
  auto scale = norm * __builtin_sqrt(squares.rounded());
  auto product = products.finish();
  if (!scale) {
    return 0.0;
  }
  auto score = product / scale;
  if (score > 1.0) {
    return 1.0;
  }
  return score < -1.0 ? -1.0 : score;
}

} // namespace aigpu::ccl::owner::arithmetic
