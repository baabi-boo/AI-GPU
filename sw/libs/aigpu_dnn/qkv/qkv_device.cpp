// SPDX-License-Identifier: Apache-2.0
#include "operations.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace qkv = aigpu::dnn::qkv;

using HeadLaunch = aigpu::tensor::Launch<qkv::HeadPass>;
using PackedBiasLaunch = aigpu::tensor::Launch<qkv::BiasGradient>;
using AffineLaunch = aigpu::tensor::Launch<qkv::AffineGradient>;
using CoefficientLaunch = aigpu::tensor::Launch<qkv::RotaryGradient>;

__kernel void aigpu_qkv_heads(const HeadLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_qkv_bias(const PackedBiasLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_qkv_affine(const AffineLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_qkv_coefficients(const CoefficientLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
