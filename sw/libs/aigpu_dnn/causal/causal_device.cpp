// SPDX-License-Identifier: Apache-2.0
#include "backward.hpp"
#include "forward.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace causal = aigpu::dnn::causal;
using IndexLaunch = aigpu::tensor::Launch<causal::Index>;
using DriveLaunch = aigpu::tensor::Launch<causal::Precompute>;
using ForwardLaunch = aigpu::tensor::Launch<causal::Forward>;
using TransposeLaunch = aigpu::tensor::Launch<causal::InputGradient>;
using ParameterLaunch = aigpu::tensor::Launch<causal::FilterGradient>;

__kernel void aigpu_causal_index(const IndexLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_causal_prepare(const DriveLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_causal_forward(const ForwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_causal_transpose(const TransposeLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_causal_parameters(const ParameterLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
