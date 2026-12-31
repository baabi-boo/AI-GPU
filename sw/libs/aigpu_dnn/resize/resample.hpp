// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "table.hpp"
#include "../ffn/arithmetic.hpp"

namespace aigpu::dnn::resize::detail {

/// Each task gathers a single scalar, in either direction. Intermediate
/// planes are channel-major even when the public arrays are channel-last.
class Line {
public:
  Line(const Data& data, const spatial::Images& images, const Geometry& g, size_t step, bool reverse)
      : data_(data), images_(images), transform_(g.path[step]), axis_(g.axes[transform_.axis]),
        taps_(data, axis_), reverse_(reverse), first_(!step), last_(step + 1 == g.rank),
        gain_(data.source(Model::source(AIGPU_RESIZE_GAIN))),
        bias_(data.source(Model::source(AIGPU_RESIZE_BIAS))) {
    if (reverse) {
      if (!last_) {
        input_ = data.temporary(First + step);
      }
      if (!first_) {
        output_ = data.temporary(First + step - 1);
      }
    } else {
      if (!first_) {
        input_ = data.temporary(First + step - 1);
      }
      if (!last_) {
        output_ = data.temporary(First + step);
      }
    }
  }

  Status apply(size_t item, Metrics& metrics) const {
    size_t volume = reverse_ ? transform_.source : transform_.target;
    size_t b;
    size_t c;
    size_t site;
    images_.split(item, volume, b, c, site);
    size_t position = transform_.position(site, axis_, reverse_);
    Interval range;
    Status status = taps_.range(position, reverse_, range);
    if (status != Status::ok) {
      return status;
    }
    Total total;
    for (size_t i = range.begin; i < range.end; ++i) {
      double coefficient;
      status = reverse_ ? taps_.weight(i, position, coefficient)
                        : taps_.weight(position, i, coefficient);
      if (status != Status::ok) {
        return status;
      }
      if (coefficient) {
        size_t neighbor = transform_.replace(site, axis_, i, reverse_);
        double value;
        status = read(b, c, neighbor, value);
        if (status != Status::ok) {
          return status;
        }
        ffn::multiply(total, value, coefficient);
      }
    }
    if (!total.valid()) {
      return Status::overflow;
    }
    if (output_.data) {
      output_[item] = total.value();
      return Status::ok;
    }
    if (reverse_) {
      return data_.write(Model::derivative(AIGPU_RESIZE_X), images_.input.offset(b, c, site),
                         total.value(), metrics);
    }
    return emit(b, c, site, total, metrics);
  }

private:
  const Data& data_;
  const spatial::Images& images_;
  Transform transform_;
  Axis axis_;
  Table taps_;
  bool reverse_;
  bool first_;
  bool last_;
  Span<const float> gain_;
  Span<const float> bias_;
  Span<double> input_{};
  Span<double> output_{};

  Status read(size_t b, size_t c, size_t site, double& value) const {
    if (input_.data) {
      size_t plane = b * images_.input.channels + c;
      size_t volume = reverse_ ? transform_.target : transform_.source;
      value = input_[plane * volume + site];
      return Status::ok;
    }
    if (!reverse_) {
      value = data_.source(Model::source(AIGPU_RESIZE_X))[images_.input.offset(b, c, site)];
      return Status::ok;
    }
    bool enabled;
    Status status = data_.enabled(Model::Enabled, b * images_.output.spatial + site, enabled);
    if (status == Status::ok) {
      double dy = data_.source(Model::Upstream)[images_.output.offset(b, c, site)];
      value = enabled ? dy * (gain_.data ? gain_[c] : 1) : 0;
    }
    return status;
  }

  Status emit(size_t b, size_t c, size_t site, Total value, Metrics& metrics) const {
    bool enabled;
    Status status = data_.enabled(Model::Enabled, b * images_.output.spatial + site, enabled);
    if (status != Status::ok) {
      return status;
    }
    size_t index = images_.output.offset(b, c, site);
    auto raw = data_.temporary(Raw);
    if (raw.data) {
      raw[index] = enabled ? value.value() : 0;
    }
    double result = 0;
    if (enabled) {
      double gain = gain_.data ? gain_[c] : 1;
      double bias = bias_.data ? bias_[c] : 0;
      // Bias may cancel the leading part of the interpolation sum.
      result = fma(gain, value.low, fma(gain, value.high, bias));
    }
    return data_.write(Model::Result, index, result, metrics);
  }
};

struct Parameters {
  static bool required(const Model& m) {
    return m.parameters();
  }

  static size_t tasks(const Model& m) {
    return m.config.shape.channels;
  }

  static size_t elements(const Model& m) {
    return m.count(Model::derivative(AIGPU_RESIZE_GAIN)) + m.count(Model::derivative(AIGPU_RESIZE_BIAS));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& m = data.model;
    const auto& shape = m.config.shape;
    spatial::Tensor image{shape.channels, m.pixels(shape.output), m.flag(AIGPU_RESIZE_CHANNEL_LAST)};
    auto raw = data.temporary(Raw);
    auto upstream = data.source(Model::Upstream);
    for (size_t c = range.begin; c < range.end; ++c) {
      Total gain;
      Total bias;
      for (size_t b = 0; b < shape.batches; ++b) {
        for (size_t site = 0; site < image.spatial; ++site) {
          bool enabled;
          Status status = data.enabled(Model::Enabled, b * image.spatial + site, enabled);
          if (status != Status::ok) {
            return status;
          }
          if (enabled) {
            size_t index = image.offset(b, c, site);
            double dy = upstream[index];
            if (raw.data) {
              ffn::multiply(gain, dy, raw[index]);
            }
            bias.add(dy);
          }
        }
      }
      Status status = Status::ok;
      if (raw.data) {
        status = data.write(Model::derivative(AIGPU_RESIZE_GAIN), c, gain.value(), metrics);
      }
      if (status == Status::ok && m.wants(AIGPU_RESIZE_BIAS)) {
        status = data.write(Model::derivative(AIGPU_RESIZE_BIAS), c, bias.value(), metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::resize::detail

namespace aigpu::dnn::resize {

using Parameters = batch::Pass<Model, detail::Parameters>;

struct alignas(8) Resample {
  Data data;
  uint32_t step;
  uint32_t reverse;

  size_t tasks() const {
    auto g = data.model.geometry();
    if (step >= g.rank) {
      return 0;
    }
    return g.planes * (reverse ? g.path[step].source : g.path[step].target);
  }

  size_t elements() const {
    bool external = reverse ? !step : step + 1 == data.model.config.shape.rank;
    return external ? tasks() : 0;
  }

  bool overlaps(Region region) const {
    return data.overlaps(region);
  }

  Status check() const {
    Status status = data.check();
    if (status != Status::ok) {
      return status;
    }
    if (step >= data.model.config.shape.rank || reverse > 1 || (reverse && !data.model.inverse())) {
      return Status::wrong_order;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Interval range;
    Status status = kernels::partition(tasks(), workers, worker, range);
    if (status != Status::ok || range.begin == range.end) {
      return status;
    }
    const auto& m = data.model;
    spatial::Images images;
    status = spatial::Images::describe(m.config.shape, m.flag(AIGPU_RESIZE_CHANNEL_LAST), images);
    if (status != Status::ok) {
      return status;
    }
    auto g = m.geometry();
    detail::Line line(data, images, g, step, reverse);
    for (size_t item = range.begin; item < range.end; ++item) {
      status = line.apply(item, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

static_assert(sizeof(Resample) == sizeof(Data) + 8);

} // namespace aigpu::dnn::resize
