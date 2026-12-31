// SPDX-License-Identifier: Apache-2.0
#include "backward.hpp"
#include "forward.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace conv = aigpu::dnn::conv;
using IndexLaunch = aigpu::tensor::Launch<conv::Index>;
using LowerLaunch = aigpu::tensor::Launch<conv::Lower>;
using ForwardLaunch = aigpu::tensor::Launch<conv::Forward>;
using InputLaunch = aigpu::tensor::Launch<conv::Input>;
using ParametersLaunch = aigpu::tensor::Launch<conv::Parameters>;

__kernel void aigpu_conv_index(const IndexLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_conv_lower(const LowerLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_conv_forward(const ForwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_conv_input(const InputLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_conv_parameters(const ParametersLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
