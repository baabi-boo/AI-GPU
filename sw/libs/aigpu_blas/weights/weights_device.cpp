// SPDX-License-Identifier: Apache-2.0
#include "projection.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace weights = aigpu::blas::weights;
using CastLaunch = aigpu::tensor::Launch<weights::Prepare>;
using PartLaunch = aigpu::tensor::Launch<weights::Split>;
using ForwardLaunch = aigpu::tensor::Launch<weights::Forward>;
using AdjointLaunch = aigpu::tensor::Launch<weights::Pullback>;

__kernel void aigpu_weights_prepare(const CastLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_weights_split(const PartLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_weights_forward(const ForwardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_weights_pullback(const AdjointLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
