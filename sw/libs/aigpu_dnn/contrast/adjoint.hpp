// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "objective.hpp"

namespace aigpu::dnn::contrast::detail {

struct Sums {
  double* values = nullptr;

  void clear(size_t features) const {
    for (size_t d = 0; d < 2*features; ++d) {
      values[d] = 0;
    }
  }

  Total get(size_t d) const {
    return {values[2*d], values[2*d+1]};
  }

  void merge(size_t d, Total x) const {
    Total current = get(d);
    current.merge(x);
    values[2*d] = current.high;
    values[2*d+1] = current.low;
  }
};

/// Apply the normalization transpose without a materialized matrix.
/// The largest axis uses a leave-one-out contraction so a projection
/// close to the identity on that axis does not lose the residual.
struct Normalization {
  Total dot;
  Total other;
  Total squares;
  Total other_squares;

  void project(const Vector& x, Sums g, size_t n) {
    for (size_t d = 0; d < n; ++d) {
      Total term = scaled(g.get(d), x.raw[d]);
      double square = double(x.raw[d]) * x.raw[d];
      dot.merge(term);
      squares.add(square);
      if (d != x.norm.pivot) {
        other.merge(term);
        other_squares.add(square);
      }
    }
  }

  double transpose(const Vector& x, size_t d, Total gradient, double epsilon) const {
    // The norm's square root has rounded. Reusing its square here
    // would create spurious radial derivatives on aligned vectors.
    // Keep epsilon separate until after the orthogonal projection.
    double length = x.norm.length;
    Total numerator;
    if (d == x.norm.pivot) {
      numerator = difference(product(gradient, other_squares), scaled(other, x.raw[d]));
    } else {
      numerator = difference(product(gradient, squares), scaled(dot, x.raw[d]));
    }
    numerator.merge(scaled(gradient, epsilon));
    return numerator.value() / (length*length*length);
  }
};

/// Only the row owner writes its embedding, bias and private
/// parameter partials. Replay a pair for each endpoint. The
/// outgoing gradient can be centered at any fixed candidate,
/// since the logit derivatives along one row sum to zero.
class Adjoint {
public:
  Adjoint(const Data& data, Index index)
    : data_(data), model_(data.model), index_(index), score_(Scoring::from(data)) {}

  Adjoint(const Data&&, Index) = delete;

  Status run(Metrics& metrics) {
    auto status = x_.open(data_, index_);
    if (status != Status::ok) {
      return status;
    }
    setup();
    if (x_.label.active()) {
      status = accumulate();
      if (status != Status::ok) {
        return status;
      }
    }
    return finish(metrics);
  }

private:
  void setup() {
    size_t n = score_.features;
    if (model_.count(index_.left ? DLeft : DRight)) {
      size_t ordinal = index_.local;
      if (!index_.left && model_.wants(AIGPU_CONTRAST_D_LEFT)) {
        ordinal += model_.config.left_rows;
      }
      vector_.values = data_.temporary(VectorSums).data + ordinal*n*2;
      vector_.clear(n);
    }
    if (model_.wants(AIGPU_CONTRAST_D_METRIC)) {
      metric_.values = data_.temporary(MetricSums).data + index_.position(model_)*n*2;
      metric_.clear(n);
    }
  }

  double seed(Index index) const {
    return data_.temporary(Factors)[index.direction()] * index.weight(data_);
  }

  Status accumulate() {
    Partition own;
    Status status = Partition::load(data_, index_, own);
    if (status == Status::ok && own.matched()) {
      status = pivot_.open(data_, index_.opposite(own.all.peak.index));
    }
    if (status != Status::ok) {
      return status;
    }
    double multiplier = seed(index_);
    bool incoming = vector_.values || model_.count(index_.left ? DLeftBias : DRightBias);
    size_t n = index_.candidates(model_);
    for (size_t j = 0; j < n; ++j) {
      Vector y;
      status = y.open(data_, index_.opposite(j));
      if (status != Status::ok) {
        return status;
      }
      if (!y.label.active()) {
        continue;
      }
      bool positive = x_.label.matches(y.label);
      auto similarity = score_.similarity(x_, y);
      double forward = multiplier * own.derivative(model_, score_.logit(similarity, y, positive),
                                                    positive);
      double reverse = 0;
      if (incoming) {
        Partition other;
        status = Partition::load(data_, y.index, other);
        if (status != Status::ok) {
          return status;
        }
        auto score = score_.logit(similarity, x_, positive);
        reverse = seed(y.index) * other.derivative(model_, score, positive);
        bias_.add(reverse);
      }
      if (forward || reverse) {
        propagate(y, forward, reverse);
      }
    }
    return Status::ok;
  }

  void propagate(const Vector& y, double forward, double reverse) {
    Total scale;
    for (size_t d = 0; d < score_.features; ++d) {
      auto a = x_[d];
      auto b = y[d];
      Total component;
      double gain = score_.gain(d);
      if (forward) {
        auto pivot = pivot_[d];
        auto displacement = difference(b, pivot);
        if (vector_.values) {
          component = scaled(displacement, forward);
        }
        if (metric_.values || model_.wants(AIGPU_CONTRAST_D_SCALE)) {
          // Difference of two quadratic scores, factored to avoid
          // subtracting nearly equal squared distances.
          Total factor = a;
          if (score_.distance) {
            b.merge(pivot);
            factor = difference(a, scaled(b, .5));
          }
          Total term = product(factor, displacement);
          if (metric_.values) {
            metric_.merge(d, scaled(term, score_.scale * forward));
          }
          scale.merge(scaled(term, gain));
        }
      }
      if (vector_.values) {
        if (reverse) {
          Total gradient = score_.distance ? difference(y[d], a) : y[d];
          component.merge(scaled(gradient, reverse));
        }
        vector_.merge(d, scaled(component, gain * score_.scale));
      }
    }
    scale_.merge(scaled(scale, forward));
  }

  Status finish(Metrics& metrics) const {
    if (model_.wants(AIGPU_CONTRAST_D_SCALE)) {
      auto dst = data_.temporary(ScaleSums).data + 2*index_.position(model_);
      dst[0] = scale_.high;
      dst[1] = scale_.low;
    }
    size_t bias = index_.left ? DLeftBias : DRightBias;
    if (model_.count(bias)) {
      auto status = data_.write(bias, index_.local, bias_.value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    if (!vector_.values) {
      return Status::ok;
    }
    Normalization norm;
    if (model_.normalized()) {
      norm.project(x_, vector_, score_.features);
    }
    for (size_t d = 0; d < score_.features; ++d) {
      auto total = vector_.get(d);
      double value = model_.normalized() ? norm.transpose(x_, d, total, model_.config.epsilon)
                                         : total.value();
      size_t i = index_.local*score_.features + d;
      auto status = data_.write(index_.left ? DLeft : DRight, i, value, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  const Data& data_;
  const Model& model_;
  Index index_;
  Scoring score_;
  Vector x_;
  Vector pivot_;
  Sums vector_;
  Sums metric_;
  Total scale_;
  Total bias_;
};

} // namespace aigpu::dnn::contrast::detail
