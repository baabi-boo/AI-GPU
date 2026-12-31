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

} // namespace aigpu::b2::capi
