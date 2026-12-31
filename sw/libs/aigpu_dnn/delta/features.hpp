// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "history.hpp"

namespace aigpu::dnn::delta::detail {

/// Each head group owns the two adjoint vectors for its current
/// physical token. Accumulate across value columns and all heads before
/// projecting through normalization or narrowing a component to FP32.
class Features {
public:
  Features(const Data& data, size_t batch, size_t group)
      : query_(data.temporary(QueryAdjoint), (batch * data.model.config.groups + group)
                                               * data.model.config.keys),
        key_(data.temporary(KeyAdjoint), (batch * data.model.config.groups + group)
                                           * data.model.config.keys) {}

  void clear(size_t width) const {
    query_.clear(width);
    key_.clear(width);
  }

  void query(size_t i, Total gradient) const {
    query_.merge(i, gradient);
  }

  void key(size_t i, Total gradient) const {
    key_.merge(i, gradient);
  }

  Status publish(const Data& data, size_t vector, Metrics& metrics) const {
    Status status = write(data, vector, AIGPU_DELTA_Q, QueryNorm, query_, metrics);
    if (status == Status::ok) {
      status = write(data, vector, AIGPU_DELTA_K, KeyNorm, key_, metrics);
    }
    return status;
  }

private:
  Accumulators query_;
  Accumulators key_;

  /// If the gradient is nearly radial, subtracting its radial part
  /// can lose even a finite answer after normalization. Re-evaluate
  /// that component as the sum of pairwise differences, keeping the
  /// epsilon term separate. The diagonal cancels identically.
  static double radial(const Vector& x, const Accumulators& gradients, size_t index,
                       double epsilon) {
    Total gradient = gradients.read(index);
    Total sum = scaled(gradient, epsilon);
    for (size_t j = 0; j < x.input.size; ++j) {
      if (j == index || x.input[j] == 0) {
        continue;
      }
      Total pair = scaled(gradient, x.input[j]);
      pair.merge(scaled(gradients.read(j), -x.input[index]));
      sum.merge(scaled(pair, x.input[j]));
    }
    double inv = x.inverse;
    return ((sum.value() * inv) * inv) * inv;
  }

  static Status write(const Data& data, size_t vector, size_t operand, size_t norm,
                      const Accumulators& gradients, Metrics& metrics) {
    if (!gradients.present()) {
      return Status::ok;
    }
    const auto& c = data.model.config;
    Vector x = Vector::at(data, vector, operand, norm);
    bool normalized = data.temporary(norm).data != nullptr;
    Total dot;
    if (normalized) {
      for (size_t j = 0; j < c.keys; ++j) {
        dot.merge(scaled(gradients.read(j), x[j]));
      }
      if (!dot.valid()) {
        return Status::overflow;
      }
    }
    for (size_t i = 0; i < c.keys; ++i) {
      Total gradient = gradients.read(i);
      double value = gradient.value();
      if (normalized) {
        double magnitude = __builtin_fabs(value);
        gradient.merge(scaled(dot, -x[i]));
        double component = gradient.value();
        if (magnitude && __builtin_fabs(component) < 1e-7 * magnitude) {
          value = radial(x, gradients, i, c.epsilon);
        } else {
          value = x.inverse * component;
        }
      }
      Status status = data.write(Model::derivative(operand), vector * c.keys + i, value, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::delta::detail
