// SPDX-License-Identifier: Apache-2.0
#include "passes.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace deform = aigpu::dnn::deform;
using PrepareLaunch = aigpu::tensor::Launch<deform::Prepare>;
using SampleLaunch = aigpu::tensor::Launch<deform::Sample>;
using ForwardLaunch = aigpu::tensor::Launch<deform::Forward>;
using FiltersLaunch = aigpu::tensor::Launch<deform::Filters>;
using TransposeLaunch = aigpu::tensor::Launch<deform::Transpose>;
using ImagesLaunch = aigpu::tensor::Launch<deform::Images>;
using ParametersLaunch = aigpu::tensor::Launch<deform::Parameters>;
using ProjectionLaunch = aigpu::tensor::Launch<deform::Projection>;

__kernel void aigpu_deform_prepare(const PrepareLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_deform_sample(const SampleLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_deform_forward(const ForwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_deform_filters(const FiltersLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_deform_transpose(const TransposeLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_deform_images(const ImagesLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_deform_parameters(const ParametersLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_deform_projection(const ProjectionLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
