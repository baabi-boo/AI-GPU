// SPDX-License-Identifier: Apache-2.0
#include "reduction.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

using PackedReduction = aigpu::tensor::Launch<aigpu::blas::packed::Reduction>;

__kernel void aigpu_mm_reduce(const PackedReduction* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
