// SPDX-License-Identifier: Apache-2.0
#include "compute.hpp"

#include <vx_spawn2.h>

using namespace aigpu::ccl::resident::abi;

static_assert(sizeof(uintptr_t) == 8);

__kernel void aigpu_ccl_resident_v1(const Dispatch* __UNIFORM__ job) {
  if (gridDim.y != 1 || gridDim.z != 1 || blockDim.y != 1 || blockDim.z != 1
      || job->schema != version || !job->reports) {
    return;
  }
  const uint64_t lane = uint64_t(blockIdx.x) * blockDim.x + threadIdx.x;
  if (lane < job->lanes) {
    auto* reports = reinterpret_cast<Report*>(job->reports);
    reports[lane] = compute(*job, static_cast<uint32_t>(lane), uint64_t(gridDim.x) * blockDim.x);
  }
}
