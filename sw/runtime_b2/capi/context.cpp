// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

namespace aigpu::b2::capi {

Options options_from(const aigpuContextOptions* source) {
  if (!source) {
    return {};
  }
  check_options(*source);
  Options options;
  options.workers = source->workers;
  options.queue_capacity = source->queue_capacity;
  options.dependency_budget = source->dependency_budget;
  options.memory_limit = source->memory_limit;
  options.slab_size = source->slab_size;
  options.cache_limit = source->cache_limit;
  options.staging_limit = source->staging_limit;
  options.trace_capacity = source->trace_capacity;
  return options;
}

aigpuContextOptions context_options(const Options& value) {
  return {sizeof(aigpuContextOptions), value.workers, value.queue_capacity,
          value.dependency_budget, value.memory_limit, value.slab_size,
          value.cache_limit, value.staging_limit, value.trace_capacity};
}

aigpuPoolStats pool_stats(const PoolStats& value) {
  return {value.live_buffers, value.live_bytes, value.reserved_bytes,
          value.idle_bytes, value.peak_live_bytes, value.peak_reserved_bytes,
          value.slab_allocations, value.slab_evictions, value.reused_buffers};
}

} // namespace aigpu::b2::capi

aigpuResult aigpuContextOptionsInit(aigpuContextOptions* options) {
  return invoke([&] {
    output(options) = context_options({});
  });
}

aigpuResult aigpuContextCreateHost(const aigpuContextOptions* options, aigpuContext* context) {
  return create<SharedContext>(context, [&] {
    return std::make_shared<Context>(options_from(options));
  });
}

aigpuResult aigpuContextId(aigpuContext context, std::uint64_t* id) {
  return invoke([&] {
    output(id) = get<Context>(context)->id();
  });
}

aigpuResult aigpuContextClose(aigpuContext context) {
  return invoke([&] {
    get<Context>(context)->close();
  });
}

aigpuResult aigpuContextPoolStats(aigpuContext context, aigpuPoolStats* stats) {
  return invoke([&] {
    output(stats) = pool_stats(get<Context>(context)->pool_stats());
  });
}

aigpuResult aigpuContextQueueStats(aigpuContext context, aigpuQueueStats* stats) {
  return invoke([&] {
    const auto value = get<Context>(context)->queue_stats();
    output(stats) = {value.submitted, value.succeeded, value.failed, value.cancelled,
                     value.skipped, value.dropped_traces, value.running, value.outstanding,
                     value.peak_outstanding, value.dependencies, value.peak_dependencies};
  });
}

aigpuResult aigpuContextTrim(aigpuContext context, size_t keep_bytes, size_t* reclaimed) {
  return invoke([&] {
    auto& result = output(reclaimed);
    result = get<Context>(context)->trim(keep_bytes);
  });
}

aigpuResult aigpuContextSynchronize(aigpuContext context, uint64_t timeout_ns,
                                    aigpuCompletion* completion) {
  return invoke([&] {
    auto result = get<Context>(context)->synchronize_for(timeout(timeout_ns));
    return report(result, completion);
  });
}

aigpuResult aigpuStreamCreate(aigpuContext context, aigpuPriority priority, aigpuStream* stream) {
  return create<Stream>(stream, [&] {
    return get<Context>(context)->stream(choice(priority, Priority::high, "invalid stream priority"));
  });
}

aigpuResult aigpuStreamGetInfo(aigpuStream stream, aigpuStreamInfo* info) {
  return invoke([&] {
    const auto owner = get<Stream>(stream);
    output(info) = {owner->id(), static_cast<aigpuPriority>(owner->priority())};
  });
}

aigpuResult aigpuStreamQuery(aigpuStream stream, aigpuCompletion* completion) {
  return invoke([&] {
    return report(get<Stream>(stream)->query(), completion);
  });
}

aigpuResult aigpuStreamSynchronize(aigpuStream stream, uint64_t timeout_ns,
                                   aigpuCompletion* completion) {
  return invoke([&] {
    auto result = get<Stream>(stream)->synchronize_for(timeout(timeout_ns));
    return report(result, completion);
  });
}

aigpuResult aigpuStreamReset(aigpuStream stream) {
  return invoke([&] {
    get<Stream>(stream)->reset();
  });
}

aigpuResult aigpuBufferAllocate(aigpuContext context, size_t bytes, aigpuBuffer* buffer) {
  return create<Buffer>(buffer, [&] {
    return get<Context>(context)->allocate(bytes);
  });
}

aigpuResult aigpuBufferSlice(aigpuBuffer buffer, size_t offset, size_t bytes, aigpuBuffer* slice) {
  return create<Buffer>(slice, [&] {
    return get<Buffer>(buffer)->slice(offset, bytes);
  });
}

aigpuResult aigpuBufferGetInfo(aigpuBuffer buffer, aigpuBufferInfo* info) {
  return invoke([&] {
    const auto owner = get<Buffer>(buffer);
    output(info) = {owner->allocation_id(), owner->offset(), owner->size(), owner->active()};
  });
}

aigpuResult aigpuBufferOverlaps(aigpuBuffer first, aigpuBuffer second, uint32_t* overlaps) {
  return invoke([&] {
    output(overlaps) = get<Buffer>(first)->overlaps(*get<Buffer>(second));
  });
}

aigpuResult aigpuBufferContains(aigpuBuffer outer, aigpuBuffer inner, uint32_t* contains) {
  return invoke([&] {
    output(contains) = get<Buffer>(outer)->contains(*get<Buffer>(inner));
  });
}
