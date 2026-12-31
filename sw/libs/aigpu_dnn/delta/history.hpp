// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "arithmetic.hpp"

namespace aigpu::dnn::delta::detail {

struct Token {
  size_t batch;
  size_t time;
  size_t row;
  bool active;
  bool reset;

  static Status load(const Data& data, size_t batch, size_t time, Token& result) {
    size_t row = batch * data.model.config.tokens + time;
    bool enabled;
    bool reset;
    Status status = data.enabled(Model::Enabled, row, enabled);
    if (status == Status::ok) {
      status = data.enabled(Model::Reset, row, reset);
    }
    if (status == Status::ok) {
      result = {batch, time, row, enabled, enabled && reset && data.model.flag(AIGPU_DELTA_RESET)};
    }
    return status;
  }
};

struct Vector {
  Span<const float> input;
  double inverse;

  double operator[](size_t i) const {
    return double(input[i]) * inverse;
  }

  static Vector at(const Data& data, size_t vector, size_t operand, size_t norm) {
    size_t width = data.model.config.keys;
    auto values = data.source(Model::source(operand));
    auto factors = data.temporary(norm);
    return {values.slice(vector * width, width), factors.data ? factors[vector] : 1};
  }
};

/// A head at a fixed time. Each value coordinate carries an independent
/// column of a D by V matrix. Columns share keys and scalar logits.
struct Step {
  size_t sequence_head;
  size_t sample;
  size_t vector;
  size_t address;
  size_t values;
  size_t rate;
  Token token;
  Vector query;
  Vector key;
  Beta beta;

  static Step at(const Data& data, Token token, size_t head) {
    const auto& m = data.model;
    const auto& c = m.config;
    size_t sample = token.row * c.heads + head;
    size_t vector = sample / m.fanout();
    size_t owner = token.batch * c.heads + head;
    return {owner, sample, vector, owner * c.keys * c.values, sample * c.values,
            sample * m.decays(), token,
            Vector::at(data, vector, AIGPU_DELTA_Q, QueryNorm),
            Vector::at(data, vector, AIGPU_DELTA_K, KeyNorm),
            Beta::at(data, sample)};
  }

  size_t decay_index(const Model& m, size_t key_feature) const {
    return m.flag(AIGPU_DELTA_KEY_DECAY) ? key_feature : 0;
  }

  double retention(const Data& data, size_t key_feature, size_t value_feature) const {
    auto a = data.temporary(Retention);
    auto b = data.temporary(ValueRetention);
    double row = a.data ? a[rate + decay_index(data.model, key_feature)] : 1;
    double column = b.data ? b[values + value_feature] : 1;
    return row * column;
  }
};

struct History {
  Span<const float> initial;
  Span<double> state;
  size_t prior_offset;
  size_t next_offset;
  size_t address;
  size_t stride;
  bool first;
  bool restart;

  static History open(const Data& data, const Step& step, size_t value) {
    size_t time = step.token.time;
    const Model& m = data.model;
    size_t offset = step.address + value;
    return {data.source(Model::source(AIGPU_DELTA_INITIAL)), data.temporary(Tape),
            time ? m.slot(time - 1) * m.states() + offset : 0,
            m.slot(time) * m.states() + offset, offset, m.config.values,
            time == 0, step.token.reset};
  }

  double prior(size_t i) const {
    if (restart) {
      return 0;
    }
    if (first) {
      return initial.data ? initial[address + i * stride] : 0;
    }
    return state[prior_offset + i * stride];
  }

  void save(size_t i, double x) const {
    state[next_offset + i * stride] = x;
  }

  double current(size_t i) const {
    return state[next_offset + i * stride];
  }
};

/// For a normalized key x, the rank-one subtraction has diagonal
/// (epsilon + sum_{j != i} x[j]^2) / (epsilon + sum_j x[j]^2).
/// When the normalized coordinate rounds to one, evaluating 1-k[i]^2
/// loses this entire diagonal. Accumulate its raw complement and
/// off-diagonal dot before a state or adjoint is overwritten.
struct Complement {
  Total squares;
  Total dot;

  static bool needed(const Model& model) {
    return model.flag(AIGPU_DELTA_NORMALIZE_K) && !model.flag(AIGPU_DELTA_ADDITIVE);
  }

