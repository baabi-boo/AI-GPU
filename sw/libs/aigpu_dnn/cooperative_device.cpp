// SPDX-License-Identifier: Apache-2.0
#include "cooperative.hpp"
#include "cooperative_device.hpp"
#include "../aigpu_quant/tensor_device.hpp"

namespace {

using namespace aigpu::dnn;

template <typename Team>
Status execute(const Cooperative<Team>& operation, uint32_t lane, Metrics& metrics) {
  aigpu::kernels::Interval rows;
  Status status = aigpu::kernels::partition(operation.target().rows, gridDim.x,
                                            blockIdx.x, rows);
  if (status != Status::ok || rows.begin == rows.end) {
    return status;
  }
  Team team;
  status = team.open(operation.operation);
  if (status != Status::ok) {
    return status;
  }
  Status result = Status::ok;
  for (size_t row = rows.begin; row < rows.end; ++row) {
    status = team.select(row);
    typename Team::Partial part{};
    if (status == Status::ok) {
      status = operation.accumulate(team, row, lane, part);
    }
    // Every lane participates, including those with an empty range or
    // an invalid code. No failing branch can strand a later collective.
    status = warp::reduce(lane, status, part);
    if (status == Status::ok) {
      status = team.finalize(row, part, lane);
    }
    if (status == Status::ok) {
      status = operation.write(team, row, lane, metrics);
    }
    if (result == Status::ok) {
      result = status;
    }
  }
  return result;
}

template <typename Team>
void invoke_team(const aigpu::tensor::Launch<Cooperative<Team>>& args) {
  const auto& grid = args.dispatch;
  if (grid.lanes != warp::width || args.operation.width != warp::width
      || !grid.matches(gridDim.x, gridDim.y, gridDim.z, blockDim.x, blockDim.y, blockDim.z)
      || args.check() != Status::ok) {
    return;
  }
  uint32_t worker = blockIdx.x * warp::width + threadIdx.x;
  Metrics metrics;
  Status status = execute(args.operation, threadIdx.x, metrics);
  if (status == Status::ok && !args.metrics.absent()) {
    args.metrics.template as<Metrics>()[worker] = metrics;
  }
  grid.report(worker, status);
}

} // namespace

__kernel void aigpu_warp_norm(const aigpu::dnn::WarpNormLaunch* __UNIFORM__ args) {
  invoke_team(*args);
}

__kernel void aigpu_warp_softmax(const aigpu::dnn::WarpSoftmaxLaunch* __UNIFORM__ args) {
  invoke_team(*args);
}

__kernel void aigpu_warp_norm_backward(const aigpu::dnn::WarpNormGradient* __UNIFORM__ args) {
  invoke_team(*args);
}

__kernel void aigpu_warp_softmax_backward(const aigpu::dnn::WarpScoreGradient* __UNIFORM__ args) {
  invoke_team(*args);
}
