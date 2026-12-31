// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "state.hpp"
#include <aigpu/native_pool.hpp>

namespace aigpu::b2::native::impl {

inline bool power_of_two(std::size_t value) {
  return value && !(value & (value - 1));
}

inline std::size_t round_up(std::size_t value, std::size_t alignment) {
  return checked_add(value, alignment - 1) & ~(alignment - 1);
}

struct Block {
  std::size_t offset;
  std::size_t node;
  std::uint8_t order;
};

class Heap final {
public:
  Heap(Device device, const PoolOptions& options, std::size_t bytes, std::uint64_t id);

  HeapInfo info() const noexcept;
  Block acquire(std::uint8_t order) noexcept;
  void release(Block block) noexcept;

  const std::uint64_t id;
  const std::size_t page_bytes;
  const std::size_t backing_bytes;
  Buffer storage;

private:
  void propagate(std::size_t node, std::uint8_t order) noexcept;

  // Each node stores one plus the largest free order in its subtree, or
  // zero when full. Coalescing and release never allocate host metadata.
  std::vector<std::uint8_t> tree_;
  std::uint8_t height_ = 0;
  std::size_t live_ = 0;
  std::size_t available_;
};

struct Lease {
  ~Lease();

  std::shared_ptr<PoolState> pool;
  Heap* heap = nullptr;
  Block block{};
  LeaseInfo info{};
};

struct PoolState {
  PoolState(Device device, PoolOptions options);
  Buffer allocate(std::shared_ptr<Lease> lease, std::size_t bytes);
  void release(const Lease& lease) noexcept;
  std::size_t trim(std::size_t keep_idle) noexcept;

  Device device;
  PoolOptions options;
  std::mutex mutex;
  std::list<Heap> heaps;
  PoolStats stats;

private:
  Heap* choose(std::size_t extent);
  Heap* grow(std::size_t extent);
};

} // namespace aigpu::b2::native::impl
