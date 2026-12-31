// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "dispatch.hpp"
#include <aigpu/native_pool.h>
#include <aigpu/native_pool.hpp>

namespace aigpu::b2::capi {

using NativeHeaps = std::vector<native::HeapInfo>;

template <> inline constexpr auto object_type<native::PagePool> = aigpuObjectType(AIGPU_TYPE_NATIVE_POOL);
template <> inline constexpr auto object_type<NativeHeaps> = aigpuObjectType(AIGPU_TYPE_NATIVE_HEAPS);
template <> inline constexpr auto object_type<native::Pipeline> = aigpuObjectType(AIGPU_TYPE_NATIVE_PIPELINE);

} // namespace aigpu::b2::capi
