// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "phase.hpp"

namespace aigpu::dnn::resample::detail {

struct Weight {
  double value = 0;
  double slope = 0;
  double beta = 0;
};

/// Return the window and both derivatives at a signed relative
/// coordinate v in (-1,1). Edge distance is carried separately to
/// preserve tap support for nearly integral sampling locations.
class Taper {
public:
  explicit Taper(const Config& c)
      : mode_(c.window), beta_(c.beta), normalizer_(Bessel::evaluate(c.beta)),
        beta_gradient_(c.flags & AIGPU_RESAMPLE_D_BETA) {}

  Weight evaluate(double v, double gap) const {
    if (mode_ == AIGPU_RESAMPLE_KAISER) {
      return kaiser(v, gap);
    }
    double sign = v < 0 ? -1 : 1;
    double angle = .5*pi*(gap < .5 ? gap : __builtin_fabs(v));
    double s = sin(angle);
    double c = cos(angle);
    double h = gap < .5 ? s*s : c*c;
    double slope = -sign*pi*s*c;
    if (mode_ == AIGPU_RESAMPLE_HANN) {
      return {h, slope, 0};
    }
    return {h*(.36+.64*h), slope*(.36+1.28*h), 0};
  }

private:
  uint32_t mode_;
  double beta_;
  Bessel normalizer_;
  bool beta_gradient_;

  Weight kaiser(double v, double gap) const {
    if (!beta_) {
      return {1, 0, 0};
    }
    double radius = sqrt(gap * (1+__builtin_fabs(v)));
    double x = beta_ * radius;
    Bessel at = Bessel::evaluate(x);
    double value = at.zero / normalizer_.zero;
    double slope = -beta_*beta_*v*at.one_over_x / normalizer_.zero;
    double gradient = 0;
    if (beta_gradient_) {
      gradient = value * delta_ratio(v, radius, at);
    }
    return {value, slope, gradient};
  }

  double delta_ratio(double v, double radius, Bessel at) const {
    // Write r(z)=I1(z)/I0(z). For very small v the difference
    // sqrt(1-v^2)*r(beta*sqrt(1-v^2))-r(beta) cancels. Integrate
    // d/ds [sqrt(s)*r(beta*sqrt(s))] = beta/2*(1-r^2) instead.
    double t = v*v;
    if (t >= 1e-4) {
      return radius * at.ratio(beta_*radius) - normalizer_.ratio(beta_);
    }
    auto derivative = [&](double fraction) {
      double z = beta_ * sqrt(1-t*fraction);
      double r = Bessel::evaluate(z).ratio(z);
      return .5 * beta_ * (1-r)*(1+r);
    };
    constexpr double d = .28867513459481288225;
    return -.5*t*(derivative(.5-d)+derivative(.5+d));
  }
};

struct Tap {
  double value = 0;
  double delay = 0;
  double rolloff = 0;
  double beta = 0;

  static Tap evaluate(const Config& config, const Grid& grid, const Taper& taper,
                      uint32_t remainder, size_t index, double delay) {
    int64_t displacement = grid.left + int64_t(index);
    Phase phase = Phase::from(grid, config.rolloff, remainder, displacement, delay);
    double distance = phase.gap(config.lobes);
    if (distance <= 0) {
      return {};
    }
    double v = phase.value() / config.lobes;
    Weight w = taper.evaluate(v, distance/config.lobes);
    Sinc sinc = Sinc::evaluate(phase);
    double g = grid.cutoff;
    double value = g*sinc.value*w.value;
    double shift = -g*g * (sinc.slope*w.value + sinc.value*w.slope/config.lobes);
    // sinc(x)+x*sinc'(x)=cos(pi*x), including its limit at zero.
    double rolloff = grid.base * (sinc.cosine*w.value + v*sinc.value*w.slope);
    return {value, shift, rolloff, g*sinc.value*w.beta};
  }
};

} // namespace aigpu::dnn::resample::detail
