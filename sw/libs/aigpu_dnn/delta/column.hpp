// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "features.hpp"
#include "decay.hpp"

namespace aigpu::dnn::delta::detail {

/// A column receives the adjoint carried from the next token plus the
/// current readout. The in-place carry buffer is private to the owner
/// of this head for the entire reverse traversal.
class Column {
public:
  Column(const Data& data, const Step& step, size_t value)
      : data_(data), step_(step), value_(value), index_(step.values + value),
        history_(History::open(data, step, value)),
        carry_(data.temporary(Carry), step.address + value) {}

  Status backward(const Features& features, const Decay& decay, Total& beta, Metrics& metrics) {
    const auto& m = data_.model;
    double input = 0;
    double retention = 0;
    if (step_.token.active) {
      // Write dQ from the current state and form h = K^T dS.
      Total h;
      Status status = readout(features, h);
      if (status != Status::ok) {
        return status;
      }
      if (m.recurrent()) {
        Total residual;
        if (m.wants(AIGPU_DELTA_K) || m.wants(AIGPU_DELTA_BETA)) {
          residual = error(data_, step_, history_, value_);
        }
        Total drive = step_.beta.apply(h);
        input = drive.value();
        if (m.wants(AIGPU_DELTA_BETA)) {
          multiply_add(beta, residual, h);
        }
        status = propagate(features, decay, drive, step_.beta.apply(residual), retention);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    Status status = Status::ok;
    if (m.wants(AIGPU_DELTA_V)) {
      status = data_.write(Model::derivative(AIGPU_DELTA_V), index_, input, metrics);
    }
    if (status == Status::ok && m.wants(AIGPU_DELTA_VALUE_DECAY)) {
      status = data_.write(Model::derivative(AIGPU_DELTA_VALUE_DECAY), index_, retention, metrics);
    }
    return status;
  }

private:
  const Data& data_;
  const Step& step_;
  size_t value_;
  size_t index_;
  History history_;
  Accumulators carry_;
  Complement complement_;

  Status readout(const Features& features, Total& h) {
    const Model& m = data_.model;
    double dy = data_.source(Model::Upstream)[index_];
    auto gate = Gate::at(data_, index_);
    Total seed;
    ffn::multiply(seed, dy * m.config.scale, gate.value);
    for (size_t i = 0; i < m.config.keys; ++i) {
      if (m.wants(AIGPU_DELTA_Q)) {
        features.query(i, scaled(seed, history_.current(i)));
      }
      if (carry_.present()) {
        size_t pos = i * m.config.values;
        auto gradient = carry_.read(pos);
        gradient.merge(scaled(seed, step_.query[i]));
        if (!gradient.valid()) {
          return Status::overflow;
        }
        carry_.write(pos, gradient);
        h.merge(scaled(gradient, step_.key[i]));
        if (Complement::needed(m)) {
          complement_.observe(step_, i, gradient);
        }
      }
    }
    return h.valid() ? Status::ok : Status::overflow;
  }

  /// For S = P + K * beta * (V - K^T P), the direct key
  /// gradient is dS * beta * residual. The prediction contributes
  /// -P * dV to dK and -K * dV to dP. ADDITIVE omits both terms.
  Status propagate(const Features& features, const Decay& decay, Total drive,
                   Total update, double& value_gradient) const {
    const Model& m = data_.model;
    bool prediction = !m.flag(AIGPU_DELTA_ADDITIVE);
    bool coefficients = m.decay() || m.wants(AIGPU_DELTA_VALUE_DECAY);
    bool prior = coefficients || (prediction && m.wants(AIGPU_DELTA_K));
    Total column;
    for (size_t i = 0; i < m.config.keys; ++i) {
      size_t pos = i * m.config.values;
      auto gradient = carry_.read(pos);
      double factor = step_.retention(data_, i, value_);
      double p = prior ? history_.prior(i) * factor : 0;
      if (m.wants(AIGPU_DELTA_K)) {
        Total key;
        multiply_add(key, gradient, update);
        if (prediction) {
          key.merge(scaled(drive, -p));
        }
        features.key(i, key);
      }
      if (prediction) {
        Total prior_gradient = gradient;
        gradient.merge(scaled(drive, -step_.key[i]));
        if (Complement::needed(m)
            && __builtin_fabs(gradient.value()) < 1e-7 * __builtin_fabs(prior_gradient.value())) {
          gradient = complement_.apply(step_, i, prior_gradient, m.config.epsilon, 0);
        }
      }
      if (!gradient.valid()) {
        return Status::overflow;
      }
      if (coefficients) {
        auto adjoint = scaled(gradient, p);
        if (m.decay()) {
          decay.bucket.merge(step_.decay_index(m, i), adjoint);
        }
        if (m.wants(AIGPU_DELTA_VALUE_DECAY)) {
          column.merge(adjoint);
        }
      }
      carry_.write(pos, step_.token.reset ? Total{} : scaled(gradient, factor));
    }
    value_gradient = column.value();
    return column.valid() ? Status::ok : Status::overflow;
  }
};

} // namespace aigpu::dnn::delta::detail
