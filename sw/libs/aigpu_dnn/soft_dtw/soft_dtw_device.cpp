// SPDX-License-Identifier: Apache-2.0
#include "reduce.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace dtw = aigpu::dnn::soft_dtw;
using ForwardLaunch = aigpu::tensor::Launch<dtw::Forward>;
using BackwardLaunch = aigpu::tensor::Launch<dtw::Backward>;
using ReduceLaunch = aigpu::tensor::Launch<dtw::Reduce>;

__kernel void aigpu_soft_dtw_forward(const ForwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_soft_dtw_backward(const BackwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_soft_dtw_reduce(const ReduceLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
