// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../../aigpu_blas/engine.hpp"

namespace aigpu::dnn::embedding::native {

using blas::device::Engine;
using blas::device::Outcome;

Outcome requirements(const aigpu_emb_shape& shape, aigpu_emb_sizes& sizes);

Outcome host(const aigpu_emb_shape& shape, aigpu_emb_arrays arrays, uint32_t workers);

Outcome run(Engine& engine, uint64_t budget, const aigpu_emb_shape& shape, aigpu_emb_arrays arrays);

} // namespace aigpu::dnn::embedding::native
