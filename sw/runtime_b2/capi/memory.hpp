// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "internal.hpp"

#include <aigpu/memory.h>
#include <aigpu/managed.hpp>
#include <aigpu/vmm.hpp>

namespace aigpu::b2::capi {

using Mappings = std::vector<MappingInfo>;
using Faults = std::vector<AddressFault>;
using Pages = std::vector<PageInfo>;

struct MappedView {
  HostMapping data;
  Mode mode;
};

template <> inline constexpr auto object_type<VirtualSpace> = aigpuObjectType(AIGPU_TYPE_SPACE);
template <> inline constexpr auto object_type<VirtualRange> = aigpuObjectType(AIGPU_TYPE_VIRTUAL_RANGE);
template <> inline constexpr auto object_type<PhysicalMemory> = aigpuObjectType(AIGPU_TYPE_PHYSICAL_MEMORY);
template <> inline constexpr auto object_type<Mappings> = aigpuObjectType(AIGPU_TYPE_MAPPINGS);
template <> inline constexpr auto object_type<Faults> = aigpuObjectType(AIGPU_TYPE_FAULTS);
template <> inline constexpr auto object_type<ManagedBuffer> = aigpuObjectType(AIGPU_TYPE_MANAGED_BUFFER);
template <> inline constexpr auto object_type<MappedView> = aigpuObjectType(AIGPU_TYPE_HOST_MAPPING);
template <> inline constexpr auto object_type<Pages> = aigpuObjectType(AIGPU_TYPE_PAGES);

template <typename T, typename Function>
aigpuResult snapshot(aigpuHandle* handle, std::size_t* count, Function function) {
  return invoke([&] {
    auto& length = output(count);
    require(static_cast<void*>(count) != static_cast<void*>(handle),
            Code::invalid_argument, "list handle and count must not alias");
    Output<T> result(handle);
    auto records = function();
    length = records.size();
    result.commit(std::move(records));
  });
}

} // namespace aigpu::b2::capi
