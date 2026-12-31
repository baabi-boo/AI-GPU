// SPDX-License-Identifier: Apache-2.0
#include "parameters.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace recurrent = aigpu::dnn::recurrent;
using ForwardLaunch = aigpu::tensor::Launch<recurrent::Forward>;
using ReverseLaunch = aigpu::tensor::Launch<recurrent::Reverse>;
using InputsLaunch = aigpu::tensor::Launch<recurrent::Inputs>;
using ParametersLaunch = aigpu::tensor::Launch<recurrent::Parameters>;

__kernel void aigpu_recurrent_forward(const ForwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_recurrent_reverse(const ReverseLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_recurrent_inputs(const InputsLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_recurrent_parameters(const ParametersLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
