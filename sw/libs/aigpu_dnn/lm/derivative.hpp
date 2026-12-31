// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "distribution.hpp"

namespace aigpu::dnn::lm {

/// Store both the uncapped score gradient and the slope. Multiplying
/// immediately would prevent an accurate subtraction of two almost
/// equal weighted slopes in the input transpose.
struct alignas(8) Delta {
  double gradient = 0;
  double slope = 0;
  uint32_t row = 0;
  uint32_t column = 0;

  Status check(size_t expected_row, size_t expected_column) const {
    if (row != expected_row || column != expected_column) {
      return Status::wrong_order;
    }
    if (!__builtin_isfinite(gradient) || !__builtin_isfinite(slope)
        || slope < 0 || slope > 1 + 1e-14 || !__builtin_isfinite(capped())) {
      return Status::malformed;
    }
    return Status::ok;
  }

  double capped() const {
    return gradient * slope;
  }
};

/// Along each input feature, the uncapped gradients sum to the
/// derivative of the log-partition penalty. This enables a second,
/// centered transpose, even with a different cap slope for each class.
/// Choose the less cancellation-prone of the two sums at publication.
struct alignas(8) Accumulator {
  Total direct;
  Total relative;
  double direct_size = 0;
  double relative_size = 0;
  uint32_t row = 0;
  uint32_t feature = 0;
  uint32_t next = 0;
  uint32_t reserved = 0;

  Status check(size_t expected_row, size_t expected_feature, size_t first) const {
    if (row != expected_row || feature != expected_feature || first != next || reserved) {
      return Status::wrong_order;
    }
    if (!direct.valid() || !relative.valid() || !__builtin_isfinite(direct_size)
        || !__builtin_isfinite(relative_size) || direct_size < 0 || relative_size < 0) {
      return Status::overflow;
    }
    return Status::ok;
  }

  void begin(uint32_t token, uint32_t col, double anchor_weight, double anchor_slope, double residual) {
    *this = {};
    row = token;
    feature = col;
    product(relative, anchor_weight * anchor_slope, residual);
    relative_size = __builtin_fabs(relative.value());
  }

  Status add(const Delta& delta, double weight, double anchor_weight, double anchor_slope) {
    Status status = delta.check(row, next);
    if (status != Status::ok) {
      return status;
    }
    if (next == UINT32_MAX) {
      return Status::overflow;
    }
    double direct_factor = weight * delta.slope;
    double anchor = anchor_weight * anchor_slope;
    double difference = fma(weight, delta.slope, -anchor) + fma(-anchor_weight, anchor_slope, anchor);
    product(direct, direct_factor, delta.gradient);
    product(relative, difference, delta.gradient);
    direct_size += __builtin_fabs(direct_factor * delta.gradient);
    relative_size += __builtin_fabs(difference * delta.gradient);
    ++next;
    return Status::ok;
  }

  double value() const {
    return relative_size < direct_size ? relative.value() : direct.value();
  }
};

static_assert(sizeof(Delta) == 24 && sizeof(Accumulator) == 64);

} // namespace aigpu::dnn::lm
