// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "cells.hpp"

namespace aigpu::dnn::recurrent::detail {

/// A reverse visit starts from the derivative arriving from the
/// successor. The public seed addresses the same chronological token
/// as the forward result, regardless of direction.
struct Incoming {
  const double* state;
  const double* carry;
  const float* dy;
  double* projection;

  static Incoming bind(const Stream& s, const Point& p) {
    return {s.state(p.step + 1), s.carry(p.step + 1), s.upstream(p), s.projection(p.step)};
  }

  double hidden(size_t i) const {
    return carry[i] + dy[i];
  }

  Status prepare(const Model& m) const {
    if (!m.projected()) {
      return Status::ok;
    }
    for (size_t j = 0; j < m.output_width(); ++j) {
      double value = interior(state[j], m.config.projection_clip) ? hidden(j) : 0;
      if (!__builtin_isfinite(value)) {
        return Status::overflow;
      }
      projection[j] = value;
    }
    return Status::ok;
  }

  double input(const Model& m, const Weights& w, size_t i) const {
    if (!m.projected()) {
      return hidden(i);
    }
    Total sum;
    for (size_t j = 0; j < m.output_width(); ++j) {
      ffn::multiply(sum, w.wp[j * m.config.hidden + i], projection[j]);
    }
    return sum.value();
  }
};

/// One row per gate for input-affine derivatives. In a reset-after
/// GRU the recurrent candidate has an extra reset multiplier. For
/// reset-before, its activation multiplies the column instead.
struct Slopes {
  double* values;
  size_t width;
  size_t count;
  bool after;

  static Slopes bind(const Stream& s, const Point& p) {
    const auto& m = s.model();
    return {s.slopes(p.step), m.config.hidden, m.gate_size(), m.reset_after()};
  }

  double& extra(size_t i) const {
    return values[count + i];
  }

  double& gate(size_t gate, size_t i) const {
    return values[gate * width + i];
  }

  double recurrent(size_t feature) const {
    if (after && feature >= 2 * width) {
      return extra(feature - 2 * width);
    }
    return values[feature];
  }

  double coefficient(const Model& m, size_t feature, size_t i) const {
    double slope = recurrent(feature);
    if (m.config.cell == AIGPU_RECURRENT_GRU_BEFORE && feature >= 2 * width) {
      slope *= extra(i);
    }
    return slope;
  }

