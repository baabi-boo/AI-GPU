// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "region.hpp"

namespace aigpu::dnn::roi::detail {

/// A scaled rational midpoint can land exactly on a pixel even when
/// its normalized value is not representable. Apply the extent before
/// division to preserve the side chosen for the one-sided derivative.
/// The integer numerator and denominator can require 65 bits.
struct Midpoint {
  Total numerator;
  Total denominator;

  static Midpoint make(uint32_t bin, uint32_t width, size_t sample, size_t count, bool centered) {
    int64_t whole = 2 * int64_t(bin) + 1 - (centered ? width : 0);
    int64_t fraction = 2 * int64_t(sample) + 1 - int64_t(count);
    Midpoint point;
    ffn::multiply(point.numerator, whole, count);
    point.numerator.add(double(fraction));
    ffn::multiply(point.denominator, 2 * double(count), width);
    return point;
  }

  Total scaled(double extent) const {
    Total product;
    ffn::multiply(product, numerator.high, extent);
    ffn::multiply(product, numerator.low, extent);
    double quotient = product.value() / denominator.value();
    ffn::multiply(product, -quotient, denominator.high);
    ffn::multiply(product, -quotient, denominator.low);
    return {quotient, product.value() / denominator.value()};
  }
};

struct Point {
  Total fraction[dimensions];
  Total local[dimensions];
  Total pixel[dimensions];

  static Status evaluate(const Model& m, const Layout& layout, const Region& region,
                         Cell cell, size_t sample, Point& result) {
    if (!region.active || sample >= region.count || cell.bin >= layout.target.spatial) {
      return Status::invalid_argument;
    }
    size_t position = cell.bin;
    Point p;
    const auto& c = m.config;
    for (size_t end = layout.rank; end > 0; --end) {
      size_t d = end - 1;
      const Axis& axis = region.axes[d];
      size_t n = axis.samples;
      if (!n) {
        return Status::wrong_order;
      }
      auto bin = static_cast<uint32_t>(position % c.pooled[d]);
      auto midpoint = Midpoint::make(bin, c.pooled[d], sample % n, n, m.rotated());
      p.fraction[d] = midpoint.scaled(1);
      p.local[d] = midpoint.scaled(axis.width);
      sample /= n;
      position /= c.pooled[d];
      if (layout.offsets.data) {
        double offset = layout.offsets[layout.component(cell, d)];
        double shift = offset * c.offset_scale;
        p.fraction[d].add(shift);
        ffn::multiply(p.local[d], axis.width, shift);
      }
      p.pixel[d] = {axis.origin};
      if (m.flag(AIGPU_ROI_ALIGNED)) {
        p.pixel[d].add(-.5);
      }
      if (!m.rotated()) {
        p.pixel[d].merge(p.local[d]);
      }
    }
    if (m.rotated()) {
      region.rotation.apply(p.local[0], p.local[1], p.pixel[0], p.pixel[1]);
    }
    result = p;
    return Status::ok;
  }
};

/// The clipping convention includes both exterior endpoints. Preserve
/// a signed displacement around a lattice knot by separating its
/// integral origin before evaluating the two neighboring pixels.
struct Coordinate {
  static int compare(Total value, double bound) {
    value.add(-bound);
    return (value.value() > 0) - (value.value() < 0);
  }

