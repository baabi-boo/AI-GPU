// SPDX-License-Identifier: Apache-2.0
#include "mass_gradient.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

using Samples = aigpu::tensor::Launch<aigpu::dnn::objectives::Samples>;
using Final = aigpu::tensor::Launch<aigpu::dnn::objectives::Finalize>;
using Logits = aigpu::tensor::Launch<aigpu::dnn::objectives::LogitGradient>;
using Mass = aigpu::tensor::Launch<aigpu::dnn::objectives::MassGradient>;

__kernel void aigpu_ce_samples(const Samples* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_ce_finalize(const Final* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_ce_logit_gradient(const Logits* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_ce_mass_gradient(const Mass* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
