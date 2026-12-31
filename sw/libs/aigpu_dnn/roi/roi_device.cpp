// SPDX-License-Identifier: Apache-2.0
#include "passes.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace roi = aigpu::dnn::roi;
using PrepareLaunch = aigpu::tensor::Launch<roi::Prepare>;
using ForwardLaunch = aigpu::tensor::Launch<roi::Forward>;
using ImagesLaunch = aigpu::tensor::Launch<roi::Images>;
using ParametersLaunch = aigpu::tensor::Launch<roi::Parameters>;
using BoxesLaunch = aigpu::tensor::Launch<roi::Boxes>;

__kernel void aigpu_roi_prepare(const PrepareLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_roi_forward(const ForwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_roi_images(const ImagesLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_roi_parameters(const ParametersLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_roi_boxes(const BoxesLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
