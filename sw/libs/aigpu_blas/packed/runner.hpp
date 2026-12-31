// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reduction.hpp"
#include "../engine.hpp"

namespace aigpu::blas::packed {

inline device::Invocation invocation(const Reduction& op) {
  return {"aigpu_mm_reduce", op.tasks(), device::Stage::reduce};
}

} // namespace aigpu::blas::packed
