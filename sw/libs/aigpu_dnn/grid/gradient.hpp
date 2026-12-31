// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "footprint.hpp"

namespace aigpu::dnn::grid::detail {

/// The interpolation basis sums to one on every line, so the sum
/// of its derivatives is zero. Subtracting a reference value on
/// that line avoids injecting a slope from a large constant channel.
struct Slope {
  static bool required(const Model& m) {
    return m.slopes();
  }

  static size_t tasks(const Model& m) {
    return m.points();
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    const auto& m = data.model;
    const auto rank = m.config.shape.rank;
    Image image = Image::describe(data);
    auto slopes = data.temporary(grid::Coordinates);
    for (size_t point = range.begin; point < range.end; ++point) {
      bool enabled;
      Status status = data.enabled(Model::Enabled, point, enabled);
      if (status != Status::ok) {
        return status;
      }
      Total sums[dimensions]{};
      if (enabled && m.config.mode != AIGPU_GRID_NEAREST) {
        Footprint taps;
        status = taps.read(data, point);
        if (status != Status::ok) {
          return status;
        }
        size_t batch = point / image.target.spatial;
        size_t site = point % image.target.spatial;
        do {
          size_t source = taps.source();
          for (size_t axis = 0; axis < rank; ++axis) {
            size_t anchor = taps.source(axis);
            double factor = taps.weight(axis);
            if (source == anchor || !factor) {
              continue;
            }
            Total projection;
            for (size_t channel = 0; channel < image.target.channels; ++channel) {
              double dy = image.dy[image.target.offset(batch, channel, site)];
              // Both factors are FP32, so each product fits exactly.
              projection.add(dy * image.fetch(batch, channel, source));
              projection.add(-dy * image.fetch(batch, channel, anchor));
            }
            ffn::multiply(sums[axis], projection.high, factor);
            ffn::multiply(sums[axis], projection.low, factor);
          }
        } while (taps.next());
      }
      for (size_t d = 0; d < rank; ++d) {
        if (!sums[d].valid()) {
          return Status::overflow;
        }
        slopes[point * rank + d] = sums[d].value();
      }
    }
    return Status::ok;
  }
};

/// Keep pixel slopes separate from the coordinate Jacobian until the
/// last use. This permits normalized matrices and pixel displacements
/// in the same operation, including shared parameters across images.
struct Parameters {
  static bool required(const Model& m) {
    return m.slopes() || m.wants(AIGPU_GRID_FILL);
  }

  static size_t tasks(const Model& m) {
    return m.count(Model::derivative(AIGPU_GRID_MATRIX))
         + m.count(Model::derivative(AIGPU_GRID_FIELD))
         + m.count(Model::derivative(AIGPU_GRID_FILL));
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const Model& m = data.model;
    auto map = m.geometry();
    auto slopes = data.temporary(grid::Coordinates);
    size_t matrices = m.count(Model::derivative(AIGPU_GRID_MATRIX));
    size_t fields = m.count(Model::derivative(AIGPU_GRID_FIELD));
    auto slope = [&](size_t point, size_t axis, double& result) {
      result = slopes[point * map.rank + axis];
      return __builtin_isfinite(result) ? Status::ok : Status::overflow;
    };

    for (size_t task = range.begin; task < range.end; ++task) {
      size_t operand;
      size_t index;
      double value;
      Status status;
      if (task < matrices) {
        operand = AIGPU_GRID_MATRIX;
        index = task;
        status = map.matrix_gradient(index, slope, value);
        if (status == Status::ok) {
          size_t axis = (index / (map.rank + 1)) % map.rank;
          value *= Coordinates::scale(m.length(axis), map.aligned);
        }
      } else if (task - matrices < fields) {
        operand = AIGPU_GRID_FIELD;
        index = task - matrices;
        status = map.field_gradient(index, slope, value);
        if (status == Status::ok && !m.flag(AIGPU_GRID_PIXEL)) {
          value *= Coordinates::scale(m.length(index % map.rank), map.aligned);
        }
      } else {
        operand = AIGPU_GRID_FILL;
        index = task - matrices - fields;
        status = missing(data, index, value);
      }
      if (status == Status::ok) {
        status = data.write(Model::derivative(operand), index, value, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  static Status missing(const Data& data, size_t channel, double& result) {
    const auto& shape = data.model.config.shape;
    if (channel >= shape.channels || !data.model.wants(AIGPU_GRID_FILL)) {
      return Status::invalid_argument;
    }
    auto partial = data.temporary(Missing);
    Total sum;
    for (size_t b = 0; b < shape.batches; ++b) {
      size_t i = 2 * (b * shape.channels + channel);
      sum.merge({partial[i], partial[i + 1]});
    }
    result = sum.value();
    return sum.valid() ? Status::ok : Status::overflow;
  }
};

} // namespace aigpu::dnn::grid::detail

namespace aigpu::dnn::grid {

using Slope = batch::Pass<Model, detail::Slope>;
using Parameters = batch::Pass<Model, detail::Parameters>;

} // namespace aigpu::dnn::grid
