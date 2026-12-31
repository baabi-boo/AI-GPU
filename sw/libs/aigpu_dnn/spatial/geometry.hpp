// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "window.h"
#include "../../aigpu_quant/core.hpp"

namespace aigpu::dnn::spatial {

using Window = aigpu_spatial_window;
using kernels::Status;

constexpr size_t dimensions = 3;

/// Use a common incidence relation for a direct operation and its
/// transpose. Left is the unpadded sampling domain. Each right site
/// and kernel tap define exactly one left site or a zero-padding gap.
struct Axis {
  size_t left = 1;
  size_t right = 1;
  size_t taps = 1;
  size_t stride = 1;
  size_t dilation = 1;
  size_t before = 0;
  size_t edges = 0;
  size_t edge_base = 0;
  size_t row_base = 0;
  uint32_t boundary = AIGPU_SPATIAL_ZERO;

  static Status describe(const Window& w, size_t index, bool transpose, Axis& result) {
    if (index >= dimensions || index >= w.rank || w.boundary > AIGPU_SPATIAL_CIRCULAR) {
      return Status::invalid_argument;
    }
    uint32_t input = w.input[index];
    uint32_t width = w.kernel[index];
    uint32_t step = w.stride[index];
    uint32_t spacing = w.dilation[index];
    uint32_t low = w.before[index];
    uint32_t high = w.after[index];
    uint32_t extra = w.output_padding[index];
    if (!input || !width || !step || !spacing || extra >= step || (!transpose && extra)) {
      return Status::invalid_shape;
    }
    uint64_t pad = uint64_t(low) + high;
    uint64_t span = uint64_t(width - 1) * spacing + 1;
    uint64_t left;
    uint64_t right;
    if (!transpose) {
      left = input;
      if (left + pad < span) {
        return Status::invalid_shape;
      }
      right = (left + pad - span) / step + 1;
      if (right > UINT32_MAX) {
        return Status::overflow;
      }
    } else {
      right = input;
      uint64_t last = (right - 1) * step;
      // Each term can approach UINT64_MAX independently. Bound the
      // padded size before adding the dilated span to the last origin.
      uint64_t limit = uint64_t(UINT32_MAX) + pad;
      if (last > limit || span > limit - last || extra > limit - last - span) {
        return Status::overflow;
      }
      uint64_t covered = last + span + extra;
      if (covered <= pad) {
        return Status::invalid_shape;
      }
      left = covered - pad;
    }
    if (w.boundary == AIGPU_SPATIAL_REFLECT && (low >= left || high >= left)) {
      return Status::invalid_argument;
    }
    Axis axis;
    axis.left = left;
    axis.right = right;
    axis.taps = width;
    axis.stride = step;
    axis.dilation = spacing;
    axis.before = low;
    axis.boundary = w.boundary;
    result = axis;
    return Status::ok;
  }

  /// The one-past left index denotes zero padding. All coordinates
  /// passed by the walker are in range on a validated axis.
  size_t sample(size_t site, size_t tap) const {
    uint64_t padded = uint64_t(site) * stride + uint64_t(tap) * dilation;
    if (padded >= before && padded - before < left) {
      return padded - before;
    }
    switch (boundary) {
    case AIGPU_SPATIAL_EDGE:
      return padded < before ? 0 : left - 1;
    case AIGPU_SPATIAL_REFLECT:
      return padded < before ? before - padded : 2 * uint64_t(left - 1) - (padded - before);
    case AIGPU_SPATIAL_CIRCULAR:
      if (padded < before) {
        return left - 1 - ((before - padded - 1) % left);
      }
      return (padded - before) % left;
    default:
      return left;
    }
  }

  /// For zero padding an input point and tap have at most one right
  /// neighbor. Test the stride congruence before the range check.
  size_t inverse(size_t site, size_t tap) const {
    uint64_t padded = uint64_t(site) + before;
    uint64_t delta = uint64_t(tap) * dilation;
    if (padded < delta || (padded - delta) % stride) {
      return right;
    }
    uint64_t position = (padded - delta) / stride;
    return position < right ? position : right;
  }
};

struct Point {
  size_t x[dimensions]{};
};

struct Grid {
  Axis axes[dimensions]{};
  size_t left = 1;
  size_t right = 1;
  size_t taps = 1;
  size_t edges = 0;
  size_t rows = 0;
  size_t rank = 0;
  bool transpose = false;
  bool indexed = false;
  bool inverse_table = false;

