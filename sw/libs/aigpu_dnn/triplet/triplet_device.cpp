// SPDX-License-Identifier: Apache-2.0
#include "reverse.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace triplet = aigpu::dnn::triplet;
using PrepareLaunch = aigpu::tensor::Launch<triplet::Prepare>;
using SelectLaunch = aigpu::tensor::Launch<triplet::Select>;
using ObjectiveLaunch = aigpu::tensor::Launch<triplet::Objective>;
using ReverseLaunch = aigpu::tensor::Launch<triplet::Reverse>;

__kernel void aigpu_triplet_prepare(const PrepareLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_triplet_select(const SelectLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_triplet_objective(const ObjectiveLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_triplet_reverse(const ReverseLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
