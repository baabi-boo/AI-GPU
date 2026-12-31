// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "geometry.hpp"
#include "../batch/frame.hpp"

namespace aigpu::dnn::spatial {

/// A compact index associates every right-site/tap pair with its
/// left coordinate. In the opposite direction a row spans a list of
/// such pairs. Keep repeated border contributions as separate edges.
struct Tables {
  Span<double> forward;
  Span<double> rows;
  Span<double> inverse;

  template <typename Model>
  static Tables at(const batch::Frame<Model>& data) {
    return {data.temporary(Model::Map), data.temporary(Model::Starts),
            data.temporary(Model::Edges)};
  }

  Status check(const Grid& grid) const {
    size_t reverse = grid.inverse_table ? grid.edges : 0;
    if (forward.size != grid.edges || rows.size != grid.rows || inverse.size != reverse) {
      return Status::invalid_shape;
    }
    Status status = grid.check();
    if (status == Status::ok) {
      status = forward.check(grid.edges);
    }
    if (status == Status::ok) {
      status = rows.check(grid.rows);
    }
    if (status == Status::ok) {
      status = inverse.check(reverse);
    }
    if (status != Status::ok) {
      return status;
    }
    auto direct = forward.region(grid.edges);
    auto offsets = rows.region(grid.rows);
    auto pairs = inverse.region(reverse);
    if (direct.overlaps(offsets) || direct.overlaps(pairs) || offsets.overlaps(pairs)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status build(const Grid& grid, size_t d) const {
    if (!grid.indexed || d >= grid.rank) {
      return Status::invalid_argument;
    }
    Status status = check(grid);
    if (status != Status::ok) {
      return status;
    }
    const auto& axis = grid.axes[d];
    double* map = forward.data + axis.edge_base;
    double* prefix = grid.inverse_table ? rows.data + axis.row_base : nullptr;
    if (prefix) {
      for (size_t i = 0; i <= axis.left; ++i) {
        prefix[i] = 0;
      }
    }
    for (size_t site = 0; site < axis.right; ++site) {
      for (size_t tap = 0; tap < axis.taps; ++tap) {
        size_t x = axis.sample(site, tap);
        map[site * axis.taps + tap] = static_cast<double>(x);
        if (prefix && x < axis.left) {
          ++prefix[x + 1];
        }
      }
    }
    if (!prefix) {
      return Status::ok;
    }
    for (size_t i = 1; i <= axis.left; ++i) {
      prefix[i] += prefix[i - 1];
    }
    // Reuse the prefix array as insertion cursors. Tap-major traversal
    // preserves the same accumulation order as the analytic inverse.
    for (size_t tap = 0; tap < axis.taps; ++tap) {
      for (size_t site = 0; site < axis.right; ++site) {
        size_t id = site * axis.taps + tap;
        size_t x = static_cast<size_t>(map[id]);
        if (x < axis.left) {
          size_t position = static_cast<size_t>(prefix[x]++);
          inverse[axis.edge_base + position] = static_cast<double>(id);
        }
      }
    }
    for (size_t i = axis.left; i; --i) {
      prefix[i] = prefix[i - 1];
    }
    prefix[0] = 0;
    return Status::ok;
  }

  /// Reject nonintegral or nonfinite scratch before using it as an
  /// index. Endpoints and the zero-padding sentinel are inclusive.
  static Status decode(double value, size_t limit, size_t& index) {
    if (!(value >= 0 && value <= static_cast<double>(limit) && value <= 0x1p53)) {
      return Status::malformed;
    }
    size_t integer = static_cast<size_t>(value);
    if (static_cast<double>(integer) != value) {
      return Status::malformed;
    }
    index = integer;
    return Status::ok;
  }

  Status sample(const Axis& axis, size_t site, size_t tap, size_t& point) const {
    if (!forward.size) {
      point = axis.sample(site, tap);
      return Status::ok;
    }
    size_t id = site * axis.taps + tap;
    return decode(forward[axis.edge_base + id], axis.left, point);
  }
};

/// The model defines the three contiguous table planes. Different
/// spatial axes write disjoint regions, so no atomics are required.
template <typename Model>
struct Index {
  static bool required(const Model& m) {
    return m.indexed();
  }

  static size_t tasks(const Model& m) {
    return m.config.window.rank;
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const batch::Frame<Model>& data, kernels::Interval range, Metrics&) {
    Grid grid = data.model.geometry();
    auto tables = Tables::at(data);
    for (size_t d = range.begin; d < range.end; ++d) {
      Status status = tables.build(grid, d);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::spatial
