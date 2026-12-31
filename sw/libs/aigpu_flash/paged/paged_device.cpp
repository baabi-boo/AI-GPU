// SPDX-License-Identifier: Apache-2.0
#include "write.hpp"
#include "packed.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

using namespace aigpu::flash::paged;

__kernel void aigpu_paged_repack(const RepackLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_paged_validate(const ValidateLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_paged_apply(const ApplyLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_paged_gather(const GatherLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_paged_attention(const AttentionLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_paged_partial(const PartialLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
