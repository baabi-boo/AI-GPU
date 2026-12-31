// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::ssm {

/// Keep the derivative on the negative tail, even when 1 - sigmoid(x)
/// would round the smaller probability to zero.
struct Modulation {
  double value = 1;
  double slope = 0;

  static Modulation silu(double x) {
    double e = exp(-__builtin_fabs(x));
    double inverse = 1 / (1 + e);
    double p = x < 0 ? e * inverse : inverse;
    return {x * p, p + x * e * inverse * inverse};
  }
};

struct Step {
  double duration = 0;
  double slope = 0;
  double tail = 0;

  static Status decode(const Model& model, double x, Step& output) {
    Step step{x, 1};
    if (model.flag(AIGPU_SSM_SOFTPLUS)) {
      double e = exp(-__builtin_fabs(x));
      step.duration = kernels::maximum(x, 0.0) + log1p(e);
      step.slope = (x < 0 ? e : 1) / (1 + e);
      // Both softplus and its derivative agree with exp(x) to
      // binary64 precision in this tail. A large log-rate may restore
      // a normal product even after exp(x) itself has underflowed.
      step.tail = x < -40 ? x : 0;
    }
    if (model.config.minimum && step.duration < model.config.minimum) {
      step = {model.config.minimum, 0};
    }
    if (model.config.maximum && step.duration > model.config.maximum) {
      step = {model.config.maximum, 0};
    }
    if (step.duration < 0 || !__builtin_isfinite(step.duration)) {
      return Status::invalid_argument;
    }
    output = step;
    return Status::ok;
  }
};

/// h(t + dt) = decay * h(t) + scale * drive. Both integrators use the
/// exact exponential for decay. The hold integrator also integrates a
/// constant drive over the duration, including the zero-rate limit.
struct Transition {
  double rate = 0;
  double duration = 0;
  double decay = 0;
  double scale = 0;
  double argument = 0;
  double argument_slope = 0;
  double step_slope = 0;
  bool logarithmic = false;
  bool hold = false;

  static Status make(const Model& model, Step step, float parameter, Transition& output) {
    Transition t;
    double dt = step.duration;
    t.logarithmic = model.flag(AIGPU_SSM_LOG_A);
    t.hold = model.flag(AIGPU_SSM_EXACT_HOLD);
    t.rate = t.logarithmic ? -exp(static_cast<double>(parameter)) : parameter;
    if (t.rate > 0 || !__builtin_isfinite(t.rate) || dt < 0 || !__builtin_isfinite(dt)) {
      return Status::invalid_argument;
    }
    t.duration = dt;
    t.step_slope = step.slope;
    t.argument = dt * t.rate;
    t.argument_slope = step.slope * t.rate;
    if (t.logarithmic && step.tail) {
      t.argument = -exp(double(parameter) + step.tail);
      t.argument_slope = t.argument;
    }
    double x = t.argument;
    t.decay = exp(x);
    t.scale = dt;
    if (t.hold && x != 0) {
      // A tiny rate can make the product subnormal. Dividing a
      // rounded subnormal by rate would corrupt an otherwise normal dt.
      t.scale = x > -1e-16 ? dt : expm1(x) / t.rate;
    }
    output = t;
    return Status::ok;
  }

  double apply(double prior, double drive) const {
    return decay * prior + scale * drive;
  }

  double duration_slope(double prior, double drive) const {
    // Differentiate with respect to the *raw* duration. Forming
    // (rate * prior) before applying a small softplus slope can
    // overflow even when the final derivative is well conditioned.
    if (hold && step_slope >= 1e-300) {
      double combined = rate * prior + drive;
      if (__builtin_isfinite(combined)) {
        return (step_slope * combined) * decay;
      }
    }
    double supply = step_slope * drive;
    return (argument_slope * decay) * prior + (hold ? decay * supply : supply);
  }

  double parameter_slope(double prior, double drive) const {
    double persistence = duration * decay;
    if (logarithmic) {
      persistence = decay ? argument * decay : 0;
    }
    return persistence * prior + scale_slope() * drive;
  }

  double scale_slope() const {
    if (!hold) {
      return 0;
    }
    double x = argument;
    if (x > -0.05) {
      // d/da integral_0^dt exp(a*s) ds = dt^2 sum x^k / ((k+2) k!).
      // In this region the direct expression loses its leading term.
      double series = 1.0 / 403200;
      series = 1.0 / 45360 + x * series;
      series = 1.0 / 5760 + x * series;
      series = 1.0 / 840 + x * series;
      series = 1.0 / 144 + x * series;
      series = 1.0 / 30 + x * series;
      series = 1.0 / 8 + x * series;
      series = 1.0 / 3 + x * series;
      series = 0.5 + x * series;
      return logarithmic ? x * duration * series : duration * duration * series;
    }
    double numerator = duration * decay - scale;
    return logarithmic ? numerator : numerator / rate;
  }
};

} // namespace aigpu::dnn::ssm
