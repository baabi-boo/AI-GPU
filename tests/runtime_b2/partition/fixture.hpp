// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../check.hpp"
#include <aigpu/partition.hpp>

#include <algorithm>
#include <atomic>
#include <future>
#include <thread>

namespace fixture {

using namespace aigpu::b2;
using namespace aigpu::b2::partition;
using namespace std::chrono_literals;

inline Device device(std::uint32_t index = 0) {
  return {index / 2, index % 2, {0x33, 0xf0, 0xaa, UINT64_C(0x8000000000004108)}, 4096, 100};
}

inline Tenant account(std::uint64_t id = 1) {
  return {id, Budget::unlimited()};
}

inline Request pick(std::uint32_t ordinal = any_device) {
  Request request;
  request.device = ordinal;
  request.units = {1, 1, 1, 1};
  request.execution = {1, 128, 65536, 4096, 256, 4096, 4096, 32};
  request.bandwidth_units = 10;
  return request;
}

inline Fabric pair(std::size_t packets = 32, std::size_t staging = 1 << 20) {
  return Fabric({device(0), device(1)}, {account(), account(2)},
                {{0, 1, packets, staging}, {1, 0, packets, staging}, {1, 1, packets, staging}});
}

inline Command hold(checks::Gate& gate) {
  return Command::host("hold", {}, [&gate](Arguments&) { gate.hold(); });
}

inline void verify(const Stream& stream, Buffer data, std::uint8_t byte) {
  CHECK(stream.download(data).get() == std::vector<std::uint8_t>(data.size(), byte));
}

template <typename Function>
void until(Function condition) {
  const auto end = std::chrono::steady_clock::now() + 5s;
  while (!condition()) {
    CHECK(std::chrono::steady_clock::now() < end);
    std::this_thread::yield();
  }
}

} // namespace fixture
