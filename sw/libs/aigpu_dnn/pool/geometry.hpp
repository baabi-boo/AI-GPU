// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../spatial/bins.hpp"
#include "../spatial/walk.hpp"

namespace aigpu::dnn::pool {

using Config = aigpu_pool_shape;
using Arrays = aigpu_pool_arrays;
using Sizes = aigpu_pool_sizes;
using kernels::Interval;
using spatial::Grid;
using spatial::Window;

namespace detail {

/// Ceil mode is the same fixed-width relation after adjusting the
/// trailing pad. Remove windows that would start in the far padding.
/// Preserve the original pad separately for explicit divisor counts.
inline Status trailing_pad(const Window& w, size_t axis, uint32_t& after) {
  if (axis >= spatial::dimensions || axis >= w.rank || w.output_padding[axis]) {
    return Status::invalid_argument;
  }
  uint64_t width = w.kernel[axis];
  uint64_t spacing = w.dilation[axis];
  uint64_t step = w.stride[axis];
  if (!w.input[axis] || !width || !spacing || !step) {
    return Status::invalid_shape;
  }
  uint64_t span = (width - 1) * spacing + 1;
  uint64_t limit = uint64_t(w.before[axis]) + w.input[axis];
  uint64_t total = limit + w.after[axis];
  if (span > total + step - 1) {
    return Status::invalid_shape;
  }
  uint64_t last = (total + step - 1 - span) / step;
  last = kernels::minimum(last, (limit - 1) / step);
  uint64_t high = last * step + span;
  uint64_t extra = high > limit ? high - limit : 0;
  if (extra > UINT32_MAX) {
    return Status::overflow;
  }
  after = static_cast<uint32_t>(extra);
  return Status::ok;
}

inline Status fixed_window(const Config& c, Window& adjusted) {
  const auto& w = c.window;
  bool ceil = c.controls & AIGPU_POOL_CEIL;
  if (ceil && w.boundary != AIGPU_SPATIAL_ZERO) {
    return Status::unsupported;
  }
  adjusted = w;
  for (size_t i = 0; i < spatial::dimensions; ++i) {
    if (c.target[i]) {
      return Status::invalid_argument;
    }
    if (ceil && i < w.rank) {
      Status status = trailing_pad(w, i, adjusted.after[i]);
      if (status != Status::ok) {
        return status;
      }
    }
  }
  return Status::ok;
}

inline Status adaptive_window(const Config& c, spatial::Bins& bins) {
  const auto& w = c.window;
  if (w.boundary != AIGPU_SPATIAL_ZERO || w.reserved
      || c.controls & (AIGPU_POOL_CEIL | AIGPU_POOL_INDEX | AIGPU_POOL_INCLUDE_PAD)) {
    return Status::invalid_argument;
  }
  for (size_t i = 0; i < spatial::dimensions; ++i) {
    if (w.kernel[i] || w.stride[i] || w.before[i] || w.after[i] || w.dilation[i]
        || w.output_padding[i]) {
      return Status::invalid_argument;
    }
  }
  return spatial::Bins::describe(w.rank, w.input, c.target, bins);
}

} // namespace detail

struct Dimensions {
  size_t image = 0;
  size_t target = 0;
  size_t taps = 0;

  static Status describe(const Config& c, bool indexed, bool reverse, Dimensions& out) {
    if (c.controls & AIGPU_POOL_ADAPTIVE) {
      spatial::Bins bins;
      Status status = detail::adaptive_window(c, bins);
      if (status == Status::ok) {
        out = {bins.image().total, bins.target().total, bins.image().total};
      }
      return status;
    }
    Window window;
    Status status = detail::fixed_window(c, window);
    Grid grid;
    if (status == Status::ok) {
      status = Grid::describe(window, false, indexed, reverse, grid);
    }
    if (status == Status::ok) {
      out = {grid.left, grid.right, grid.taps};
    }
    return status;
  }
};

/// Shared higher-order and extrema kernels can traverse fixed and
/// adaptive neighborhoods through the same two-way visitor contract.
class Neighborhood {
public:
  static Status open(const Config& c, const Grid& grid, spatial::Tables tables,
                     Neighborhood& result) {
    Neighborhood next;
    Status status;
    if (c.controls & AIGPU_POOL_ADAPTIVE) {
      if (tables.forward.size || tables.rows.size || tables.inverse.size) {
        return Status::invalid_layout;
      }
      status = detail::adaptive_window(c, next.bins_);
      if (status != Status::ok) {
        return status;
      }
      next.shape_ = {next.bins_.image().total, next.bins_.target().total, next.bins_.image().total};
    } else {
      status = spatial::Walk::open(grid, tables, next.walk_);
      if (status != Status::ok) {
        return status;
      }
      next.shape_ = {grid.left, grid.right, grid.taps};
      for (size_t i = 0; i < grid.rank; ++i) {
        auto& w = c.window;
        next.explicit_extent_[i] = uint64_t(w.input[i]) + w.before[i] + w.after[i];
      }
    }
    result = next;
    return Status::ok;
  }

  Dimensions shape() const {
    return shape_;
  }

  /// Count taps within the explicitly padded box. The extra sites
  /// extending only a ceil-mode partial window do not contribute.
  size_t padded_count(size_t site) const {
    const Grid& grid = walk_.grid();
    if (!grid.rank || site >= grid.right) {
      return 0;
    }
    auto coordinate = grid.decompose(site, false);
    size_t count = 1;
    for (size_t i = 0; i < grid.rank; ++i) {
      const auto& a = grid.axes[i];
      uint64_t start = uint64_t(coordinate.x[i]) * a.stride;
      if (start >= explicit_extent_[i]) {
        return 0;
      }
      uint64_t taps = 1 + (explicit_extent_[i] - start - 1) / a.dilation;
      count *= kernels::minimum<uint64_t>(a.taps, taps);
    }
    return count;
  }

  template <typename Visitor>
  Status visit(size_t site, bool reverse, Visitor& visitor) const {
    if (bins_.ready()) {
      return bins_.visit(site, reverse, visitor);
    }
    return walk_.visit(site, reverse, visitor);
  }

private:
  spatial::Walk walk_;
  spatial::Bins bins_;
  Dimensions shape_;
  uint64_t explicit_extent_[spatial::dimensions]{};
};

} // namespace aigpu::dnn::pool
