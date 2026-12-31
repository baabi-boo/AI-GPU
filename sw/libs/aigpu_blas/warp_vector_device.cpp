// SPDX-License-Identifier: Apache-2.0
#include "warp_vector.hpp"
#include "../aigpu_quant/tensor_device.hpp"

namespace {

using namespace aigpu::blas::linear;

constexpr uint32_t lanes = VX_CFG_NUM_THREADS;
constexpr int clamp = lanes - 1;
constexpr int segments = (~clamp) & 0x3f;
static_assert(lanes && lanes <= WarpVector::maximum_lanes && !(lanes & clamp));

float exchange(float value, uint32_t distance) {
  uint32_t bits;
  __builtin_memcpy(&bits, &value, sizeof(bits));
  bits = static_cast<uint32_t>(vx_shfl_bfly(bits, distance, clamp, segments));
  __builtin_memcpy(&value, &bits, sizeof(value));
  return value;
}

/// Every lane executes the complete reduction, even if its input was
/// malformed. A single failing read prevents a partial vector write.
Status reduce(Status status, float& primary, float& update) {
  uint32_t code = static_cast<uint32_t>(status);
  for (uint32_t distance = lanes / 2; distance; distance >>= 1) {
    uint32_t other = static_cast<uint32_t>(vx_shfl_bfly(code, distance, clamp, segments));
    primary += exchange(primary, distance);
    update += exchange(update, distance);
    code = aigpu::kernels::maximum(code, other);
  }
  return static_cast<Status>(code);
}

Status execute(const WarpVector& request, uint32_t block, uint32_t blocks, uint32_t lane,
               Metrics& metrics) {
  aigpu::kernels::Interval work;
  Status status = aigpu::kernels::partition(request.product.output.lines(), blocks, block, work);
  if (status != Status::ok || work.begin == work.end) {
    return status;
  }
  VectorExecution state;
  status = VectorExecution::open(request.product, state);
  if (status != Status::ok) {
    return status;
  }
  Status result = Status::ok;
  for (size_t line = work.begin; line < work.end; ++line) {
    float primary = 0;
    float update = 0;
    status = state.partial(line, lanes, lane, primary, update);
    status = reduce(status, primary, update);
    if (status == Status::ok && lane == 0) {
      status = state.publish(line, primary, update, metrics);
    }
    if (result == Status::ok) {
      result = status;
    }
  }
  return result;
}

} // namespace

__kernel void aigpu_warp_vector(const VectorLaunch* __UNIFORM__ request) {
  const auto& args = request->args;
  const auto& dispatch = args.dispatch;
  if (blockDim.x != lanes || request->check() != Status::ok
      || !dispatch.matches(gridDim.x, gridDim.y, gridDim.z, blockDim.x, blockDim.y, blockDim.z)) {
    return;
  }
  uint32_t worker = blockIdx.x * lanes + threadIdx.x;
  Metrics metrics;
  Status status = execute(args.operation, blockIdx.x, dispatch.blocks, threadIdx.x, metrics);
  if (status == Status::ok && !args.metrics.absent()) {
    args.metrics.as<Metrics>()[worker] = metrics;
  }
  dispatch.report(worker, status);
}
