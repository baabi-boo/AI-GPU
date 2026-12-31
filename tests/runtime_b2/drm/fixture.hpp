// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../check.hpp"
#include <aigpu/drm_program.hpp>
#include <aigpu/graph.hpp>

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <cstring>
#include <thread>

namespace test {

namespace b2 = aigpu::b2;
using namespace b2::drm;
using b2::Code;
using b2::Mode;
using Bytes = std::vector<std::uint8_t>;

inline std::atomic<unsigned long> count{0};
constexpr std::size_t page = DRM_AIGPU_PAGE_BYTES;

#define VERIFY(...) do { ++::test::count; CHECK((__VA_ARGS__)); } while (false)
#define REJECT(code, ...) do { ++::test::count; THROWS(code, (__VA_ARGS__)); } while (false)

template <typename F>
Progress rejects(int expected, F function, const char* file, int line) {
  try {
    function();
  } catch (const DriverError& error) {
    ++count;
    if (error.status() != expected) {
      std::fprintf(stderr, "expected %d, saw %s\n", expected, error.what());
      checks::failed(file, line, "wrong driver status");
    }
    return error.progress();
  }
  checks::failed(file, line, "missing driver error");
}

#define DRIVER_ERROR(status, ...) ::test::rejects(status, [&] { __VA_ARGS__; }, __FILE__, __LINE__)

inline int pass(const char* suite) {
  std::printf("runtime_b2 DRM %s: %lu checks PASS\n", suite, count.load());
  return 0;
}

inline drm_aigpu_resources resources() {
  return {0x5555, 255, 255, UINT64_MAX, 8ULL << 30, 4ULL << 30};
}

inline MockDevice device() {
  return MockDevice::create(resources(), 4);
}

inline ag_placement request(std::uint32_t lanes = 4, std::uint64_t local = 4 << 20,
                            std::uint64_t system = 4 << 20, std::uint64_t required = 0) {
  return {0, required, local, system, lanes, AG_ANY_SLICE};
}

inline Lease reserve(FaultPolicy policy = FaultPolicy::manual) {
  return device().open(100).reserve(request(), policy);
}

inline Bytes data(std::size_t size, std::uint32_t seed = 1234) {
  Bytes result(size);
  for (auto& cell : result) {
    seed = seed * 1664525U + 1013904223U;
    cell = static_cast<std::uint8_t>(seed >> 24);
  }
  return result;
}

inline std::uint64_t word(const Region& region) {
  auto input = region.slice(0, 8).read();
  std::uint64_t result = 0;
  for (std::size_t i = 0; i < 8; ++i) {
    result |= std::uint64_t(input[i]) << (8 * i);
  }
  return result;
}

inline void fill(const Region& region, std::uint8_t value) {
  region.fill(&value, sizeof(value));
}

inline void write(const Region& region, const Bytes& values) {
  region.write(values.data(), values.size());
}

} // namespace test