  void observe(const Step& step, size_t i, Total element) {
    double x = step.key.input[i];
    squares.add(x * x);
    dot.merge(scaled(element, x));
  }

  /// For V close to (x^T P) / length, use a difference of squares.
  /// Keep the norm tail through the subtraction, including epsilon
  /// when the largest key coordinate rounds to a unit vector.
  Total prediction_error(const Step& step, double input, double epsilon) const {
    double inv = step.key.inverse;
    Total residual{input, 0};
    residual.merge(scaled(dot, -inv));
    if (__builtin_fabs(residual.value()) < 1e-7 * __builtin_fabs(input)) {
      Total length = squares;
      length.add(epsilon);
      Total numerator = scaled(length, input * input);
      Total inner{dot.high, 0};
      inner.add(dot.low);
      multiply_add(numerator, inner, {-inner.high, -inner.low});
      double denominator = input + inner.value() * inv;
      return scaled(numerator, (inv * inv) / denominator);
    }
    return residual;
  }

  Total apply(const Step& step, size_t i, Total prior, double epsilon, double input) const {
    double x = step.key.input[i];
    Total other = squares;
    other.add(-x * x);
    other.add(epsilon);
    Total neighbors = dot;
    neighbors.merge(scaled(prior, -x));
    Total numerator;
    multiply_add(numerator, prior, other);
    numerator.merge(scaled(neighbors, -x));
    double inv = step.key.inverse;
    Total projected = scaled(scaled(numerator, inv), inv);
    ffn::multiply(projected, step.key[i], input);
    // beta * projected + (1-beta) * prior. Keep a positive sigmoid's
    // small tail independently, even when beta itself rounds to one.
    Total next = step.beta.apply(projected);
    double complement = step.beta.subtract ? step.beta.tail : 1 - step.beta.value;
    next.merge(scaled(prior, complement));
    return next;
  }
};

/// Residual prediction is completed for the whole column before the
/// first state store. This allows the same code to use a rolling
/// inference matrix, a saved tape or a checkpoint replay segment.
inline Total error(const Data& data, const Step& step, const History& history, size_t value,
                   Complement* complement = nullptr) {
  double input = data.source(Model::source(AIGPU_DELTA_V))[step.values + value];
  Total residual{input, 0};
  if (!data.model.flag(AIGPU_DELTA_ADDITIVE)) {
    Complement local;
    bool normalized = Complement::needed(data.model);
    Complement& raw = complement ? *complement : local;
    for (size_t i = 0; i < data.model.config.keys; ++i) {
      double p = step.retention(data, i, value) * history.prior(i);
      if (normalized) {
        raw.observe(step, i, {p, 0});
      } else {
        ffn::multiply(residual, -step.key[i], p);
      }
    }
    if (normalized) {
      return raw.prediction_error(step, input, data.model.config.epsilon);
    }
  }
  return residual;
}

inline Status advance(const Data& data, const Step& step, size_t value, Total* projection) {
  const auto& c = data.model.config;
  History history = History::open(data, step, value);
  if (!step.token.active) {
    for (size_t i = 0; i < c.keys; ++i) {
      history.save(i, history.prior(i));
    }
    return Status::ok;
  }
  Complement complement;
  bool normalized = Complement::needed(data.model);
  Total residual = error(data, step, history, value, normalized ? &complement : nullptr);
  Total update = step.beta.apply(residual);
  if (!update.valid()) {
    return Status::overflow;
  }
  for (size_t i = 0; i < c.keys; ++i) {
    double prior = step.retention(data, i, value) * history.prior(i);
    Total next{prior, 0};
    next.merge(scaled(update, step.key[i]));
    if (normalized && __builtin_fabs(next.value()) < 1e-7 * __builtin_fabs(prior)) {
      double input = data.source(Model::source(AIGPU_DELTA_V))[step.values + value];
      next = complement.apply(step, i, {prior, 0}, c.epsilon, input);
    }
    if (!next.valid()) {
      return Status::overflow;
    }
    double state = next.value();
    history.save(i, state);
    if (projection) {
      ffn::multiply(*projection, step.query[i], state);
    }
  }
  return Status::ok;
}

} // namespace aigpu::dnn::delta::detail
