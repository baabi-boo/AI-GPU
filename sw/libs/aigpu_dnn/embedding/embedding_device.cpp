// SPDX-License-Identifier: Apache-2.0
#include "gradient.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace embedding = aigpu::dnn::embedding;

using Renorm = aigpu::tensor::Launch<embedding::Renormalize>;
using Gather = aigpu::tensor::Launch<embedding::Gather>;
using Pullback = aigpu::tensor::Launch<embedding::TableGradient>;
using Sample = aigpu::tensor::Launch<embedding::SampleGradient>;

__kernel void aigpu_emb_renorm(const Renorm* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_emb_gather(const Gather* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_emb_table_gradient(const Pullback* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_emb_sample_gradient(const Sample* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
