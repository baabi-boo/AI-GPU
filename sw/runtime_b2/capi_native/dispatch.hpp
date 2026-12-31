// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "internal.hpp"
#include <aigpu/native_kernel.h>

namespace aigpu::b2::capi {

static_assert(native::Batch::max_launches == AIGPU_NATIVE_MAX_BATCH);

template <> inline constexpr auto object_type<native::Image> = aigpuObjectType(AIGPU_TYPE_NATIVE_IMAGE);
template <> inline constexpr auto object_type<native::Module> = aigpuObjectType(AIGPU_TYPE_NATIVE_MODULE);
template <> inline constexpr auto object_type<native::Kernel> = aigpuObjectType(AIGPU_TYPE_NATIVE_KERNEL);
template <> inline constexpr auto object_type<native::Launch> = aigpuObjectType(AIGPU_TYPE_NATIVE_LAUNCH);
template <> inline constexpr auto object_type<native::Batch> = aigpuObjectType(AIGPU_TYPE_NATIVE_BATCH);

native::Geometry geometry(const aigpuGeometry& value);
native::Params parameters(const aigpuNativeDispatch& dispatch);

} // namespace aigpu::b2::capi
