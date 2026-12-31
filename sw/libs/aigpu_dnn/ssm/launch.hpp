// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../../aigpu_blas/engine.hpp"

namespace aigpu::dnn::ssm::native {

using blas::device::Engine;
using blas::device::Outcome;

Outcome requirements(const aigpu_ssm_shape& config, aigpu_ssm_sizes& sizes);

Outcome host(const aigpu_ssm_shape& config, aigpu_ssm_arrays arrays, uint32_t workers);

Outcome run(Engine& engine, uint64_t budget, const aigpu_ssm_shape& config, aigpu_ssm_arrays arrays);

} // namespace aigpu::dnn::ssm::native
