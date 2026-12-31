// SPDX-License-Identifier: Apache-2.0
#include "dispatch.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

namespace {

native::ImageLimits image_limits(const aigpuNativeImageLimits* limits) {
  if (!limits) {
    return {};
  }
  check_options(*limits);
  return {limits->file_bytes, limits->memory_bytes, limits->entries};
}

} // namespace

aigpuResult aigpuNativeImageLimitsInit(aigpuNativeImageLimits* limits) {
  return invoke([&] {
    const native::ImageLimits defaults;
    output(limits) = {sizeof(aigpuNativeImageLimits), defaults.file_bytes,
                      defaults.memory_bytes, defaults.entries};
  });
}

aigpuResult aigpuNativeImageRead(const char* path, const aigpuNativeImageLimits* limits,
                                 aigpuNativeImage* image) {
  return create<native::Image>(image, [&] {
    require(path != nullptr, Code::invalid_argument, "missing native image path");
    return native::Image::read(path, image_limits(limits));
  });
}

aigpuResult aigpuNativeImageParse(const void* data, size_t bytes,
                                  const aigpuNativeImageLimits* limits, aigpuNativeImage* image) {
  return create<native::Image>(image, [&] {
    check_array(static_cast<const std::uint8_t*>(data), bytes, PTRDIFF_MAX);
    return native::Image::parse(data, bytes, image_limits(limits));
  });
}

aigpuResult aigpuNativeImageGetInfo(aigpuNativeImage image, aigpuNativeImageInfo* info) {
  return invoke([&] {
    const auto source = get<native::Image>(image);
    output(info) = {source->base(), source->size(), source->payload_size(), source->entries().size()};
  });
}

aigpuResult aigpuNativeImageEntry(aigpuNativeImage image, size_t position, uint64_t* pc,
                                  char* name, size_t capacity, size_t* bytes) {
  return invoke([&] {
    auto& address = output(pc);
    require(static_cast<void*>(pc) != bytes, Code::invalid_argument, "entry outputs overlap");
    const auto source = get<native::Image>(image);
    const auto& entry = at(source->entries(), position);
    copy_text(entry.name, name, capacity, bytes);
    address = entry.pc;
  });
}

aigpuResult aigpuNativeModuleLoad(aigpuNativeDevice device, aigpuNativeImage image,
                                  aigpuNativeModule* module) {
  return create<native::Module>(module, [&] {
    return get<native::Device>(device)->load(*get<native::Image>(image));
  });
}

aigpuResult aigpuNativeModuleKernel(aigpuNativeModule module, const char* name,
                                    aigpuNativeKernel* kernel) {
  return create<native::Kernel>(kernel, [&] {
    require(name && *name, Code::invalid_argument, "missing kernel name");
    std::size_t length = 0;
    while (length <= UINT16_MAX && name[length] != 0) {
      ++length;
    }
    require(length <= UINT16_MAX, Code::out_of_range, "kernel name exceeds symbol record limit");
    return get<native::Module>(module)->kernel({name, length});
  });
}

aigpuResult aigpuNativeKernelInfo(aigpuNativeKernel kernel, uint64_t* pc, aigpuDimensions* hint) {
  return invoke([&] {
    auto& address = output(pc);
    auto& dimensions = output(hint);
    const auto owner = get<native::Kernel>(kernel);
    const auto block = owner->block_hint();
    address = owner->entry().pc;
    dimensions = {block[0], block[1], block[2]};
  });
}
