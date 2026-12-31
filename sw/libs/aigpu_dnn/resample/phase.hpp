// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::resample::detail {

constexpr double pi = 3.14159265358979323846;

/// Preserve a small phase shift even if it is below the ulp of a
/// nonzero sampling offset. The reduced distance is measured relative
/// to the nearest integer zero of the sinc kernel.
struct Phase {
  int64_t nearest;
  double offset;

  static Phase from(const Grid& grid, double rolloff, uint32_t remainder,
                    int64_t displacement, double delay) {
    int64_t numerator = displacement * int64_t(grid.up) - int64_t(remainder);
    double denominator = kernels::maximum(grid.up, grid.down);
    double delay_term = rolloff * delay;
    double phase = (rolloff * numerator - delay_term * grid.up) / denominator;
    int64_t nearest = static_cast<int64_t>(phase + (phase < 0 ? -.5 : .5));
    double residual = fma(rolloff, double(numerator), -nearest*denominator);
    residual = fma(-delay_term, double(grid.up), residual);
    return {nearest, residual / denominator};
  }

  double value() const {
    return nearest + offset;
  }

  double gap(size_t lobes) const {
    // lobes and nearest are both small integers. Subtract them
    // exactly before including the fractional distance.
    if (nearest > 0) {
      return (int64_t(lobes) - nearest) - offset;
    }
    if (nearest < 0) {
      return (int64_t(lobes) + nearest) + offset;
    }
    return lobes - __builtin_fabs(offset);
  }
};

struct Sinc {
  double value;
  double slope;
  double cosine;

  static Sinc evaluate(Phase phase) {
    double x = phase.value();
    double y = pi * phase.offset;
    if (!phase.nearest && __builtin_fabs(y) < .01) {
      // Directly subtracting sinc from cos loses all significant
      // bits in the derivative as x approaches the origin.
      double t = y*y;
      double value = 1 + t*(-1./6 + t*(1./120 + t*(-1./5040 + t/362880)));
      double slope = pi*y*(-1./3 + t*(1./30 + t*(-1./840 + t/45360)));
      return {value, slope, cos(y)};
    }
    double sign = phase.nearest % 2 ? -1. : 1.;
    double sine = sign*sin(y);
    double cosine = sign*cos(y);
    double value = sine/(pi*x);
    return {value, (cosine-value)/x, cosine};
  }
};

/// The Kaiser taper needs I0, I1 and the finite limit of I1(x)/x.
/// The positive power series converges within the supported beta range.
/// Advancing both terms together avoids cancellation at beta zero.
struct Bessel {
  double zero;
  double one_over_x;

  static Bessel evaluate(double x) {
    double y = .25*x*x;
    double term = 1;
    Total z{1, 0};
    Total slope{.5, 0};
    for (size_t k = 1; k <= 160; ++k) {
      term *= y / double(k*k);
      z.add(term);
      slope.add(.5*term/(k+1));
      if (term <= z.high * 0x1p-56) {
        break;
      }
    }
    return {z.value(), slope.value()};
  }

  double ratio(double x) const {
    return x * one_over_x / zero;
  }
};

} // namespace aigpu::dnn::resample::detail
