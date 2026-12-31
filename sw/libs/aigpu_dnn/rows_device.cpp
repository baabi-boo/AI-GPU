// SPDX-License-Identifier: Apache-2.0
#include "reduce.hpp"
#include "normalize.hpp"
#include "../aigpu_quant/tensor_device.hpp"

__kernel void aigpu_reduce_rows(const aigpu::dnn::RowReduction* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_partial_rows(const aigpu::dnn::RowPieces* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_combine_rows(const aigpu::dnn::RowMerge* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_normalize(const aigpu::dnn::NormalizeRows* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_normalize_backward(const aigpu::dnn::DifferentiateNorm* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_norm_parameters(const aigpu::dnn::NormGradients* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
