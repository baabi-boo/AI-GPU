// SPDX-License-Identifier: Apache-2.0
#include "analysis.hpp"
#include "synthesis.hpp"
#include "../../aigpu_quant/tensor_device.hpp"

namespace patch = aigpu::dnn::patch;
using IndexLaunch = aigpu::tensor::Launch<patch::Index>;
using SynthesisLaunch = aigpu::tensor::Launch<patch::Synthesis>;
using AnalysisLaunch = aigpu::tensor::Launch<patch::Analysis>;
using WeightLaunch = aigpu::tensor::Launch<patch::Weight>;

__kernel void aigpu_patch_index(const IndexLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_patch_synthesis(const SynthesisLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_patch_analysis(const AnalysisLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_patch_weight(const WeightLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
