// SPDX-License-Identifier: Apache-2.0
#include "reduce.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace pcen = aigpu::dnn::pcen;
using ForwardLaunch = aigpu::tensor::Launch<pcen::Forward>;
using ReverseLaunch = aigpu::tensor::Launch<pcen::Reverse>;
using ReduceLaunch = aigpu::tensor::Launch<pcen::Reduce>;

__kernel void aigpu_pcen_forward(const ForwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_pcen_reverse(const ReverseLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_pcen_reduce(const ReduceLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
