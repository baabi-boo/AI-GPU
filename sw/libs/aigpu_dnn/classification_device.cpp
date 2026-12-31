// SPDX-License-Identifier: Apache-2.0
#include "cross_entropy.hpp"
#include "shards.hpp"
#include "../aigpu_quant/tensor_device.hpp"

__kernel void aigpu_softmax(const aigpu::dnn::SoftmaxForward* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_softmax_backward(const aigpu::dnn::DifferentiateSoftmax* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_cross_entropy(const aigpu::dnn::Classification* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_reduce_loss(const aigpu::dnn::LossReduction* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_mean_gradient(const aigpu::dnn::AverageGradient* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_split_scores(const aigpu::dnn::ShardLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_merge_scores(const aigpu::dnn::MergeLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_apply_scores(const aigpu::dnn::ApplyLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
