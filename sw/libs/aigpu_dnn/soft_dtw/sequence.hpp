// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "softmin.hpp"

namespace aigpu::dnn::soft_dtw::detail {

struct Sums {
  double* base = nullptr;
  size_t size = 0;

  void clear() const {
    for (size_t i = 0; i < size*2; ++i) {
      base[i] = 0;
    }
  }

  Total get(size_t i) const {
    return {base[2*i], base[2*i+1]};
  }

  void add(size_t i, Total value) const {
    if (base) {
      Total sum = get(i);
      sum.merge(value);
      base[2*i] = sum.high;
      base[2*i+1] = sum.low;
    }
  }
};

/// One owner per pair. All geometric indices are local to this
/// example until a signal or published result is addressed.
struct Sequence {
  const Data& data;
  const Model& model;
  const Config& cfg;
  size_t batch;
  size_t left;
  size_t right;
  double gamma = 0;
  double penalty[2]{};

  Sequence(const Data& frame, size_t b)
    : data(frame), model(data.model), cfg(model.config), batch(b),
      left(cfg.left_frames), right(cfg.right_frames) {}

  Sequence(const Data&&, size_t) = delete;

  // Parameter reductions need the example weight and length divisor
  // only. Checking the metric for each feature would be quadratic.
  Status open_example() {
    if (batch >= cfg.batches) {
      return Status::invalid_argument;
    }
    if (model.has(AIGPU_DTW_LENGTHS)) {
      left = data.planes[LeftLengths].as<const uint32_t>()[batch];
      right = data.planes[RightLengths].as<const uint32_t>()[batch];
      if (left > cfg.left_frames || right > cfg.right_frames) {
        return Status::malformed;
      }
    }
    return weight() < 0 ? Status::invalid_argument : Status::ok;
  }

  Status open() {
    auto status = open_example();
    if (status != Status::ok) {
      return status;
    }
    gamma = data.source(Gamma)[0];
    if (gamma < 0 || (!gamma && model.wants(AIGPU_DTW_D_GAMMA))) {
      return Status::invalid_argument;
    }
    auto gaps = data.source(Gaps);
    for (size_t i = 0; i < gaps.size; ++i) {
      if (gaps[i] < 0) {
        return Status::invalid_argument;
      }
      penalty[i] = gaps[i];
    }
    auto metric = data.source(Metric);
    for (size_t d = 0; d < metric.size; ++d) {
      if (metric[d] < 0) {
        return Status::invalid_argument;
      }
    }
    return Status::ok;
  }

  double weight() const {
    auto w = data.source(Weights);
    return w.data ? w[batch] : 1.;
  }

  double divisor() const {
    double size = left+right;
    double frames = size && model.has(AIGPU_DTW_NORMALIZE) ? size : 1.;
    return cfg.reduction == AIGPU_DTW_MEAN ? frames*cfg.batches : frames;
  }

  double upstream() const {
    auto dy = data.source(Upstream);
    if (!dy.data) {
      return 0;
    }
    return dy[dy.size == 1 ? 0 : batch] / divisor();
  }

  size_t cell(size_t i, size_t j) const {
    return i*cfg.right_frames+j;
  }

  size_t global(size_t i, size_t j) const {
    return cell(batch*cfg.left_frames+i, j);
  }

  Status permitted(size_t i, size_t j, bool& allowed) const {
    if (i >= left || j >= right) {
      return Status::invalid_argument;
    }
    allowed = (i > j ? i-j : j-i) <= cfg.radius;
    if (model.has(AIGPU_DTW_MASK)) {
      auto mask = data.planes[Mask].as<const uint32_t>();
      uint32_t bit = mask[global(i,j)];
      if (bit > 1) {
        return Status::malformed;
      }
      allowed &= bit != 0;
    }
    return Status::ok;
  }

  double* block(size_t slot) const {
    auto x = data.temporary(slot);
    return x.data ? x.data + batch*(x.size/cfg.batches) : nullptr;
  }

  Sums sums(size_t slot) const {
    return {block(slot), data.temporary(slot).size/cfg.batches/2};
  }

  Total delta(size_t i, size_t j, size_t d) const {
    auto a = data.source(Left);
    auto b = data.source(Right);
    Total value{a[(batch*cfg.left_frames+i)*cfg.features+d], 0};
    value.add(-b[(batch*cfg.right_frames+j)*cfg.features+d]);
    return value;
  }

  Total component(Total x) const {
    if (model.has(AIGPU_DTW_ABSOLUTE)) {
      return x.value() < 0 ? scaled(x, -1) : x;
    }
    return product(x, x);
  }

  Total slope(Total x) const {
    if (model.has(AIGPU_DTW_ABSOLUTE)) {
      return {double((x.value() > 0) - (x.value() < 0)), 0};
    }
    return scaled(x, 2.);
  }

  double metric(size_t d) const {
    auto x = data.source(Metric);
    return x.data ? x[d] : 1.;
  }

  Total distance(size_t i, size_t j) const {
    Total result;
    for (size_t d = 0; d < cfg.features; ++d) {
      result.merge(scaled(component(delta(i, j, d)), metric(d)));
    }
    return result;
  }
};

} // namespace aigpu::dnn::soft_dtw::detail
