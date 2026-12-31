// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "arithmetic.hpp"

namespace aigpu::dnn::ffn {

/// Each worker owns disjoint parameters of the contraction. The
/// optional channel scale consumes the projection before that scale,
/// so a zero scale still has a well-defined derivative.
struct LastParameters {
  static bool required(const Model& model) {
    return model.last_parameters();
  }

  static size_t tasks(const Model& model) {
    return elements(model);
  }

  static size_t elements(const Model& model) {
    return model.count(derivative(AIGPU_FFN_DOWN)) + model.count(derivative(AIGPU_FFN_DOWN_BIAS))
         + model.count(derivative(AIGPU_FFN_CHANNEL));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& c = data.model.config;
    size_t weights = data.model.count(derivative(AIGPU_FFN_DOWN));
    size_t biases = data.model.count(derivative(AIGPU_FFN_DOWN_BIAS));
    auto hidden = data.temporary(Hidden);
    auto raw = data.temporary(Projected);
    for (size_t task = range.begin; task < range.end; ++task) {
      bool weight = task < weights;
      bool channel = task >= weights + biases;
      size_t column = weight ? task / c.hidden : task - weights - (channel ? biases : 0);
      size_t operand = weight ? AIGPU_FFN_DOWN : (channel ? AIGPU_FFN_CHANNEL : AIGPU_FFN_DOWN_BIAS);
      Total sum;
      for (size_t token = 0; token < c.rows; ++token) {
        size_t index = token * c.output + column;
        double gradient;
        Status status = detail::branch_gradient(data, index, gradient);
        if (status != Status::ok) {
          return status;
        }
        if (channel) {
          multiply(sum, gradient, raw[index]);
        } else {
          double activation = weight ? hidden[token * c.hidden + task % c.hidden] : 1;
          multiply(sum, gradient, activation);
        }
      }
      double value = sum.value() * (channel ? 1 : detail::channel(data, column));
      Status status = data.write(derivative(operand), weight ? task : column, value, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

/// Consume the hidden slopes in place. The checkpoint variant
/// reconstructs them from the original features and immutable masks.
/// Each task owns one cell and no longer needs its hidden output.
struct Pullback {
  static bool required(const Model& model) {
    return model.hidden_gradient();
  }

  static size_t tasks(const Model& model) {
    return model.hidden_count();
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    const auto& model = data.model;
    const auto& c = model.config;
    auto down = data.source(source(AIGPU_FFN_DOWN));
    auto gate = data.temporary(model.gate_delta());
    auto up = data.temporary(model.up_delta());
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t token = i / c.hidden;
      size_t feature = i % c.hidden;
      Product slopes;
      if (model.control(AIGPU_FFN_CHECKPOINT)) {
        Status status = detail::project(data, i, slopes);
        if (status != Status::ok) {
          return status;
        }
      } else {
        slopes.gate = gate.data ? gate[i] : 0;
        slopes.up = up.data ? up[i] : 0;
      }
      Total total;
      if (slopes.gate || slopes.up) {
        for (size_t column = 0; column < c.output; ++column) {
          double gradient;
          Status status = detail::branch_gradient(data, token * c.output + column, gradient);
          if (status != Status::ok) {
            return status;
          }
          double scale = detail::channel(data, column) * down[column * c.hidden + feature];
          multiply(total, scale, gradient);
        }
      }
      double first = total.value() * slopes.gate;
      double second = total.value() * slopes.up;
      if (!__builtin_isfinite(first) || !__builtin_isfinite(second)) {
        return Status::overflow;
      }
      if (model.gate_gradient()) {
        gate[i] = first;
      }
      if (model.up_gradient()) {
        up[i] = second;
      }
    }
    return Status::ok;
  }
};

/// Paired reductions over tokens share input reads between gate and
/// up weights. Never request either branch's tape for unused gradients.
struct FirstParameters {
  static bool required(const Model& model) {
    return model.first_parameters();
  }

  static size_t tasks(const Model& model) {
    size_t matrices = model.wants(AIGPU_FFN_GATE) || model.wants(AIGPU_FFN_UP)
                    ? model.operand_count(AIGPU_FFN_GATE) : 0;
    size_t biases = model.wants(AIGPU_FFN_GATE_BIAS) || model.wants(AIGPU_FFN_UP_BIAS)
                  ? model.config.hidden : 0;
    return matrices + biases;
  }

  static size_t elements(const Model& model) {
    return model.count(derivative(AIGPU_FFN_GATE)) + model.count(derivative(AIGPU_FFN_UP))
         + model.count(derivative(AIGPU_FFN_GATE_BIAS)) + model.count(derivative(AIGPU_FFN_UP_BIAS));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& model = data.model;
    const auto& c = model.config;
    size_t matrices = model.wants(AIGPU_FFN_GATE) || model.wants(AIGPU_FFN_UP)
                    ? model.operand_count(AIGPU_FFN_GATE) : 0;
    auto gate = data.temporary(model.gate_delta());
    auto up = data.temporary(model.up_delta());
    for (size_t task = range.begin; task < range.end; ++task) {
      bool bias = task >= matrices;
      size_t column = bias ? task - matrices : task / c.input;
      size_t left = bias ? AIGPU_FFN_GATE_BIAS : AIGPU_FFN_GATE;
      size_t right = bias ? AIGPU_FFN_UP_BIAS : AIGPU_FFN_UP;
      Total a;
      Total b;
      for (size_t token = 0; token < c.rows; ++token) {
        double x = bias ? 1 : detail::feature(data, token * c.input + task % c.input);
        size_t index = token * c.hidden + column;
        if (model.wants(left)) {
          multiply(a, gate[index], x);
        }
        if (model.wants(right)) {
          multiply(b, up[index], x);
        }
      }
      size_t output = bias ? column : task;
      Status status = Status::ok;
      if (model.wants(left)) {
        status = data.write(derivative(left), output, a.value(), metrics);
      }
      if (status == Status::ok && model.wants(right)) {
        status = data.write(derivative(right), output, b.value(), metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

/// Complete the expansion transpose. When normalization is omitted,
/// the input derivative needs only the optional gain at each feature.
struct Input {
  static bool required(const Model& model) {
    return model.feature_gradient();
  }

  static size_t tasks(const Model& model) {
    return model.input_count();
  }

  static size_t elements(const Model& model) {
    return model.normalized() ? 0 : model.count(derivative(AIGPU_FFN_X));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& model = data.model;
    const auto& c = model.config;
    auto gate = data.source(source(AIGPU_FFN_GATE));
    auto up = data.source(source(AIGPU_FFN_UP));
    auto dg = data.temporary(model.gate_delta());
    auto du = data.temporary(model.up_delta());
    auto saved = data.temporary(FeatureGradient);
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t token = i / c.input;
      size_t column = i % c.input;
      Total total;
      for (size_t j = 0; j < c.hidden; ++j) {
        size_t weight = j * c.input + column;
        size_t cell = token * c.hidden + j;
        multiply(total, gate[weight], dg[cell]);
        if (up.data) {
          multiply(total, up[weight], du[cell]);
        }
      }
      if (!total.valid()) {
        return Status::overflow;
      }
      if (saved.data) {
        saved[i] = total.value();
      }
      if (elements(model)) {
        double value = total.value() * detail::gain(data, column);
        Status status = data.write(derivative(AIGPU_FFN_X), i, value, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }
};

using DownGradient = batch::Pass<Model, LastParameters>;
using HiddenGradient = batch::Pass<Model, Pullback>;
using ExpandGradient = batch::Pass<Model, FirstParameters>;
using InputGradient = batch::Pass<Model, Input>;

} // namespace aigpu::dnn::ffn
