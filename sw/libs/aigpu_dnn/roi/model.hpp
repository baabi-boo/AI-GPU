// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../batch/contract.hpp"
#include "../spatial/linear.hpp"

namespace aigpu::dnn::roi {

using Config = aigpu_roi_shape;
using Sizes = aigpu_roi_sizes;
using Arrays = aigpu_roi_arrays;
using spatial::dimensions;
using kernels::Interval;

enum Scratch : size_t {
  Table,
  Winner,
  Scatter,
  Pooled,
  Partials,
  ScratchCount
};

struct Geometry {
  spatial::Extents input;
  spatial::Extents pooled;
  size_t channels = 0;
  size_t columns = 0;
  size_t fields = 0;
  size_t sources = 0;
  size_t results = 0;
  size_t row_cells = 0;
  size_t table_cells = 0;

  static Status describe(const Config& c, Geometry& output) {
    Geometry g;
    Status status = spatial::Extents::describe(c.rank, c.input, g.input);
    if (status == Status::ok) {
      status = spatial::Extents::describe(c.rank, c.pooled, g.pooled);
    }
    if (status != Status::ok) {
      return status;
    }
    if (!c.batches || !c.channels || !c.regions || !c.groups) {
      return Status::invalid_shape;
    }
    if (c.controls & AIGPU_ROI_POSITION_SENSITIVE) {
      if (c.channels % g.pooled.total) {
        return Status::invalid_shape;
      }
      g.channels = c.channels / g.pooled.total;
    } else {
      g.channels = c.channels;
    }
    if (g.channels % c.groups) {
      return Status::invalid_shape;
    }
    g.columns = c.controls & AIGPU_ROI_ROTATED ? 6 : 1 + 2 * c.rank;
    size_t n;
    if (!kernels::checked_mul(c.batches, c.channels, n)
        || !kernels::checked_mul(n, g.input.total, g.sources)
        || !kernels::checked_mul(c.regions, g.columns, n)
        || !kernels::checked_mul(c.regions, g.channels, n)
        || !kernels::checked_mul(n, g.pooled.total, g.results)
        || !kernels::checked_mul(c.regions, c.groups, n)
        || !kernels::checked_mul(n, g.pooled.total, g.fields)
        || !kernels::checked_mul(g.fields, c.rank, n)) {
      return Status::overflow;
    }
    g.row_cells = 1 + c.rank * spatial::LinearPair::cells;
    if (c.controls & AIGPU_ROI_TABLE) {
      if (!kernels::checked_mul(g.fields, c.sample_limit, n)
          || !kernels::checked_mul(n, g.row_cells, g.table_cells)) {
        return Status::overflow;
      }
    }
    output = g;
    return Status::ok;
  }
};

struct Model : batch::Contract<Config, AIGPU_ROI_COUNT, 3, ScratchCount, 1, 1, 1> {
  static constexpr size_t Result = outputs;
  static constexpr size_t Upstream = inputs + operands;
  static constexpr size_t Enabled = controls;

  bool rotated() const {
    return flag(AIGPU_ROI_ROTATED);
  }

  bool quantized() const {
    return config.mode == AIGPU_ROI_POOL_MAX || config.mode == AIGPU_ROI_POOL_AVERAGE;
  }

  bool maximum() const {
    return config.mode == AIGPU_ROI_ALIGN_MAX || config.mode == AIGPU_ROI_POOL_MAX;
  }

  bool position_sensitive() const {
    return flag(AIGPU_ROI_POSITION_SENSITIVE);
  }

  bool slopes() const {
    return wants(AIGPU_ROI_BOXES) || wants(AIGPU_ROI_OFFSET);
  }

  bool retain_winners() const {
    return maximum() && (slopes() || wants(AIGPU_ROI_X));
  }

  Geometry geometry() const {
    Geometry g;
    Geometry::describe(config, g);
    return g;
  }

  size_t operand_count(size_t index) const {
    auto g = geometry();
    switch (index) {
    case AIGPU_ROI_X:
      return g.sources;
    case AIGPU_ROI_BOXES:
      return config.regions * g.columns;
    case AIGPU_ROI_OFFSET:
      return g.fields * config.rank;
    case AIGPU_ROI_WEIGHT:
      return g.fields;
    default:
      return 0;
    }
  }

