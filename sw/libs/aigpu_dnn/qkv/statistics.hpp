// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "geometry.hpp"

namespace aigpu::dnn::qkv {

/// Two ways to subtract a mean. Anchor-relative centering preserves
/// nearly constant offsets. Direct centering handles oppositely signed
/// inputs whose sum may be many orders of magnitude smaller than either.
struct Center {
  double origin = 0;
  double offset = 0;
  double average = 0;

  double shift(double x) const {
    double delta = x - origin;
    if (__builtin_fabs(x) + __builtin_fabs(average) <= __builtin_fabs(delta) + __builtin_fabs(offset)) {
      return x - average;
    }
    return delta - offset;
  }

  bool finite() const {
    return __builtin_isfinite(origin) && __builtin_isfinite(offset) && __builtin_isfinite(average);
  }

  bool zero() const {
    return origin == 0 && offset == 0 && average == 0;
  }
};

template <typename Read>
inline Status center(const Geometry& geometry, Read read, Center& result) {
  if (geometry.config.normalization != AIGPU_QKV_LAYER) {
    result = {};
    return Status::ok;
  }
  double first = 0;
  Total direct;
  Total relative;
  for (size_t col = 0; col < geometry.config.width; ++col) {
    double x;
    Status status = read(col, x);
    if (status != Status::ok) {
      return status;
    }
    if (!col) {
      first = x;
    }
    direct.add(x);
    relative.add(x - first);
  }
  double n = geometry.config.width;
  if (!n || !direct.valid() || !relative.valid()) {
    return Status::overflow;
  }
  result = {first, relative.value() / n, direct.value() / n};
  return Status::ok;
}

/// Statistics are saved per token and Q/K head. The largest magnitude
/// coordinate supplies a well-conditioned pivot for the pullback.
struct alignas(8) Normal {
  Center mean;
  double squares = 0;
  double inverse = 1;
  double pivot = 0;
  uint64_t identity = UINT64_MAX;
  uint32_t anchor = 0;
  uint32_t active = 0;

  double regularizer(const Geometry& geometry) const {
    return double(geometry.config.width) * geometry.config.epsilon;
  }

  double denominator(const Geometry& geometry) const {
    return squares + regularizer(geometry);
  }

  double apply(double x) const {
    return mean.shift(x) * inverse;
  }

  Status check(const Geometry& geometry, Head row, bool expected) const {
    if (identity != geometry.record(row) || active != uint32_t(expected)) {
      return Status::wrong_order;
    }
    if (!mean.finite() || !__builtin_isfinite(squares) || !__builtin_isfinite(inverse)
        || !__builtin_isfinite(pivot) || squares < 0 || inverse <= 0
        || anchor >= geometry.config.width || (geometry.config.normalization == AIGPU_QKV_RMS && !mean.zero())) {
      return Status::malformed;
    }
    if (!expected || !geometry.normalized()) {
      return mean.zero() && !squares && !pivot && !anchor && inverse == 1
           ? Status::ok : Status::malformed;
    }
    double scaled = inverse * inverse * denominator(geometry) / geometry.config.width;
    if (!__builtin_isfinite(scaled) || __builtin_fabs(scaled - 1) > 1e-13
        || ((pivot == 0) != (squares == 0)) || pivot * pivot > squares * (1 + 1e-13)) {
      return Status::malformed;
    }
    return Status::ok;
  }

  template <typename Read>
  static Status compute(const Geometry& geometry, Head row, bool enabled, Read read, Normal& output) {
    Normal record;
    record.identity = geometry.record(row);
    record.active = enabled;
    if (enabled && geometry.normalized()) {
      Status status = center(geometry, read, record.mean);
      if (status != Status::ok) {
        return status;
      }
      Total sum;
      for (size_t col = 0; col < geometry.config.width; ++col) {
        double value;
        status = read(col, value);
        if (status != Status::ok) {
          return status;
        }
        double z = record.mean.shift(value);
        sum.add(z * z);
        if (__builtin_fabs(z) > __builtin_fabs(record.pivot)) {
          record.anchor = col;
          record.pivot = z;
        }
      }
      record.squares = sum.value();
      record.inverse = sqrt(double(geometry.config.width) / record.denominator(geometry));
    }
    Status status = record.check(geometry, row, enabled);
    if (status == Status::ok) {
      output = record;
    }
    return status;
  }
};

/// Form a*b-c*d with a correction for the rounded second product.
/// This handles an upstream parallel to the normalized input, where
/// direct subtraction can erase the entire regularization derivative.
inline double difference(double a, double b, double c, double d) {
  double product = c * d;
  return fma(a, b, -product) + fma(-c, d, product);
}

struct alignas(8) Delta {
  Center mean;
  double pivot = 0;
  double direct = 0;
  double relative = 0;
  uint64_t identity = UINT64_MAX;

  Status check(const Geometry& geometry, Head row) const {
    if (identity != geometry.record(row)) {
      return Status::wrong_order;
    }
    if (!mean.finite() || !__builtin_isfinite(pivot) || !__builtin_isfinite(direct)
        || !__builtin_isfinite(relative)
        || (geometry.config.normalization == AIGPU_QKV_RMS && !mean.zero())) {
      return Status::malformed;
    }
    return Status::ok;
  }

  double residual(const Normal& norm, double z, double g) const {
    return norm.pivot ? difference(g, norm.pivot, pivot, z) / norm.pivot : g;
  }

  double apply(const Normal& norm, double x, double upstream) const {
    double g = mean.shift(upstream);
    double z = norm.mean.shift(x);
    double r = residual(norm, z, g);
    if (__builtin_fabs(g) + __builtin_fabs(z * direct)
        <= __builtin_fabs(r) + __builtin_fabs(z * relative)) {
      return fma(-z, direct, g) * norm.inverse;
    }
    return fma(-z, relative, r) * norm.inverse;
  }

  /// Decompose g = lambda*z + r around the largest input coordinate.
  /// J(lambda*z) = inverse * lambda*z * (n*epsilon)/(z'z+n*epsilon).
  /// Keep the parallel and orthogonal terms separate until reduction.
  template <typename Source, typename Gradient>
  static Status compute(const Geometry& geometry, Head row, const Normal& norm,
                        Source source, Gradient gradient, Delta& output) {
    Delta record;
    record.identity = geometry.record(row);
    if (norm.active && geometry.normalized()) {
      Status status = center(geometry, gradient, record.mean);
      double anchor;
      if (status == Status::ok) {
        status = gradient(norm.anchor, anchor);
      }
      if (status != Status::ok) {
        return status;
      }
      record.pivot = record.mean.shift(anchor);
      Total raw;
      Total orthogonal;
      for (size_t i = 0; i < geometry.config.width; ++i) {
        double x;
        double dy;
        status = source(i, x);
        if (status == Status::ok) {
          status = gradient(i, dy);
        }
        if (status != Status::ok) {
          return status;
        }
        double z = norm.mean.shift(x);
        double g = record.mean.shift(dy);
        raw.add(z * g);
        orthogonal.add(z * record.residual(norm, z, g));
      }
      double parallel = norm.pivot ? record.pivot / norm.pivot : 0;
      orthogonal.add(-norm.regularizer(geometry) * parallel);
      record.direct = raw.value() / norm.denominator(geometry);
      record.relative = orthogonal.value() / norm.denominator(geometry);
    }
    Status status = record.check(geometry, row);
    if (status == Status::ok) {
      output = record;
    }
    return status;
  }
};

static_assert(sizeof(Center) == 24 && sizeof(Normal) == 64 && sizeof(Delta) == 56);

} // namespace aigpu::dnn::qkv
