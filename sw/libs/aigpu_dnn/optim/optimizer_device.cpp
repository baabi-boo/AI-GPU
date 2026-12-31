// SPDX-License-Identifier: Apache-2.0
#include "update.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

using Scan = aigpu::tensor::Launch<aigpu::dnn::optim::Scan>;
using Reduce = aigpu::tensor::Launch<aigpu::dnn::optim::Reduce>;
using Update = aigpu::tensor::Launch<aigpu::dnn::optim::Update>;

__kernel void aigpu_opt_scan(const Scan* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_opt_reduce(const Reduce* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_opt_update(const Update* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
