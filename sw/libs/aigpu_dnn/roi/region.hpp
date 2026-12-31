// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::roi::detail {

/// The device can lower a bounded truncation in divergent code.
/// Apply the half-unit rule to the residual, avoiding an addition
/// that rounds a value just below a half up to a tie.
inline double nearest(double x) {
  if (!(x >= -0x1p35 && x <= 0x1p35)) {
    return x;
  }
  int64_t whole = static_cast<int64_t>(x);
  double residual = x - double(whole);
  return double(whole + (residual >= .5) - (residual <= -.5));
}

/// Store axes in spatial order. Box and field operands enumerate
/// Cartesian components in the opposite direction.
struct Axis {
  double origin = 0;
  double width = 0;
  size_t samples = 0;
  bool variable = true;

  Status align(const Model& m, size_t d, double first, double second, size_t& count) {
    const auto& c = m.config;
    double scale = c.spatial_scale[d];
    origin = first * scale;
    width = (m.rotated() ? second : second - first) * scale;
    if (!(width > 0)) {
      return Status::invalid_argument;
    }
    variable = true;
    if (!m.flag(AIGPU_ROI_ALIGNED) && width < 1) {
      width = 1;
      variable = false;
    }
    double n = c.samples[d] ? c.samples[d] : width / c.pooled[d];
    if (!count || !(n > 0 && n <= c.sample_limit / count)) {
      return Status::invalid_shape;
    }
    size_t whole = static_cast<size_t>(n);
    samples = whole + (double(whole) < n);
    count *= samples;
    return Status::ok;
  }

