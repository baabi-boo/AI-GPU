// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::resize::detail {

/// Rows describe forward taps. Columns describe the contiguous set
/// of rows covering a source coordinate, including zero-length runs
/// when nearest interpolation skips a coordinate on downsampling.
class Table {
public:
  Table(const Data& data, const Axis& axis)
      : axis_(axis), rows_(data.temporary(Rows)), gains_(data.temporary(Weights)),
        columns_(data.temporary(Columns)) {}

  Status range(size_t index, bool reverse, Interval& result) const {
    if (index >= (reverse ? axis_.size : axis_.count)) {
      return Status::insufficient_storage;
    }
    if (reverse) {
      return read(columns_, axis_.column + index, axis_.count, result);
    }
    return read(rows_, axis_.row + index, axis_.size, result);
  }

  Status weight(size_t row, size_t column, double& value) const {
    Interval taps;
    Status status = range(row, false, taps);
    if (status != Status::ok) {
      return status;
    }
    if (row >= axis_.count || column < taps.begin || column >= taps.end
        || taps.end - taps.begin > axis_.capacity) {
      return Status::malformed;
    }
    size_t index = offset(row) + (column - taps.begin);
    if (!gains_.data || index >= gains_.size) {
      return Status::insufficient_storage;
    }
    value = gains_[index];
    return __builtin_isfinite(value) ? Status::ok : Status::nonfinite;
  }

  Status filter(uint32_t row, const Model& model) const {
    if (!gains_.data || row >= axis_.count || offset(row) > gains_.size
        || axis_.capacity > gains_.size - offset(row)) {
      return Status::invalid_shape;
    }
    uint32_t mode = model.config.mode;
    if (mode <= AIGPU_RESIZE_NEAREST_EXACT) {
      auto site = spatial::Coordinate::nearest(row, axis_.size, axis_.count,
                                               mode == AIGPU_RESIZE_NEAREST_EXACT);
      gains_[offset(row)] = 1;
      return save(rows_, axis_.row + row, site, size_t(site) + 1);
    }
    bool aligned = model.flag(AIGPU_RESIZE_ALIGN_CORNERS);
    auto center = aligned ? spatial::Coordinate::corners(row, axis_.size, axis_.count)
                          : spatial::Coordinate::half_pixel(row, axis_.size, axis_.count);
    int64_t begin = center.whole + 1 - axis_.radius;
    int64_t end = center.whole + 1 + axis_.radius;
    size_t first = begin > 0 ? size_t(begin) : 0;
    size_t limit = end > axis_.size ? axis_.size : size_t(end);
    if (limit <= first || limit - first > axis_.capacity) {
      return Status::invalid_shape;
    }

    double* values = gains_.data + offset(row);
    for (size_t i = 0; i < limit - first; ++i) {
      values[i] = 0;
    }
    bool aa = model.flag(AIGPU_RESIZE_ANTIALIAS);
    double factor = aa && axis_.size > axis_.count ? double(axis_.count) / axis_.size : 1;
    Total mass;
    for (int64_t i = begin; i < end; ++i) {
      bool outside = i < 0 || i >= axis_.size;
      if (outside && aa) {
        continue;
      }
      // With replication multiple virtual taps accumulate into a
      // single real input. The transpose uses that same coefficient.
      size_t site = i < 0 ? 0 : (i >= axis_.size ? axis_.size - 1 : size_t(i));
      double distance = center.distance(i) * factor;
      double coefficient = evaluate(mode, aa, distance);
      values[site - first] += coefficient;
      mass.add(coefficient);
    }
    if (!mass.valid() || mass.value() <= 0) {
      return Status::overflow;
    }
    for (size_t i = 0; i < limit - first; ++i) {
      values[i] /= mass.value();
    }
    return save(rows_, axis_.row + row, first, limit);
  }

  Status invert(uint32_t column) const {
    if (column >= axis_.size) {
      return Status::invalid_argument;
    }
    size_t begin;
    size_t end;
    Status status = upper(column, true, begin);
    if (status == Status::ok) {
      status = upper(column, false, end);
    }
    if (status != Status::ok) {
      return status;
    }
    if (begin > end) {
      return Status::malformed;
    }
    return save(columns_, axis_.column + column, begin, end);
  }

private:
  Axis axis_;
  Span<double> rows_;
  Span<double> gains_;
  Span<double> columns_;

  size_t offset(size_t row) const {
    return axis_.weights + row * axis_.capacity;
  }

  static double evaluate(uint32_t mode, bool aa, double distance) {
    if (mode == AIGPU_RESIZE_LINEAR) {
      return spatial::Basis::linear(distance).value;
    }
    if (mode == AIGPU_RESIZE_CUBIC) {
      return spatial::Basis::cubic(distance, -.75 + .25 * aa).value;
    }
    return spatial::lanczos3(distance);
  }

  static Status save(Span<double> table, size_t index, size_t begin, size_t end) {
    if (!table.data || index >= table.size / 2) {
      return Status::insufficient_storage;
    }
    table[2 * index] = static_cast<double>(begin);
    table[2 * index + 1] = static_cast<double>(end);
    return Status::ok;
  }

  static Status read(Span<double> table, size_t index, uint32_t extent, Interval& result) {
    if (!table.data || index >= table.size / 2) {
      return Status::insufficient_storage;
    }
    double low = table[2 * index];
    double high = table[2 * index + 1];
    if (!(low >= 0 && low <= high && high <= extent)
        || size_t(low) != low || size_t(high) != high) {
      return Status::malformed;
    }
    result = {size_t(low), size_t(high)};
    return Status::ok;
  }

  /// Both endpoints increase monotonically in row order. Binary
  /// search avoids a sequential prefix scan over the whole filter.
  Status upper(uint32_t column, bool end, size_t& result) const {
    size_t low = 0;
    size_t high = axis_.count;
    while (low < high) {
      size_t row = low + (high - low) / 2;
      Interval taps;
      Status status = range(row, false, taps);
      if (status != Status::ok) {
        return status;
      }
      if ((end ? taps.end : taps.begin) > column) {
        high = row;
      } else {
        low = row + 1;
      }
    }
    result = low;
    return Status::ok;
  }
};

template <bool Reverse>
struct Precompute {
  static bool required(const Model& m) {
    return !Reverse || m.inverse();
  }

  static size_t tasks(const Model& m) {
    auto g = m.geometry();
    return Reverse ? g.columns : g.rows;
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    auto g = data.model.geometry();
    for (size_t item = range.begin; item < range.end; ++item) {
      size_t d;
      uint32_t site;
      Status status = g.locate(item, Reverse, d, site);
      if (status != Status::ok) {
        return status;
      }
      Table table(data, g.axes[d]);
      status = Reverse ? table.invert(site) : table.filter(site, data.model);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::resize::detail

namespace aigpu::dnn::resize {

using Filter = batch::Pass<Model, detail::Precompute<false>>;
using Inverse = batch::Pass<Model, detail::Precompute<true>>;

} // namespace aigpu::dnn::resize
