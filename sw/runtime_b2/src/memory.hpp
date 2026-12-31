// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "aigpu/runtime.hpp"

#include <atomic>
#include <condition_variable>
#include <list>
#include <memory>
#include <mutex>

namespace aigpu::b2::detail {

class Pool;

struct Span {
  std::size_t offset;
  std::size_t extent;
  bool free;
};

class Slab final {
public:
  static constexpr std::size_t alignment = 256;
  explicit Slab(std::size_t bytes);
  Slab(const Slab&) = delete;
  Slab& operator=(const Slab&) = delete;
  ~Slab();

  using Iterator = std::list<Span>::iterator;

  Iterator reserve(Iterator position, std::size_t bytes);
  void release(Iterator position) noexcept;
  bool idle() const noexcept;

  std::size_t size;
  std::list<Span> spans;
  std::uint8_t* bytes;
};

class Allocation final {
public:
  Allocation(std::shared_ptr<Pool> pool, std::size_t bytes);
  Allocation(const Allocation&) = delete;
  Allocation& operator=(const Allocation&) = delete;
  ~Allocation();

  std::uint8_t* data() const noexcept;
  bool active() const noexcept;
  void mark_retiring() noexcept;
  void release() noexcept;

  const std::shared_ptr<Pool> pool;
  const std::size_t size;
  std::uint64_t id = 0;

private:
  friend class Pool;
  std::atomic<bool> retiring_{false};
  Slab* slab_ = nullptr;
  Slab::Iterator position_;
};

class Pool final : public std::enable_shared_from_this<Pool> {
public:
  explicit Pool(const Options& options);
  std::shared_ptr<Allocation> allocate(std::size_t bytes);
  void release(Allocation& allocation) noexcept;
  PoolStats stats() const;
  void seal();
  bool sealed() const;
  void wait_sealed();
  std::size_t trim(std::size_t keep_bytes);

private:
  std::size_t trim_locked(std::size_t keep_bytes) noexcept;
  void grow(Allocation& allocation, std::size_t extent);

  std::size_t limit_;
  std::size_t normal_slab_;
  std::size_t cache_limit_;
  bool sealed_ = false;
  std::condition_variable stopped_;
  mutable std::mutex mutex_;
  std::list<Slab> slabs_;
  PoolStats stats_;
  std::uint64_t last_id_ = 0;
};

} // namespace aigpu::b2::detail