  Status check(size_t size) const {
    for (size_t i = 0; i < size; ++i) {
      if (!__builtin_isfinite(values[i])) {
        return Status::overflow;
      }
    }
    return Status::ok;
  }
};

/// Subtract the candidate relative to its nearer endpoint in the
/// saturated region. A gate still sees a small displacement when
/// tanh rounds to the previous state at exactly +1 or -1.
inline double displacement(double previous, double argument) {
  if (__builtin_fabs(argument) < 1 || __builtin_fabs(previous) < .5
      || (previous < 0) != (argument < 0)) {
    return previous - tanh(argument);
  }
  double endpoint = argument < 0 ? -1 : 1;
  auto tail = ffn::Logistic::evaluate(-2 * __builtin_fabs(argument));
  return (previous - endpoint) + 2 * endpoint * tail.high;
}

/// Carry and affine adjoints for both variants of the LSTM. The
/// output gate observes the clipped cell. Its peephole contributes
/// to the current cell derivative before the clip transpose.
struct LstmTranspose {
  static void compute(const Model& m, const Weights& w, const Incoming& source, Prior prior,
                      const double* gates, Slopes slopes, double* previous) {
    size_t hidden = m.config.hidden;
    size_t offset = m.output_width();
    size_t forget = m.coupled() ? 0 : 1;
    for (size_t i = 0; i < hidden; ++i) {
      double c = source.state[offset + i];
      double old = prior.cell(i);
      auto cell = Lstm::load(m, w, gates, old, i);
      auto out = Lstm::output(m, w, gates, c, i);
      double du = source.input(m, w, i);
      double d_output = du * tanh(c) * sigmoid_slope(out);

      double dc = 0;
      if (interior(c, m.config.cell_clip)) {
        Total total;
        total.add(source.carry[offset + i]);
        ffn::multiply(total, du, out.high * tanh_slope(c));
        ffn::multiply(total, d_output, w.link(forget + 1, hidden, i));
        dc = total.value();
      }
      double delta = m.coupled() ? displacement(old, cell.argument) : old;
      double d_forget = dc * delta * sigmoid_slope(cell.forget);
      double d_candidate = dc * cell.input.high * tanh_slope(cell.argument);
      slopes.gate(forget, i) = d_forget;
      slopes.gate(forget + 1, i) = d_candidate;
      slopes.gate(forget + 2, i) = d_output;

      Total link;
      ffn::multiply(link, dc, cell.forget.high);
      ffn::multiply(link, d_forget, w.link(forget, hidden, i));
      if (!m.coupled()) {
        double d_input = dc * cell.candidate * sigmoid_slope(cell.input);
        slopes.gate(0, i) = d_input;
        ffn::multiply(link, d_input, w.link(0, hidden, i));
      }
      previous[offset + i] = link.value();
    }
  }
};

struct GruTranspose {
  static void compute(const Model& m, const Weights& w, const Incoming& source, Prior prior,
                      const double* gates, Slopes slopes) {
    size_t hidden = m.config.hidden;
    const double* extra = gates + m.gate_size();
    for (size_t i = 0; i < hidden; ++i) {
      double dh = source.hidden(i);
      auto update = ffn::Logistic::evaluate(gates[hidden + i]);
      double z = gates[2 * hidden + i];
      double dn = dh * update.low * tanh_slope(z);
      slopes.gate(1, i) = dh * displacement(prior.hidden(i), z) * sigmoid_slope(update);
      slopes.gate(2, i) = dn;
      if (m.reset_after()) {
        auto r = ffn::Logistic::evaluate(gates[i]);
        slopes.gate(0, i) = dn * extra[i] * sigmoid_slope(r);
        slopes.extra(i) = dn * r.high;
      }
    }
    if (!m.reset_after()) {
      for (size_t i = 0; i < hidden; ++i) {
        // Every candidate row contributes to this reset column.
        Total column;
        for (size_t j = 0; j < hidden; ++j) {
          double weight = w.wh[(2 * hidden + j) * hidden + i];
          ffn::multiply(column, slopes.gate(2, j), weight);
        }
        auto r = ffn::Logistic::evaluate(gates[i]);
        double x = prior.hidden(i) * w.h_factor(i);
        slopes.gate(0, i) = column.value() * x * sigmoid_slope(r);
        slopes.extra(i) = extra[i];
      }
    }
  }
};

/// Recurrent weights act on the scaled hidden state. The GRU has
/// an additional direct carry which bypasses the scale. A segment
/// boundary disconnects the entire predecessor in both cases.
struct HiddenTranspose {
  static Status compute(const Stream& s, const Weights& w, const Point& p, const Incoming& source,
                        const double* gates, Slopes slopes, double* previous) {
    const auto& m = s.model();
    auto prior = s.previous(p);
    double* scales = s.scale_slopes(p.step);
    if (p.reset) {
      for (size_t i = 0; i < m.state(); ++i) {
        previous[i] = 0;
      }
      if (scales) {
        for (size_t i = 0; i < m.output_width(); ++i) {
          scales[i] = 0;
        }
      }
      return Status::ok;
    }
    for (size_t i = 0; i < m.output_width(); ++i) {
      Total sum;
      for (size_t f = 0; f < m.gate_size(); ++f) {
        ffn::multiply(sum, slopes.coefficient(m, f, i), w.wh[f * m.output_width() + i]);
      }
      if (scales) {
        scales[i] = sum.value() * prior.hidden(i);
        if (!__builtin_isfinite(scales[i])) {
          return Status::overflow;
        }
      }
      Total result;
      ffn::multiply(result, sum.high, w.h_factor(i));
      ffn::multiply(result, sum.low, w.h_factor(i));
      if (m.gru()) {
        auto update = ffn::Logistic::evaluate(gates[m.config.hidden + i]);
        ffn::multiply(result, update.high, source.hidden(i));
      }
      previous[i] = result.value();
    }
    for (size_t i = 0; i < m.state(); ++i) {
      if (!__builtin_isfinite(previous[i])) {
        return Status::overflow;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::recurrent::detail
