// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::unpool::detail {

/// One owner per batch-channel plane keeps collisions deterministic.
/// Chosen records an occupancy count in reducing modes, otherwise the
/// selected source index plus one. Zero always identifies a hole.
class Plane {
public:
  Plane(const Data& data, const spatial::Images& images, size_t plane)
      : data_(data), images_(images), plane_(plane),
        batch_(plane / images.input.channels), channel_(plane % images.input.channels),
        x_(data.source(Model::source(AIGPU_UNPOOL_X))),
        indices_{data.source(Model::Indices), images.output.spatial},
        chosen_(data.temporary(Chosen)), high_(data.temporary(Sum)), low_(data.temporary(Correction)) {}

  Status run(Metrics& metrics) const {
    clear();
    for (size_t i = 0; i < images_.input.spatial; ++i) {
      size_t target;
      Status status = destination(i, target);
      if (status != Status::ok) {
        return status;
      }
      if (target < images_.output.spatial) {
        status = update(i, target);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    Status status = emit(metrics);
    if (status == Status::ok && data_.model.wants(AIGPU_UNPOOL_X)) {
      status = gradient(metrics);
    }
    return status;
  }

private:
  const Data& data_;
  const spatial::Images& images_;
  size_t plane_;
  size_t batch_;
  size_t channel_;
  Span<const float> x_;
  Sites indices_;
  Span<double> chosen_;
  Span<double> high_;
  Span<double> low_;

  size_t input(size_t site) const {
    return images_.input.offset(batch_, channel_, site);
  }

  size_t output(size_t site) const {
    return images_.output.offset(batch_, channel_, site);
  }

  void clear() const {
    size_t base = plane_ * images_.output.spatial;
    for (size_t i = base; i < base + images_.output.spatial; ++i) {
      chosen_[i] = 0;
      if (high_.data) {
        high_[i] = 0;
        low_[i] = 0;
      }
    }
  }

  Status destination(size_t i, size_t& target) const {
    Status status = indices_.read(input(i), target);
    if (status != Status::ok) {
      return status;
    }
    bool enabled;
    status = data_.enabled(Model::Enabled, batch_ * images_.input.spatial + i, enabled);
    if (status == Status::ok && !enabled) {
      target = images_.output.spatial;
    }
    return status;
  }

  Status update(size_t source, size_t target) const {
    size_t index = plane_ * images_.output.spatial + target;
    double value = x_[input(source)];
    double previous = chosen_[index];
    if (data_.model.reduce()) {
      Total sum{high_[index], low_[index]};
      sum.add(value);
      high_[index] = sum.high;
      low_[index] = sum.low;
      chosen_[index] = previous + 1;
      return sum.valid() ? Status::ok : Status::overflow;
    }
    if (previous) {
      switch (data_.model.config.collision) {
      case AIGPU_UNPOOL_FIRST:
        return Status::ok;
      case AIGPU_UNPOOL_LAST:
        break;
      case AIGPU_UNPOOL_REJECT:
        return Status::invalid_argument;
      case AIGPU_UNPOOL_MAX:
        if (value <= x_[input(size_t(previous) - 1)]) {
          return Status::ok;
        }
        break;
      default:
        return Status::unsupported;
      }
    }
    chosen_[index] = static_cast<double>(source + 1);
    return Status::ok;
  }

  Status emit(Metrics& metrics) const {
    auto fill = data_.source(Model::source(AIGPU_UNPOOL_FILL));
    auto upstream = data_.source(Model::Upstream);
    Total missing;
    for (size_t i = 0; i < images_.output.spatial; ++i) {
      size_t position = output(i);
      size_t index = plane_ * images_.output.spatial + i;
      double count = chosen_[index];
      double value;
      if (!count) {
        value = fill.data ? fill[channel_] : 0;
        if (data_.model.fill()) {
          missing.add(upstream[position]);
        }
      } else if (data_.model.reduce()) {
        value = high_[index] + low_[index];
        if (data_.model.config.collision == AIGPU_UNPOOL_MEAN) {
          value /= count;
        }
      } else {
        value = x_[input(size_t(count) - 1)];
      }
      Status status = data_.write(Model::Result, position, value, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    if (data_.model.fill()) {
      auto partial = data_.temporary(Missing);
      partial[2 * plane_] = missing.high;
      partial[2 * plane_ + 1] = missing.low;
    }
    return missing.valid() ? Status::ok : Status::overflow;
  }

  Status gradient(Metrics& metrics) const {
    auto upstream = data_.source(Model::Upstream);
    for (size_t i = 0; i < images_.input.spatial; ++i) {
      size_t target;
      Status status = destination(i, target);
      if (status != Status::ok) {
        return status;
      }
      double value = 0;
      if (target < images_.output.spatial) {
        double owner = chosen_[plane_ * images_.output.spatial + target];
        if (data_.model.reduce() || owner == static_cast<double>(i + 1)) {
          value = upstream[output(target)];
          if (data_.model.config.collision == AIGPU_UNPOOL_MEAN) {
            value /= owner;
          }
        }
      }
      status = data_.write(Model::derivative(AIGPU_UNPOOL_X), input(i), value, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct Scatter {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.planes();
  }

  static size_t elements(const Model& m) {
    return m.output_size() + m.count(Model::derivative(AIGPU_UNPOOL_X));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    spatial::Images images;
    Status status = spatial::Images::describe(data.model.config.shape, data.model.last(), images);
    if (status != Status::ok) {
      return status;
    }
    for (size_t plane = range.begin; plane < range.end; ++plane) {
      status = Plane(data, images, plane).run(metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct Fill {
  static bool required(const Model& m) {
    return m.fill();
  }

  static size_t tasks(const Model& m) {
    return m.config.shape.channels;
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& shape = data.model.config.shape;
    auto partial = data.temporary(Missing);
    for (size_t c = range.begin; c < range.end; ++c) {
      Total sum;
      for (size_t b = 0; b < shape.batches; ++b) {
        size_t index = 2 * (b * shape.channels + c);
        sum.merge({partial[index], partial[index + 1]});
      }
      Status status = data.write(Model::derivative(AIGPU_UNPOOL_FILL), c, sum.value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::unpool::detail

namespace aigpu::dnn::unpool {

using Scatter = batch::Pass<Model, detail::Scatter>;
using Fill = batch::Pass<Model, detail::Fill>;

} // namespace aigpu::dnn::unpool
