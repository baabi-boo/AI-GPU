// SPDX-License-Identifier: Apache-2.0
#include "repack.hpp"

#include <vx_spawn2.h>

using namespace aigpu::blas::wmma;

static_assert(sizeof(uintptr_t) == 8);

__kernel void aigpu_prepare_panel(const Repack* __UNIFORM__ args) {
  PanelMap map;
  aigpu::quant::Capacity capacity;
  if (!args->dispatch.matches(gridDim.x, gridDim.y, gridDim.z, blockDim.x, blockDim.y, blockDim.z)
      || args->check(map, capacity) != Status::ok) {
    return;
  }
  size_t worker = blockIdx.x * uint32_t(blockDim.x) + threadIdx.x;
  args->dispatch.report(worker, args->run(worker));
}
