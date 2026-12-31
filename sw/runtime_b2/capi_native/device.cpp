// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

namespace {

native::QueueOptions queue_options(const aigpuNativeQueueOptions* options) {
  if (!options) {
    return {};
  }
  check_options(*options);
  const auto priority = choice(options->priority, Priority::high, "unknown queue priority");
  return {priority, flag(options->profiling), options->capacity, options->staging_bytes};
}

} // namespace

aigpuResult aigpuNativeDeviceCount(uint32_t* count) {
  return invoke([&] {
    auto& result = output(count);
    result = native::Device::count();
  });
}

aigpuResult aigpuNativeDeviceOpen(const char* driver, uint32_t ordinal, aigpuNativeDevice* device) {
  return create<native::Device>(device, [&] {
    return native::Device::open(label(driver), ordinal);
  });
}

aigpuResult aigpuNativeDeviceGetInfo(aigpuNativeDevice device, aigpuNativeDeviceInfo* info) {
  return invoke([&] {
    const auto owner = get<native::Device>(device);
    const auto caps = owner->capabilities();
    output(info) = {owner->ordinal(), caps.version, caps.isa, caps.xlen,
                    caps.threads, caps.warps, caps.cores, caps.clusters,
                    caps.cores_per_socket, caps.issue_width, caps.line_bytes,
                    caps.banks, caps.bank_bytes, caps.global_bytes, caps.local_bytes,
                    caps.clock_mhz, caps.peak_mb_per_second, caps.vm, caps.pinned_bytes};
  });
}

aigpuResult aigpuNativeDeviceMemory(aigpuNativeDevice device, aigpuNativeMemoryInfo* info) {
  return invoke([&] {
    auto& result = output(info);
    const auto memory = get<native::Device>(device)->memory_info();
    result = {memory.free, memory.used, memory.pinned_free};
  });
}

aigpuResult aigpuNativeDeviceCollect(aigpuNativeDevice device, size_t* retired) {
  return invoke([&] {
    auto& result = output(retired);
    result = get<native::Device>(device)->collect();
  });
}

aigpuResult aigpuNativeQueueOptionsInit(aigpuNativeQueueOptions* options) {
  return invoke([&] {
    const native::QueueOptions defaults;
    output(options) = {sizeof(aigpuNativeQueueOptions), static_cast<aigpuPriority>(defaults.priority),
                       defaults.profiling, defaults.capacity, defaults.staging_bytes};
  });
}

aigpuResult aigpuNativeQueueCreate(aigpuNativeDevice device, const aigpuNativeQueueOptions* options,
                                   aigpuNativeQueue* queue) {
  return create<native::Queue>(queue, [&] {
    return get<native::Device>(device)->queue(queue_options(options));
  });
}

aigpuResult aigpuNativeQueueGetStats(aigpuNativeQueue queue, aigpuNativeQueueStats* stats) {
  return invoke([&] {
    auto& result = output(stats);
    const auto value = get<native::Queue>(queue)->stats();
    result = {value.submitted, value.retired, value.failed, value.launches, value.batches,
              value.host_to_device, value.device_to_host, value.device_to_device, value.filled,
              value.in_flight, value.staging_bytes, value.peak_in_flight, value.peak_staging_bytes};
  });
}

aigpuResult aigpuNativeQueueFlush(aigpuNativeQueue queue) {
  return invoke([&] {
    get<native::Queue>(queue)->flush();
  });
}

aigpuResult aigpuNativeQueueFinish(aigpuNativeQueue queue) {
  return invoke([&] {
    get<native::Queue>(queue)->finish();
  });
}
