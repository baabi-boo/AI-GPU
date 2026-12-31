// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"
#include "../ffn/arithmetic.hpp"

namespace aigpu::dnn::delta::detail {

/// The prediction subtraction can erase nearly the entire old matrix.
/// Preserve both components through the outer product and residual add.
inline Total scaled(Total sum, double a) {
  Total product;
  ffn::multiply(product, sum.high, a);
  ffn::multiply(product, sum.low, a);
  return product;
}

inline void multiply_add(Total& sum, Total left, Total right) {
  ffn::multiply(sum, left.high, right.high);
  ffn::multiply(sum, left.high, right.low);
  ffn::multiply(sum, left.low, right.high);
  ffn::multiply(sum, left.low, right.low);
}

class Accumulators {
public:
  Accumulators(Span<double> storage, size_t first)
      : storage_(storage), first_(first) {}

  bool present() const {
    return storage_.data != nullptr;
  }

  Total read(size_t i) const {
    size_t pos = 2 * (first_ + i);
    return {storage_[pos], storage_[pos + 1]};
  }

  void write(size_t i, Total value) const {
    size_t pos = 2 * (first_ + i);
    storage_[pos] = value.high;
    storage_[pos + 1] = value.low;
  }

  void clear(size_t width) const {
    if (present()) {
      for (size_t i = 0; i < width; ++i) {
        write(i, {});
      }
    }
  }

  void merge(size_t i, Total value) const {
    Total sum = read(i);
    sum.merge(value);
    write(i, sum);
  }

private:
  Span<double> storage_;
  size_t first_;
};

struct Beta {
  double value = 1;
  double tail = 0;
  double slope = 1;
  bool subtract = false;

  static Beta at(const Data& data, size_t sample) {
    auto pair = data.temporary(BetaPair);
    if (pair.data) {
      double high = pair[2 * sample];
      double low = pair[2 * sample + 1];
      return {high, low, high * low, high > low};
    }
    auto raw = data.source(Model::source(AIGPU_DELTA_BETA));
    return {raw.data ? double(raw[sample]) : 1, 0, 1, false};
  }

  Total apply(Total x) const {
    if (!subtract) {
      return scaled(x, value);
    }
    // sigmoid(40) rounds to 1 in binary64. The complementary term
    // is still significant when the prediction cancels the state.
    Total correction = scaled(x, -tail);
    x.merge(correction);
    return x;
  }
};

struct Retain {
  double value;
  double step;
  double rate;

  static Status direct(double log_value, Retain& out) {
    if (!(log_value <= 0) || !__builtin_isfinite(log_value)) {
      return Status::invalid_argument;
    }
    out = {exp(log_value), 1, 0};
    return Status::ok;
  }

  /// Derivatives are of log retention. Compute the positive duration
  /// and rate product in log space. For strongly negative durations a
  /// finite difference between two very large logits can still imply
  /// an order-one decay, even if exp(LOG_A) overflows on its own.
  static Status derive(double delta, double bias, double log_a, Retain& out) {
    if (!__builtin_isfinite(delta) || !__builtin_isfinite(bias) || !__builtin_isfinite(log_a)) {
      return Status::nonfinite;
    }
    Total time{delta, 0};
    time.add(bias);
    double x = time.value();
    double exponent;
    double ratio;
    if (x < -38) {
      time.add(log_a);
      exponent = time.value();
      ratio = 1;
    } else {
      double duration = x > 0 ? x + log1p(exp(-x)) : log1p(exp(x));
      exponent = log_a + log(duration);
      ratio = ffn::Logistic::evaluate(x).high / duration;
    }
    // Above exp(7), the retention and both derivatives underflow.
    if (exponent > 7) {
      out = {};
      return Status::ok;
    }
    double lambda = exp(exponent);
    out = {exp(-lambda), -lambda * ratio, -lambda};
    return Status::ok;
  }
};

struct Gate {
  double value = 1;
  double slope = 1;

  static Gate at(const Data& data, size_t index) {
    auto input = data.source(Model::source(AIGPU_DELTA_GATE));
    if (!input.data) {
      return {};
    }
    double x = input[index];
    if (!data.model.flag(AIGPU_DELTA_SILU_GATE)) {
      return {x, 1};
    }
    auto logistic = ffn::Logistic::evaluate(x);
    return {x * logistic.high, logistic.high * fma(x, logistic.low, 1)};
  }
};

} // namespace aigpu::dnn::delta::detail
