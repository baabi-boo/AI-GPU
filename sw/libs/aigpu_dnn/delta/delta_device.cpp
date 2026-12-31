// SPDX-License-Identifier: Apache-2.0
#include "backward.hpp"
#include "forward.hpp"
#include "signals.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace delta = aigpu::dnn::delta;
using PrepareLaunch = aigpu::tensor::Launch<delta::Prepare>;
using ScanLaunch = aigpu::tensor::Launch<delta::Scan>;
using ReverseLaunch = aigpu::tensor::Launch<delta::Pullback>;
using ReduceLaunch = aigpu::tensor::Launch<delta::Reduce>;

__kernel void aigpu_delta_signals(const PrepareLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_delta_forward(const ScanLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_delta_reverse(const ReverseLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_delta_parameters(const ReduceLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
