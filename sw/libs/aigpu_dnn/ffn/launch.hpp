// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../../aigpu_blas/engine.hpp"

namespace aigpu::dnn::ffn::native {

using blas::device::Engine;
using blas::device::Outcome;

Outcome requirements(const aigpu_ffn_shape& config, aigpu_ffn_sizes& sizes);

Outcome host(const aigpu_ffn_shape& config, aigpu_ffn_arrays arrays, uint32_t workers);

Outcome run(Engine& engine, uint64_t budget, const aigpu_ffn_shape& config, aigpu_ffn_arrays arrays);

} // namespace aigpu::dnn::ffn::native
