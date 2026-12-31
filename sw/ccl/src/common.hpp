// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/types.hpp>
#include <algorithm>
#include <limits>
#include <type_traits>

namespace aigpu::ccl::detail {

inline void require(bool condition, Code code, const char* message) {
  if (!condition) {
    throw Error(code, message);
  }
}

inline void invariant(bool condition, const char* message) {
  require(condition, Code::internal_error, message);
}

inline void rank_count(Rank ranks) {
  require(ranks > 0 && ranks <= max_ranks, Code::invalid_rank,
          "communicator size outside supported rank range");
}

inline void check_rank(Rank rank, Rank ranks) {
  require(rank < ranks, Code::invalid_rank, "rank outside communicator");
}

template <typename T>
T add(T first, T second) {
  static_assert(std::is_unsigned_v<T>);
  require(second <= std::numeric_limits<T>::max() - first, Code::overflow,
          "collective sum overflow");
  return first + second;
}

template <typename T>
T multiply(T first, T second) {
  static_assert(std::is_unsigned_v<T>);
  require(!first || second <= std::numeric_limits<T>::max() / first, Code::overflow,
          "collective product overflow");
  return first * second;
}

template <typename T>
T divide_up(T value, T divisor) {
  static_assert(std::is_unsigned_v<T>);
  invariant(divisor != 0, "zero divisor");
  return value / divisor + (value % divisor != 0);
}

inline std::size_t addressable(std::size_t bytes) {
  require(bytes <= PTRDIFF_MAX, Code::overflow, "collective range exceeds addressable bytes");
  return bytes;
}

inline std::uintptr_t end_address(const void* address, std::size_t bytes) {
  require(address || !bytes, Code::invalid_argument, "missing collective storage");
  addressable(bytes);
  const auto begin = reinterpret_cast<std::uintptr_t>(address);
  require(bytes <= UINTPTR_MAX - begin, Code::overflow, "collective buffer address wraps");
  return begin + bytes;
}

} // namespace aigpu::ccl::detail
