// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "footprint.hpp"

namespace aigpu::dnn::grid::detail {

/// A plane has a unique owner when dX or dFill is needed. A
/// collision adds to this plane's compensated sum in site order.
class Scatter {
public:
  Scatter(const Data& data, size_t plane, size_t sites)
      : plane_(plane), sites_(sites), high_(data.temporary(Samples)),
        low_(data.temporary(Residuals)), fill_(data.temporary(Missing)) {}

  void clear() const {
    if (high_.data) {
      size_t base = plane_ * sites_;
      for (size_t i = 0; i < sites_; ++i) {
        high_[base + i] = 0;
        low_[base + i] = 0;
      }
    }
  }

  void add(size_t source, double weight, double upstream) {
    if (source == Footprint::missing) {
      if (fill_.data) {
        ffn::multiply(sum_, weight, upstream);
      }
    } else if (high_.data) {
      size_t i = plane_ * sites_ + source;
      Total value{high_[i], low_[i]};
      ffn::multiply(value, weight, upstream);
      high_[i] = value.high;
      low_[i] = value.low;
    }
  }

  Status finish(const Data& data, const Image& image, Metrics& metrics) const {
    if (fill_.data) {
      if (!sum_.valid()) {
        return Status::overflow;
      }
      fill_[2 * plane_] = sum_.high;
      fill_[2 * plane_ + 1] = sum_.low;
    }
    if (high_.data) {
      size_t batch = plane_ / image.source.channels;
      size_t channel = plane_ % image.source.channels;
      for (size_t i = 0; i < sites_; ++i) {
        size_t index = plane_ * sites_ + i;
        size_t output = image.source.offset(batch, channel, i);
        Status status = data.write(Model::derivative(AIGPU_GRID_X), output,
                                   high_[index] + low_[index], metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

private:
  size_t plane_;
  size_t sites_;
  Span<double> high_;
  Span<double> low_;
  Span<double> fill_;
  Total sum_;
};

struct Sample {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.scatter() ? m.planes() : m.output_size();
  }

  static size_t elements(const Model& m) {
    return m.output_size() + m.count(Model::derivative(AIGPU_GRID_X));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Image image = Image::describe(data);
    bool adjoint = data.model.scatter();
    for (size_t task = range.begin; task < range.end; ++task) {
      size_t plane = adjoint ? task : task / image.target.spatial;
      size_t start = adjoint ? 0 : task % image.target.spatial;
      size_t end = adjoint ? image.target.spatial : start + 1;
      size_t batch = plane / image.target.channels;
      size_t channel = plane % image.target.channels;
      Scatter scatter(data, plane, image.source.spatial);
      scatter.clear();
      for (size_t i = start; i < end; ++i) {
        size_t point = batch * image.target.spatial + i;
        size_t output = image.target.offset(batch, channel, i);
        bool enabled;
        Status status = data.enabled(Model::Enabled, point, enabled);
        if (status != Status::ok) {
          return status;
        }
        Total sum;
        if (enabled) {
          Footprint samples;
          status = samples.read(data, point);
          if (status != Status::ok) {
            return status;
          }
          do {
            double weight = samples.weight();
            if (weight) {
              size_t source = samples.source();
              ffn::multiply(sum, image.fetch(batch, channel, source), weight);
              if (adjoint) {
                scatter.add(source, weight, image.dy[output]);
              }
            }
          } while (samples.next());
        }
        status = data.write(Model::Result, output, sum.value(), metrics);
        if (status != Status::ok) {
          return status;
        }
      }
      Status status = scatter.finish(data, image, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::grid::detail

namespace aigpu::dnn::grid {

using Sample = batch::Pass<Model, detail::Sample>;

} // namespace aigpu::dnn::grid
