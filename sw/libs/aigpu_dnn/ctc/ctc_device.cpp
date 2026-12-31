// SPDX-License-Identifier: Apache-2.0
#include "reduce.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace ctc = aigpu::dnn::ctc;
using ForwardLaunch = aigpu::tensor::Launch<ctc::Forward>;
using ReverseLaunch = aigpu::tensor::Launch<ctc::Reverse>;
using ReduceLaunch = aigpu::tensor::Launch<ctc::Reduce>;

__kernel void aigpu_ctc_forward(const ForwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_ctc_reverse(const ReverseLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_ctc_reduce(const ReduceLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
