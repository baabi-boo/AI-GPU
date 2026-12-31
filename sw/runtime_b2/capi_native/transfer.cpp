// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::b2::capi {

native::Region region(const aigpuNativeRegion* view) {
  const auto& spec = input(view);
  return {*get<native::Buffer>(spec.buffer),
          {spec.width, spec.rows, spec.slices}, {spec.row_pitch, spec.slice_pitch}};
}

} // namespace aigpu::b2::capi

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

aigpuResult aigpuNativeAllocate(aigpuNativeDevice device, size_t bytes, aigpuPlacement where,
                                aigpuNativeBuffer* buffer) {
  return create<native::Buffer>(buffer, [&] {
    return get<native::Device>(device)->allocate(bytes, placement(where));
  });
}

aigpuResult aigpuNativeSlice(aigpuNativeBuffer buffer, size_t offset, size_t bytes,
                             aigpuNativeBuffer* slice) {
  return create<native::Buffer>(slice, [&] {
    return get<native::Buffer>(buffer)->slice(offset, bytes);
  });
}

aigpuResult aigpuNativeBufferGetInfo(aigpuNativeBuffer buffer, aigpuNativeBufferInfo* info) {
  return invoke([&] {
    const auto owner = get<native::Buffer>(buffer);
    output(info) = {owner->address(), owner->offset(), owner->size(),
                    static_cast<aigpuPlacement>(owner->placement())};
  });
}

aigpuResult aigpuNativeBufferContains(aigpuNativeBuffer outer, aigpuNativeBuffer inner,
                                      uint32_t* contains) {
  return invoke([&] {
    output(contains) = get<native::Buffer>(outer)->contains(*get<native::Buffer>(inner));
  });
}

aigpuResult aigpuNativeBufferOverlaps(aigpuNativeBuffer first, aigpuNativeBuffer second,
                                      uint32_t* overlaps) {
  return invoke([&] {
    output(overlaps) = get<native::Buffer>(first)->overlaps(*get<native::Buffer>(second));
  });
}

aigpuResult aigpuNativeRegionInit(aigpuNativeBuffer buffer, aigpuNativeRegion* storage) {
  return invoke([&] {
    output(storage) = {buffer, get<native::Buffer>(buffer)->size(), 1, 1, 0, 0};
  });
}

aigpuResult aigpuNativeRegionDescribe(const aigpuNativeRegion* spec, aigpuNativeRegionInfo* info) {
  return invoke([&] {
    const auto value = region(spec);
    output(info) = {value.pitches().row, value.pitches().slice, value.bytes(),
                    value.envelope().size(), value.contiguous()};
  });
}

aigpuResult aigpuNativeQueueWrite(aigpuNativeQueue queue, const aigpuNativeRegion* destination,
                                  const void* source, size_t bytes, size_t count,
                                  const aigpuNativeEvent* waits, aigpuNativeEvent* event) {
  return create<native::Event>(event, [&] {
    return get<native::Queue>(queue)->write(region(destination), source, bytes,
                                             dependencies(count, waits));
  });
}

aigpuResult aigpuNativeQueueRead(aigpuNativeQueue queue, const aigpuNativeRegion* source,
                                 size_t count, const aigpuNativeEvent* waits,
                                 aigpuNativeDownload* download) {
  return create<native::Download>(download, [&] {
    return get<native::Queue>(queue)->read(region(source), dependencies(count, waits));
  });
}

aigpuResult aigpuNativeQueueCopy(aigpuNativeQueue queue, const aigpuNativeRegion* destination,
                                 const aigpuNativeRegion* source, size_t count,
                                 const aigpuNativeEvent* waits, aigpuNativeEvent* event) {
  return create<native::Event>(event, [&] {
    return get<native::Queue>(queue)->copy(region(destination), region(source),
                                            dependencies(count, waits));
  });
}

aigpuResult aigpuNativeQueueFill(aigpuNativeQueue queue, aigpuNativeBuffer destination,
                                 const void* pattern, size_t bytes, size_t count,
                                 const aigpuNativeEvent* waits, aigpuNativeEvent* event) {
  return create<native::Event>(event, [&] {
    return get<native::Queue>(queue)->fill(*get<native::Buffer>(destination), pattern, bytes,
                                            dependencies(count, waits));
  });
}

aigpuResult aigpuNativeQueueBarrier(aigpuNativeQueue queue, size_t count,
                                    const aigpuNativeEvent* waits, aigpuNativeEvent* event) {
  return create<native::Event>(event, [&] {
    return get<native::Queue>(queue)->barrier(dependencies(count, waits));
  });
}

aigpuResult aigpuNativeDownloadEvent(aigpuNativeDownload download, aigpuNativeEvent* event) {
  return create<native::Event>(event, [&] {
    return get<native::Download>(download)->event();
  });
}

aigpuResult aigpuNativeDownloadCopy(aigpuNativeDownload download, void* destination,
                                    size_t capacity, size_t* bytes) {
  return invoke([&] {
    require(bytes && (destination || !capacity), Code::invalid_argument,
            "invalid native readback destination");
    const auto owner = get<native::Download>(download);
    const auto& data = owner->get();
    copy_bytes(data.data(), data.size(), destination, capacity, bytes);
  });
}