  static Status axis(Total value, uint32_t n, uint32_t boundary,
                     spatial::LinearPair& pair, bool& outside) {
    if (!value.valid()) {
      return Status::nonfinite;
    }
    if (boundary == AIGPU_ROI_CLIP) {
      if (compare(value, -1) < 0 || compare(value, double(n)) > 0) {
        outside = true;
        return Status::ok;
      }
      boundary = AIGPU_SPATIAL_EDGE;
    }
    if (__builtin_fabs(value.value()) > 0x1p34) {
      double period;
      if (boundary == AIGPU_SPATIAL_CIRCULAR) {
        period = n;
      } else if (boundary == AIGPU_SPATIAL_REFLECT) {
        period = n > 1 ? 2 * double(n - 1) : 1;
      } else {
        return spatial::LinearPair::shift(0, value.value(), n, boundary, pair);
      }
      Total folded{fmod(value.high, period)};
      folded.add(fmod(value.low, period));
      value = folded;
    }
    int64_t integer = static_cast<int64_t>(nearest(value.value()));
    value.add(-double(integer));
    return spatial::LinearPair::shift(integer, value.value(), n, boundary, pair);
  }
};

/// Pixel derivatives are expressed in source coordinates. These
/// reductions reverse translation, rotation, dimension scaling and
/// the optional normalized displacement for a single bin and group.
struct Jacobian {
  Total box[2 * dimensions];
  Total offset[dimensions];

  void accumulate(const Model& m, const Region& region, const Point& point,
                  const spatial::Interpolation& sample, double upstream) {
    const auto& c = m.config;
    double local[dimensions]{};
    if (!m.rotated()) {
      for (size_t d = 0; d < c.rank; ++d) {
        local[d] = sample.slope[d];
      }
    } else {
      const Rotation& r = region.rotation;
      double dy = sample.slope[0];
      double dx = sample.slope[1];
      local[0] = fma(r.sine, dx, r.cosine * dy);
      local[1] = fma(-r.sine, dy, r.cosine * dx);
      if (m.wants(AIGPU_ROI_BOXES)) {
        // Differentiate R(theta) via its local skew generator.
        Total angle;
        ffn::multiply(angle, local[1], point.local[0].high);
        ffn::multiply(angle, local[1], point.local[0].low);
        ffn::multiply(angle, -local[0], point.local[1].high);
        ffn::multiply(angle, -local[0], point.local[1].low);
        ffn::multiply(box[4], angle.value(), r.factor * upstream);
      }
    }
    for (size_t d = 0; d < c.rank; ++d) {
      double slope = local[d] * upstream;
      if (m.wants(AIGPU_ROI_OFFSET)) {
        ffn::multiply(offset[d], slope, region.axes[d].width * c.offset_scale);
      }
      if (m.wants(AIGPU_ROI_BOXES)) {
        size_t index = c.rank - d - 1;
        double scale = c.spatial_scale[d];
        Total size;
        if (region.axes[d].variable) {
          ffn::multiply(size, slope, point.fraction[d].high);
          ffn::multiply(size, slope, point.fraction[d].low);
        }
        ffn::multiply(box[c.rank + index], size.value(), scale);
        double origin = sample.slope[d] * upstream;
        if (!m.rotated() && region.axes[d].variable) {
          Total complement{1};
          complement.add(-point.fraction[d].high);
          complement.add(-point.fraction[d].low);
          origin = slope * complement.value();
        }
        ffn::multiply(box[index], origin, scale);
      }
    }
  }

  Status store(const Data& data, const Layout& layout, Cell cell, Metrics& metrics) const {
    if (data.model.wants(AIGPU_ROI_OFFSET)) {
      size_t slot = Model::derivative(AIGPU_ROI_OFFSET);
      for (size_t d = 0; d < layout.rank; ++d) {
        Status status = data.write(slot, layout.component(cell, d), offset[d].value(), metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    if (data.model.wants(AIGPU_ROI_BOXES)) {
      size_t count = layout.geometry.columns - 1;
      size_t base = layout.index(cell) * count;
      auto out = data.temporary(Partials);
      if (count > 2 * dimensions || !out.data || base + count > out.size / 2) {
        return Status::insufficient_storage;
      }
      for (size_t i = 0; i < count; ++i) {
        if (!box[i].valid()) {
          return Status::overflow;
        }
        out[2 * (base + i)] = box[i].high;
        out[2 * (base + i) + 1] = box[i].low;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::roi::detail
