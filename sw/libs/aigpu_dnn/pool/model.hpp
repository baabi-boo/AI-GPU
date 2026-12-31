// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "geometry.hpp"
#include "../batch/contract.hpp"

namespace aigpu::dnn::pool {

enum Scratch : size_t {
  Direct,
  Prefix,
  Reverse,
  Slope,
  Origin,
  Center,
  Thermal,
  ScratchCount
};

struct Model : batch::Contract<Config, AIGPU_POOL_COUNT, 1, ScratchCount, 2, 1, 1> {
  static constexpr size_t Map = Direct;
  static constexpr size_t Starts = Prefix;
  static constexpr size_t Edges = Reverse;
  static constexpr size_t Result = outputs;
  static constexpr size_t Indices = Result + 1;
  static constexpr size_t Upstream = inputs + operands;
  static constexpr size_t Enabled = controls;

  bool adaptive() const {
    return flag(AIGPU_POOL_ADAPTIVE);
  }

  bool reverse() const {
    return wants(AIGPU_POOL_X);
  }

  bool indexed() const {
    return flag(AIGPU_POOL_INDEX) || (reverse() && config.window.boundary != AIGPU_SPATIAL_ZERO);
  }

  bool extrema() const {
    return config.mode == AIGPU_POOL_MAX || config.mode == AIGPU_POOL_MIN;
  }

  bool thermal() const {
    return config.mode == AIGPU_POOL_SOFTMAX || config.mode == AIGPU_POOL_LOGMEANEXP;
  }

  bool mean() const {
    return config.mode == AIGPU_POOL_MEAN || config.mode == AIGPU_POOL_RMS;
  }

  bool switches() const {
    return flag(AIGPU_POOL_RETURN_INDICES);
  }

  Grid geometry() const {
    Grid grid;
    Window window;
    if (!adaptive() && detail::fixed_window(config, window) == Status::ok) {
      Grid::describe(window, false, indexed(), reverse(), grid);
    }
    return grid;
  }

  Dimensions dimensions() const {
    Dimensions value;
    Dimensions::describe(config, indexed(), reverse(), value);
    return value;
  }

  size_t features() const {
    return size_t(config.batches) * config.channels;
  }

  size_t results() const {
    return features() * dimensions().target;
  }

  size_t operand_count(size_t index) const {
    switch (index) {
    case AIGPU_POOL_X:
      return features() * dimensions().image;
    case AIGPU_POOL_TEMPERATURE:
      return config.channels;
    default:
      return 0;
    }
  }

  size_t count(size_t slot) const {
    switch (slot) {
    case Map:
      return indexed() ? geometry().edges : 0;
    case Starts:
      return indexed() && reverse() ? geometry().rows : 0;
    case Edges:
      return indexed() && reverse() ? geometry().edges : 0;
    case Slope:
      return reverse() ? results() : 0;
    case Origin:
      return reverse() && (extrema() || thermal() || config.mode == AIGPU_POOL_LP) ? results() : 0;
    case Center:
      return reverse() && config.mode == AIGPU_POOL_SOFTMAX ? results() : 0;
    case Thermal:
      return wants(AIGPU_POOL_TEMPERATURE) ? results() : 0;
    case Result:
      return results();
    case Indices:
      return switches() ? 2 * results() : 0;
    case Upstream:
      return config.gradients ? results() : 0;
    case Enabled:
      return flag(AIGPU_POOL_ENABLED) ? size_t(config.batches) * dimensions().target : 0;
    default:
      return extent(*this, slot);
    }
  }

  Status check() const {
    constexpr uint32_t allowed = AIGPU_POOL_CHANNEL_LAST | AIGPU_POOL_ENABLED
        | AIGPU_POOL_ADAPTIVE | AIGPU_POOL_CEIL | AIGPU_POOL_INCLUDE_PAD
        | AIGPU_POOL_INDEX | AIGPU_POOL_RETURN_INDICES;
    Status status = flags(allowed);
    if (status != Status::ok) {
      return status;
    }
    const auto& c = config;
    if (!c.batches || !c.channels) {
      return Status::invalid_shape;
    }
    if (c.mode > AIGPU_POOL_SOFTMAX) {
      return Status::unsupported;
    }
    if (!kernels::finite(c.temperature) || !kernels::finite(c.power)) {
      return Status::nonfinite;
    }
    bool learnable = has(AIGPU_POOL_TEMPERATURE);
    if ((learnable && !thermal()) || (switches() && !extrema())
        || (!mean() && (c.divisor || flag(AIGPU_POOL_INCLUDE_PAD)))
        || (flag(AIGPU_POOL_INCLUDE_PAD) && c.window.boundary != AIGPU_SPATIAL_ZERO)) {
      return Status::invalid_argument;
    }
    if (thermal() && !learnable ? !(c.temperature > 0) : c.temperature != 0) {
      return Status::invalid_argument;
    }
    if (c.mode == AIGPU_POOL_LP ? c.power < 1 || c.power > 128 : c.power != 0) {
      return Status::invalid_argument;
    }
    Dimensions shape;
    status = Dimensions::describe(c, indexed(), reverse(), shape);
    if (status != Status::ok) {
      return status;
    }
    // A returned source index uses two 16-bit digits. The largest
    // code denotes an absent site. Winner taps are exact FP64 values.
    size_t n;
    if (shape.taps > (UINT64_C(1) << 53) || (switches() && shape.image > UINT32_MAX)
        || !kernels::checked_mul(c.batches, c.channels, n)
        || !kernels::checked_mul(n, shape.image, n)
        || !kernels::checked_mul(features(), shape.target, n)
        || (switches() && !kernels::checked_mul(n, 2, n))) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

using Plan = batch::Layout<Model>;
using Data = batch::Frame<Model>;
using Index = batch::Pass<Model, spatial::Index<Model>>;

static_assert(sizeof(Model) == 144);
static_assert(sizeof(Data) == sizeof(Model) + Model::slots * 16);

namespace detail {

/// A worker traverses one channel of an image and one output at a
/// time. All coordinates passed to this helper belong to a checked
/// frame with disjoint workspace and staged result planes.
struct Domain {
  Neighborhood neighborhood;
  spatial::Tensor input{};
  spatial::Tensor output{};

  Status open(const Data& data) {
    const Model& m = data.model;
    Status status = Neighborhood::open(m.config, m.geometry(), spatial::Tables::at(data),
                                       neighborhood);
    if (status == Status::ok) {
      bool last = m.flag(AIGPU_POOL_CHANNEL_LAST);
      input = {m.config.channels, neighborhood.shape().image, last};
      output = {m.config.channels, neighborhood.shape().target, last};
    }
    return status;
  }

  static double temperature(const Data& data, size_t channel) {
    auto values = data.source(Model::source(AIGPU_POOL_TEMPERATURE));
    return values.data ? values[channel] : data.model.config.temperature;
  }
};

} // namespace detail
} // namespace aigpu::dnn::pool
