// SPDX-License-Identifier: Apache-2.0
#include "normalize.hpp"
#include "parameters.hpp"
#include "statistics.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace channel = aigpu::dnn::channel_norm;
using MomentsLaunch = aigpu::tensor::Launch<channel::Moments>;
using ResolveLaunch = aigpu::tensor::Launch<channel::Resolve>;
using ForwardLaunch = aigpu::tensor::Launch<channel::Forward>;
using CovarianceLaunch = aigpu::tensor::Launch<channel::Covariance>;
using ProjectLaunch = aigpu::tensor::Launch<channel::ResolveCovariance>;
using GradientLaunch = aigpu::tensor::Launch<channel::Gradient>;
using ParametersLaunch = aigpu::tensor::Launch<channel::Parameters>;

__kernel void aigpu_channel_moments(const MomentsLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_channel_resolve(const ResolveLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_channel_forward(const ForwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_channel_covariance(const CovarianceLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_channel_project(const ProjectLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_channel_gradient(const GradientLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_channel_parameters(const ParametersLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
