// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "arithmetic.hpp"

namespace aigpu::dnn::delta {
namespace detail {

inline Status norm(const Data& data, size_t operand, size_t scratch, size_t vector) {
  auto norms = data.temporary(scratch);
  if (!norms.data) {
    return Status::ok;
  }
  auto values = data.source(Model::source(operand));
  const auto& c = data.model.config;
  Total squares{c.epsilon, 0};
  for (size_t i = 0; i < c.keys; ++i) {
    double x = values[vector * c.keys + i];
    squares.add(x * x);
  }
  if (!squares.valid() || !(squares.value() > 0)) {
    return Status::nonfinite;
  }
  norms[vector] = 1 / sqrt(squares.value());
  return Status::ok;
}

inline Status beta(const Data& data, size_t sample) {
  auto input = data.source(Model::source(AIGPU_DELTA_BETA));
  if (!input.data) {
    return Status::ok;
  }
  float value = input[sample];
  if (!kernels::finite(value)) {
    return Status::nonfinite;
  }
  auto output = data.temporary(BetaPair);
  if (output.data) {
    auto pair = ffn::Logistic::evaluate(value);
    output[2 * sample] = pair.high;
    output[2 * sample + 1] = pair.low;
  } else if (!(value >= 0 && value <= 2)) {
    return Status::invalid_argument;
  }
  return Status::ok;
}

inline Status retention(const Data& data, size_t sample) {
  const auto& m = data.model;
  auto raw = data.source(Model::source(AIGPU_DELTA_DECAY));
  auto values = data.temporary(Retention);
  auto slopes = data.temporary(StepSlope);
  auto rates = data.temporary(RateSlope);
  if (raw.data) {
    size_t head = sample % m.config.heads;
    auto steps = data.source(Model::source(AIGPU_DELTA_DT_BIAS));
    auto parameter = data.source(Model::source(AIGPU_DELTA_LOG_A));
    double bias = steps.data ? steps[head] : 0;
    double log_a = parameter.data ? parameter[head] : 0;
    for (size_t i = 0; i < m.decays(); ++i) {
      size_t p = sample * m.decays() + i;
      Retain coefficient;
      Status status = m.flag(AIGPU_DELTA_SOFTPLUS)
                    ? Retain::derive(raw[p], bias, log_a, coefficient)
                    : Retain::direct(raw[p], coefficient);
      if (status != Status::ok) {
        return status;
      }
      values[p] = coefficient.value;
      if (slopes.data) {
        slopes[p] = coefficient.step;
      }
      if (rates.data) {
        rates[p] = coefficient.rate;
      }
    }
  }
  auto raw_value = data.source(Model::source(AIGPU_DELTA_VALUE_DECAY));
  if (raw_value.data) {
    auto coefficients = data.temporary(ValueRetention);
    for (size_t j = 0; j < m.config.values; ++j) {
      size_t index = sample * m.config.values + j;
      Retain coefficient;
      Status status = Retain::direct(raw_value[index], coefficient);
      if (status != Status::ok) {
        return status;
      }
      coefficients[index] = coefficient.value;
    }
  }
  return Status::ok;
}

/// Time-independent work is fanned out over all physical tokens.
/// The first head of a group owns its Q and K normalization factors.
struct Signals {
  static bool required(const Model& m) {
    return m.prepared();
  }

  static size_t tasks(const Model& m) {
    return m.samples();
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    size_t fanout = data.model.fanout();
    for (size_t i = range.begin; i < range.end; ++i) {
      Status status = beta(data, i);
      if (status == Status::ok) {
        status = retention(data, i);
      }
      if (status == Status::ok && i % fanout == 0) {
        status = norm(data, AIGPU_DELTA_Q, QueryNorm, i / fanout);
        if (status == Status::ok) {
          status = norm(data, AIGPU_DELTA_K, KeyNorm, i / fanout);
        }
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Prepare = batch::Pass<Model, detail::Signals>;

} // namespace aigpu::dnn::delta
