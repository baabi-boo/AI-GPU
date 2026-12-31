// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "score.hpp"

namespace aigpu::dnn::cross::detail {

/// Softmax is a pair of streaming scans. The first identifies a
/// reference for the visible keys. The second shares each exponential
/// across the denominator and the complete value vector.
struct Attend {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.geometry().q.rows();
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    Attention a = Attention::bind(data);
    auto storage = data.temporary(Mass);
    for (size_t i = range.begin; i < range.end; ++i) {
      Query query = a.g.decode(i);
      if (a.scales.data && !(a.scales[query.head] > 0)) {
        return Status::invalid_argument;
      }
      a.context.clear(a.g.context(i, 0), a.g.v.depth);
      Row record;
      if (a.masks.active(a.g.token(query))) {
        Status status = prepare(a, query, record);
        if (status != Status::ok) {
          return status;
        }
      }
      if (storage.data) {
        Status status = record.write(storage, i);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

private:
  static Status prepare(const Attention& a, Query query, Row& record) {
    Interval keys = a.masks.window(query);
    bool empty = true;
    for (size_t k = keys.begin; k < keys.end; ++k) {
      if (a.masks.include(query, k)) {
        Score score;
        Status status = a.score(query, k, score);
        if (status != Status::ok) {
          return status;
        }
        if (empty || score.value > record.peak) {
          record.peak = score.value;
          empty = false;
        }
      }
    }
    if (empty) {
      return Status::ok;
    }
    size_t row = a.g.row(query);
    size_t base = a.g.context(row, 0);
    for (size_t k = keys.begin; k < keys.end; ++k) {
      if (!a.masks.include(query, k)) {
        continue;
      }
      Score score;
      Status status = a.score(query, k, score);
      if (status != Status::ok) {
        return status;
      }
      double term = record.weight(score);
      record.mass.add(term);
      double coefficient = term * a.masks.dropout(row, k);
      if (coefficient) {
        size_t kv = a.g.kv_row(query, k);
        for (size_t v = 0; v < a.g.v.depth; ++v) {
          a.context.add(base + v, coefficient, a.v.at(kv, v));
        }
      }
    }
    if (!record.mass.valid() || record.mass.value() < 1) {
      return Status::overflow;
    }
    for (size_t v = 0; v < a.g.v.depth; ++v) {
      Total sum = a.context.get(base + v);
      double normalized = sum.value() / record.mass.value();
      // Preserve the normalization residual for a later projection
      // with a large weight, including cancellation against its bias.
      ffn::multiply(sum, -normalized, record.mass.high);
      ffn::multiply(sum, -normalized, record.mass.low);
      if (!sum.valid()) {
        return Status::overflow;
      }
      a.context.set(base + v, {normalized, sum.value() / record.mass.value()});
    }
    return Status::ok;
  }
};

/// The output map consumes the projected context in place. Its
/// transpose returns a seed at the same location after all parameter
/// readers have completed. This avoids a second context-sized plane.
struct Output {
  Geometry g;
  Masks masks;
  Pairs context;
  Span<const float> matrix;
  Span<const float> bias;
  Span<const float> scale;
  Span<const float> residual;
  Span<const float> upstream;

  static Output bind(const Data& data) {
    return {data.model.geometry(), Masks::bind(data), {data.temporary(Context)},
            data.source(Model::source(AIGPU_CROSS_WO)),
            data.source(Model::source(AIGPU_CROSS_BO)),
            data.source(Model::source(AIGPU_CROSS_LAYER_SCALE)),
            data.source(Model::source(AIGPU_CROSS_RESIDUAL)), data.source(Model::Upstream)};
  }

  double gain(size_t output) const {
    return scale.data ? scale[output] : 1;
  }

  Total project(size_t token, size_t output) const {
    Total sum;
    if (bias.data) {
      sum.add(bias[output]);
    }
    for (size_t i = 0; i < g.channels; ++i) {
      Total x = context.get(token * g.channels + i);
      double w = matrix[output * g.channels + i];
      ffn::multiply(sum, x.high, w);
      ffn::multiply(sum, x.low, w);
    }
    return sum;
  }

  double forward(size_t token, size_t output) const {
    Total value = project(token, output);
    double factor = gain(output);
    Total result;
    if (residual.data) {
      result.add(residual[token * g.output + output]);
    }
    ffn::multiply(result, value.high, factor);
    ffn::multiply(result, value.low, factor);
    return result.value();
  }

  Total transpose(size_t token, size_t input) const {
    Total sum;
    if (masks.active(token)) {
      for (size_t o = 0; o < g.output; ++o) {
        double dz = gain(o) * upstream[token * g.output + o];
        ffn::multiply(sum, dz, matrix[o * g.channels + input]);
      }
    }
    return sum;
  }

  double parameter(size_t operand, size_t index) const {
    size_t output = operand == AIGPU_CROSS_WO ? index / g.channels : index;
    size_t input = index % g.channels;
    Total sum;
    for (size_t t = 0; t < g.q.tokens; ++t) {
      if (!masks.active(t)) {
        continue;
      }
      double dy = upstream[t * g.output + output];
      if (operand == AIGPU_CROSS_LAYER_SCALE) {
        Total value = project(t, output);
        ffn::multiply(sum, dy, value.high);
        ffn::multiply(sum, dy, value.low);
      } else if (operand == AIGPU_CROSS_WO) {
        Total x = context.get(t * g.channels + input);
        double dz = dy * gain(output);
        ffn::multiply(sum, dz, x.high);
        ffn::multiply(sum, dz, x.low);
      } else {
        ffn::multiply(sum, dy, gain(output));
      }
    }
    return sum.value();
  }
};

struct Finish {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.count(Model::Result);
  }

  static size_t elements(const Model& m) {
    return tasks(m) * (m.wants(AIGPU_CROSS_RESIDUAL) ? 2 : 1);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Output output = Output::bind(data);
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t token = i / output.g.output;
      size_t column = i % output.g.output;
      bool active = output.masks.active(token);
      double value = active ? output.forward(token, column) : 0;
      Status status = data.write(Model::Result, i, value, metrics);
      if (status == Status::ok && data.model.wants(AIGPU_CROSS_RESIDUAL)) {
        double seed = active ? output.upstream[i] : 0;
        status = data.write(Model::derivative(AIGPU_CROSS_RESIDUAL), i, seed, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct OutputParameters {
  static bool required(const Model& m) {
    return m.output_parameters();
  }

  static size_t tasks(const Model& m) {
    auto g = m.geometry();
    return m.gradients_for(AIGPU_CROSS_WO, g) + m.gradients_for(AIGPU_CROSS_BO, g)
         + m.gradients_for(AIGPU_CROSS_LAYER_SCALE, g);
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Output output = Output::bind(data);
    size_t matrix = data.model.gradients_for(AIGPU_CROSS_WO, output.g);
    size_t bias = data.model.gradients_for(AIGPU_CROSS_BO, output.g);
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t column;
      size_t operand;
      if (i < matrix) {
        operand = AIGPU_CROSS_WO;
        column = i;
      } else if (i < matrix + bias) {
        operand = AIGPU_CROSS_BO;
        column = i - matrix;
      } else {
        operand = AIGPU_CROSS_LAYER_SCALE;
        column = i - matrix - bias;
      }
      double value = output.parameter(operand, column);
      Status status = data.write(Model::derivative(operand), column, value, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::cross::detail
