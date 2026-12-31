// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "mapping.hpp"

namespace aigpu::dnn::grid::affine {

using Config = aigpu_affine_grid_shape;
using Sizes = aigpu_affine_grid_sizes;
using Arrays = aigpu_affine_grid_arrays;
using detail::Coordinates;
using detail::Mapping;

/// This path produces the grid itself. There is no source image,
/// channel layout, interpolation scratch or quantized coordinate.
struct Model : batch::Contract<Config, AIGPU_AFFINE_GRID_COUNT, 1, 1, 1, 1, 1> {
  static constexpr size_t Result = outputs;
  static constexpr size_t Upstream = inputs + operands;
  static constexpr size_t Enabled = controls;

  Status describe(Mapping& map) const {
    return Mapping::describe(config.rank, config.output, config.batches, config.controls, true,
                             has(AIGPU_AFFINE_GRID_FIELD), map);
  }

  Mapping geometry() const {
    Mapping map;
    describe(map);
    return map;
  }

  Status check() const {
    constexpr uint32_t allowed = AIGPU_GRID_ALIGN_CORNERS | AIGPU_GRID_ENABLED
                               | AIGPU_GRID_SHARED_MATRIX | AIGPU_GRID_SHARED_FIELD;
    Status status = flags(allowed);
    Mapping map;
    return status == Status::ok ? describe(map) : status;
  }

  size_t operand_count(size_t index) const {
    switch (index) {
    case AIGPU_AFFINE_GRID_MATRIX:
      return geometry().matrix;
    case AIGPU_AFFINE_GRID_FIELD:
      return geometry().field;
    default:
      return 0;
    }
  }

  size_t count(size_t slot) const {
    switch (slot) {
    case Result:
      return geometry().points * config.rank;
    case Upstream:
      return config.gradients ? count(Result) : 0;
    case Enabled:
      return flag(AIGPU_GRID_ENABLED) ? geometry().points : 0;
    default:
      return extent(*this, slot);
    }
  }

  void extents(const batch::Layout<Model>&, Sizes&) const {}
};

using Data = batch::Frame<Model>;
static_assert(sizeof(Model) == 32);
static_assert(sizeof(Data) == sizeof(Model) + 16 * Model::slots);

struct Generate {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.geometry().points;
  }

  static size_t elements(const Model& m) {
    return m.count(Model::Result);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    auto map = data.model.geometry();
    Coordinates transform{map, data.source(Model::source(AIGPU_AFFINE_GRID_MATRIX)),
                          data.source(Model::source(AIGPU_AFFINE_GRID_FIELD))};
    for (size_t row = range.begin; row < range.end; ++row) {
      bool enabled;
      Status status = data.enabled(Model::Enabled, row, enabled);
      if (status != Status::ok) {
        return status;
      }
      auto base = map.base(row);
      for (size_t d = 0; d < map.rank; ++d) {
        double coordinate = enabled ? transform.generate(base, row, d) : 0;
        status = data.write(Model::Result, row * map.rank + d, coordinate, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }
};

struct Gradient {
  static bool required(const Model& m) {
    return m.config.gradients != 0;
  }

  static size_t tasks(const Model& m) {
    return m.count(Model::derivative(AIGPU_AFFINE_GRID_MATRIX))
         + m.count(Model::derivative(AIGPU_AFFINE_GRID_FIELD));
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    auto map = data.model.geometry();
    size_t matrices = data.model.count(Model::derivative(AIGPU_AFFINE_GRID_MATRIX));
    auto dy = data.source(Model::Upstream);
    auto slope = [&](size_t site, size_t d, double& result) {
      bool enabled;
      Status status = data.enabled(Model::Enabled, site, enabled);
      if (status == Status::ok) {
        result = enabled ? double(dy[site * map.rank + d]) : 0;
      }
      return status;
    };
    for (size_t i = range.begin; i < range.end; ++i) {
      double value;
      bool matrix = i < matrices;
      size_t index = matrix ? i : i - matrices;
      size_t operand = matrix ? AIGPU_AFFINE_GRID_MATRIX : AIGPU_AFFINE_GRID_FIELD;
      Status status = matrix ? map.matrix_gradient(index, slope, value)
                             : map.field_gradient(index, slope, value);
      if (status == Status::ok) {
        status = data.write(Model::derivative(operand), index, value, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

using GeneratePass = batch::Pass<Model, Generate>;
using GradientPass = batch::Pass<Model, Gradient>;

} // namespace aigpu::dnn::grid::affine
