// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::mel::detail {

struct Magnitude {
  double power;
  double real;
  double imag;

  static Status evaluate(const Data& data, size_t bin, Magnitude& result) {
    size_t width = data.model.components();
    auto input = data.source(Input);
    double a = input[bin*width];
    double b = width == 2 ? input[bin*width+1] : 0;
    if (width == 1 && a < 0) {
      return Status::invalid_argument;
    }
    double p = data.model.config.power;
    double square = a*a + b*b;
    if (!square) {
      result = {0, width == 1 && p == 1 ? 1. : 0., 0};
    } else if (p == 2) {
      result = {square, 2*a, 2*b};
    } else {
      double norm = width == 1 ? a : sqrt(square);
      double value = p == 1 ? norm : pow(norm, p);
      // For p>1 the norm derivative tends to zero at the origin.
      // Retain exact identity for the real power-one passthrough.
      double slope = p * value / norm;
      result = {value, slope * (a / norm), slope * (b / norm)};
    }
    return __builtin_isfinite(result.power) && __builtin_isfinite(result.real)
        && __builtin_isfinite(result.imag) ? Status::ok : Status::overflow;
  }
};

struct Compressed {
  double value;
  double slope;

  static Compressed apply(const Config& c, double energy) {
    if (c.compression == AIGPU_MEL_IDENTITY) {
      return {energy, 1};
    }
    if (c.compression == AIGPU_MEL_LOG1P) {
      return {log1p(energy), 1/(1+energy)};
    }
    bool active = energy > c.minimum;
    double x = active ? energy : c.minimum;
    double factor = c.compression == AIGPU_MEL_LOG ? 1. : .43429448190325182765;
    if (c.compression == AIGPU_MEL_DECIBEL) {
      factor *= 20. / c.power;
    }
    return {factor * log(x), active ? factor / x : 0};
  }
};

/// Track a separate maximum for each active sequence. The clipping
/// threshold is differentiable through the maximum. A tie shares its
/// accumulated cotangent across all attaining coordinates.
class Range {
public:
  void add(double x) {
    if (!count_ || x > high_) {
      high_ = x;
      count_ = 1;
    } else if (x == high_) {
      ++count_;
    }
  }

  bool clipped(double x, double top) const {
    return top && high_ - x > top;
  }

  double map(const Config& c, double value) const {
    if (clipped(value, c.top)) {
      // Compute gain*(high-top)+bias as a sum so even a small top
      // survives when the affine bias cancels a large peak.
      Total result;
      result.add(fma(c.gain, high_, c.bias));
      result.add(-double(c.gain)*c.top);
      return result.value();
    }
    return fma(c.gain, value, c.bias);
  }

  /// A temporal difference or non-DC cosine removes a shared
  /// constant. For a narrow dynamic range remove the peak before
  /// the affine map, so a sub-ulp top is still represented exactly.
  double relative(const Config& c, double value) const {
    if (c.top && 2.*c.top <= __builtin_fabs(high_)) {
      double offset = clipped(value, c.top) ? -double(c.top) : value-high_;
      return c.gain * offset;
    }
    double level = clipped(value, c.top) ? high_-c.top : value;
    return c.gain * level;
  }

  double share(double x, Total transferred) const {
    return count_ && high_ == x ? transferred.value()/count_ : 0;
  }

private:
  size_t count_ = 0;
  double high_ = 0;
};

} // namespace aigpu::dnn::mel::detail
