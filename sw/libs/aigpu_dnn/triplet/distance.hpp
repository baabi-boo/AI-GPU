// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::triplet::detail {

using contrast::detail::Norm;
using contrast::detail::Vector;
using contrast::detail::difference;
using contrast::detail::product;
using contrast::detail::scaled;

/// Compare squared norms directly in Euclidean mining. Distance
/// differences are rationalized only after selecting both endpoints.
struct Distance {
  Total accumulated{};
  double value = 0;

  Status finish(uint32_t kind) {
    if (!accumulated.valid() || accumulated.value() < 0) {
      return Status::overflow;
    }
    value = kind == AIGPU_TRIPLET_EUCLIDEAN ? sqrt(accumulated.value()) : accumulated.value();
    return Status::ok;
  }

  int compare(const Distance& other) const {
    double delta = difference(accumulated, other.accumulated).value();
    return (delta > 0) - (delta < 0);
  }

  Total minus(const Distance& other, uint32_t kind) const {
    auto gap = difference(accumulated, other.accumulated);
    if (kind == AIGPU_TRIPLET_EUCLIDEAN && (value || other.value)) {
      // A rounded reciprocal times an exact difference can create
      // a spurious residual at a hinge equality. Divide directly
      // and recover only the rounding error of this quotient.
      double denominator = value + other.value;
      double quotient = gap.high / denominator;
      double residual = fma(-quotient, denominator, gap.high);
      gap = {quotient, (residual + gap.low)/denominator};
    }
    return gap;
  }
};

class Geometry {
public:
  explicit Geometry(const Data& data)
    : data_(data), cfg_(data.model.config), metric_(data.source(Metric).data) {}

  Geometry(const Data&&) = delete;

  Status vector(size_t index, Vector& value) const {
    if (index >= cfg_.rows) {
      return Status::malformed;
    }
    value.raw = data_.source(Input).data + index*cfg_.features;
    if (cfg_.epsilon) {
      auto p = data_.temporary(Normalizers).data + 4*index;
      return Norm::load(p, cfg_.features, value.norm);
    }
    value.norm = {};
    return Status::ok;
  }

  Total component(Total delta) const {
    if (cfg_.distance == AIGPU_TRIPLET_MANHATTAN) {
      return delta.value() < 0 ? scaled(delta, -1) : delta;
    }
    return product(delta, delta);
  }

  double gain(size_t d) const {
    return metric_ ? metric_[d] : 1;
  }

  Status measure(const Vector& a, const Vector& b, Distance& result) const {
    result = {};
    for (size_t d = 0; d < cfg_.features; ++d) {
      auto term = component(difference(a[d], b[d]));
      result.accumulated.merge(scaled(term, gain(d)));
    }
    return result.finish(cfg_.distance);
  }

  Total sensitivity(Total delta, size_t d, double distance) const {
    if (cfg_.distance == AIGPU_TRIPLET_MANHATTAN) {
      int sign = (delta.value() > 0) - (delta.value() < 0);
      return {sign * gain(d), 0};
    }
    if (cfg_.distance == AIGPU_TRIPLET_EUCLIDEAN) {
      return distance ? scaled(delta, gain(d)/distance) : Total{};
    }
    return scaled(delta, 2*gain(d));
  }

  Total metric_gradient(Total delta, double distance) const {
    auto term = component(delta);
    if (cfg_.distance == AIGPU_TRIPLET_EUCLIDEAN) {
      return distance ? scaled(term, .5/distance) : Total{};
    }
    return term;
  }

private:
  const Data& data_;
  const Config& cfg_;
  const float* metric_;
};

struct Prepare {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.config.epsilon ? model.config.rows : 1;
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    if (!range.begin) {
      for (size_t i = Margin; i <= Weights; ++i) {
        auto x = data.source(i);
        for (size_t j = 0; j < x.size; ++j) {
          if (x[j] < 0) {
            return Status::invalid_argument;
          }
        }
      }
    }
    const auto& c = data.model.config;
    if (c.epsilon) {
      for (size_t i = range.begin; i < range.end; ++i) {
        auto x = data.source(Input).data + i*c.features;
        auto norm = Norm::measure(x, c.features, c.epsilon);
        norm.save(data.temporary(Normalizers).data + i*4);
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::triplet::detail
