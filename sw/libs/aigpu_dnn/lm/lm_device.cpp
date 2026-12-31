// SPDX-License-Identifier: Apache-2.0
#include "backward.hpp"
#include "forward.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace lm = aigpu::dnn::lm;

using ProjectLaunch = aigpu::tensor::Launch<lm::Project>;
using ClassifyLaunch = aigpu::tensor::Launch<lm::Classify>;
using BatchLaunch = aigpu::tensor::Launch<lm::Summarize>;
using DerivativeLaunch = aigpu::tensor::Launch<lm::Differentiate>;
using ParameterLaunch = aigpu::tensor::Launch<lm::Parameters>;
using ActivationLaunch = aigpu::tensor::Launch<lm::Activation>;

__kernel void aigpu_lm_project(const ProjectLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_lm_classify(const ClassifyLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_lm_batch(const BatchLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_lm_derivative(const DerivativeLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_lm_parameters(const ParameterLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_lm_activation(const ActivationLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
