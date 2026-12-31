// SPDX-License-Identifier: Apache-2.0
#include "parameters.hpp"
#include "../aigpu_quant/tensor_device.hpp"

__kernel void aigpu_flash_prepare(const aigpu::flash::PrepareLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_flash_dq(const aigpu::flash::QueryLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_flash_dkv(const aigpu::flash::KeyValueLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_flash_dbias(const aigpu::flash::BiasLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_flash_head_sums(const aigpu::flash::ParameterReductionLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_flash_parameters(const aigpu::flash::ParameterLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
