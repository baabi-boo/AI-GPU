// SPDX-License-Identifier: Apache-2.0
#include "scatter.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace unpool = aigpu::dnn::unpool;
using ScatterLaunch = aigpu::tensor::Launch<unpool::Scatter>;
using FillLaunch = aigpu::tensor::Launch<unpool::Fill>;

__kernel void aigpu_unpool_scatter(const ScatterLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_unpool_fill(const FillLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
