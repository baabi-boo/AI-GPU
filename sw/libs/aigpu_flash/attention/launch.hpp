// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../../aigpu_blas/engine.hpp"

namespace aigpu::flash::attention {

using blas::device::Engine;
using blas::device::Outcome;

Outcome requirements(const aigpu_attn_shape& shape, aigpu_attn_sizes& sizes);

Outcome host(const aigpu_attn_shape& shape, aigpu_attn_arrays arrays, uint32_t workers);

Outcome run(Engine& engine, uint64_t budget, const aigpu_attn_shape& shape, aigpu_attn_arrays arrays);

} // namespace aigpu::flash::attention
