// SPDX-License-Identifier: Apache-2.0
#include "heap.hpp"

namespace aigpu::b2::native {
namespace impl {

PoolState::PoolState(Device device, PoolOptions options)
    : device(std::move(device))
    , options(options) {
  const auto caps = this->device.capabilities();
  require(power_of_two(options.page_bytes) && options.page_bytes >= caps.line_bytes,
          Code::invalid_argument, "native pool pages must cover a cache line");
  require(power_of_two(options.heap_bytes) && options.heap_bytes >= options.page_bytes,
          Code::invalid_argument, "native heap requires a power-of-two number of pages");
  require(options.capacity >= options.heap_bytes && options.capacity % options.page_bytes == 0,
          Code::invalid_argument, "invalid native pool capacity");
  require(options.capacity <= caps.global_bytes, Code::out_of_range, "pool exceeds device capacity");
  require(options.placement == Placement::regular || options.placement == Placement::physical,
          Code::invalid_argument, "invalid native pool placement");
}

Heap* PoolState::choose(std::size_t extent) {
  Heap* best = nullptr;
  std::size_t smallest = 0;
  for (auto& heap : heaps) {
    const auto info = heap.info();
    if (info.largest_free >= extent && (!best || info.largest_free < smallest)) {
      best = &heap;
      smallest = info.largest_free;
      if (smallest == extent) {
        break;
      }
    }
  }
  return best;
}

Heap* PoolState::grow(std::size_t extent) {
  const auto room = options.capacity - stats.capacity_bytes + stats.idle_bytes;
  require(extent <= room, Code::out_of_memory, "native pool is full or fragmented");
  auto bytes = std::max(extent, options.heap_bytes);
  if (bytes > room) {
    bytes = extent;
  }
  require(stats.heap_allocations < UINT64_MAX, Code::out_of_range, "native heap id exhausted");
  trim(room - bytes);
  const auto backing = checked_add(bytes, options.page_bytes - 1);
  const auto after = checked_add(stats.backing_bytes, backing);
  auto& heap = heaps.emplace_back(device, options, bytes, stats.heap_allocations + 1);
  ++stats.heaps;
  ++stats.heap_allocations;
  stats.backing_bytes = after;
  stats.idle_bytes += bytes;
  stats.capacity_bytes += bytes;
  stats.peak_capacity = std::max(stats.peak_capacity, stats.capacity_bytes);
  return &heap;
}

Buffer PoolState::allocate(std::shared_ptr<Lease> lease, std::size_t bytes) {
  require(bytes > 0, Code::invalid_argument, "empty native pool allocation");
  require(bytes <= options.capacity, Code::out_of_memory, "request exceeds native pool capacity");
  std::size_t extent = options.page_bytes;
  std::uint8_t order = 0;
  while (extent < bytes) {
    require(extent <= options.capacity / 2, Code::out_of_memory, "no fitting native buddy order");
    extent *= 2;
    ++order;
  }

  // Queue retirement drops pool references. Always take the device lock
  // before the allocator mutex, including the path that grows a heap.
  Lock admission(*Access::state(device));
  device.collect();
  std::lock_guard<std::mutex> lock(mutex);
  require(stats.allocations < UINT64_MAX, Code::out_of_range, "native lease id exhausted");
  auto* heap = choose(extent);
  if (!heap) {
    heap = grow(extent);
  }
  if (heap->info().allocations == 0) {
    stats.idle_bytes -= heap->storage.size();
  }

  lease->block = heap->acquire(order);
  lease->heap = heap;
  auto view = heap->storage.slice(lease->block.offset, bytes);
  lease->info = {++stats.allocations, heap->id, view.address(), bytes, extent};
  ++stats.live_buffers;
  stats.requested_bytes += bytes;
  stats.charged_bytes += extent;
  stats.peak_requested = std::max(stats.peak_requested, stats.requested_bytes);
  stats.peak_charged = std::max(stats.peak_charged, stats.charged_bytes);
  return Access::pooled(std::move(view), std::move(lease));
}

void PoolState::release(const Lease& lease) noexcept {
  std::lock_guard<std::mutex> lock(mutex);
  lease.heap->release(lease.block);
  --stats.live_buffers;
  stats.requested_bytes -= lease.info.requested_bytes;
  stats.charged_bytes -= lease.info.charged_bytes;
  if (lease.heap->info().allocations == 0) {
    stats.idle_bytes += lease.heap->storage.size();
    trim(options.idle_limit);
  }
}

std::size_t PoolState::trim(std::size_t keep_idle) noexcept {
  const auto initial = stats.capacity_bytes;
  auto it = heaps.begin();
  while (it != heaps.end() && stats.idle_bytes > keep_idle) {
    const auto info = it->info();
    if (info.allocations) {
      ++it;
      continue;
    }
    --stats.heaps;
    ++stats.evictions;
    stats.capacity_bytes -= info.bytes;
    stats.idle_bytes -= info.bytes;
    stats.backing_bytes -= it->backing_bytes;
    it = heaps.erase(it);
  }
  return initial - stats.capacity_bytes;
}

} // namespace impl

PagePool::PagePool(Device device, PoolOptions options)
    : state_(std::make_shared<impl::PoolState>(std::move(device), options)) {}

impl::PoolState& PagePool::checked() const {
  return *impl::Access::valid(state_, "empty native page pool");
}

Device PagePool::device() const {
  return checked().device;
}

PoolOptions PagePool::options() const {
  return checked().options;
}

PoolStats PagePool::stats() const {
  auto& state = checked();
  std::lock_guard<std::mutex> lock(state.mutex);
  return state.stats;
}

std::vector<HeapInfo> PagePool::heaps() const {
  auto& state = checked();
  std::lock_guard<std::mutex> lock(state.mutex);
  std::vector<HeapInfo> heaps;
  heaps.reserve(state.heaps.size());
  for (const auto& heap : state.heaps) {
    heaps.push_back(heap.info());
  }
  return heaps;
}

Buffer PagePool::allocate(std::size_t bytes) const {
  auto lease = std::make_shared<impl::Lease>();
  lease->pool = state_;
  return checked().allocate(std::move(lease), bytes);
}

bool PagePool::owns(const Buffer& buffer) const noexcept {
  const auto& lease = impl::Access::lease(buffer);
  return state_ && lease && lease->pool == state_;
}

LeaseInfo PagePool::describe(const Buffer& buffer) const {
  checked();
  impl::require(owns(buffer), Code::wrong_context, "foreign native pool lease");
  return impl::Access::lease(buffer)->info;
}

std::size_t PagePool::trim(std::size_t keep_idle) const {
  auto& state = checked();
  state.device.collect();
  std::lock_guard<std::mutex> lock(state.mutex);
  return state.trim(keep_idle);
}

} // namespace aigpu::b2::native
