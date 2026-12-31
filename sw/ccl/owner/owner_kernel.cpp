// SPDX-License-Identifier: Apache-2.0
#include "job.hpp"

#include <vx_spawn2.h>

using namespace aigpu::ccl::owner::abi;

static_assert(sizeof(uintptr_t) == 8);

__kernel void aigpu_rank_owner_v1(const Job* __UNIFORM__ job) {
  Layout layout;
  if (!layout.read(job->schema) || !job->cursors || !job->values || !job->queries
      || !job->output || (job->blocked && !job->exclusions)
      || gridDim.y != 1 || gridDim.z != 1 || blockDim.y != 1 || blockDim.z != 1) {
    return;
  }
  uint64_t index = uint64_t{blockIdx.x} * blockDim.x + threadIdx.x;
  if (index < job->count) {
    compute(*job, static_cast<uint32_t>(index));
  }
}
