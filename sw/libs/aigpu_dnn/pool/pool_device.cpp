// SPDX-License-Identifier: Apache-2.0
#include "passes.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace pool = aigpu::dnn::pool;
using IndexLaunch = aigpu::tensor::Launch<pool::Index>;
using ForwardLaunch = aigpu::tensor::Launch<pool::Forward>;
using BackwardLaunch = aigpu::tensor::Launch<pool::Backward>;
using TemperatureLaunch = aigpu::tensor::Launch<pool::Temperature>;

__kernel void aigpu_pool_index(const IndexLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_pool_forward(const ForwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_pool_backward(const BackwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_pool_temperature(const TemperatureLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
