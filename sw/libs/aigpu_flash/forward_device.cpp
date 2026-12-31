// SPDX-License-Identifier: Apache-2.0
#include "split.hpp"
#include "../aigpu_quant/tensor_device.hpp"

__kernel void aigpu_flash_angles(const aigpu::flash::BuildRotaryLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_flash_rotate(const aigpu::flash::RotateLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_flash_dense(const aigpu::flash::ForwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_flash_inspect(const aigpu::flash::InspectLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_flash_partial(const aigpu::flash::PartialLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_flash_combine(const aigpu::flash::CombineLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
