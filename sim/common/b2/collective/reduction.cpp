// SPDX-License-Identifier: Apache-2.0
#include "reduction.h"

#include <algorithm>

namespace vortex::b2::noc {

namespace {

constexpr uint32_t negative = 0x80000000u;
constexpr uint32_t infinity = 0x7f800000u;
constexpr uint32_t canonical = 0x7fc00000u;
constexpr uint32_t hidden = 1u << 23;

bool nan32(uint32_t bits) {
  return (bits & ~negative) > infinity;
}

uint32_t significand(uint32_t magnitude) {
  return (magnitude & (hidden - 1)) | ((magnitude >= hidden) ? hidden : 0);
}

uint32_t round_nearest(uint64_t integer, unsigned discarded) {
  if (!discarded) {
    return static_cast<uint32_t>(integer);
  }
  const uint64_t midpoint = uint64_t{1} << (discarded - 1);
  const auto tail = integer & (2 * midpoint - 1);
  auto retained = static_cast<uint32_t>(integer >> discarded);
  return retained + (tail > midpoint || (tail == midpoint && (retained & 1)));
}

uint32_t add32(uint32_t left, uint32_t right) {
  if ((left & ~negative) < (right & ~negative)) {
    std::swap(left, right);
  }
  const auto big = left & ~negative;
  const auto small = right & ~negative;
  const auto sign = left & negative;
  const bool subtract = (left ^ right) & negative;
  if (big > infinity || (small == infinity && subtract)) {
    return canonical;
  }
  if (big == infinity) {
    return left;
  }
  if (!small) {
    return big ? left : (left & right);
  }

  // Even at the lower binade boundary a difference of 26 exponents
  // is below half a step. All closer pairs fit exactly in 50 bits.
  auto exponent = std::max(1u, small >> 23);
  const auto shift = std::max(1u, big >> 23) - exponent;
  if (shift > 25) {
    return left;
  }
  const uint64_t a = uint64_t{significand(big)} << shift;
  const uint64_t b = significand(small);
  uint64_t sum = subtract ? (a - b) : (a + b);
  if (!sum) {
    return 0;
  }
  while (sum < hidden && exponent > 1) {
    sum <<= 1;
    --exponent;
  }
  unsigned discarded = 0;
  while ((sum >> discarded) >= hidden * 2) {
    ++discarded;
  }
  exponent += discarded;
  auto rounded = round_nearest(sum, discarded);
  if (rounded == hidden * 2) {
    rounded = hidden;
    ++exponent;
  }
  if (exponent >= 255) {
    return sign | infinity;
  }
  return sign | (((exponent - 1) << 23) + rounded);
}

uint32_t order_key(uint32_t bits) {
  return (bits & negative) ? ~bits : (bits ^ negative);
}

uint32_t combine(Reduction op, uint32_t left, uint32_t right) {
  switch (op) {
  case Reduction::add:
    return add32(left, right);
  case Reduction::bit_xor:
    return left ^ right;
  case Reduction::minimum:
  case Reduction::maximum:
    if (nan32(left)) {
      return nan32(right) ? canonical : right;
    }
    if (nan32(right)) {
      return left;
    }
    // Negative zero immediately precedes positive zero.
    return ((order_key(left) < order_key(right)) == (op == Reduction::minimum))
        ? left : right;
  default:
    throw std::invalid_argument("invalid floating reduction");
  }
}

uint32_t widen(LaneType type, uint16_t bits) {
  if (type == LaneType::bf16) {
    auto value = uint32_t{bits} << 16;
    return nan32(value) ? (value | canonical) : value;
  }
  const auto sign = uint32_t{bits & 0x8000u} << 16;
  uint32_t fraction = bits & 0x3ff;
  unsigned exponent = (bits >> 10) & 31;
  if (exponent == 31) {
    auto special = fraction ? canonical : infinity;
    return sign | special | (fraction << 13);
  }
  if (exponent) {
    return sign | ((exponent + 112) << 23) | (fraction << 13);
  }
  if (!fraction) {
    return sign;
  }
  unsigned biased = 113;
  while (fraction < 1024) {
    fraction <<= 1;
    --biased;
  }
  return sign | (biased << 23) | ((fraction - 1024) << 13);
}

uint16_t narrow(LaneType type, uint32_t bits) {
  if (type == LaneType::bf16) {
    return nan32(bits) ? 0x7fc0 : round_nearest(bits, 16);
  }
  if (nan32(bits)) {
    return 0x7e00;
  }
  const auto sign = (bits >> 16) & 0x8000;
  const auto magnitude = bits & ~negative;
  const auto exponent = magnitude >> 23;
  if (exponent > 142) {
    return sign | 0x7c00;
  }
  // FP16 results below the normal range flush before rounding, even
  // though denormal inputs were admitted at full precision.
  if (exponent < 113) {
    return sign;
  }
  return sign | round_nearest(magnitude - (112u << 23), 13);
}

template <typename T>
T integer(Reduction op, T left, T right) {
  constexpr T sign = T{1} << (8 * sizeof(T) - 1);
  switch (op) {
  case Reduction::add:
    return left + right;
  case Reduction::bit_xor:
    return left ^ right;
  case Reduction::minimum:
    return (left ^ sign) < (right ^ sign) ? left : right;
  case Reduction::maximum:
    return (left ^ sign) > (right ^ sign) ? left : right;
  default:
    throw std::invalid_argument("invalid integer reduction");
  }
}

template <typename T>
T value(const Block& bytes, size_t offset) {
  T result = 0;
  for (unsigned i = 0; i < sizeof(T); ++i) {
    result |= static_cast<T>(bytes[offset + i]) << (8 * i);
  }
  return result;
}

template <typename T, typename F>
Block map(const Block& left, const Block& right, F operation) {
  Block output{};
  for (size_t i = 0; i < output.size(); i += sizeof(T)) {
    T result = operation(value<T>(left, i), value<T>(right, i));
    for (unsigned j = 0; j < sizeof(T); ++j) {
      output[i + j] = static_cast<uint8_t>(result >> (8 * j));
    }
  }
  return output;
}

} // namespace

Block reduce(LaneType type, Reduction op, const Block& left, const Block& right) {
  switch (type) {
  case LaneType::int64:
    return map<uint64_t>(left, right, [op](auto a, auto b) {
      return integer(op, a, b);
    });
  case LaneType::fp32:
    return map<uint32_t>(left, right, [op](auto a, auto b) {
      return combine(op, a, b);
    });
  case LaneType::fp16:
  case LaneType::bf16:
    return map<uint16_t>(left, right, [type, op](auto a, auto b) {
      return narrow(type, combine(op, widen(type, a), widen(type, b)));
    });
  default:
    if (static_cast<unsigned>(type) > 7) {
      throw std::invalid_argument("invalid collective lane type");
    }
    return map<uint32_t>(left, right, [op](auto a, auto b) {
      return integer(op, a, b);
    });
  }
}

bool has_nan(LaneType type, const Block& data) {
  if (type == LaneType::fp32) {
    for (size_t i = 0; i < data.size(); i += 4) {
      if (nan32(value<uint32_t>(data, i))) {
        return true;
      }
    }
  } else if (type == LaneType::fp16 || type == LaneType::bf16) {
    unsigned limit = type == LaneType::fp16 ? 0x7c00 : 0x7f80;
    for (size_t i = 0; i < data.size(); i += 2) {
      if ((value<uint16_t>(data, i) & 0x7fffu) > limit) {
        return true;
      }
    }
  } else if (static_cast<unsigned>(type) > 7) {
    throw std::invalid_argument("invalid collective lane type");
  }
  return false;
}

} // namespace vortex::b2::noc