  /// The tables are separable. Memory grows with the sum of
  /// per-axis edge counts, independently of batch and channel count.
  static Status describe(const Window& w, bool transposed, bool request_index,
                         bool need_reverse, Grid& result) {
    if (!w.rank || w.rank > dimensions) {
      return Status::invalid_shape;
    }
    if (w.reserved || w.boundary > AIGPU_SPATIAL_CIRCULAR) {
      return Status::unsupported;
    }
    Grid grid;
    grid.rank = w.rank;
    grid.transpose = transposed;
    grid.indexed = request_index || (need_reverse && w.boundary != AIGPU_SPATIAL_ZERO);
    grid.inverse_table = need_reverse && grid.indexed;
    for (size_t d = 0; d < dimensions; ++d) {
      if (d >= w.rank) {
        if (w.input[d] || w.kernel[d] || w.stride[d] || w.dilation[d]
            || w.before[d] || w.after[d] || w.output_padding[d]) {
          return Status::invalid_argument;
        }
        continue;
      }
      Axis& axis = grid.axes[d];
      Status status = Axis::describe(w, d, transposed, axis);
      if (status != Status::ok) {
        return status;
      }
      if (!kernels::checked_mul(grid.left, axis.left, grid.left)
          || !kernels::checked_mul(grid.right, axis.right, grid.right)
          || !kernels::checked_mul(grid.taps, axis.taps, grid.taps)) {
        return Status::overflow;
      }
      if (grid.indexed) {
        axis.edge_base = grid.edges;
        axis.row_base = grid.rows;
        // Exact integer edge positions are stored in binary64 slots.
        if (!kernels::checked_mul(axis.right, axis.taps, axis.edges)
            || axis.edges > (UINT64_C(1) << 53)
            || !kernels::checked_add(grid.edges, axis.edges, grid.edges)) {
          return Status::overflow;
        }
        if (grid.inverse_table && (!kernels::checked_add(grid.rows, axis.left, grid.rows)
                                   || !kernels::checked_add(grid.rows, 1, grid.rows))) {
          return Status::overflow;
        }
      }
    }
    result = grid;
    return Status::ok;
  }

  /// Verify every offset and arithmetic bound used by a table builder
  /// or walker. A copied grid with stale products must be rejected
  /// before either path touches externally supplied scratch.
  Status check() const {
    if (!rank || rank > dimensions || (inverse_table && !indexed)) {
      return Status::invalid_shape;
    }
    size_t a = 1;
    size_t b = 1;
    size_t k = 1;
    size_t offsets = 0;
    size_t links = 0;
    for (size_t d = 0; d < rank; ++d) {
      const Axis& axis = axes[d];
      if (!axis.left || !axis.right || !axis.taps || !axis.stride || !axis.dilation
          || axis.left > UINT32_MAX || axis.right > UINT32_MAX || axis.taps > UINT32_MAX
          || axis.stride > UINT32_MAX || axis.dilation > UINT32_MAX || axis.before > UINT32_MAX
          || axis.boundary > AIGPU_SPATIAL_CIRCULAR || axis.boundary != axes[0].boundary
          || axis.edge_base != links || axis.row_base != offsets) {
        return Status::invalid_shape;
      }
      // Reflection performs at most one fold on either side.
      uint64_t extra = UINT32_MAX;
      if (axis.boundary == AIGPU_SPATIAL_REFLECT) {
        if (axis.before >= axis.left) {
          return Status::invalid_shape;
        }
        extra = axis.left - 1;
      }
      uint64_t beyond = extra + axis.left + axis.before;
      uint64_t origin = uint64_t(axis.right - 1) * axis.stride;
      uint64_t distance = uint64_t(axis.taps - 1) * axis.dilation;
      if (origin >= beyond || distance >= beyond - origin) {
        return Status::invalid_shape;
      }
      if (!kernels::checked_mul(a, axis.left, a) || !kernels::checked_mul(b, axis.right, b)
          || !kernels::checked_mul(k, axis.taps, k)) {
        return Status::overflow;
      }
      size_t length = 0;
      if (indexed && (!kernels::checked_mul(axis.right, axis.taps, length)
                      || length > (UINT64_C(1) << 53)
                      || !kernels::checked_add(links, length, links))) {
        return Status::overflow;
      }
      if (length != axis.edges) {
        return Status::invalid_layout;
      }
      if (inverse_table && (!kernels::checked_add(offsets, axis.left, offsets)
                            || !kernels::checked_add(offsets, 1, offsets))) {
        return Status::overflow;
      }
    }
    return a == left && b == right && k == taps && links == edges && offsets == rows
         ? Status::ok : Status::invalid_layout;
  }

  size_t inputs() const {
    return transpose ? right : left;
  }

  size_t outputs() const {
    return transpose ? left : right;
  }

  void extents(uint32_t (&out)[dimensions]) const {
    for (size_t i = 0; i < dimensions; ++i) {
      size_t extent = transpose ? axes[i].left : axes[i].right;
      out[i] = i < rank ? static_cast<uint32_t>(extent) : 0;
    }
  }

  Point decompose(size_t site, bool reverse) const {
    Point point;
    for (size_t end = rank; end > 0; --end) {
      size_t d = end - 1;
      size_t width = reverse ? axes[d].left : axes[d].right;
      point.x[d] = site % width;
      site /= width;
    }
    return point;
  }

  Point kernel(size_t tap) const {
    Point point;
    for (size_t end = rank; end > 0; --end) {
      size_t d = end - 1;
      point.x[d] = tap % axes[d].taps;
      tap /= axes[d].taps;
    }
    return point;
  }
};

/// Map a spatial point and channel to its physical offset. Channels
/// stay contiguous in their own dimension for either tensor layout.
struct Tensor {
  size_t channels;
  size_t spatial;
  bool last;

  size_t offset(size_t batch, size_t channel, size_t site) const {
    return last ? (batch * spatial + site) * channels + channel
                : (batch * channels + channel) * spatial + site;
  }

  void decode(size_t index, size_t& batch, size_t& channel, size_t& site) const {
    if (last) {
      channel = index % channels;
      site = index / channels % spatial;
    } else {
      site = index % spatial;
      channel = index / spatial % channels;
    }
    batch = index / spatial / channels;
  }
};

} // namespace aigpu::dnn::spatial
