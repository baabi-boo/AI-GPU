// SPDX-License-Identifier: Apache-2.0

#include "expand.hpp"
#include "down.hpp"
#include "gate_pullback.hpp"
#include "input_gradient.hpp"
#include "parameter_gradient.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

using namespace aigpu::moe::experts;

__kernel void aigpu_expert_expand(const ExpandLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_expert_down(const DownLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_expert_gate_pullback(const GatePullbackLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_expert_input_gradient(const InputGradientLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_expert_parameter_gradient(const ParameterGradientLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
