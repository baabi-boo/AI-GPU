// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tensor_store.hpp"

#include <vx_spawn2.h>

namespace aigpu::tensor {

static_assert(sizeof(uintptr_t) == 8);

template <typename Operation>
inline void invoke(const Launch<Operation>& launch) {
  const auto& dispatch = launch.dispatch;
  if (!dispatch.matches(gridDim.x, gridDim.y, gridDim.z, blockDim.x, blockDim.y, blockDim.z)
      || launch.check() != Status::ok) {
    return;
  }
  launch.execute(blockIdx.x * uint32_t(blockDim.x) + threadIdx.x);
}

} // namespace aigpu::tensor
