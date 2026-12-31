// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"
#include "../ffn/arithmetic.hpp"

namespace aigpu::dnn::recurrent::detail {

/// Token indices for one visit in traversal order. Each Stream and
/// Point borrows a checked frame for the duration of a single pass.
struct Point {
  size_t step;
  size_t token;
  size_t row;
  bool enabled;
  bool reset;
};

struct Prior {
  const double* data;
  size_t width;

  double hidden(size_t j) const {
    return data ? data[j] : 0;
  }

  double cell(size_t j) const {
    return data ? data[width + j] : 0;
  }
};

class Stream {
public:
  Stream(const Data& data, size_t index)
      : data_(data), m_(data.model), stream_(index), direction_(index / m_.config.batches),
        batch_(index % m_.config.batches) {}

  Stream(Data&&, size_t) = delete;
  Stream(const Data&&, size_t) = delete;

  const Model& model() const {
    return m_;
  }

  size_t index() const {
    return stream_;
  }

  size_t direction() const {
    return direction_;
  }

  Status visit(size_t step, Point& point) const {
    size_t tokens = m_.config.tokens;
    if (step >= tokens || direction_ >= m_.directions()) {
      return Status::invalid_argument;
    }
    size_t time = m_.reversed(direction_) ? tokens - 1 - step : step;
    size_t row = batch_ * tokens + time;
    bool enabled;
    Status status = data_.enabled(Model::Enabled, row, enabled);
    bool reset = false;
    if (status == Status::ok && enabled && m_.flag(AIGPU_RECURRENT_RESET)) {
      status = data_.enabled(Model::Reset, stream_ * tokens + time, reset);
    }
    if (status == Status::ok) {
      point = {step, time, row, enabled, reset};
    }
    return status;
  }

  size_t output(const Point& p) const {
    return (p.row * m_.directions() + direction_) * m_.output_width();
  }

  double* state(size_t step) const {
    return row(States, m_.records(), step, m_.state());
  }

  Prior previous(const Point& p) const {
    return {p.reset ? nullptr : state(p.step), m_.output_width()};
  }

  double* gates(size_t step) const {
    return row(Gates, m_.gate_rows(), step, m_.gate_stride());
  }

  double* slopes(size_t step) const {
    return row(GateGradient, m_.slope_rows(), step, m_.slope_stride());
  }

  double* carry(size_t step) const {
    return row(CarryGradient, 2, step, m_.state());
  }

  double* features(size_t step) const {
    return row(Unprojected, m_.feature_rows(), step, m_.config.hidden);
  }

  double* projection(size_t step) const {
    return row(ProjectionGradient, m_.output_rows(), step, m_.output_width());
  }

  double* scale_slopes(size_t step) const {
    return row(ScaleGradient, m_.config.tokens, step, m_.output_width());
  }

  const float* initial() const {
    return source(AIGPU_RECURRENT_INITIAL, stream_, m_.state());
  }

  const float* final_upstream() const {
    auto values = data_.source(Model::FinalUpstream);
    return values.data ? values.data + stream_ * m_.state() : nullptr;
  }

  const float* input(const Point& p) const {
    return source(AIGPU_RECURRENT_X, p.row, m_.config.input);
  }

  const float* upstream(const Point& p) const {
    return data_.source(Model::Upstream).data + output(p);
  }

  const float* x_scale() const {
    return source(AIGPU_RECURRENT_X_SCALE, stream_, m_.config.input);
  }

  const float* h_scale() const {
    return source(AIGPU_RECURRENT_H_SCALE, stream_, m_.output_width());
  }

  const float* coefficients(size_t operand) const {
    return source(operand, direction_, m_.operand_count(operand) / m_.directions());
  }

private:
  const Data& data_;
  const Model& m_;
  size_t stream_;
  size_t direction_;
  size_t batch_;

  const float* source(size_t operand, size_t index, size_t width) const {
    auto span = data_.source(Model::source(operand));
    return span.data ? span.data + index * width : nullptr;
  }

  double* row(size_t slot, size_t rows, size_t step, size_t width) const {
    auto span = data_.temporary(slot);
    size_t pos = stream_ * rows + step % rows;
    return span.data ? span.data + pos * width : nullptr;
  }
};

/// Bias, affine weight and scale rows are shared by all steps of a
/// stream. Gate rows are laid out consecutively in the direction bank.
struct Weights {
  const float* wi;
  const float* wh;
  const float* bi;
  const float* bh;
  const float* peephole;
  const float* wp;
  const float* bp;
  const float* x_scale;
  const float* h_scale;

  static Weights bind(const Stream& s) {
    return {s.coefficients(AIGPU_RECURRENT_WI), s.coefficients(AIGPU_RECURRENT_WH),
            s.coefficients(AIGPU_RECURRENT_BI), s.coefficients(AIGPU_RECURRENT_BH),
            s.coefficients(AIGPU_RECURRENT_PEEPHOLE), s.coefficients(AIGPU_RECURRENT_WP),
            s.coefficients(AIGPU_RECURRENT_BP), s.x_scale(), s.h_scale()};
  }

  double x_factor(size_t j) const {
    return x_scale ? x_scale[j] : 1;
  }

  double h_factor(size_t j) const {
    return h_scale ? h_scale[j] : 1;
  }

  double link(size_t gate, size_t hidden, size_t j) const {
    return peephole ? peephole[gate * hidden + j] : 0;
  }

  Total input(const Model& m, const float* x, size_t feature) const {
    Total result;
    if (bi) {
      result.add(bi[feature]);
    }
    size_t width = m.config.input;
    for (size_t i = 0; i < width; ++i) {
      ffn::multiply(result, wi[feature * width + i], x[i] * x_factor(i));
    }
    return result;
  }

  Total hidden(const Model& m, Prior prior, size_t feature, const double* reset) const {
    Total result;
    if (bh) {
      result.add(bh[feature]);
    }
    if (prior.data) {
      size_t width = m.output_width();
      for (size_t j = 0; j < width; ++j) {
        double h = prior.hidden(j) * h_factor(j);
        if (reset) {
          h *= reset[j];
        }
        ffn::multiply(result, wh[feature * width + j], h);
      }
    }
    return result;
  }
};

template <typename T>
inline void initialize(double* target, const T* source, size_t size) {
  for (size_t i = 0; i < size; ++i) {
    target[i] = source ? source[i] : 0;
  }
}

inline Status publish(const Data& data, size_t slot, size_t offset, const double* values,
                      size_t count, Metrics& metrics) {
  for (size_t i = 0; i < count; ++i) {
    Status status = data.write(slot, offset + i, values ? values[i] : 0, metrics);
    if (status != Status::ok) {
      return status;
    }
  }
  return Status::ok;
}

} // namespace aigpu::dnn::recurrent::detail