  Status pool(const Config& c, size_t d, double first, double second) {
    if (first >= second) {
      return Status::invalid_argument;
    }
    double scale = c.spatial_scale[d];
    origin = nearest(first * scale);
    double last = nearest(second * scale);
    width = last - origin + 1;
    if (!(__builtin_fabs(origin) <= UINT32_MAX && __builtin_fabs(last) <= UINT32_MAX
          && width >= 1 && width <= UINT32_MAX)) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

struct Rotation {
  double cosine = 1;
  double sine = 0;
  double factor = 0;

  void set(const Model& m, double angle) {
    constexpr double radians = 0.017453292519943295769;
    factor = m.flag(AIGPU_ROI_DEGREES) ? radians : 1;
    if (m.flag(AIGPU_ROI_CLOCKWISE)) {
      factor = -factor;
    }
    // Reducing in degrees preserves exact quarter turns even for
    // angles beyond the integer precision of a radian conversion.
    if (m.flag(AIGPU_ROI_DEGREES)) {
      angle = fmod(angle, 360.);
      if (!fmod(angle, 90.)) {
        int q = static_cast<int>(angle / 90);
        if (factor < 0) {
          q = -q;
        }
        q = (q + 4) % 4;
        sine = (q == 1) - (q == 3);
        cosine = (q == 0) - (q == 2);
        return;
      }
    }
    sine = sin(angle * factor);
    cosine = cos(angle * factor);
  }

  /// Image y increases downward. A positive angle rotates the
  /// positive x direction toward the negative y direction.
  void apply(const Total& y, const Total& x, Total& row, Total& col) const {
    ffn::multiply(row, cosine, y.high);
    ffn::multiply(row, cosine, y.low);
    ffn::multiply(row, -sine, x.high);
    ffn::multiply(row, -sine, x.low);
    ffn::multiply(col, sine, y.high);
    ffn::multiply(col, sine, y.low);
    ffn::multiply(col, cosine, x.high);
    ffn::multiply(col, cosine, x.low);
  }
};

struct Region {
  size_t batch = 0;
  size_t count = 1;
  bool active = false;
  Axis axes[dimensions]{};
  Rotation rotation;

  static Status read(const Data& data, size_t index, Region& output) {
    const Model& model = data.model;
    const auto& c = model.config;
    if (index >= c.regions || !c.rank || c.rank > dimensions) {
      return Status::invalid_argument;
    }
    Region region;
    Status status = data.enabled(Model::Enabled, index, region.active);
    if (status != Status::ok) {
      return status;
    }
    if (!region.active) {
      output = region;
      return Status::ok;
    }
    auto input = data.source(Model::source(AIGPU_ROI_BOXES));
    if (model.rotated() && c.rank != 2) {
      return Status::invalid_shape;
    }
    size_t columns = model.rotated() ? 6 : 1 + 2 * c.rank;
    if (!input.data || index >= input.size / columns) {
      return Status::insufficient_storage;
    }
    const float* box = input.data + index * columns;
    double batch = box[0];
    if (!(batch >= 0 && batch < c.batches) || size_t(batch) != batch) {
      return Status::invalid_argument;
    }
    region.batch = size_t(batch);
    for (size_t d = 0; d < c.rank; ++d) {
      double a = box[c.rank - d];
      double b = box[2 * c.rank - d];
      status = model.quantized() ? region.axes[d].pool(c, d, a, b)
                                 : region.axes[d].align(model, d, a, b, region.count);
      if (status != Status::ok) {
        return status;
      }
    }
    if (model.rotated()) {
      region.rotation.set(model, box[5]);
    }
    output = region;
    return Status::ok;
  }
};

struct Cell {
  size_t region;
  size_t group;
  size_t bin;
};

/// A position-sensitive input contributes to one bin, even when
/// several fields cover the same box. Other inputs serve every bin.
struct Layout {
  spatial::Tensor source;
  spatial::Tensor target;
  Geometry geometry;
  size_t groups;
  size_t rank;
  bool sensitive;
  Span<const float> offsets;
  Span<const float> weights;
  bool sigmoid;

  static Layout bind(const Data& data) {
    const Model& m = data.model;
    Geometry g = m.geometry();
    bool last = m.flag(AIGPU_ROI_CHANNEL_LAST);
    return {{m.config.channels, g.input.total, last}, {g.channels, g.pooled.total, last},
            g, m.config.groups, m.config.rank, m.position_sensitive(),
            data.source(Model::source(AIGPU_ROI_OFFSET)),
            data.source(Model::source(AIGPU_ROI_WEIGHT)), m.flag(AIGPU_ROI_SIGMOID)};
  }

  size_t input(size_t channel, size_t bin) const {
    return sensitive ? channel * target.spatial + bin : channel;
  }

  size_t output(size_t input) const {
    return sensitive ? input / target.spatial : input;
  }

  Interval bins(size_t input) const {
    size_t bin = input % target.spatial;
    return sensitive ? Interval{bin, bin + 1} : Interval{0, target.spatial};
  }

  Interval channels(Cell cell) const {
    size_t width = target.channels / groups;
    return {cell.group * width, (cell.group + 1) * width};
  }

  Cell cell(size_t region, size_t channel, size_t bin) const {
    return {region, channel / (target.channels / groups), bin};
  }

  size_t index(Cell cell) const {
    return (cell.region * groups + cell.group) * target.spatial + cell.bin;
  }

  size_t component(Cell cell, size_t d) const {
    size_t row = (cell.region * groups + cell.group) * rank + (rank - d - 1);
    return row * target.spatial + cell.bin;
  }

  Cell decode(size_t index) const {
    size_t row = index / target.spatial;
    return {row / groups, row % groups, index % target.spatial};
  }

  double weight(Cell cell) const {
    if (!weights.data) {
      return 1;
    }
    double value = weights[index(cell)];
    return sigmoid ? ffn::Logistic::evaluate(value).high : value;
  }

  double multiplier(Cell cell) const {
    if (!sigmoid) {
      return 1;
    }
    auto p = ffn::Logistic::evaluate(weights[index(cell)]);
    return p.high * p.low;
  }
};

} // namespace aigpu::dnn::roi::detail
