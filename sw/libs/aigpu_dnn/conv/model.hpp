// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../spatial/problem.hpp"

namespace aigpu::dnn::conv {

using Config = aigpu_conv_shape;
using Sizes = aigpu_conv_sizes;
using Arrays = aigpu_conv_arrays;
using kernels::Interval;
using spatial::Grid;

enum Scratch : size_t {
  Lowered = 3,
  Delta,
  Activated,
  ScratchCount
};

struct Model : spatial::Problem<Config, AIGPU_CONV_COUNT, 3, ScratchCount> {
  bool transposed() const {
    return flag(AIGPU_CONV_TRANSPOSE);
  }

  bool lowered() const {
    return flag(AIGPU_CONV_LOWER);
  }

  bool reverse() const {
    return transposed() || wants(AIGPU_CONV_X);
  }

  bool indexed() const {
    return flag(AIGPU_CONV_INDEX)
        || (reverse() && config.window.boundary != AIGPU_SPATIAL_ZERO);
  }

  bool needs_delta() const {
    return wants(AIGPU_CONV_X) || wants(AIGPU_CONV_FILTER) || wants(AIGPU_CONV_BIAS);
  }

  bool parameters() const {
    return wants(AIGPU_CONV_FILTER) || wants(AIGPU_CONV_BIAS) || wants(AIGPU_CONV_GAIN);
  }

  size_t fanin() const {
    return config.input / config.groups;
  }

  size_t fanout() const {
    return config.output / config.groups;
  }

  Grid geometry() const {
    Grid grid;
    Grid::describe(config.window, transposed(), indexed(), reverse(), grid);
    return grid;
  }

  size_t outputs_for(const Grid& grid) const {
    return size_t(config.batches) * config.output * grid.outputs();
  }

  size_t operand_count(size_t index) const {
    switch (index) {
    case AIGPU_CONV_X:
      return size_t(config.batches) * config.input * geometry().inputs();
    case AIGPU_CONV_FILTER:
      return size_t(config.output) * fanin() * geometry().taps;
    case AIGPU_CONV_BIAS:
    case AIGPU_CONV_GAIN:
      return config.output;
    case AIGPU_CONV_RESIDUAL:
      return outputs_for(geometry());
    default:
      return 0;
    }
  }

  size_t count(size_t plane) const {
    switch (plane) {
    case Map:
    case Starts:
    case Edges:
      return indexed() ? table_count(geometry(), plane) : 0;
    case Lowered: {
      if (!lowered()) {
        return 0;
      }
      Grid grid = geometry();
      return size_t(config.batches) * config.input * grid.right * grid.taps;
    }
    case Delta:
      return needs_delta() ? outputs_for(geometry()) : 0;
    case Activated:
      return wants(AIGPU_CONV_GAIN) ? outputs_for(geometry()) : 0;
    case Result:
      return outputs_for(geometry());
    case Upstream:
      return config.gradients ? outputs_for(geometry()) : 0;
    case Enabled:
      return flag(AIGPU_CONV_ENABLED) ? size_t(config.batches) * geometry().outputs() : 0;
    default:
      return extent(*this, plane);
    }
  }

  void extents(const batch::Layout<Model>& layout, Sizes& sizes) const {
    window_sizes(layout, geometry(), sizes);
    sizes.lowered_bytes = layout.section(Lowered).bytes;
  }

  Status check() const {
    constexpr uint32_t allowed = AIGPU_CONV_TRANSPOSE | AIGPU_CONV_CHANNEL_LAST
        | AIGPU_CONV_ENABLED | AIGPU_CONV_INDEX | AIGPU_CONV_LOWER;
    Status status = flags(allowed);
    if (status != Status::ok) {
      return status;
    }
    const auto& c = config;
    if (c.activation > AIGPU_CONV_SQUARED_RELU || (lowered() && transposed())) {
      return Status::unsupported;
    }
    if (!c.batches || !c.groups || !c.input || !c.output || c.input % c.groups
        || c.output % c.groups) {
      return Status::invalid_shape;
    }
    if (!kernels::finite(c.alpha) || !kernels::finite(c.beta)) {
      return Status::nonfinite;
    }
    if (c.alpha == 0 || (c.beta != 0) != has(AIGPU_CONV_RESIDUAL)) {
      return Status::invalid_argument;
    }
    Grid grid;
    status = Grid::describe(c.window, transposed(), indexed(), reverse(), grid);
    if (status != Status::ok) {
      return status;
    }
    size_t channels;
    size_t n;
    if (!kernels::checked_mul(c.batches, c.input, channels)
        || !kernels::checked_mul(channels, grid.inputs(), n)
        || (lowered() && (!kernels::checked_mul(channels, grid.right, n)
                          || !kernels::checked_mul(n, grid.taps, n)))
        || !kernels::checked_mul(c.batches, c.output, n)
        || !kernels::checked_mul(n, grid.outputs(), n)
        || !kernels::checked_mul(c.output, fanin(), n)
        || !kernels::checked_mul(n, grid.taps, n)) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

using Plan = batch::Layout<Model>;
using Data = batch::Frame<Model>;
using Index = batch::Pass<Model, spatial::Index<Model>>;

static_assert(sizeof(Model) == 136);
static_assert(sizeof(Data) == 136 + 16 * Model::slots);

} // namespace aigpu::dnn::conv
