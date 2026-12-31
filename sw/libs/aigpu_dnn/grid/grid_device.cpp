// SPDX-License-Identifier: Apache-2.0
#include "affine.hpp"
#include "samples.hpp"
#include "gradient.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace grid = aigpu::dnn::grid;
using PrepareLaunch = aigpu::tensor::Launch<grid::Prepare>;
using SampleLaunch = aigpu::tensor::Launch<grid::Sample>;
using SlopeLaunch = aigpu::tensor::Launch<grid::Slope>;
using ParametersLaunch = aigpu::tensor::Launch<grid::Parameters>;
using GenerateLaunch = aigpu::tensor::Launch<grid::affine::GeneratePass>;
using GradientLaunch = aigpu::tensor::Launch<grid::affine::GradientPass>;

__kernel void aigpu_grid_prepare(const PrepareLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_grid_sample(const SampleLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_grid_slope(const SlopeLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_grid_parameters(const ParametersLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_affine_grid_generate(const GenerateLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_affine_grid_gradient(const GradientLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
