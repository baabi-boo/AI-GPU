// SPDX-License-Identifier: Apache-2.0
#include "reduce.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace rnnt = aigpu::dnn::rnnt;
using ForwardLaunch = aigpu::tensor::Launch<rnnt::Forward>;
using ReverseLaunch = aigpu::tensor::Launch<rnnt::Reverse>;
using ReduceLaunch = aigpu::tensor::Launch<rnnt::Reduce>;

__kernel void aigpu_rnnt_forward(const ForwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_rnnt_reverse(const ReverseLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_rnnt_reduce(const ReduceLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
