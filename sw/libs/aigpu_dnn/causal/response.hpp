// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "timeline.hpp"
#include "../ffn/arithmetic.hpp"

namespace aigpu::dnn::causal {

using ffn::ActivationPair;

namespace detail {

/// Select the common FFN value/slope pair. Keep the C enumerations
/// independent so including one C interface never requires the other.
inline Status activation(uint32_t mode, double x, ActivationPair& pair) {
  static_assert(uint32_t(AIGPU_CAUSAL_IDENTITY) == AIGPU_FFN_IDENTITY);
  static_assert(uint32_t(AIGPU_CAUSAL_RELU) == AIGPU_FFN_RELU);
  static_assert(uint32_t(AIGPU_CAUSAL_SILU) == AIGPU_FFN_SILU);
  static_assert(uint32_t(AIGPU_CAUSAL_GELU) == AIGPU_FFN_GELU);
  static_assert(uint32_t(AIGPU_CAUSAL_GELU_TANH) == AIGPU_FFN_GELU_TANH);
  static_assert(uint32_t(AIGPU_CAUSAL_SIGMOID) == AIGPU_FFN_SIGMOID);
  static_assert(uint32_t(AIGPU_CAUSAL_SQUARED_RELU) == AIGPU_FFN_SQUARED_RELU);
  ffn::Config config{};
  config.activation = mode;
  return ActivationPair::evaluate(config, x, pair);
}

inline Status input_gate(const Data& data, size_t index, ActivationPair& gate) {
  auto values = data.source(Model::source(AIGPU_CAUSAL_INPUT_GATE));
  if (!values.data) {
    gate = {1, 0};
    return Status::ok;
  }
  return activation(data.model.config.input_activation, values[index], gate);
}

inline Status drive(const Data& data, size_t index, double& value) {
  ActivationPair gate;
  Status status = input_gate(data, index, gate);
  if (status == Status::ok) {
    value = gate.value * data.source(Model::source(AIGPU_CAUSAL_X))[index];
    if (!__builtin_isfinite(value)) {
      return Status::overflow;
    }
  }
  return status;
}

/// Both filter taps and final history read from this address space.
/// A position below the boundary of the current segment reads as zero.
inline Status sample(const Data& data, const Timeline& axis, size_t channel,
                     size_t position, size_t floor, double& value) {
  value = 0;
  if (position < floor) {
    return Status::ok;
  }
  const Model& m = data.model;
  if (position < m.history()) {
    if (m.has(AIGPU_CAUSAL_INITIAL)) {
      size_t index = (axis.sequence() * m.config.input + channel) * m.history() + position;
      value = data.source(Model::source(AIGPU_CAUSAL_INITIAL))[index];
    }
    return Status::ok;
  }
  size_t row;
  Status status = axis.physical(position, row);
  if (status != Status::ok) {
    return status;
  }
  size_t index = row * m.config.input + channel;
  if (m.cache()) {
    value = data.temporary(Drive)[index];
    return Status::ok;
  }
  return drive(data, index, value);
}

inline Status convolve(const Data& data, const Timeline& axis, const Point& token,
                       size_t output, ActivationPair& result) {
  const auto& m = data.model;
  const auto& c = m.config;
  auto bias = data.source(Model::source(AIGPU_CAUSAL_BIAS));
  auto filter = data.source(Model::source(AIGPU_CAUSAL_FILTER));
  Total sum;
  if (bias.data) {
    sum.add(bias[output]);
  }
  size_t start = token.position - m.history();
  size_t group = output / m.out_group();
  for (size_t lane = 0; lane < m.in_group(); ++lane) {
    size_t channel = group * m.in_group() + lane;
    size_t base = (output * m.in_group() + lane) * c.width;
    for (size_t k = 0; k < c.width; ++k) {
      double x;
      Status status = sample(data, axis, channel, start + k * c.dilation, token.floor, x);
      if (status != Status::ok) {
        return status;
      }
      ffn::multiply(sum, filter[base + k], x);
    }
  }
  return activation(c.activation, sum.value(), result);
}

inline Status publish(const Data& data, size_t i, const ActivationPair& pair,
                      bool active, Metrics& metrics) {
  const Model& m = data.model;
  ActivationPair gate{1, 0};
  if (active && m.has(AIGPU_CAUSAL_GATE)) {
    auto gates = data.source(Model::source(AIGPU_CAUSAL_GATE));
    Status status = activation(m.config.gate_activation, gates[i], gate);
    if (status != Status::ok) {
      return status;
    }
  }
  Total y;
  ffn::multiply(y, gate.value, pair.value);
  if (active && m.has(AIGPU_CAUSAL_RESIDUAL)) {
    auto residual = data.source(Model::source(AIGPU_CAUSAL_RESIDUAL));
    ffn::multiply(y, m.config.beta, residual[i]);
  }
  Status status = data.write(Model::Result, i, y.value(), metrics);
  if (status != Status::ok || !m.config.gradients) {
    return status;
  }
  double dy = active ? data.source(Model::Upstream)[i] : 0;
  auto delta = data.temporary(Delta);
  if (delta.data) {
    delta[i] = dy * gate.value * pair.slope;
    if (!__builtin_isfinite(delta[i])) {
      return Status::overflow;
    }
  }
  if (m.wants(AIGPU_CAUSAL_GATE)) {
    double gradient = dy * pair.value * gate.slope;
    status = data.write(Model::derivative(AIGPU_CAUSAL_GATE), i, gradient, metrics);
  }
  if (status == Status::ok && m.wants(AIGPU_CAUSAL_RESIDUAL)) {
    status = data.write(Model::derivative(AIGPU_CAUSAL_RESIDUAL), i, dy * m.config.beta, metrics);
  }
  return status;
}

} // namespace detail

} // namespace aigpu::dnn::causal
