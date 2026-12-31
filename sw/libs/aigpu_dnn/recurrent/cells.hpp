// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "views.hpp"

namespace aigpu::dnn::recurrent::detail {

inline double bound(double x, double limit) {
  if (!limit) {
    return x;
  }
  return x < -limit ? -limit : (x > limit ? limit : x);
}

inline bool interior(double value, double limit) {
  return !limit || __builtin_fabs(value) < limit;
}

inline double sigmoid_slope(ffn::Logistic gate) {
  return gate.high * gate.low;
}

inline double tanh_slope(double z) {
  // tanh(z) may round to one long before its derivative underflows.
  auto gate = ffn::Logistic::evaluate(2 * z);
  return 4 * gate.high * gate.low;
}

inline double activate(const Model& m, double x) {
  if (m.config.cell == AIGPU_RECURRENT_RELU) {
    return x > 0 ? x : 0;
  }
  return tanh(x);
}

inline double activation_slope(const Model& m, double x) {
  if (m.config.cell == AIGPU_RECURRENT_RELU) {
    return x > 0 ? 1 : 0;
  }
  return tanh_slope(x);
}

/// The direct interpolation remains well-conditioned when endpoints
/// have different signs. For a small update between similar endpoints,
/// subtract and scale the displacement from the stronger endpoint.
inline double blend(ffn::Logistic keep, double prior, double next) {
  if ((prior < 0) != (next < 0)) {
    Total sum;
    ffn::multiply(sum, keep.high, prior);
    ffn::multiply(sum, keep.low, next);
    return sum.value();
  }
  return keep.high > keep.low ? fma(keep.low, next - prior, prior)
                              : fma(keep.high, prior - next, next);
}

struct Lstm {
  ffn::Logistic input;
  ffn::Logistic forget;
  double candidate;
  double argument;

  static Lstm load(const Model& m, const Weights& w, const double* gates,
                   double previous, size_t j) {
    size_t hidden = m.config.hidden;
    size_t forget = m.coupled() ? 0 : 1;
    size_t index = forget * hidden + j;
    Total term;
    term.add(gates[index]);
    term.add(m.config.forget_bias);
    ffn::multiply(term, w.link(forget, hidden, j), previous);
    auto f = ffn::Logistic::evaluate(term.value());
    ffn::Logistic i;
    if (m.coupled()) {
      i = {f.low, f.high};
    } else {
      double z = fma(w.link(0, hidden, j), previous, gates[j]);
      i = ffn::Logistic::evaluate(z);
    }
    double raw = gates[index + hidden];
    return {i, f, tanh(raw), raw};
  }

  double update(const Model& m, double previous) const {
    double value;
    if (m.coupled()) {
      value = blend(forget, previous, candidate);
    } else {
      Total sum;
      ffn::multiply(sum, forget.high, previous);
      ffn::multiply(sum, input.high, candidate);
      value = sum.value();
    }
    return bound(value, m.config.cell_clip);
  }

  static ffn::Logistic output(const Model& m, const Weights& w, const double* gates,
                              double current, size_t j) {
    size_t hidden = m.config.hidden;
    size_t last = m.gate_count() - 1;
    double z = fma(w.link(last - 1, hidden, j), current, gates[last * hidden + j]);
    return ffn::Logistic::evaluate(z);
  }
};

/// Candidate gates in the two GRU conventions differ in the placement
/// of the reset factor and the recurrent bias. Other affines can share
/// a single per-feature reduction in all supported cells.
struct Affine {
  static Status evaluate(const Stream& stream, const Weights& w, const Point& p) {
    const Model& m = stream.model();
    auto prior = stream.previous(p);
    const float* x = stream.input(p);
    double* gates = stream.gates(p.step);
    size_t hidden = m.config.hidden;
    size_t features = m.gru() ? 2 * hidden : m.gate_size();
    for (size_t f = 0; f < features; ++f) {
      Total sum = w.input(m, x, f);
      sum.merge(w.hidden(m, prior, f, nullptr));
      if (!sum.valid()) {
        return Status::overflow;
      }
      gates[f] = sum.value();
    }
    if (!m.gru()) {
      return Status::ok;
    }

    double* extra = gates + m.gate_size();
    if (!m.reset_after()) {
      for (size_t i = 0; i < hidden; ++i) {
        extra[i] = ffn::Logistic::evaluate(gates[i]).high;
      }
    }
    for (size_t j = 0; j < hidden; ++j) {
      size_t f = features + j;
      Total sum = w.input(m, x, f);
      Total recurrent = w.hidden(m, prior, f, m.reset_after() ? nullptr : extra);
      if (m.reset_after()) {
        double r = ffn::Logistic::evaluate(gates[j]).high;
        if (m.training()) {
          extra[j] = recurrent.value();
        }
        ffn::multiply(sum, r, recurrent.high);
        ffn::multiply(sum, r, recurrent.low);
      } else {
        sum.merge(recurrent);
      }
      if (!sum.valid()) {
        return Status::overflow;
      }
      gates[f] = sum.value();
    }
    return Status::ok;
  }
};

struct Transition {
  static Status next(const Stream& stream, const Weights& w, const Point& p) {
    const Model& m = stream.model();
    const double* gates = stream.gates(p.step);
    auto prior = stream.previous(p);
    double* current = stream.state(p.step + 1);
    double* unprojected = m.projected() ? stream.features(p.step) : current;
    size_t hidden = m.config.hidden;
    for (size_t i = 0; i < hidden; ++i) {
      double h;
      if (m.lstm()) {
        auto cell = Lstm::load(m, w, gates, prior.cell(i), i);
        double value = cell.update(m, prior.cell(i));
        if (!__builtin_isfinite(value)) {
          return Status::overflow;
        }
        current[m.output_width() + i] = value;
        auto output = Lstm::output(m, w, gates, value, i);
        h = output.high * tanh(value);
      } else if (m.gru()) {
        auto update = ffn::Logistic::evaluate(gates[hidden + i]);
        h = blend(update, prior.hidden(i), tanh(gates[2 * hidden + i]));
      } else {
        h = activate(m, gates[i]);
      }
      if (!__builtin_isfinite(h)) {
        return Status::overflow;
      }
      unprojected[i] = h;
    }
    if (m.projected()) {
      return project(m, w, unprojected, current);
    }
    return Status::ok;
  }

private:
  static Status project(const Model& m, const Weights& w, const double* input, double* result) {
    size_t hidden = m.config.hidden;
    for (size_t i = 0; i < m.output_width(); ++i) {
      Total value;
      if (w.bp) {
        value.add(w.bp[i]);
      }
      for (size_t j = 0; j < hidden; ++j) {
        ffn::multiply(value, w.wp[i * hidden + j], input[j]);
      }
      if (!value.valid()) {
        return Status::overflow;
      }
      result[i] = bound(value.value(), m.config.projection_clip);
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::recurrent::detail
