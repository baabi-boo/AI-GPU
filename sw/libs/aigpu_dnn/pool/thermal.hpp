// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"
#include "../ffn/arithmetic.hpp"

namespace aigpu::dnn::pool::detail {

/// Two remainders needed for the value and temperature derivative
/// when logits are almost uniform. Near zero both begin at z^2/2,
/// well below the rounding error in exp(z) for small logits.
struct ExponentialTail {
  double phi;
  double psi;

  static ExponentialTail at(double z, double change) {
    if (__builtin_fabs(z) >= .03125) {
      return {change - z, fma(z, 1 + change, -change)};
    }
    double term = .5 * z * z;
    double phi = term;
    double psi = term;
    for (int k = 3; k <= 11; ++k) {
      term *= z / k;
      phi += term;
      psi += (k - 1) * term;
    }
    return {phi, psi};
  }
};

inline double log_tail(double z) {
  if (__builtin_fabs(z) >= .03125) {
    return log1p(z) - z;
  }
  double term = -z * z;
  double sum = term / 2;
  for (int k = 3; k <= 15; ++k) {
    term *= -z;
    sum += term / k;
  }
  return sum;
}

struct TemperatureResult {
  double value;
  double derivative;
  double logit_mean;
  double mass;
};

/// With logits spanning at most half a unit, center at the arithmetic
/// mean. Otherwise use the largest sample, keeping every exponential
/// bounded. Both paths work with logits measured in temperature units.
class Distribution {
public:
  Distribution(double temperature, double low, double high, double mean)
      : temperature_(temperature), narrow_((high - low) <= .5 * temperature),
        origin_(narrow_ ? mean : high) {}

  double origin() const {
    return origin_;
  }

  void observe(double x) {
    double z = (x - origin_) / temperature_;
    double weight;
    if (narrow_) {
      double change = expm1(z);
      auto tail = ExponentialTail::at(z, change);
      change_.add(change);
      phi_.add(tail.phi);
      psi_.add(tail.psi);
      weight = 1 + change;
      // In a nearly uniform distribution the arithmetic sum can
      // cancel. Its first correction may be the entire soft value.
      mass_.add(1);
      mass_.add(change);
      weighted_.add(x);
      ffn::multiply(weighted_, change, x);
    } else {
      weight = exp(z);
      mass_.add(weight);
      ffn::multiply(weighted_, weight, x);
    }
    ffn::multiply(first_, weight, z);
    ffn::multiply(second_, weight, z * z);
    ++count_;
  }

  Status summarize(bool soft, TemperatureResult& result) const {
    if (!count_ || !(temperature_ > 0)) {
      return Status::invalid_argument;
    }
    double mass = mass_.value();
    if (!(mass > 0) || !mass_.valid() || !first_.valid() || !second_.valid()) {
      return Status::overflow;
    }
    double count = static_cast<double>(count_);
    double mean = first_.value() / mass;
    double value;
    double derivative;
    if (soft) {
      value = weighted_.value() / mass;
      derivative = kernels::minimum(0., fma(mean, mean, -second_.value() / mass));
    } else if (narrow_) {
      // For a = mean(exp(z)-1) and E[z] = 0, log(1+a)
      // equals mean(phi(z)) + (log(1+a)-a). The derivative is
      // ((1+a)*log(1+a)-a-mean(psi(z)))/(1+a).
      double a = change_.value() / count;
      double tail = log_tail(a);
      double correction = phi_.value() / count + tail;
      value = fma(temperature_, correction, origin_);
      derivative = tail + (a * a - psi_.value() / count) / (1 + a);
    } else {
      double log_mean = log(mass / count);
      value = fma(temperature_, log_mean, origin_);
      derivative = log_mean - mean;
    }
    if (!__builtin_isfinite(mean) || !__builtin_isfinite(value) || !__builtin_isfinite(derivative)) {
      return Status::overflow;
    }
    result = {value, derivative, mean, mass};
    return Status::ok;
  }

private:
  double temperature_;
  bool narrow_;
  double origin_;
  size_t count_ = 0;
  Total mass_;
  Total weighted_;
  Total first_;
  Total second_;
  Total change_;
  Total phi_;
  Total psi_;
};

} // namespace aigpu::dnn::pool::detail
