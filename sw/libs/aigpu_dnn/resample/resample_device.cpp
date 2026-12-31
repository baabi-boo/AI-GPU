// SPDX-License-Identifier: Apache-2.0
#include "process.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace rs = aigpu::dnn::resample;
using PrepareLaunch = aigpu::tensor::Launch<rs::Prepare>;
using ProcessLaunch = aigpu::tensor::Launch<rs::Process>;
using ReduceLaunch = aigpu::tensor::Launch<rs::Reduce>;

__kernel void aigpu_resample_prepare(const PrepareLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_resample_process(const ProcessLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_resample_reduce(const ReduceLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
