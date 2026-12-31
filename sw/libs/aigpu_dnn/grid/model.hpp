// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "stencil.hpp"

namespace aigpu::dnn::grid {

using Config = aigpu_grid_shape;
using Sizes = aigpu_grid_sizes;
using Arrays = aigpu_grid_arrays;

enum Scratch : size_t {
  Taps,
  Samples,
  Residuals,
  Missing,
  Coordinates,
  ScratchCount
};

struct Model : spatial::ImageProblem<Config, AIGPU_GRID_COUNT, ScratchCount> {
  bool scatter() const {
    return wants(AIGPU_GRID_X) || wants(AIGPU_GRID_FILL);
  }

  bool slopes() const {
    return wants(AIGPU_GRID_MATRIX) || wants(AIGPU_GRID_FIELD);
  }

  bool last() const {
    return flag(AIGPU_GRID_CHANNEL_LAST);
  }

  Status describe(detail::Mapping& map) const {
    return detail::Mapping::describe(config.shape.rank, config.shape.output, config.shape.batches,
                                     config.controls, has(AIGPU_GRID_MATRIX),
                                     has(AIGPU_GRID_FIELD), map);
  }

  detail::Mapping geometry() const {
    detail::Mapping map;
    describe(map);
    return map;
  }

  uint32_t length(size_t axis) const {
    return config.shape.input[config.shape.rank - 1 - axis];
  }

  size_t operand_count(size_t operand) const {
    switch (operand) {
    case AIGPU_GRID_X:
      return input_size();
    case AIGPU_GRID_FIELD:
      return geometry().field;
    case AIGPU_GRID_MATRIX:
      return geometry().matrix;
    case AIGPU_GRID_FILL:
      return config.shape.channels;
    default:
      return 0;
    }
  }

  size_t points() const {
    return size_t(config.shape.batches) * pixels(config.shape.output);
  }

  size_t count(size_t slot) const {
    switch (slot) {
    case Taps:
      return detail::Stencil::width(config.mode) * points() * config.shape.rank;
    case Samples:
    case Residuals:
      return wants(AIGPU_GRID_X) ? input_size() : 0;
    case Missing:
      return wants(AIGPU_GRID_FILL) ? 2 * planes() : 0;
    case Coordinates:
      return slopes() ? points() * config.shape.rank : 0;
    case Result:
      return output_size();
    case Upstream:
      return upstream_size();
    case Enabled:
      return flag(AIGPU_GRID_ENABLED) ? points() : 0;
    default:
      return extent(*this, slot);
    }
  }

  void extents(const batch::Layout<Model>& layout, Sizes& sizes) const {
    sizes.stencil_bytes = layout.section(Taps).bytes;
    sizes.scatter_bytes = layout.section(Samples).bytes + layout.section(Residuals).bytes
                        + layout.section(Missing).bytes;
    sizes.coordinate_bytes = layout.section(Coordinates).bytes;
  }

  Status check() const {
    constexpr uint32_t allowed = AIGPU_GRID_CHANNEL_LAST | AIGPU_GRID_ENABLED
                               | AIGPU_GRID_ALIGN_CORNERS | AIGPU_GRID_OFFSET | AIGPU_GRID_PIXEL
                               | AIGPU_GRID_SHARED_MATRIX | AIGPU_GRID_SHARED_FIELD;
    Status status = flags(allowed);
    if (status != Status::ok) {
      return status;
    }
    if (!detail::Stencil::support(config.mode) || config.boundary > AIGPU_SPATIAL_CIRCULAR) {
      return Status::unsupported;
    }
    if ((!has(AIGPU_GRID_FIELD) && flag(AIGPU_GRID_OFFSET | AIGPU_GRID_PIXEL))
        || (has(AIGPU_GRID_MATRIX) && has(AIGPU_GRID_FIELD) && !flag(AIGPU_GRID_OFFSET))
        || (has(AIGPU_GRID_FILL) && config.boundary != AIGPU_SPATIAL_ZERO)) {
      return Status::invalid_argument;
    }
    detail::Mapping map;
    spatial::Images images;
    status = describe(map);
    if (status == Status::ok) {
      status = spatial::Images::describe(config.shape, last(), images);
    }
    if (status != Status::ok) {
      return status;
    }
    size_t n;
    if (!kernels::checked_mul(map.points * map.rank, detail::Stencil::width(config.mode), n)
        || (wants(AIGPU_GRID_FILL) && !kernels::checked_mul(images.planes, 2, n))) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

using Data = batch::Frame<Model>;
using Plan = batch::Layout<Model>;
static_assert(sizeof(Model) == 56);
static_assert(sizeof(Data) == sizeof(Model) + 16 * Model::slots);

namespace detail {

struct Precompute {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.points();
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    const auto& m = data.model;
    auto map = m.geometry();
    Coordinates transform{map, data.source(Model::source(AIGPU_GRID_MATRIX)),
                          data.source(Model::source(AIGPU_GRID_FIELD))};
    auto table = data.temporary(Taps);
    for (size_t item = range.begin; item < range.end; ++item) {
      bool enabled;
      Status status = data.enabled(Model::Enabled, item, enabled);
      if (status != Status::ok) {
        return status;
      }
      if (!enabled) {
        continue;
      }
      Point base = map.base(item);
      for (size_t axis = 0; axis < map.rank; ++axis) {
        Axis dimension(m.length(axis), m.config.boundary, map.aligned);
        double pixel = transform.pixel(base, item, axis, dimension.length(), m.config.controls);
        Stencil stencil;
        status = Stencil::make(dimension, m.config.mode, pixel, stencil);
        if (status == Status::ok) {
          status = stencil.save(table, item * map.rank + axis, m.config.mode);
        }
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Prepare = batch::Pass<Model, detail::Precompute>;

} // namespace aigpu::dnn::grid