  size_t count(size_t slot) const {
    switch (slot) {
    case Table:
      return geometry().table_cells;
    case Winner:
      return retain_winners() ? geometry().results : 0;
    case Scatter:
      return wants(AIGPU_ROI_X) ? 2 * geometry().sources : 0;
    case Pooled:
      return wants(AIGPU_ROI_WEIGHT) ? geometry().results : 0;
    case Partials:
      if (wants(AIGPU_ROI_BOXES)) {
        auto g = geometry();
        return 2 * g.fields * (g.columns - 1);
      }
      return 0;
    case Result:
      return geometry().results;
    case Upstream:
      return config.gradients ? geometry().results : 0;
    case Enabled:
      return flag(AIGPU_ROI_ENABLED) ? config.regions : 0;
    default:
      return extent(*this, slot);
    }
  }

  void extents(const batch::Layout<Model>& plan, Sizes& sizes) const {
    Geometry g = geometry();
    sizes.output_channels = static_cast<uint32_t>(g.channels);
    sizes.box_columns = static_cast<uint32_t>(g.columns);
    sizes.table_bytes = plan.section(Table).bytes;
    sizes.winner_bytes = plan.section(Winner).bytes;
    sizes.scatter_bytes = plan.section(Scatter).bytes;
    sizes.reduction_bytes = plan.section(Pooled).bytes + plan.section(Partials).bytes;
  }

  Status check() const {
    constexpr uint32_t allowed = AIGPU_ROI_CHANNEL_LAST | AIGPU_ROI_ENABLED | AIGPU_ROI_ALIGNED
        | AIGPU_ROI_POSITION_SENSITIVE | AIGPU_ROI_ROTATED | AIGPU_ROI_CLOCKWISE
        | AIGPU_ROI_DEGREES | AIGPU_ROI_TABLE | AIGPU_ROI_SIGMOID;
    Status status = flags(allowed);
    if (status != Status::ok) {
      return status;
    }
    const auto& c = config;
    if (c.mode > AIGPU_ROI_POOL_AVERAGE || c.boundary > AIGPU_ROI_CLIP) {
      return Status::unsupported;
    }
    if ((rotated() && c.rank != 2) || (!rotated() && flag(AIGPU_ROI_DEGREES | AIGPU_ROI_CLOCKWISE))
        || (flag(AIGPU_ROI_SIGMOID) && !has(AIGPU_ROI_WEIGHT))) {
      return Status::invalid_argument;
    }
    if (quantized()) {
      if (c.sample_limit || c.boundary != AIGPU_ROI_CLIP || rotated() || has(AIGPU_ROI_OFFSET)
          || wants(AIGPU_ROI_BOXES) || flag(AIGPU_ROI_TABLE | AIGPU_ROI_ALIGNED)) {
        return Status::invalid_argument;
      }
    } else if (!c.sample_limit) {
      return Status::invalid_argument;
    }
    if (!kernels::finite(c.offset_scale)) {
      return Status::nonfinite;
    }
    if (has(AIGPU_ROI_OFFSET) ? c.offset_scale <= 0 : c.offset_scale != 0) {
      return Status::invalid_argument;
    }
    Geometry g;
    status = Geometry::describe(c, g);
    if (status != Status::ok) {
      return status;
    }
    size_t bound = 1;
    for (size_t d = 0; d < dimensions; ++d) {
      if (!kernels::finite(c.spatial_scale[d])) {
        return Status::nonfinite;
      }
      if (d >= c.rank) {
        if (c.spatial_scale[d] != 0 || c.samples[d]) {
          return Status::invalid_argument;
        }
        continue;
      }
      if (c.spatial_scale[d] <= 0 || (quantized() && c.samples[d])) {
        return Status::invalid_argument;
      }
      if (c.samples[d]) {
        if (c.samples[d] > c.sample_limit / bound) {
          return Status::invalid_shape;
        }
        bound *= c.samples[d];
      }
    }
    size_t n;
    if ((wants(AIGPU_ROI_BOXES) && !kernels::checked_mul(g.fields, 2 * (g.columns - 1), n))
        || (wants(AIGPU_ROI_X) && !kernels::checked_mul(g.sources, 2, n))
        || (quantized() && retain_winners() && g.input.total > (UINT64_C(1) << 53))) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

using Plan = batch::Layout<Model>;
using Data = batch::Frame<Model>;

static_assert(sizeof(Model) == 96);
static_assert(sizeof(Data) == 96 + 16 * Model::slots);

} // namespace aigpu::dnn::roi
