// SPDX-License-Identifier: Apache-2.0
#include "device.hpp"

#include <vx_spawn2.h>

static_assert(sizeof(uintptr_t) == 8);

namespace {

template <bool Pack>
inline void convert(const aigpu::quant::Conversion& args) {
  using namespace aigpu::kernels;
  if (!args.dispatch.matches(gridDim.x, gridDim.y, gridDim.z, blockDim.x, blockDim.y, blockDim.z)
      || args.check() != Status::ok) {
    return;
  }
  uint32_t worker = blockIdx.x * uint32_t(blockDim.x) + threadIdx.x;
  Status status = Pack ? args.encode_lines(worker) : args.decode_lines(worker);
  args.dispatch.report(worker, status);
}

} // namespace

__kernel void aigpu_quantize(const aigpu::quant::Conversion* __UNIFORM__ args) {
  convert<true>(*args);
}

__kernel void aigpu_dequantize(const aigpu::quant::Conversion* __UNIFORM__ args) {
  convert<false>(*args);
}
