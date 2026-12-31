// SPDX-License-Identifier: Apache-2.0
#include "dispatch.hpp"

namespace aigpu::b2::capi {
namespace {

native::Dimensions dimensions(aigpuDimensions value) {
  return {value.x, value.y, value.z};
}

aigpuDimensions dimensions(native::Dimensions value) {
  return {value.x, value.y, value.z};
}

aigpuGeometry geometry_info(const native::Geometry& value) {
  return {dimensions(value.grid), dimensions(value.block), dimensions(value.cluster),
          value.local_bytes};
}

aigpuOccupancy resources(const native::Occupancy& value) {
  return {value.dimensions, value.threads_per_block, value.warps_per_block,
          value.blocks_per_cluster, value.clusters_per_core, value.idle_lanes_per_block,
          value.grid_blocks, value.grid_threads, value.minimum_waves};
}

} // namespace

native::Geometry geometry(const aigpuGeometry& value) {
  return {dimensions(value.grid), dimensions(value.block), dimensions(value.cluster),
          value.local_bytes};
}

native::Params parameters(const aigpuNativeDispatch& dispatch) {
  check_array(dispatch.bindings, dispatch.count, 65536);
  require(dispatch.bytes <= PTRDIFF_MAX, Code::out_of_range, "parameter block exceeds pointer range");
  native::Params params(dispatch.bytes);
  if (dispatch.initial) {
    params.write(0, dispatch.initial, dispatch.bytes);
  }
  for (std::size_t i = 0; i < dispatch.count; ++i) {
    const auto& binding = dispatch.bindings[i];
    const auto buffer = get<native::Buffer>(binding.buffer);
    const auto access = mode(binding.mode);
    if (binding.offset == AIGPU_NATIVE_INDIRECT) {
      params.retain(*buffer, access);
    } else {
      params.bind(binding.offset, *buffer, access);
    }
  }
  return params;
}

} // namespace aigpu::b2::capi

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

aigpuResult aigpuNativeGeometryCover(aigpuDimensions items, aigpuDimensions block,
                                     uint32_t local_bytes, aigpuGeometry* result) {
  return invoke([&] {
    const auto shape = native::Geometry::cover(dimensions(items), dimensions(block), local_bytes);
    output(result) = geometry_info(shape);
  });
}

aigpuResult aigpuNativeOccupancy(aigpuNativeDevice device, const aigpuGeometry* shape,
                                 aigpuOccupancy* occupancy) {
  return invoke([&] {
    const auto caps = get<native::Device>(device)->capabilities();
    output(occupancy) = resources(native::occupancy(caps, geometry(input(shape))));
  });
}

aigpuResult aigpuNativeLaunchCreate(const aigpuNativeDispatch* dispatch, aigpuNativeLaunch* launch) {
  return create<native::Launch>(launch, [&] {
    const auto& spec = input(dispatch);
    const auto kernel = get<native::Kernel>(spec.kernel);
    return native::Launch(*kernel, geometry(spec.geometry), parameters(spec));
  });
}

aigpuResult aigpuNativeLaunchGetInfo(aigpuNativeLaunch launch, aigpuNativeLaunchInfo* info) {
  return invoke([&] {
    const auto source = get<native::Launch>(launch);
    output(info) = {geometry_info(source->geometry()), resources(source->occupancy()),
                    source->params().bytes().size(), source->params().bindings().size()};
  });
}

aigpuResult aigpuNativeLaunchParams(aigpuNativeLaunch launch, void* destination,
                                    size_t capacity, size_t* bytes) {
  return invoke([&] {
    const auto source = get<native::Launch>(launch);
    const auto& data = source->params().bytes();
    copy_bytes(data.data(), data.size(), destination, capacity, bytes);
  });
}

aigpuResult aigpuNativeBatchCreate(size_t count, const aigpuNativeLaunch* launches,
                                   aigpuNativeBatch* batch) {
  return create<native::Batch>(batch, [&] {
    return native::Batch(objects<native::Launch>(count, launches, native::Batch::max_launches));
  });
}

aigpuResult aigpuNativeBatchSize(aigpuNativeBatch batch, size_t* count, size_t* bytes) {
  return invoke([&] {
    require(count != bytes, Code::invalid_argument, "batch outputs overlap");
    auto& length = output(count);
    auto& size = output(bytes);
    const auto source = get<native::Batch>(batch);
    length = source->launches().size();
    size = source->argument_bytes();
  });
}

aigpuResult aigpuNativeBatchLaunch(aigpuNativeBatch batch, size_t position, aigpuNativeLaunch* launch) {
  return create<native::Launch>(launch, [&] {
    return at(get<native::Batch>(batch)->launches(), position);
  });
}

aigpuResult aigpuNativeQueueLaunch(aigpuNativeQueue queue, aigpuNativeLaunch launch,
                                   size_t count, const aigpuNativeEvent* waits,
                                   aigpuNativeEvent* event) {
  return create<native::Event>(event, [&] {
    return get<native::Queue>(queue)->launch(*get<native::Launch>(launch),
                                              dependencies(count, waits));
  });
}

aigpuResult aigpuNativeQueueBatch(aigpuNativeQueue queue, aigpuNativeBatch batch,
                                  size_t count, const aigpuNativeEvent* waits,
                                  aigpuNativeEvent* event) {
  return create<native::Event>(event, [&] {
    return get<native::Queue>(queue)->batch(*get<native::Batch>(batch),
                                             dependencies(count, waits));
  });
}

aigpuResult aigpuNativeLaunchCommand(aigpuNativeBridge bridge, aigpuNativeLaunch launch,
                                     aigpuCommand* result) {
  return command(result, [&] {
    return get<native::Bridge>(bridge)->launch(*get<native::Launch>(launch));
  });
}

aigpuResult aigpuNativeBatchCommand(aigpuNativeBridge bridge, aigpuNativeBatch batch,
                                    aigpuCommand* result) {
  return command(result, [&] {
    return get<native::Bridge>(bridge)->batch(*get<native::Batch>(batch));
  });
}
