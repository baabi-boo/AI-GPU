// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "bank.hpp"
#include "../stft/window.hpp"

namespace aigpu::dnn::resample::detail {

inline void product(Total& sum, double value, double weight) {
  double contribution = value*weight;
  sum.add(contribution);
  sum.add(fma(value, weight, -contribution));
}

struct Row {
  const float* samples;
  const Bank& bank;
  const double* coefficients;
  Grid::Center center;
  size_t length;
  uint32_t padding;
  double delay;

  size_t index(size_t tap) const {
    int64_t position = center.source + bank.shape.left + int64_t(tap);
    return stft::detail::extend(padding, length, position);
  }

  Tap tap(size_t i) const {
    return bank.tap(coefficients, center, i, delay);
  }
};

/// Integrate one output and its parameter derivatives. The derivative
/// of a normalized row is invariant to a constant shift in every
/// sample. Accumulate the relative numerator separately to avoid a
/// spurious derivative of a large DC input.
class Integral {
public:
  Status evaluate(const Row& row, uint32_t normalization) {
    if (!row.samples || row.center.source < 0 || uint64_t(row.center.source) >= row.length) {
      return Status::invalid_argument;
    }
    bool normalized = normalization != AIGPU_RESAMPLE_RAW;
    auto& parameters = row.bank.parameters;
    double anchor = normalized ? row.samples[size_t(row.center.source)] : 0;
    Total weights;
    Total numerator;
    Total relative;
    Total gradient[3];
    Total correction[3];
    for (size_t i = 0; i < row.bank.shape.taps; ++i) {
      size_t at = row.index(i);
      if (at == SIZE_MAX && normalization == AIGPU_RESAMPLE_VALID) {
        continue;
      }
      double input = at == SIZE_MAX ? 0 : row.samples[at];
      Tap tap = row.tap(i);
      product(numerator, input, tap.value);
      if (normalized) {
        weights.add(tap.value);
        product(relative, input-anchor, tap.value);
      }
      for (size_t p = 0; p < parameters.count(); ++p) {
        double dw = parameters.select(tap, p);
        product(gradient[p], input-anchor, dw);
        if (normalized) {
          correction[p].add(dw);
        }
      }
    }
    double sum = normalized ? weights.value() : 1;
    if (!sum || !__builtin_isfinite(sum)) {
      return Status::rejected;
    }
    denominator = sum;
    value = numerator.value()/sum;
    if (!__builtin_isfinite(value)) {
      return Status::overflow;
    }
    for (size_t p = 0; p < parameters.count(); ++p) {
      if (normalized) {
        product(gradient[p], -relative.value()/sum, correction[p].value());
      }
      derivative[p] = gradient[p].value()/sum;
      if (!__builtin_isfinite(derivative[p])) {
        return Status::overflow;
      }
    }
    return Status::ok;
  }

  double denominator = 1;
  double value = 0;
  double derivative[3]{};
};

struct Partials {
  double* values;
  size_t count;

  void clear() const {
    for (size_t i = 0; i < count * 2; ++i) {
      values[i] = 0;
    }
  }

  Total get(size_t index) const {
    return {values[2*index], values[2*index+1]};
  }

  void multiply(size_t index, double value, double weight) const {
    Total sum = get(index);
    product(sum, value, weight);
    values[2*index] = sum.high;
    values[2*index+1] = sum.low;
  }

  static Partials at(const Data& data, size_t plane, size_t channel) {
    auto terms = data.temporary(plane);
    size_t count = terms.size / (2*data.model.channels());
    return {terms.data ? terms.data + 2*channel*count : nullptr, count};
  }
};

} // namespace aigpu::dnn::resample::detail
