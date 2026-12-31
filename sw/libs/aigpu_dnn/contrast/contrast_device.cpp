// SPDX-License-Identifier: Apache-2.0
#include "reduce.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace contrast = aigpu::dnn::contrast;
using PrepareLaunch = aigpu::tensor::Launch<contrast::Prepare>;
using ForwardLaunch = aigpu::tensor::Launch<contrast::Forward>;
using ObjectiveLaunch = aigpu::tensor::Launch<contrast::Objective>;
using ReverseLaunch = aigpu::tensor::Launch<contrast::Reverse>;
using ReduceLaunch = aigpu::tensor::Launch<contrast::Reduce>;

__kernel void aigpu_contrast_prepare(const PrepareLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_contrast_forward(const ForwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_contrast_objective(const ObjectiveLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_contrast_reverse(const ReverseLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_contrast_reduce(const ReduceLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
