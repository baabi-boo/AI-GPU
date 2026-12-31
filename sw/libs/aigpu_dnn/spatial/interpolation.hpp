// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "images.hpp"
#include <math.h>

namespace aigpu::dnn::spatial {

/// A value and derivative with respect to the signed distance from
/// the source sample. Keys cubic has compact support [-2,2]. Factoring
/// the zeros at 1 and 2 preserves small side lobes near integer sites.
struct Basis {
  double value;
  double slope;

  static Basis linear(double distance) {
    if (distance >= 0 && distance < 1) {
      return {1 - distance, -1};
    }
    if (distance < 0 && distance >= -1) {
      return {1 + distance, 1};
    }
    return {};
  }

  static Basis cubic(double distance, double coefficient) {
    double x = __builtin_fabs(distance);
    double value;
    double slope;
    if (x < 1) {
      value = (1 - x) * fma(-(coefficient + 2), x*x, 1 + x);
      slope = x * fma(3 * (coefficient + 2), x, -2 * (coefficient + 3));
    } else if (x < 2) {
      value = coefficient * (x - 1) * (x - 2) * (x - 2);
      slope = coefficient * (x - 2) * (3*x - 4);
    } else {
      return {};
    }
    return {value, distance < 0 ? -slope : slope};
  }
};

/// Normalized sinc on the bounded Lanczos support. Reduce around
/// the nearest integer so exactly aligned sites interpolate exactly.
inline double sinc(double x) {
  constexpr double pi = 3.1415926535897932384626433832795;
  if (!x) {
    return 1;
  }
  x = __builtin_fabs(x);
  if (!(x <= 3)) {
    return 0;
  }
  uint32_t nearest = static_cast<uint32_t>(x + .5);
  double y = sin(pi * (x - nearest)) / (pi * x);
  return (1 - 2 * int(nearest & 1)) * y;
}

inline double lanczos3(double distance) {
  double x = __builtin_fabs(distance);
  return x < 3 ? sinc(x) * sinc(x / 3) : 0;
}

/// Exact pixel-center arithmetic. Multiplying two 32-bit indices
/// fits uint64_t, but doubling their product first need not fit.
struct Coordinate {
  int64_t whole;
  uint64_t fraction;
  uint64_t denominator;

  static Coordinate half_pixel(uint32_t site, uint32_t size, uint32_t count) {
    if (!size || site >= count) {
      return {0, 0, 1};
    }
    uint64_t scaled = uint64_t(site) * size;
    int64_t origin = static_cast<int64_t>(scaled / count);
    int64_t tail = int64_t(2 * (scaled % count)) + size - count;
    int64_t step = int64_t(2) * count;
    if (tail < 0) {
      --origin;
      tail += step;
    }
    return {origin + tail / step, uint64_t(tail % step), uint64_t(step)};
  }

  static Coordinate corners(uint32_t site, uint32_t size, uint32_t count) {
    if (count == 1 || !size || site >= count) {
      return {0, 0, 1};
    }
    uint64_t scaled = uint64_t(site) * (size - 1);
    uint64_t denominator = count - 1;
    return {int64_t(scaled / denominator), scaled % denominator, denominator};
  }

  static uint32_t nearest(uint32_t site, uint32_t size, uint32_t count, bool exact) {
    if (!size || site >= count) {
      return 0;
    }
    uint64_t scaled = uint64_t(site) * size;
    uint64_t index = scaled / count;
    if (exact) {
      index += (2 * (scaled % count) + size) / (2 * uint64_t(count));
    }
    return static_cast<uint32_t>(index);
  }

  double distance(int64_t index) const {
    if (index > whole) {
      return double(whole + 1 - index) - double(denominator - fraction) / denominator;
    }
    return double(whole - index) + double(fraction) / denominator;
  }
};

} // namespace aigpu::dnn::spatial
