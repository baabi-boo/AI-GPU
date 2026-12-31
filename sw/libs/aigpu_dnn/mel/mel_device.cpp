// SPDX-License-Identifier: Apache-2.0
#include "process.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace mel = aigpu::dnn::mel;
using PrepareLaunch = aigpu::tensor::Launch<mel::Prepare>;
using ProcessLaunch = aigpu::tensor::Launch<mel::Process>;
using GradientLaunch = aigpu::tensor::Launch<mel::FilterGradient>;

__kernel void aigpu_mel_prepare(const PrepareLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_mel_process(const ProcessLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_mel_filter_gradient(const GradientLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
