// SPDX-License-Identifier: Apache-2.0
#include "number.hpp"
#include <aigpu_quant/formats.hpp>

#include <cmath>
#include <cstring>

namespace aigpu::ccl {
namespace {

static_assert(sizeof(double) == 8 && std::numeric_limits<double>::is_iec559);
static_assert(std::numeric_limits<float>::is_iec559);

std::uint64_t load(const std::uint8_t* bytes, std::size_t width) {
  std::uint64_t value = 0;
  for (std::size_t i = 0; i < width; ++i) {
    value |= std::uint64_t(bytes[i]) << (8 * i);
  }
  return value;
}

void store(std::uint8_t* bytes, std::size_t width, std::uint64_t value) {
  for (std::size_t i = 0; i < width; ++i) {
    bytes[i] = static_cast<std::uint8_t>(value >> (8 * i));
  }
}

double read_double(const std::uint8_t* bytes) {
  const auto bits = load(bytes, 8);
  double value;
  std::memcpy(&value, &bits, sizeof(value));
  return value;
}

std::uint64_t bits(double value) {
  std::uint64_t encoded;
  std::memcpy(&encoded, &value, sizeof(encoded));
  return encoded;
}

quant::Format format(Type type) {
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
  default:
    throw Error(Code::invalid_argument, "unknown collective scalar type");
  }
}

// Binary64 to the requested encoding in a single rounding step. Passing
// an accumulator through binary32 first can move a result onto a midpoint.
std::uint32_t rounded(std::uint64_t significand, unsigned shift) {
  if (shift > 53) {
    return 0;
  }
  const std::uint64_t half = std::uint64_t(1) << (shift - 1);
  const auto remainder = significand & ((half << 1) - 1);
  const auto quotient = significand >> shift;
  const bool up = remainder > half || (remainder == half && (quotient & 1));
  return static_cast<std::uint32_t>(quotient + up);
}

std::uint32_t finite_code(double value, quant::Encoding code) {
  if (code.integer()) {
    const auto magnitude = std::abs(value);
    auto integer = static_cast<std::uint32_t>(magnitude);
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
  constexpr std::uint64_t implicit = std::uint64_t(1) << 52;
  const auto mantissa = (raw & (implicit - 1)) | implicit;
  int biased = exponent - 1023 + code.bias;
  unsigned shift = 52 - code.fraction;
  if (biased < 1) {
    shift += 1 - biased;
    biased = 1;
  }
  const auto leading = static_cast<std::uint32_t>(biased - 1) << code.fraction;
  return sign | (leading + rounded(mantissa, shift));
}

class Scalar final {
public:
  explicit Scalar(Type type)
      : format_(format(type))
      , encoding_(quant::encoding(format_))
      , width_(element_bytes(type)) {}

  float read(const std::uint8_t* bytes) const {
    float value = 0;
    const auto encoded = static_cast<std::uint32_t>(load(bytes, width_));
    detail::require(quant::decode(encoded, format_, value) == kernels::Status::ok,
                    Code::non_finite, "nonfinite collective input");
    return value;
  }

  bool write(double value, Overflow overflow, std::uint8_t* output) const {
    detail::require(!std::isnan(value), Code::non_finite, "invalid collective result");
    const double limit = encoding_.integer() && value < 0 ? 128 : encoding_.max_value;
    const bool saturated = std::abs(value) > limit;
    if (saturated) {
      detail::require(overflow == Overflow::saturate, Code::overflow,
                      "collective result exceeds output range");
      value = std::copysign(limit, value);
    }
    store(output, width_, finite_code(value, encoding_));
    return saturated;
  }

  std::size_t width() const noexcept {
    return width_;
  }

private:
  quant::Format format_;
  quant::Encoding encoding_;
  std::size_t width_;
};

struct Accumulator {
  double high = 0;
  double low = 0;

  static Accumulator read(const std::uint8_t* bytes) {
    return {read_double(bytes), read_double(bytes + 8)};
  }

  void store_at(std::uint8_t* bytes) const {
    store(bytes, 8, bits(high));
    store(bytes + 8, 8, bits(low));
  }

  bool valid(Reduction reduction) const {
    if (!std::isfinite(high) || !std::isfinite(low)) {
      return false;
    }
    if (reduction == Reduction::product) {
      if (high == 0) {
        return low == 0;
      }
      return std::abs(high) >= 0.5 && std::abs(high) < 1 && std::abs(low) <= max_ranks * 150
          && std::trunc(low) == low;
    }
    const auto largest = static_cast<double>(std::numeric_limits<float>::max());
    if (reduction == Reduction::minimum || reduction == Reduction::maximum) {
      return low == 0 && std::abs(high) <= largest;
    }
    return std::abs(high) <= max_ranks * largest && std::abs(low) <= max_ranks * largest;
  }

  void add(double value) {
    const auto combined = high + value;
    if (std::abs(high) >= std::abs(value)) {
      low += (high - combined) + value;
    } else {
      low += (value - combined) + high;
    }
    high = combined;
  }

  void product(double value, double exponent) {
    int adjustment = 0;
    high = std::frexp(value, &adjustment);
    low = high == 0 ? 0 : exponent + adjustment;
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
      if (incoming.high < high || (incoming.high == high && std::signbit(incoming.high))) {
        high = incoming.high;
      }
      break;
    case Reduction::maximum:
      if (incoming.high > high || (incoming.high == high && !std::signbit(incoming.high))) {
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
        return std::copysign(std::numeric_limits<double>::infinity(), high);
      }
      if (low < -149) {
        return std::copysign(0.0, high);
      }
      return std::ldexp(high, static_cast<int>(low));
    case Reduction::minimum:
    case Reduction::maximum:
      return high;
    }
    throw Error(Code::invalid_argument, "unknown collective reduction");
  }
};

} // namespace

