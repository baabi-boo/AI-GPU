// SPDX-License-Identifier: Apache-2.0
#include "source.hpp"
#include "gradients.hpp"
#include "fold_gradient.hpp"
#include "folded_map.hpp"
#include "materialize.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

using namespace aigpu::flash::latent;

__kernel void aigpu_mla_project(const ProjectLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_mla_materialize(const MaterializeLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_mla_attention(const AttentionLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_mla_partial(const PartialLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_mla_weights(const WeightGradientLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_mla_cache(const CacheGradientLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_mla_fold(const FoldLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_mla_folded_map(const FoldedMapLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_mla_folded_backward(const FoldedGradientLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_mla_unfold_backward(const UnfoldGradientLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
