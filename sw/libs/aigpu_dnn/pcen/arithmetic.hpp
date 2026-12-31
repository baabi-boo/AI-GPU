// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::pcen::detail {

inline void multiply(Total& sum, double x, double y) {
  double term = x*y;
  sum.add(term);
  sum.add(fma(x, y, -term));
}

inline Total weighted(Total x, double scale) {
  Total result;
  multiply(result, x.high, scale);
  multiply(result, x.low, scale);
  return result;
}

inline Total add(Total x, double y) {
  x.add(y);
  return x;
}

struct Parameters {
  double smoothing;
  double strength;
  double bias;
  double exponent;
  double epsilon;

  static Status read(const Data& data, size_t channel, Parameters& result) {
    if (channel >= data.model.config.channels) {
      return Status::invalid_argument;
    }
    auto field = [&](size_t slot) {
      auto values = data.source(slot);
      return values[values.size == 1 ? 0 : channel];
    };
    Parameters p{field(Smoothing), field(Strength), field(Bias), field(Exponent), field(Epsilon)};
    if (!(p.smoothing > 0 && p.smoothing <= 1 && p.strength >= 0 && p.strength <= 1
          && p.bias > 0 && p.exponent > 0 && p.exponent <= 1 && p.epsilon > 0)) {
      return Status::invalid_argument;
    }
    result = p;
    return Status::ok;
  }
};

/// Store the correction to a complement near one rather than
/// rounding it away. This also keeps a small displacement available
/// for the smoothing derivative after a long run of equal samples.
inline Total transition(Total previous, double source, double smoothing) {
  if (smoothing == 1) {
    return {source, 0};
  }
  if (smoothing > .5) {
    auto delta = add(previous, -source);
    return add(weighted(delta, 1-smoothing), source);
  }
  auto delta = add(previous, -source);
  previous.merge(weighted(delta, -smoothing));
  return previous;
}

struct Response {
  double value = 0;
  double direct = 0;
  double memory = 0;
  double strength = 0;
  double bias = 0;
  double exponent = 0;
  double denominator = 0;

  /// Evaluate the power difference through log1p and expm1. Forming
  /// bias+x first would erase a small foreground on a large bias.
  Status evaluate(double energy, Total state, const Parameters& p) {
    Total level = add(state, p.epsilon);
    denominator = level.value();
    if (energy < 0 || !(denominator > 0) || !level.valid()) {
      return Status::invalid_argument;
    }
    double log_level = level.high > 0 && __builtin_fabs(level.low) < .5*level.high
                     ? log(level.high) + log1p(level.low/level.high) : log(denominator);
    double gain = exp(-p.strength * log_level);
    double normalized = energy * gain;
    double u = log1p(normalized / p.bias);
    double z = p.exponent * u;
    double log_bias = log(p.bias);
    double a = exp(p.exponent * log_bias);
    double increment = expm1(z);
    value = p.exponent == 1 ? normalized : a * increment;
    double q = (p.exponent-1) * u;
    double slope = p.exponent == 1 ? 1 : p.exponent * (a / p.bias);
    double local = slope * exp(q);
    direct = local * gain;
    memory = -p.strength * local * normalized / denominator;
    strength = -local * normalized * log_level;
    bias = slope * expm1(q);
    if (normalized > p.bias) {
      // Use the foreground as origin when it dominates. Adding u
      // to log_bias would erase the derivative of a total near one.
      double log_total = log(normalized) + log1p(p.bias / normalized);
      exponent = fma(exp(p.exponent * log_total), log_total, -a * log_bias);
    } else {
      exponent = a * fma(increment, log_bias, u * exp(z));
    }
    return __builtin_isfinite(value) && __builtin_isfinite(direct)
        && __builtin_isfinite(memory) && __builtin_isfinite(strength)
        && __builtin_isfinite(bias) && __builtin_isfinite(exponent) ? Status::ok : Status::overflow;
  }

  /// When energy is its own selected reference, combine the local
  /// direct and feedback terms analytically. The uncombined sum can
  /// lose the entire derivative for strength one and a tiny epsilon.
  double self(double energy, Total previous, double smoothing, const Parameters& p) const {
    Total numerator{p.epsilon, 0};
    if (smoothing < 1) {
      numerator.merge(weighted(previous, 1-smoothing));
    }
    if (p.strength < 1) {
      multiply(numerator, energy, smoothing * (1-p.strength));
    }
    return direct * (numerator.value() / denominator);
  }
};

} // namespace aigpu::dnn::pcen::detail
