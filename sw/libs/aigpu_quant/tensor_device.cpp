// SPDX-License-Identifier: Apache-2.0
#include "affine.hpp"
#include "tensor_device.hpp"

__kernel void aigpu_convert(const aigpu::tensor::Conversion* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
