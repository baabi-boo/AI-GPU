// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"
#include "../ffn/arithmetic.hpp"

namespace aigpu::dnn::conv::detail {

/// All scaled terms, including the residual, remain in the corrected
/// sum for a linear branch. A tiny bias can be the entire result if
/// the convolution and residual have opposite signs.
inline Total scale(Total value, double multiplier) {
  Total result;
  ffn::multiply(result, value.high, multiplier);
  ffn::multiply(result, value.low, multiplier);
  return result;
}

struct Branch {
  Total value;
  double derivative = 0;

  Status activate(const Config& config, Total input) {
    if (!input.valid()) {
      return Status::overflow;
    }
    if (config.activation == AIGPU_CONV_IDENTITY
        || (config.activation == AIGPU_CONV_RELU && input.value() > 0)) {
      value = input;
      derivative = 1;
      return Status::ok;
    }
    ffn::Config activation{};
    activation.activation = config.activation;
    ffn::ActivationPair pair;
    Status status = ffn::ActivationPair::evaluate(activation, input.value(), pair);
    if (status == Status::ok) {
      value = {pair.value, 0};
      derivative = pair.slope;
    }
    return status;
  }
};

/// Forward owns each output and its local residual gradient. The
/// reverse passes consume the activation and the seed before alpha,
/// allowing one upstream read for all convolution derivatives.
inline Status finish(const Data& data, size_t i, size_t channel, Total sum, bool active,
                     Metrics& metrics) {
  const auto& m = data.model;
  const auto& c = m.config;
  auto bias = data.source(Model::source(AIGPU_CONV_BIAS));
  auto gain = data.source(Model::source(AIGPU_CONV_GAIN));
  auto residual = data.source(Model::source(AIGPU_CONV_RESIDUAL));
  auto upstream = data.source(Model::Upstream);
  double dy = active && upstream.data ? upstream[i] : 0;
  double multiplier = gain.data ? double(gain[channel]) : 1;
  Total output;
  Branch branch;
  if (active) {
    Total feature = scale(sum, c.alpha);
    if (bias.data) {
      feature.add(bias[channel]);
    }
    Status status = branch.activate(c, feature);
    if (status != Status::ok) {
      return status;
    }
    output = scale(branch.value, multiplier);
    if (residual.data) {
      ffn::multiply(output, residual[i], c.beta);
    }
  }
  auto delta = data.temporary(Delta);
  if (delta.data) {
    delta[i] = dy * multiplier * branch.derivative;
    if (!__builtin_isfinite(delta[i])) {
      return Status::overflow;
    }
  }
  auto activated = data.temporary(Activated);
  if (activated.data) {
    activated[i] = branch.value.value();
  }
  Status status = data.write(Model::Result, i, output.value(), metrics);
  if (status == Status::ok && m.wants(AIGPU_CONV_RESIDUAL)) {
    status = data.write(Model::derivative(AIGPU_CONV_RESIDUAL), i, dy * c.beta, metrics);
  }
  return status;
}

} // namespace aigpu::dnn::conv::detail
