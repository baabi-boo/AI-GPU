// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../capi/internal.hpp"
#include <aigpu/native.h>
#include <aigpu/native.hpp>

namespace aigpu::b2::capi {

template <> inline constexpr auto object_type<native::Device> = aigpuObjectType(AIGPU_TYPE_NATIVE_DEVICE);
template <> inline constexpr auto object_type<native::Queue> = aigpuObjectType(AIGPU_TYPE_NATIVE_QUEUE);
template <> inline constexpr auto object_type<native::Buffer> = aigpuObjectType(AIGPU_TYPE_NATIVE_BUFFER);
template <> inline constexpr auto object_type<native::Event> = aigpuObjectType(AIGPU_TYPE_NATIVE_EVENT);
template <> inline constexpr auto object_type<native::Timeline> = aigpuObjectType(AIGPU_TYPE_NATIVE_TIMELINE);
template <> inline constexpr auto object_type<native::Download> = aigpuObjectType(AIGPU_TYPE_NATIVE_DOWNLOAD);
template <> inline constexpr auto object_type<native::Bridge> = aigpuObjectType(AIGPU_TYPE_NATIVE_BRIDGE);

inline native::Placement placement(aigpuPlacement value) {
  return choice(value, native::Placement::physical, "unknown native memory placement");
}

inline native::WaitList dependencies(std::size_t count, const aigpuNativeEvent* waits) {
  return objects<native::Event>(count, waits, 65536);
}

native::Region region(const aigpuNativeRegion* view);

} // namespace aigpu::b2::capi
