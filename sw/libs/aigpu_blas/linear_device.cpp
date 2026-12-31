// SPDX-License-Identifier: Apache-2.0
#include "linear.hpp"
#include "../aigpu_quant/tensor_device.hpp"

__kernel void aigpu_compress(const aigpu::blas::linear::Compression* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_expand(const aigpu::blas::linear::Expansion* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_linear(const aigpu::blas::linear::Multiplication* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
