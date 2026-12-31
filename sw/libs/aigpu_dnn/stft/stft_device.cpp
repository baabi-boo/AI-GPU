// SPDX-License-Identifier: Apache-2.0
#include "process.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace stft = aigpu::dnn::stft;
using PrepareLaunch = aigpu::tensor::Launch<stft::Prepare>;
using ProcessLaunch = aigpu::tensor::Launch<stft::Process>;
using ReduceLaunch = aigpu::tensor::Launch<stft::Reduce>;

__kernel void aigpu_stft_prepare(const PrepareLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_stft_process(const ProcessLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_stft_reduce(const ReduceLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
