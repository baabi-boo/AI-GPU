// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

aigpuResult aigpuNativeBridgeCreate(aigpuStream stream, aigpuNativeQueue queue,
                                    aigpuNativeBridge* bridge) {
  return create<native::Bridge>(bridge, [&] {
    return native::Bridge(*get<Stream>(stream), *get<native::Queue>(queue));
  });
}

aigpuResult aigpuNativeUploadCommand(aigpuNativeBridge bridge, const aigpuNativeRegion* destination,
                                     aigpuBuffer source, aigpuCommand* result) {
  return command(result, [&] {
    return get<native::Bridge>(bridge)->upload(region(destination), *get<Buffer>(source));
  });
}

aigpuResult aigpuNativeDownloadCommand(aigpuNativeBridge bridge, aigpuBuffer destination,
                                       const aigpuNativeRegion* source, aigpuCommand* result) {
  return command(result, [&] {
    return get<native::Bridge>(bridge)->download(*get<Buffer>(destination), region(source));
  });
}

aigpuResult aigpuNativeFillCommand(aigpuNativeBridge bridge, aigpuNativeBuffer destination,
                                   const void* pattern, size_t bytes, aigpuCommand* result) {
  return command(result, [&] {
    return get<native::Bridge>(bridge)->fill(*get<native::Buffer>(destination), pattern, bytes);
  });
}

aigpuResult aigpuNativeCopyCommand(aigpuNativeBridge bridge, const aigpuNativeRegion* destination,
                                   const aigpuNativeRegion* source, aigpuCommand* result) {
  return command(result, [&] {
    return get<native::Bridge>(bridge)->copy(region(destination), region(source));
  });
}

aigpuResult aigpuNativeBarrierCommand(aigpuNativeBridge bridge, aigpuCommand* result) {
  return command(result, [&] {
    return get<native::Bridge>(bridge)->barrier();
  });
}
