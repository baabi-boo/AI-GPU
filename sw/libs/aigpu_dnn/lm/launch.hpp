// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../../aigpu_blas/engine.hpp"

namespace aigpu::dnn::lm::native {

using blas::device::Engine;
using blas::device::Outcome;

Outcome requirements(const aigpu_lm_shape& shape, aigpu_lm_sizes& sizes);

Outcome host(const aigpu_lm_shape& shape, aigpu_lm_arrays arrays, uint32_t workers);

Outcome run(Engine& engine, uint64_t budget, const aigpu_lm_shape& shape, aigpu_lm_arrays arrays);

} // namespace aigpu::dnn::lm::native
