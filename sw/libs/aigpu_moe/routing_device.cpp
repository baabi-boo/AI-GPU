// SPDX-License-Identifier: Apache-2.0

#include "feedback.hpp"
#include "gradient.hpp"
#include "routing.hpp"
#include "sequence_loss.hpp"
#include "transfer.hpp"
#include "../aigpu_quant/tensor_device.hpp"

using namespace aigpu::moe;

__kernel void aigpu_moe_gate(const GateLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_moe_admit(const AdmitLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_moe_prefix(const PrefixLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_moe_assign(const AssignLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_moe_reverse(const ReverseLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_moe_audit(const AuditLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_moe_scatter(const ScatterLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_moe_combine(const CombineLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_moe_weight_gradient(const WeightGradientLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_moe_router_gradient(const RouterGradientLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_moe_feedback(const FeedbackLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_moe_measure(const MeasureLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}

__kernel void aigpu_moe_sequence_reduce(const SequenceReduceLaunch* __UNIFORM__ args) {
  aigpu::tensor::invoke(*args);
}
