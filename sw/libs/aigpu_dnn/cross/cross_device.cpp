// SPDX-License-Identifier: Apache-2.0
#include "gradients.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace cross = aigpu::dnn::cross;
using EncodeLaunch = aigpu::tensor::Launch<cross::Encode>;
using AttendLaunch = aigpu::tensor::Launch<cross::Attend>;
using FinishLaunch = aigpu::tensor::Launch<cross::Finish>;
using OutputLaunch = aigpu::tensor::Launch<cross::OutputParameters>;
using SeedLaunch = aigpu::tensor::Launch<cross::Seed>;
using EdgesLaunch = aigpu::tensor::Launch<cross::Edges>;
using DenseLaunch = aigpu::tensor::Launch<cross::DenseTranspose>;
using GainsLaunch = aigpu::tensor::Launch<cross::Gains>;

__kernel void aigpu_cross_encode(const EncodeLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_cross_attend(const AttendLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_cross_finish(const FinishLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_cross_output_parameters(const OutputLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_cross_seed(const SeedLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_cross_edges(const EdgesLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_cross_dense_transpose(const DenseLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_cross_gains(const GainsLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
