// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../spatial/interpolation.hpp"

namespace aigpu::dnn::resize {

using Config = aigpu_resize_shape;
using Arrays = aigpu_resize_arrays;
using Sizes = aigpu_resize_sizes;
using kernels::Interval;

struct Axis {
  uint32_t size = 0;
  uint32_t count = 0;
  uint32_t capacity = 0;
  size_t row = 0;
  size_t column = 0;
  size_t weights = 0;
  int64_t radius = 0;

  static uint32_t support(uint32_t mode) {
    switch (mode) {
    case AIGPU_RESIZE_LINEAR:
      return 1;
    case AIGPU_RESIZE_CUBIC:
      return 2;
    case AIGPU_RESIZE_LANCZOS3:
      return 3;
    default:
      return 0;
    }
  }

  /// At most twice the support radius distinct indices appear in
  /// a filter. Clip the allocated length to the source dimension.
  static Axis make(uint32_t size, uint32_t count, uint32_t mode, bool antialias) {
    if (!size || !count) {
      return {};
    }
    uint64_t reach = support(mode);
    if (antialias && size > count) {
      reach = (reach * size + count - 1) / count;
    }
    uint64_t width = reach ? kernels::minimum<uint64_t>(2 * reach, size) : 1;
    return {size, count, static_cast<uint32_t>(width), 0, 0, 0, int64_t(reach)};
  }

  bool before(const Axis& other) const {
    return uint64_t(count) * other.size < uint64_t(size) * other.count;
  }
};

/// Fields describe a transform in its forward direction. During the
/// adjoint, read from the output extent and write the input extent.
/// The stride of the selected axis is invariant within this step.
struct Transform {
  uint32_t axis = 0;
  size_t inner = 0;
  size_t source = 0;
  size_t target = 0;

  size_t position(size_t site, const Axis& dimension, bool reverse) const {
    return site / inner % (reverse ? dimension.size : dimension.count);
  }

  size_t replace(size_t site, const Axis& dimension, size_t neighbor, bool reverse) const {
    size_t stride = reverse ? dimension.size : dimension.count;
    size_t outer = site / inner / stride;
    size_t size = reverse ? dimension.count : dimension.size;
    return (outer * size + neighbor) * inner + site % inner;
  }
};

struct Geometry {
  Axis axes[spatial::dimensions]{};
  Transform path[spatial::dimensions]{};
  size_t rows = 0;
  size_t columns = 0;
  size_t weights = 0;
  size_t planes = 0;
  size_t rank = 0;

  static Status describe(const Config& c, Geometry& out) {
    spatial::Images images;
    Status status = spatial::Images::describe(c.shape, c.controls & AIGPU_RESIZE_CHANNEL_LAST,
                                              images);
    if (status != Status::ok) {
      return status;
    }
    Geometry g;
    g.planes = images.planes;
    g.rank = c.shape.rank;
    for (size_t d = 0; d < g.rank; ++d) {
      auto& axis = g.axes[d];
      axis = Axis::make(c.shape.input[d], c.shape.output[d], c.mode,
                        c.controls & AIGPU_RESIZE_ANTIALIAS);
      axis.row = g.rows;
      axis.column = g.columns;
      axis.weights = g.weights;
      size_t values;
      if (!kernels::checked_mul(axis.count, axis.capacity, values)
          || !kernels::checked_add(g.weights, values, g.weights)
          || !kernels::checked_add(g.rows, axis.count, g.rows)
          || !kernels::checked_add(g.columns, axis.size, g.columns)) {
        return Status::overflow;
      }

      // Sorting by output/input ratio minimizes every intermediate
      // volume. Equal ratios keep the original axis order.
      size_t position = d;
      while (position && axis.before(g.axes[g.path[position - 1].axis])) {
        g.path[position].axis = g.path[position - 1].axis;
        --position;
      }
      g.path[position].axis = static_cast<uint32_t>(d);
    }

    size_t n;
    if (!kernels::checked_mul(2, g.rows, n) || !kernels::checked_mul(2, g.columns, n)) {
      return Status::overflow;
    }
    auto shape = images.source;
    for (size_t step = 0; step < g.rank; ++step) {
      auto& op = g.path[step];
      auto& axis = g.axes[op.axis];
      op.inner = 1;
      for (size_t j = op.axis + 1; j < g.rank; ++j) {
        op.inner *= shape.sizes[j];
      }
      op.source = shape.total;
      if (!kernels::checked_mul(shape.total / axis.size, axis.count, op.target)
          || !kernels::checked_mul(op.target, images.planes, n)) {
        return Status::overflow;
      }
      shape.total = op.target;
      shape.sizes[op.axis] = axis.count;
    }
    out = g;
    return Status::ok;
  }

  /// Map a table work item to its axis and row or column within
  /// that axis. Axis count is bounded by three.
  Status locate(size_t item, bool inverse, size_t& dimension, uint32_t& site) const {
    if (rank > spatial::dimensions) {
      return Status::invalid_shape;
    }
    for (size_t d = 0; d < rank; ++d) {
      const auto& axis = axes[d];
      size_t start = inverse ? axis.column : axis.row;
      size_t count = inverse ? axis.size : axis.count;
      if (item >= start && item - start < count) {
        dimension = d;
        site = static_cast<uint32_t>(item - start);
        return Status::ok;
      }
    }
    return Status::invalid_argument;
  }
};

} // namespace aigpu::dnn::resize
