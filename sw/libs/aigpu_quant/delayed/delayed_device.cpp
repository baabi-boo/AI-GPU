// SPDX-License-Identifier: Apache-2.0
#include "cast.hpp"
#include "../tensor_device.hpp"

using Observe = aigpu::tensor::Launch<aigpu::quant::delayed::Observe>;
using Calibrate = aigpu::tensor::Launch<aigpu::quant::delayed::Calibrate>;
using Cast = aigpu::tensor::Launch<aigpu::quant::delayed::Cast>;

__kernel void aigpu_q_observe(const Observe* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_q_calibrate(const Calibrate* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_q_cast(const Cast* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
