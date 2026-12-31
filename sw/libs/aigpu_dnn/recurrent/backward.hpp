// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "adjoints.hpp"

namespace aigpu::dnn::recurrent::detail {

struct Reverse {
  static bool required(const Model& m) {
    return m.training();
  }

  static size_t tasks(const Model& m) {
    return m.streams();
  }

  static size_t elements(const Model& m) {
    return m.count(Model::derivative(AIGPU_RECURRENT_INITIAL));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    for (size_t i = range.begin; i < range.end; ++i) {
      Stream s(data, i);
      Status status = scan(data, s, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  static Status step(const Stream& s, const Weights& w, const Point& p) {
    const Model& m = s.model();
    double* previous = s.carry(p.step);
    if (!p.enabled) {
      initialize(previous, s.carry(p.step + 1), m.state());
      return Status::ok;
    }
    if (!m.retain_gates()) {
      Status status = Affine::evaluate(s, w, p);
      if (status != Status::ok) {
        return status;
      }
    }
    const double* gates = s.gates(p.step);
    auto slopes = Slopes::bind(s, p);
    auto input = Incoming::bind(s, p);
    Status status = input.prepare(m);
    if (status != Status::ok) {
      return status;
    }
    if (m.lstm()) {
      LstmTranspose::compute(m, w, input, s.previous(p), gates, slopes, previous);
    } else if (m.gru()) {
      GruTranspose::compute(m, w, input, s.previous(p), gates, slopes);
    } else {
      for (size_t i = 0; i < m.config.hidden; ++i) {
        slopes.values[i] = input.hidden(i) * activation_slope(m, gates[i]);
      }
    }
    status = slopes.check(m.slope_stride());
    if (status == Status::ok) {
      status = HiddenTranspose::compute(s, w, p, input, gates, slopes, previous);
    }
    return status;
  }

  static Status scan(const Data& data, const Stream& s, Metrics& metrics) {
    const Model& m = s.model();
    auto w = Weights::bind(s);
    size_t end = m.config.tokens;
    initialize(s.carry(end), s.final_upstream(), m.state());
    while (end) {
      Point p;
      Status status = s.visit(--end, p);
      if (status == Status::ok) {
        status = step(s, w, p);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    if (m.wants(AIGPU_RECURRENT_INITIAL)) {
      return publish(data, Model::derivative(AIGPU_RECURRENT_INITIAL), s.index() * m.state(),
                     s.carry(0), m.state(), metrics);
    }
    return Status::ok;
  }
};

/// A token is shared across directions, while a locked input factor
/// is shared across tokens. The two transposes use the same input
/// column reduction but gather over different outer dimensions.
struct Column {
  static Total derivative(const Stream& s, const Point& p, size_t column) {
    const Model& m = s.model();
    const double* slopes = s.slopes(p.step);
    const float* wi = s.coefficients(AIGPU_RECURRENT_WI);
    Total sum;
    for (size_t f = 0; f < m.gate_size(); ++f) {
      ffn::multiply(sum, wi[f * m.config.input + column], slopes[f]);
    }
    return sum;
  }

  static void add(Total& result, const Stream& s, const Point& p, size_t column,
                  bool factor) {
    auto sum = derivative(s, p, column);
    const float* gain = s.x_scale();
    double multiplier = factor ? s.input(p)[column] : (gain ? gain[column] : 1);
    ffn::multiply(result, sum.high, multiplier);
    ffn::multiply(result, sum.low, multiplier);
  }
};

struct Inputs {
  static bool required(const Model& m) {
    return m.wants(AIGPU_RECURRENT_X);
  }

  static size_t tasks(const Model& m) {
    return m.operand_count(AIGPU_RECURRENT_X);
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& m = data.model;
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t row = i / m.config.input;
      size_t b = row / m.config.tokens;
      size_t t = row % m.config.tokens;
      Total sum;
      for (size_t d = 0; d < m.directions(); ++d) {
        Stream stream(data, d * m.config.batches + b);
        size_t step = m.reversed(d) ? m.config.tokens - 1 - t : t;
        Point p;
        Status status = stream.visit(step, p);
        if (status != Status::ok) {
          return status;
        }
        if (p.enabled) {
          Column::add(sum, stream, p, i % m.config.input, false);
        }
      }
      Status status = data.write(Model::derivative(AIGPU_RECURRENT_X), i, sum.value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::recurrent::detail
