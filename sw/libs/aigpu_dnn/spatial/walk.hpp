// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tables.hpp"

namespace aigpu::dnn::spatial {

struct Neighbor {
  size_t site;
  size_t tap;
};

namespace detail {

/// A cursor ranges over either tap numbers or a precomputed inverse
/// row. A site with no incident edges gives a valid empty iteration.
struct Cursor {
  size_t point = 0;
  size_t first = 0;
  size_t end = 1;
  bool reverse = false;
  bool indexed = false;

  Status start(const Axis& axis, const Tables& tables, size_t origin, bool backward) {
    point = origin;
    reverse = backward;
    first = 0;
    end = axis.taps;
    indexed = backward && tables.rows.size;
    if (!indexed) {
      return backward && axis.boundary != AIGPU_SPATIAL_ZERO ? Status::wrong_order : Status::ok;
    }
    size_t row = axis.row_base + point;
    Status status = Tables::decode(tables.rows[row], axis.edges, first);
    if (status == Status::ok) {
      status = Tables::decode(tables.rows[row + 1], axis.edges, end);
    }
    return status == Status::ok && first <= end ? Status::ok : Status::malformed;
  }

  Status read(const Axis& axis, const Tables& tables, size_t position, Neighbor& result) const {
    result.tap = position;
    if (!reverse) {
      return tables.sample(axis, point, position, result.site);
    }
    if (!indexed) {
      result.site = axis.inverse(point, position);
      return Status::ok;
    }
    size_t id;
    Status status = Tables::decode(tables.inverse[axis.edge_base + position], axis.edges - 1, id);
    if (status != Status::ok) {
      return status;
    }
    result = {id / axis.taps, id % axis.taps};
    return Status::ok;
  }
};

} // namespace detail

/// Operates on a validated grid and its corresponding initialized
/// tables. The iterator holds only per-axis positions. No tensor-sized
/// Cartesian product is needed to traverse overlapping windows.
class Walk {
public:
  static Status open(const Grid& grid, Tables tables, Walk& result) {
    if (!grid.rank || grid.rank > dimensions) {
      return Status::invalid_shape;
    }
    Status status = tables.check(grid);
    if (status == Status::ok) {
      result.grid_ = grid;
      result.tables_ = tables;
    }
    return status;
  }

  const Grid& grid() const & {
    return grid_;
  }

  const Grid& grid() const && = delete;

  /// Lookup one filter coefficient without walking unrelated taps.
  /// A returned site equal to grid.left denotes a missing edge.
  Status source(size_t right, size_t tap, size_t& left) const {
    if (!grid_.rank || right >= grid_.right || tap >= grid_.taps) {
      return Status::invalid_argument;
    }
    Point p = grid_.decompose(right, false);
    Point k = grid_.kernel(tap);
    size_t source = 0;
    for (size_t d = 0; d < grid_.rank; ++d) {
      const auto& axis = grid_.axes[d];
      size_t x;
      Status status = tables_.sample(axis, p.x[d], k.x[d], x);
      if (status != Status::ok) {
        return status;
      }
      if (x == axis.left) {
        left = grid_.left;
        return Status::ok;
      }
      source = source * axis.left + x;
    }
    left = source;
    return Status::ok;
  }

  template <typename Visitor>
  Status visit(size_t site, bool reverse, Visitor& visitor) const {
    if (!grid_.rank || site >= (reverse ? grid_.left : grid_.right)) {
      return Status::invalid_argument;
    }
    Point p = grid_.decompose(site, reverse);
    detail::Cursor cursor[dimensions];
    for (size_t d = 0; d < grid_.rank; ++d) {
      Status status = cursor[d].start(grid_.axes[d], tables_, p.x[d], reverse);
      if (status != Status::ok) {
        return status;
      }
      if (cursor[d].first == cursor[d].end) {
        return Status::ok;
      }
    }

    // Iterate the Cartesian product in row-major order, descending
    // only when the current edge is valid. Skip a padded plane or
    // row in one step without computing its inner coordinates.
    size_t next[dimensions]{};
    size_t source[dimensions + 1]{};
    size_t kernel[dimensions + 1]{};
    size_t d = 0;
    next[0] = cursor[0].first;
    for (;;) {
      if (next[d] == cursor[d].end) {
        if (!d) {
          return Status::ok;
        }
        --d;
        continue;
      }
      const Axis& axis = grid_.axes[d];
      size_t extent = reverse ? axis.right : axis.left;
      Neighbor edge;
      Status status = cursor[d].read(axis, tables_, next[d]++, edge);
      if (status != Status::ok) {
        return status;
      }
      if (edge.site == extent) {
        continue;
      }
      source[d + 1] = source[d] * extent + edge.site;
      kernel[d + 1] = kernel[d] * axis.taps + edge.tap;
      if (d + 1 == grid_.rank) {
        status = visitor(source[d + 1], kernel[d + 1]);
        if (status != Status::ok) {
          return status;
        }
      } else {
        ++d;
        next[d] = cursor[d].first;
      }
    }
  }

private:
  Grid grid_{};
  Tables tables_{};
};

} // namespace aigpu::dnn::spatial
