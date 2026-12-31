// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../engine.hpp"

namespace aigpu::blas::packed::native {

using device::Engine;
using device::Outcome;

Outcome requirements(const aigpu_mm_shape& shape, aigpu_mm_sizes& sizes);

Outcome host(const aigpu_mm_shape& shape, aigpu_mm_arrays arrays, uint32_t workers);

Outcome run(Engine& engine, uint64_t budget, const aigpu_mm_shape& shape, aigpu_mm_arrays arrays);

} // namespace aigpu::blas::packed::native
