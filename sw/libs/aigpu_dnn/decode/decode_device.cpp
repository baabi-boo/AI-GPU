// SPDX-License-Identifier: Apache-2.0
#include "write.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace decode = aigpu::dnn::decode;
using SearchLaunch = aigpu::tensor::Launch<decode::Search>;
using WriteLaunch = aigpu::tensor::Launch<decode::Write>;

__kernel void aigpu_decode_search(const SearchLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_decode_write(const WriteLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
