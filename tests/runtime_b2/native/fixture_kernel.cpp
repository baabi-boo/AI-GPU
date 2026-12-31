// SPDX-License-Identifier: Apache-2.0
#include "args.hpp"

#include <vx_spawn2.h>

__kernel void affine3(const Affine* __UNIFORM__ args) {
  const uint32_t x = blockIdx.x * blockDim.x + threadIdx.x;
  const uint32_t y = blockIdx.y * blockDim.y + threadIdx.y;
  const uint32_t z = blockIdx.z * blockDim.z + threadIdx.z;
  if (x < args->width && y < args->rows && z < args->slices) {
    const uint32_t index = (z * args->rows + y) * args->width + x;
    const auto* source = reinterpret_cast<const uint32_t*>(args->source);
    auto* destination = reinterpret_cast<uint32_t*>(args->destination);
    destination[index] = source[index] * args->scale + args->bias;
  }
}
