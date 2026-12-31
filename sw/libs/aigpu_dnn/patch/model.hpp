// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../spatial/problem.hpp"
#include "../spatial/patches.hpp"

namespace aigpu::dnn::patch {

using Config = aigpu_patch_shape;
using Sizes = aigpu_patch_sizes;
using Arrays = aigpu_patch_arrays;
using kernels::Interval;
using spatial::Grid;

enum Scratch : size_t {
  Divisor = 3,
  Tail,
  Numerator,
  Correction,
  ScratchCount
};

struct Model : spatial::Problem<Config, AIGPU_PATCH_COUNT, 1, ScratchCount> {
  bool fold() const {
    return flag(AIGPU_PATCH_FOLD);
  }

  bool separate() const {
    return flag(AIGPU_PATCH_PER_CHANNEL);
  }

  bool sum_to_image() const {
    return fold() || wants(AIGPU_PATCH_X);
  }

  bool extract() const {
    return !fold() || wants(AIGPU_PATCH_X);
  }

  bool indexed() const {
    return flag(AIGPU_PATCH_INDEX)
        || (sum_to_image() && config.window.boundary != AIGPU_SPATIAL_ZERO);
  }

  bool energy_gradient() const {
    return wants(AIGPU_PATCH_WEIGHT) && config.normalization == AIGPU_PATCH_ENERGY;
  }

  Grid geometry() const {
    Grid grid;
    Grid::describe(config.window, false, indexed(), sum_to_image(), grid);
    return grid;
  }

  size_t planes() const {
    return size_t(config.batches) * config.channels;
  }

  size_t image_values() const {
    return planes() * geometry().left;
  }

  size_t column_values() const {
    auto grid = geometry();
    return planes() * grid.right * grid.taps;
  }

  size_t operand_count(size_t operand) const {
    switch (operand) {
    case AIGPU_PATCH_X:
      return fold() ? column_values() : image_values();
    case AIGPU_PATCH_WEIGHT:
      return geometry().taps * (separate() ? config.channels : 1);
    default:
      return 0;
    }
  }

  size_t count(size_t slot) const {
    switch (slot) {
    case Map:
    case Starts:
    case Edges:
      return indexed() ? table_count(geometry(), slot) : 0;
    case Divisor:
      return config.gradients && config.normalization != AIGPU_PATCH_SUM ? image_values() : 0;
    case Tail:
    case Numerator:
    case Correction:
      return energy_gradient() ? image_values() : 0;
    case Result:
      return fold() ? image_values() : column_values();
    case Upstream:
      return config.gradients ? count(Result) : 0;
    case Enabled:
      return flag(AIGPU_PATCH_ENABLED) ? size_t(config.batches) * geometry().right : 0;
    default:
      return extent(*this, slot);
    }
  }

  void extents(const batch::Layout<Model>& layout, Sizes& sizes) const {
    window_sizes(layout, geometry(), sizes);
  }

  Status check() const {
    constexpr uint32_t allowed = AIGPU_PATCH_FOLD | AIGPU_PATCH_CHANNEL_LAST | AIGPU_PATCH_TAP_LAST
                               | AIGPU_PATCH_ENABLED | AIGPU_PATCH_PER_CHANNEL | AIGPU_PATCH_INDEX;
    Status status = flags(allowed);
    if (status != Status::ok) {
      return status;
    }
    const auto& c = config;
    if (!c.batches || !c.channels) {
      return Status::invalid_shape;
    }
    if (!kernels::finite(c.epsilon)) {
      return Status::nonfinite;
    }
    if (c.normalization > AIGPU_PATCH_ENERGY) {
      return Status::unsupported;
    }
    if ((c.normalization != AIGPU_PATCH_SUM && !fold()) || c.epsilon < 0
        || (c.epsilon != 0 && c.normalization != AIGPU_PATCH_ENERGY)
        || (separate() && !has(AIGPU_PATCH_WEIGHT))) {
      return Status::invalid_argument;
    }
    Grid grid;
    status = Grid::describe(c.window, false, indexed(), sum_to_image(), grid);
    if (status != Status::ok) {
      return status;
    }
    size_t n;
    if (!kernels::checked_mul(c.batches, c.channels, n)
        || !kernels::checked_mul(n, grid.left, n)
        || !kernels::checked_mul(planes(), grid.right, n)
        || !kernels::checked_mul(n, grid.taps, n)) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

using Plan = batch::Layout<Model>;
using Data = batch::Frame<Model>;
using Index = batch::Pass<Model, spatial::Index<Model>>;

static_assert(sizeof(Model) == 128);
static_assert(sizeof(Data) == sizeof(Model) + Model::slots * 16);

namespace detail {

struct Locations {
  spatial::Tensor image;
  spatial::Patches columns;
  Span<const float> weights;
  bool separate;

  static Locations of(const Data& data, const Grid& grid) {
    const auto& m = data.model;
    size_t channels = m.config.channels;
    return {{channels, grid.left, m.flag(AIGPU_PATCH_CHANNEL_LAST)},
            {channels, grid.right, grid.taps, !m.flag(AIGPU_PATCH_TAP_LAST)},
            data.source(Model::source(AIGPU_PATCH_WEIGHT)), m.separate()};
  }

  double weight(size_t channel, size_t tap) const {
    size_t position = separate ? channel * columns.taps + tap : tap;
    return weights.data ? weights[position] : 1;
  }

  Status enabled(const Data& data, size_t batch, size_t site, bool& value) const {
    return data.enabled(Model::Enabled, batch * columns.sites + site, value);
  }
};

} // namespace detail
} // namespace aigpu::dnn::patch
