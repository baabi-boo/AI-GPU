// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "common.hpp"

namespace aigpu::ccl::detail {

/// Reduction packets carry two little-endian binary64 values per element.
/// Sums use a correction, products a separate exponent, extrema a zero tail.
constexpr std::size_t accumulator_bytes = 16;

void lift(const Request& request, const std::uint8_t* values, std::size_t count,
          std::uint8_t* destination);
void validate_packet(Reduction reduction, const std::uint8_t* packet, std::size_t count);
void combine(Reduction reduction, const std::uint8_t* packet, std::size_t count,
             std::uint8_t* destination);
std::size_t publish(const Request& request, Rank ranks, const std::uint8_t* packet,
                    std::size_t count, std::uint8_t* destination);

} // namespace aigpu::ccl::detail