Bytes encode(Type type, const std::vector<float>& values, Overflow overflow) {
  detail::require(overflow <= Overflow::reject, Code::invalid_argument, "invalid overflow policy");
  const Scalar scalar(type);
  Bytes output(detail::addressable(detail::multiply(scalar.width(), values.size())));
  for (std::size_t i = 0; i < values.size(); ++i) {
    detail::require(std::isfinite(values[i]), Code::non_finite, "nonfinite collective input");
    scalar.write(values[i], overflow, output.data() + i * scalar.width());
  }
  return output;
}

std::vector<float> decode(Type type, const void* input, std::size_t bytes) {
  const Scalar scalar(type);
  detail::end_address(input, bytes);
  detail::require(bytes % scalar.width() == 0, Code::invalid_shape, "incomplete collective scalar");
  const auto count = bytes / scalar.width();
  detail::addressable(detail::multiply(count, sizeof(float)));
  std::vector<float> values(count);
  auto* data = static_cast<const std::uint8_t*>(input);
  for (std::size_t i = 0; i < count; ++i) {
    values[i] = scalar.read(data + i * scalar.width());
  }
  return values;
}

std::vector<float> decode(Type type, const Bytes& input) {
  return decode(type, input.data(), input.size());
}

namespace detail {

void lift(const Request& request, const std::uint8_t* values, std::size_t count,
          std::uint8_t* destination) {
  const Scalar scalar(request.type);
  for (std::size_t i = 0; i < count; ++i) {
    const auto value = scalar.read(values + i * scalar.width());
    Accumulator element{value, 0};
    if (request.reduction == Reduction::product) {
      element.product(value, 0);
    }
    element.store_at(destination + i * accumulator_bytes);
  }
}

void validate_packet(Reduction reduction, const std::uint8_t* packet, std::size_t count) {
  for (std::size_t i = 0; i < count; ++i) {
    const auto value = Accumulator::read(packet + i * accumulator_bytes);
    require(value.valid(reduction), Code::corrupt_message, "invalid reduction accumulator");
  }
}

void combine(Reduction reduction, const std::uint8_t* packet, std::size_t count,
             std::uint8_t* destination) {
  for (std::size_t i = 0; i < count; ++i) {
    auto* output = destination + i * accumulator_bytes;
    auto existing = Accumulator::read(output);
    existing.merge(reduction, Accumulator::read(packet + i * accumulator_bytes));
    require(existing.valid(reduction), Code::corrupt_message, "invalid reduction range");
    existing.store_at(output);
  }
}

std::size_t publish(const Request& request, Rank ranks, const std::uint8_t* packet,
                    std::size_t count, std::uint8_t* destination) {
  const Scalar scalar(request.type);
  std::size_t saturated = 0;
  for (std::size_t i = 0; i < count; ++i) {
    const auto value = Accumulator::read(packet + i * accumulator_bytes);
    saturated += scalar.write(value.value(request.reduction, ranks), request.overflow,
                              destination + i * scalar.width());
  }
  return saturated;
}

} // namespace detail
} // namespace aigpu::ccl
