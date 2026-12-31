// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../../aigpu_blas/engine.hpp"

namespace aigpu::dnn::optim::native {

using blas::device::Engine;
using blas::device::Outcome;
using kernels::Span;

Outcome requirements(const aigpu_opt_shape& shape, Span<const aigpu_opt_group> groups,
                     aigpu_opt_sizes& sizes);

Outcome host(const aigpu_opt_shape& shape, Span<const aigpu_opt_group> groups,
             aigpu_opt_arrays arrays, uint32_t workers);

Outcome run(Engine& engine, uint64_t budget, const aigpu_opt_shape& shape,
            Span<const aigpu_opt_group> groups, aigpu_opt_arrays arrays);

Outcome advance(const aigpu_opt_scaling& policy, uint32_t skipped, aigpu_opt_scale_state& state);

} // namespace aigpu::dnn::optim::native
