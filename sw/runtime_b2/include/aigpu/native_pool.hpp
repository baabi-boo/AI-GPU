// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/native.hpp>

namespace aigpu::b2::native {

namespace impl {
struct PoolState;
struct PipelineState;
}

struct PoolOptions {
  std::size_t page_bytes = 4096;
  std::size_t heap_bytes = 4 * 1024 * 1024;
  std::size_t capacity = 256 * 1024 * 1024;
  std::size_t idle_limit = 16 * 1024 * 1024;
  Placement placement = Placement::regular;
};

struct HeapInfo {
  std::uint64_t id;
  std::size_t bytes;
  std::size_t free_bytes;
  std::size_t largest_free;
  std::size_t allocations;
};

struct PoolStats {
  std::size_t heaps = 0;
  std::size_t backing_bytes = 0;
  std::size_t capacity_bytes = 0;
  std::size_t idle_bytes = 0;
  std::size_t live_buffers = 0;
  std::size_t requested_bytes = 0;
  std::size_t charged_bytes = 0;
  std::size_t peak_requested = 0;
  std::size_t peak_charged = 0;
  std::size_t peak_capacity = 0;
  std::uint64_t allocations = 0;
  std::uint64_t heap_allocations = 0;
  std::uint64_t evictions = 0;
};

struct LeaseInfo {
  std::uint64_t id;
  std::uint64_t heap_id;
  std::uint64_t address;
  std::size_t requested_bytes;
  std::size_t charged_bytes;
};

/// Power-of-two page allocator for real device memory. The capacity is a limit
/// on usable heap bytes. Each heap requests up to page_bytes - 1 extra bytes
/// to align its first page. Reused storage is uninitialized.
class PagePool final {
public:
  explicit PagePool(Device device, PoolOptions options = {});
  Device device() const;
  PoolOptions options() const;
  PoolStats stats() const;
  std::vector<HeapInfo> heaps() const;

  /// Allocation collects completed native payloads on all device queues.
  Buffer allocate(std::size_t bytes) const;
  bool owns(const Buffer& buffer) const noexcept;
  LeaseInfo describe(const Buffer& buffer) const;

  /// Release whole idle heaps, returning the reduction in usable capacity.
  std::size_t trim(std::size_t keep_idle = 0) const;

private:
  impl::PoolState& checked() const;
  std::shared_ptr<impl::PoolState> state_;
};

struct Scratch {
  std::string name;
  std::size_t bytes;
  std::size_t alignment = 256;
};

struct ScratchArg {
  std::size_t slot;
  std::size_t offset;
  Mode mode;
};

/// Permanent addresses are bound through Params. Each scratch argument binds
/// one additional address field. Its first use must initialize the full slot.
struct Stage {
  Kernel kernel;
  Geometry geometry;
  Params params;
  std::vector<ScratchArg> scratch;
};

struct PlacementInfo {
  Scratch slot;
  std::size_t offset;
  std::size_t first_stage;
  std::size_t last_stage;
};

struct Workspace {
  std::vector<PlacementInfo> placements;
  std::size_t bytes = 0;
  std::size_t alignment = 1;
  std::size_t sum_bytes = 0;
  std::size_t peak_live = 0;
};

/// Immutable CP batch with shared workspace planning. Slots can reuse bytes
/// only across disjoint stage lifetimes. The batch retains its bound workspace.
class Pipeline final {
public:
  Pipeline(std::vector<Scratch> slots, std::vector<Stage> stages);
  Device device() const;
  Workspace workspace() const;
  std::size_t size() const;
  Stage stage(std::size_t index) const;
  Batch bind(Buffer storage) const;
  Batch bind(const PagePool& pool) const;

private:
  friend class Bridge;
  const impl::PipelineState& checked() const;
  std::shared_ptr<const impl::PipelineState> state_;
};

} // namespace aigpu::b2::native
