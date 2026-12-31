// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "edges.hpp"
#include "feature_gradient.hpp"
#include "forward.hpp"

namespace aigpu::dnn::rnnt {

namespace detail {

class Backward {
public:
  Backward(const Example& item, Metrics& metrics)
      : item_(item), model_(item.model), config_(item.config), metrics_(metrics),
        features_(item), scale_(item.weight() * item.upstream()) {}

  Backward(const Example&&, Metrics&) = delete;

  Status run() {
    Path likelihood;
    Status status = item_.read(likelihood);
    if (status != Status::ok) {
      return status;
    }
    features_.initialize();
    size_t end = likelihood.reachable() ? item_.target.frames : 0;
    for (size_t t = end; t < config_.tokens; ++t) {
      features_.begin_row();
      status = padding(t, 0);
      if (status == Status::ok) {
        status = features_.end_row(t, metrics_);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    auto future = item_.beta(end % 2);
    future.clear();
    future.set(item_.target.length, Path::unit());
    Replay replay(item_);
    while (end) {
      size_t begin = ((end - 1) / config_.stride) * config_.stride;
      status = replay.prepare(begin, end);
      if (status != Status::ok) {
        return status;
      }
      while (end > begin) {
        size_t time = --end;
        Paths current = item_.beta(time % 2);
        Paths prefix = replay.prefix(begin, time);
        status = row(time, prefix, future, current, likelihood);
        if (status != Status::ok) {
          return status;
        }
        future = current;
      }
    }
    return features_.finish(metrics_);
  }

private:
  const Example& item_;
  const Model& model_;
  const Config& config_;
  Metrics& metrics_;
  FeatureGradient features_;
  double scale_;

  Status posterior(size_t at, const Edges& edges) const {
    if (!model_.has(AIGPU_RNNT_POSTERIOR)) {
      return Status::ok;
    }
    Status status = item_.data.write(BlankPosterior, at, edges.p_blank, metrics_);
    return status == Status::ok
         ? item_.data.write(LabelPosterior, at, edges.p_label, metrics_) : status;
  }

  Status padding(size_t time, size_t start) const {
    if (!model_.has(AIGPU_RNNT_POSTERIOR) && !model_.requests(AIGPU_RNNT_D_SCORES)) {
      return Status::ok;
    }
    for (size_t u = start; u < model_.columns(); ++u) {
      size_t at = item_.cell(time, u);
      Status status = posterior(at, Edges{});
      if (status != Status::ok) {
        return status;
      }
      if (model_.requests(AIGPU_RNNT_D_SCORES)) {
        for (size_t i = 0; i < config_.classes; ++i) {
          status = item_.data.write(DScores, at * config_.classes + i, 0, metrics_);
          if (status != Status::ok) {
            return status;
          }
        }
      }
    }
    return Status::ok;
  }

  Status row(size_t time, Paths prefix, Paths future, Paths current, Path likelihood) {
    features_.begin_row();
    Path right;
    for (size_t pos = current.count; pos; --pos) {
      size_t u = pos - 1;
      Cell cell(item_, time, u);
      Status status = cell.evaluate(true);
      if (status != Status::ok) {
        return status;
      }
      Edges edges;
      status = edges.evaluate(cell, future.get(u), right, prefix.get(u), likelihood);
      if (status != Status::ok) {
        return status;
      }
      right = edges.future;
      current.set(u, right);
      size_t at = item_.cell(time, u);
      status = posterior(at, edges);
      if (status == Status::ok && model_.transpose()) {
        status = transpose(cell, edges, at, u);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    Status status = padding(time, current.count);
    return status == Status::ok ? features_.end_row(time, metrics_) : status;
  }

  Status transpose(const Cell& cell, const Edges& edges, size_t at, size_t position) {
    features_.begin_cell();
    bool center = model_.normalized() && cell.norm.log_mass < .6931471805599453;
    Total remainder;
    for (size_t i = 0; i < config_.classes; ++i) {
      if (center && i == cell.norm.column) {
        continue;
      }
      double derivative;
      Status status = edges.gradient(config_, cell, i, derivative);
      if (status != Status::ok) {
        return status;
      }
      remainder.add(derivative);
      status = write(cell, at, i, derivative);
      if (status != Status::ok) {
        return status;
      }
    }
    if (center) {
      Status status = write(cell, at, cell.norm.column, -remainder.value());
      if (status != Status::ok) {
        return status;
      }
    }
    return features_.end_cell(position);
  }

  Status write(const Cell& cell, size_t at, size_t symbol, double derivative) {
    double factor = cell.slope(symbol);
    double class_slope = scale_ * factor * derivative;
    double score_slope = class_slope * config_.scale;
    if (!__builtin_isfinite(score_slope)) {
      return Status::overflow;
    }
    double reference = model_.features() ? cell.slope(cell.norm.column) : factor;
    double difference = model_.features() ? cell.slope_change(symbol) : 0;
    double seed = scale_ * config_.scale * derivative;
    features_.add(symbol, cell.norm.column, class_slope, score_slope,
                  seed * kernels::minimum(factor, reference), seed * difference, difference > 0);
    if (model_.requests(AIGPU_RNNT_D_SCORES)) {
      return item_.data.write(DScores, at * config_.classes + symbol, score_slope, metrics_);
    }
    return Status::ok;
  }
};

struct Reverse {
  static bool required(const Model& model) {
    return model.reverse();
  }

  static size_t tasks(const Model& model) {
    return model.config.batches;
  }

  static size_t elements(const Model& model) {
    return model.count(BlankPosterior) + model.count(LabelPosterior)
         + model.count(DScores) + model.count(DEncoder) + model.count(DPredictor);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    for (size_t b = range.begin; b < range.end; ++b) {
      Example item(data, b);
      Status status = item.open();
      if (status == Status::ok) {
        status = Backward(item, metrics).run();
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Reverse = batch::Pass<Model, detail::Reverse>;

} // namespace aigpu::dnn::rnnt
