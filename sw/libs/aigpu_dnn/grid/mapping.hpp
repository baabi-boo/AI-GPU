// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../spatial/interpolation.hpp"
#include "../ffn/arithmetic.hpp"

namespace aigpu::dnn::grid {

using kernels::Interval;
constexpr size_t dimensions = spatial::dimensions;

namespace detail {

/// The final coordinate of a homogeneous point is one. Other
/// components follow the public x,y,z convention. Keep spatial
/// indices too, so an exact identity need not round-trip through
/// a normalized floating-point coordinate.
struct Point {
  uint32_t index[dimensions]{};
  double component[dimensions + 1]{};
};

struct Mapping {
  spatial::Extents extent;
  size_t rank = 0;
  size_t batches = 0;
  size_t points = 0;
  size_t matrix = 0;
  size_t field = 0;
  bool shared_matrix = false;
  bool shared_field = false;
  bool aligned = false;

  static Status describe(uint32_t rank, const uint32_t (&sizes)[dimensions], uint32_t batches,
                         uint32_t controls, bool matrix, bool field, Mapping& result) {
    Mapping map;
    Status status = spatial::Extents::describe(rank, sizes, map.extent);
    if (status != Status::ok) {
      return status;
    }
    if (!batches) {
      return Status::invalid_shape;
    }
    map.rank = rank;
    map.batches = batches;
    map.shared_matrix = controls & AIGPU_GRID_SHARED_MATRIX;
    map.shared_field = controls & AIGPU_GRID_SHARED_FIELD;
    map.aligned = controls & AIGPU_GRID_ALIGN_CORNERS;
    if ((map.shared_matrix && !matrix) || (map.shared_field && !field)) {
      return Status::invalid_argument;
    }
    size_t values;
    if (!kernels::checked_mul(map.extent.total, batches, map.points)
        || !kernels::checked_mul(map.points, rank, values)) {
      return Status::overflow;
    }
    if (matrix && !kernels::checked_mul(rank * (rank + 1), map.shared_matrix ? 1 : batches,
                                        map.matrix)) {
      return Status::overflow;
    }
    if (field) {
      map.field = map.shared_field ? map.extent.total * rank : values;
    }
    result = map;
    return Status::ok;
  }

  size_t matrix_row(size_t point, size_t axis) const {
    size_t batch = shared_matrix ? 0 : point / extent.total;
    return (batch * rank + axis) * (rank + 1);
  }

  size_t field_index(size_t point, size_t axis) const {
    size_t origin = shared_field ? point % extent.total : point;
    return origin * rank + axis;
  }

  uint32_t size(size_t axis) const {
    return extent.sizes[rank - 1 - axis];
  }

  double normalized(uint32_t position, uint32_t length) const {
    // Both coordinate conventions place a singleton at the center.
    if (length == 1) {
      return 0;
    }
    int64_t numerator = 2 * int64_t(position) + 1 - length;
    return double(numerator) / (length - uint32_t(aligned));
  }

  Point base(size_t site) const {
    Point point;
    for (size_t i = 0; i < rank; ++i) {
      uint32_t length = size(i);
      point.index[i] = site % length;
      point.component[i] = normalized(point.index[i], length);
      site /= length;
    }
    point.component[rank] = 1;
    return point;
  }

  /// One deterministic row-major reduction per coefficient. The
  /// supplied slope is with respect to a normalized or pixel component
  /// as appropriate for the specific operand.
  template <typename Slope>
  Status matrix_gradient(size_t index, const Slope& slope, double& result) const {
    if (index >= matrix) {
      return Status::invalid_argument;
    }
    size_t column = index % (rank + 1);
    size_t axis = index / (rank + 1) % rank;
    size_t batch = index / ((rank + 1) * rank);
    size_t begin = batch * extent.total;
    size_t count = shared_matrix ? points : extent.total;
    Total sum;
    for (size_t i = begin; i < begin + count; ++i) {
      double value;
      Status status = slope(i, axis, value);
      if (status != Status::ok) {
        return status;
      }
      double factor = column == rank ? 1 : base(i).component[column];
      ffn::multiply(sum, value, factor);
    }
    result = sum.value();
    return sum.valid() ? Status::ok : Status::overflow;
  }

  template <typename Slope>
  Status field_gradient(size_t index, const Slope& slope, double& result) const {
    if (index >= field) {
      return Status::invalid_argument;
    }
    size_t origin = index / rank;
    size_t count = shared_field ? batches : 1;
    Total sum;
    for (size_t b = 0; b < count; ++b) {
      double value;
      Status status = slope(origin + b * extent.total, index % rank, value);
      if (status != Status::ok) {
        return status;
      }
      sum.add(value);
    }
    result = sum.value();
    return sum.valid() ? Status::ok : Status::overflow;
  }
};

/// A matrix is always in normalized coordinates. A field may instead
/// be expressed in pixel units. Identity and translation rows can
/// reuse exact rational sample centers from the resize operation.
struct Coordinates {
  Mapping map;
  Span<const float> matrix;
  Span<const float> field;

  Total project(const Point& base, size_t point, size_t axis) const {
    if (!matrix.data) {
      return {base.component[axis]};
    }
    size_t row = map.matrix_row(point, axis);
    Total sum;
    for (size_t j = 0; j <= map.rank; ++j) {
      ffn::multiply(sum, matrix[row + j], base.component[j]);
    }
    return sum;
  }

  double generate(const Point& base, size_t point, size_t axis) const {
    Total result = project(base, point, axis);
    if (field.data) {
      result.add(field[map.field_index(point, axis)]);
    }
    return result.value();
  }

  static double scale(uint32_t length, bool aligned) {
    return .5 * (length - uint32_t(aligned));
  }

  bool translation(size_t point, size_t axis) const {
    if (matrix.data) {
      size_t row = map.matrix_row(point, axis);
      for (size_t j = 0; j < map.rank; ++j) {
        if (matrix[row + j] != float(j == axis)) {
          return false;
        }
      }
    }
    return true;
  }

  double pixel(const Point& base, size_t point, size_t axis, uint32_t length, uint32_t controls) const {
    double center = .5 * (length - 1);
    double unit = scale(length, map.aligned);
    double displacement = field.data ? field[map.field_index(point, axis)] : 0;
    bool pixels = controls & AIGPU_GRID_PIXEL;
    if (field.data && !(controls & AIGPU_GRID_OFFSET)) {
      return pixels ? displacement : fma(displacement, unit, center);
    }
    Total result;
    if (translation(point, axis)) {
      uint32_t n = map.size(axis);
      uint32_t i = base.index[axis];
      if (n == 1) {
        result.add(center);
      } else {
        auto index = map.aligned ? spatial::Coordinate::corners(i, length, n)
                                 : spatial::Coordinate::half_pixel(i, length, n);
        result.add(static_cast<double>(index.whole));
        result.add(double(index.fraction) / index.denominator);
      }
      if (matrix.data) {
        ffn::multiply(result, matrix[map.matrix_row(point, axis) + map.rank], unit);
      }
    } else {
      Total v = project(base, point, axis);
      result.add(center);
      ffn::multiply(result, v.high, unit);
      ffn::multiply(result, v.low, unit);
    }
    ffn::multiply(result, displacement, pixels ? 1 : unit);
    return result.value();
  }
};

} // namespace detail
} // namespace aigpu::dnn::grid
