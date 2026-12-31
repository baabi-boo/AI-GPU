// SPDX-License-Identifier: Apache-2.0
#include "affine_gradient.hpp"
#include "map.hpp"
#include "../aigpu_quant/tensor_device.hpp"

__kernel void aigpu_pointwise(const aigpu::dnn::Forward* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_pointwise_backward(const aigpu::dnn::Backward* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_affine_gradient(const aigpu::dnn::ParameterGradient* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
