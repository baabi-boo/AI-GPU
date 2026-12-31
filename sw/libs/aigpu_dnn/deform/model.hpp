// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../batch/contract.hpp"
#include "../spatial/linear.hpp"

namespace aigpu::dnn::deform {

using Config = aigpu_deform_shape;
using Arrays = aigpu_deform_arrays;
using Sizes = aigpu_deform_sizes;
using kernels::Interval;
using spatial::Grid;

enum Scratch : size_t {
  Stencils,
  Lowered,
  Scatter,
  Normalizers,
  ModulationSlope,
  ScratchCount
};

struct Model : batch::Contract<Config, AIGPU_DEFORM_COUNT, 7, ScratchCount, 1, 1, 1> {
  static constexpr size_t Result = outputs;
  static constexpr size_t Upstream = inputs + operands;
  static constexpr size_t Enabled = controls;

  bool shared() const {
    return flag(AIGPU_DEFORM_SHARED);
  }

  bool indexed() const {
    return flag(AIGPU_DEFORM_INDEX);
  }

  bool lowered() const {
    return flag(AIGPU_DEFORM_LOWER);
  }

  bool normalized() const {
    return config.modulation == AIGPU_DEFORM_SOFTMAX;
  }

  bool parameters() const {
    return wants(AIGPU_DEFORM_OFFSET) || wants(AIGPU_DEFORM_MODULATION);
  }

  bool transpose() const {
    return parameters() || wants(AIGPU_DEFORM_X);
  }

  size_t fields() const {
    return shared() ? 1 : config.batches;
  }

  size_t per_group() const {
    return config.input / config.groups;
  }

  Grid geometry() const {
    Grid grid;
    Grid::describe(config.window, false, false, false, grid);
    return grid;
  }

  size_t rows() const {
    return fields() * config.offset_groups * geometry().right;
  }

  size_t samples() const {
    return rows() * geometry().taps;
  }

  size_t operand_count(size_t index) const {
    switch (index) {
    case AIGPU_DEFORM_X:
      return size_t(config.batches) * config.input * geometry().left;
    case AIGPU_DEFORM_FILTER:
      return size_t(config.output) * per_group() * geometry().taps;
    case AIGPU_DEFORM_OFFSET:
      return samples() * config.window.rank;
    case AIGPU_DEFORM_MODULATION:
      return samples();
    case AIGPU_DEFORM_BIAS:
      return config.output;
    default:
      return 0;
    }
  }

  size_t count(size_t slot) const {
    switch (slot) {
    case Stencils:
      return indexed() ? operand_count(AIGPU_DEFORM_OFFSET) * spatial::LinearPair::cells : 0;
    case Lowered:
      if (lowered()) {
        Grid grid = geometry();
        return size_t(config.batches) * config.input * grid.taps * grid.right;
      }
      return 0;
    case Scatter:
      return wants(AIGPU_DEFORM_X) ? 2 * operand_count(AIGPU_DEFORM_X) : 0;
    case Normalizers:
      return normalized() ? 2 * rows() : 0;
    case ModulationSlope:
      return normalized() && wants(AIGPU_DEFORM_MODULATION) ? samples() : 0;
    case Result:
      return size_t(config.batches) * config.output * geometry().right;
    case Upstream:
      return config.gradients ? count(Result) : 0;
    case Enabled:
      return flag(AIGPU_DEFORM_ENABLED) ? size_t(config.batches) * geometry().right : 0;
    default:
      return extent(*this, slot);
    }
  }

  void extents(const batch::Layout<Model>& layout, Sizes& sizes) const {
    geometry().extents(sizes.output);
    sizes.rank = config.window.rank;
    sizes.stencil_bytes = layout.section(Stencils).bytes;
    sizes.lowered_bytes = layout.section(Lowered).bytes;
    sizes.scatter_bytes = layout.section(Scatter).bytes;
    sizes.modulation_bytes = layout.section(Normalizers).bytes + layout.section(ModulationSlope).bytes;
  }

  Status check() const {
    constexpr uint32_t allowed = AIGPU_DEFORM_ENABLED | AIGPU_DEFORM_CHANNEL_LAST
        | AIGPU_DEFORM_INDEX | AIGPU_DEFORM_LOWER | AIGPU_DEFORM_SHARED;
    Status status = flags(allowed);
    if (status != Status::ok) {
      return status;
    }
    const auto& c = config;
    if (!c.batches || !c.input || !c.output || !c.groups || !c.offset_groups
        || c.input % c.groups || c.input % c.offset_groups || c.output % c.groups) {
      return Status::invalid_shape;
    }
    if (c.modulation > AIGPU_DEFORM_SOFTMAX) {
      return Status::unsupported;
    }
    if (!kernels::finite(c.offset_scale)) {
      return Status::nonfinite;
    }
    if (c.offset_scale <= 0 || (c.modulation != AIGPU_DEFORM_RAW && !has(AIGPU_DEFORM_MODULATION))) {
      return Status::invalid_argument;
    }
    Grid grid;
    status = Grid::describe(c.window, false, false, false, grid);
    if (status != Status::ok) {
      return status;
    }
    size_t channels, sites, n;
    if (!kernels::checked_mul(c.batches, c.input, channels)
        || !kernels::checked_mul(channels, grid.left, n)
        || (wants(AIGPU_DEFORM_X) && !kernels::checked_mul(n, 2, n))
        || (lowered() && (!kernels::checked_mul(channels, grid.taps, n)
                          || !kernels::checked_mul(n, grid.right, n)))
        || !kernels::checked_mul(c.batches, c.output, n)
        || !kernels::checked_mul(n, grid.right, n)
        || !kernels::checked_mul(c.output, per_group(), n)
        || !kernels::checked_mul(n, grid.taps, n)
        || !kernels::checked_mul(fields(), c.offset_groups, sites)
        || !kernels::checked_mul(sites, grid.right, sites)
        || (normalized() && !kernels::checked_mul(sites, 2, n))
        || !kernels::checked_mul(sites, grid.taps, n)
        || !kernels::checked_mul(n, grid.rank, n)
        || (indexed() && !kernels::checked_mul(n, spatial::LinearPair::cells, n))) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

using Plan = batch::Layout<Model>;
using Data = batch::Frame<Model>;
static_assert(sizeof(Model) == 136);
static_assert(sizeof(Data) == 136 + 16 * Model::slots);

} // namespace aigpu::dnn::deform
