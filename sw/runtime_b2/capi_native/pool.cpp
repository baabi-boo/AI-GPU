// SPDX-License-Identifier: Apache-2.0
#include "pool.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

namespace {

native::PoolOptions pool_options(const aigpuNativePoolOptions* options) {
  if (!options) {
    return {};
  }
  check_options(*options);
  return {options->page_bytes, options->heap_bytes, options->capacity,
          options->idle_limit, placement(options->placement)};
}

} // namespace

aigpuResult aigpuNativePoolOptionsInit(aigpuNativePoolOptions* options) {
  return invoke([&] {
    const native::PoolOptions defaults;
    output(options) = {sizeof(aigpuNativePoolOptions), defaults.page_bytes,
                       defaults.heap_bytes, defaults.capacity, defaults.idle_limit,
                       static_cast<aigpuPlacement>(defaults.placement)};
  });
}

aigpuResult aigpuNativePoolCreate(aigpuNativeDevice device, const aigpuNativePoolOptions* options,
                                  aigpuNativePool* pool) {
  return create<native::PagePool>(pool, [&] {
    return native::PagePool(*get<native::Device>(device), pool_options(options));
  });
}

aigpuResult aigpuNativePoolGetStats(aigpuNativePool pool, aigpuNativePoolStats* stats) {
  return invoke([&] {
    const auto view = get<native::PagePool>(pool)->stats();
    output(stats) = {view.heaps, view.backing_bytes, view.capacity_bytes, view.idle_bytes,
                     view.live_buffers, view.requested_bytes, view.charged_bytes,
                     view.peak_requested, view.peak_charged, view.peak_capacity,
                     view.allocations, view.heap_allocations, view.evictions};
  });
}

aigpuResult aigpuNativePoolAllocate(aigpuNativePool pool, size_t bytes, aigpuNativeBuffer* buffer) {
  return create<native::Buffer>(buffer, [&] {
    return get<native::PagePool>(pool)->allocate(bytes);
  });
}

aigpuResult aigpuNativePoolOwns(aigpuNativePool pool, aigpuNativeBuffer buffer, uint32_t* owns) {
  return invoke([&] {
    output(owns) = get<native::PagePool>(pool)->owns(*get<native::Buffer>(buffer));
  });
}

aigpuResult aigpuNativePoolLease(aigpuNativePool pool, aigpuNativeBuffer buffer,
                                 aigpuNativeLeaseInfo* info) {
  return invoke([&] {
    const auto lease = get<native::PagePool>(pool)->describe(*get<native::Buffer>(buffer));
    output(info) = {lease.id, lease.heap_id, lease.address,
                    lease.requested_bytes, lease.charged_bytes};
  });
}

aigpuResult aigpuNativePoolTrim(aigpuNativePool pool, size_t keep_idle, size_t* reclaimed) {
  return invoke([&] {
    auto& result = output(reclaimed);
    result = get<native::PagePool>(pool)->trim(keep_idle);
  });
}

aigpuResult aigpuNativePoolHeaps(aigpuNativePool pool, aigpuNativeHeaps* heaps, size_t* count) {
  return snapshot<NativeHeaps>(heaps, count, [&] {
    return get<native::PagePool>(pool)->heaps();
  });
}

aigpuResult aigpuNativeHeapsGet(aigpuNativeHeaps heaps, size_t position, aigpuNativeHeapInfo* info) {
  return invoke([&] {
    const auto owner = get<NativeHeaps>(heaps);
    const auto& heap = at(*owner, position);
    output(info) = {heap.id, heap.bytes, heap.free_bytes, heap.largest_free, heap.allocations};
  });
}
