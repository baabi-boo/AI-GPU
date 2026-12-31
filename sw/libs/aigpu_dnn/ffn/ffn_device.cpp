// SPDX-License-Identifier: Apache-2.0
#include "backward.hpp"
#include "forward.hpp"
#include "normalization.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace ffn = aigpu::dnn::ffn;

using PrepareLaunch = aigpu::tensor::Launch<ffn::Prepare>;
using ExpandLaunch = aigpu::tensor::Launch<ffn::Expansion>;
using OutputLaunch = aigpu::tensor::Launch<ffn::Output>;
using DownLaunch = aigpu::tensor::Launch<ffn::DownGradient>;
using HiddenLaunch = aigpu::tensor::Launch<ffn::HiddenGradient>;
using ParameterLaunch = aigpu::tensor::Launch<ffn::ExpandGradient>;
using InputLaunch = aigpu::tensor::Launch<ffn::InputGradient>;
using RestoreLaunch = aigpu::tensor::Launch<ffn::Restore>;
using AffineLaunch = aigpu::tensor::Launch<ffn::AffineGradient>;

__kernel void aigpu_ffn_prepare(const PrepareLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_ffn_expand(const ExpandLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_ffn_contract(const OutputLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_ffn_down_gradient(const DownLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_ffn_hidden_gradient(const HiddenLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_ffn_expand_gradient(const ParameterLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_ffn_input_gradient(const InputLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_ffn_restore(const RestoreLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_ffn_affine_gradient(const AffineLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
