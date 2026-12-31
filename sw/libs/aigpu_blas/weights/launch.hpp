// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"
#include "../engine.hpp"

namespace aigpu::blas::weights::native {

using device::Outcome;
using device::Engine;
using device::Stage;

Outcome describe(const Job& job, Footprint& footprint);
Outcome host(Buffer image, const Job& job, Arrays arrays, uint32_t workers);
Outcome run(Engine& engine, uint64_t budget, Buffer image, const Job& job, Arrays arrays);

} // namespace aigpu::blas::weights::native
