// SPDX-License-Identifier: Apache-2.0
#include "number.hpp"
#include <aigpu/ccl/detail/accumulator.hpp>

#include <cmath>

namespace aigpu::ccl {
namespace {

static_assert(sizeof(double) == 8 && std::numeric_limits<double>::is_iec559);
static_assert(std::numeric_limits<float>::is_iec559);

using wire::Accumulator;
static_assert(detail::accumulator_bytes == Accumulator::bytes);

class Scalar final {
public:
  explicit Scalar(Type type)
      : scalar_(type) {
    detail::require(scalar_.width(), Code::invalid_argument, "unknown collective scalar type");
  }

  float read(const std::uint8_t* bytes) const {
    float value = 0;
    detail::require(scalar_.read(bytes, value), Code::non_finite, "nonfinite collective input");
    return value;
  }

  bool write(double value, Overflow overflow, std::uint8_t* output) const {
    const auto status = scalar_.write(value, overflow, output);
    detail::require(status != wire::Conversion::non_finite, Code::non_finite,
                    "invalid collective result");
    detail::require(status != wire::Conversion::overflow, Code::overflow,
                    "collective result exceeds output range");
    return status == wire::Conversion::saturated;
  }

  std::size_t width() const noexcept {
    return scalar_.width();
  }

private:
  wire::Scalar scalar_;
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
    Accumulator::lift(value, request.reduction).store_at(destination + i * accumulator_bytes);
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
