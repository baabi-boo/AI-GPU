// SPDX-License-Identifier: Apache-2.0
#include "backward.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace ssm = aigpu::dnn::ssm;
using ScanLaunch = aigpu::tensor::Launch<ssm::Scan>;
using AdjointLaunch = aigpu::tensor::Launch<ssm::Adjoint>;
using ParametersLaunch = aigpu::tensor::Launch<ssm::ParameterGradient>;

__kernel void aigpu_ssm_scan(const ScanLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_ssm_adjoint(const AdjointLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_ssm_parameters(const ParametersLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
