// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_CC_RV64_DEVICE_HPP
#define AIGPU_CC_RV64_DEVICE_HPP

#include <vx_spawn2.h>
#include "numeric.hpp"

namespace aigpu {

inline uint32_t thread() {
  return blockIdx.x * blockDim.x + threadIdx.x;
}

inline void record(Arguments* args, uint32_t tid, const Completion& done) {
  reinterpret_cast<Completion*>(args->completions)[tid] = done;
}

} // namespace aigpu

#endif
