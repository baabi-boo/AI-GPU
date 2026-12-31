// SPDX-License-Identifier: Apache-2.0
#include "resample.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace resize = aigpu::dnn::resize;
using FilterLaunch = aigpu::tensor::Launch<resize::Filter>;
using InverseLaunch = aigpu::tensor::Launch<resize::Inverse>;
using ResampleLaunch = aigpu::tensor::Launch<resize::Resample>;
using ParametersLaunch = aigpu::tensor::Launch<resize::Parameters>;

__kernel void aigpu_resize_filter(const FilterLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_resize_inverse(const InverseLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_resize_resample(const ResampleLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_resize_parameters(const ParametersLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
