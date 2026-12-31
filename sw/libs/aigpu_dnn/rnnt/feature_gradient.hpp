// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "example.hpp"

namespace aigpu::dnn::rnnt::detail {

/// The reverse traversal visits every prediction position in a time
/// row before moving back one frame. A rolling encoder accumulator
/// and a persistent table for the predictor suffice for the transpose.
class FeatureGradient {
public:
  explicit FeatureGradient(const Example& item)
      : item_(item), config_(item.config), hidden_(item.partials(HiddenAdjoint)),
        encoder_(item.partials(EncoderRow)), predictor_(item.partials(PredictorRows)),
        projection_(item.partials(ProjectionPartials)), shift_(item.partials(JointPartials)),
        bias_(item.partials(ClassPartials)) {}

  FeatureGradient(const Example&&) = delete;

  void initialize() {
    predictor_.clear();
    projection_.clear();
    shift_.clear();
    bias_.clear();
  }

  void begin_row() {
    encoder_.clear();
  }

  void begin_cell() {
    hidden_.clear();
  }

  void add(size_t symbol, size_t anchor, double class_slope, double projection_slope,
           double common_slope, double slope_change, bool larger) {
    if (bias_.data) {
      Total sum = bias_.get(symbol);
      sum.add(class_slope);
      bias_.set(symbol, sum);
    }
    if (!hidden_.data && !projection_.data) {
      return;
    }
    size_t first = symbol * config_.hidden;
    size_t origin = anchor * config_.hidden;
    auto weights = item_.data.source(Projection);
    Sums activations = item_.partials(Activations);
    for (size_t h = 0; h < config_.hidden; ++h) {
      if (hidden_.data && symbol != anchor) {
        // Softmax is invariant to a common shift before normalization.
        // Subtract the anchor's effective projection analytically. Use
        // the smaller cap slope on the weight difference and charge
        // the slope difference to the other row.
        double weight = weights[first + h];
        double base = weights[origin + h];
        Total delta = ctc::difference({weight, 0}, {base, 0});
        hidden_.multiply(h, delta.high, common_slope);
        hidden_.multiply(h, delta.low, common_slope);
        hidden_.multiply(h, larger ? weight : base, slope_change);
      }
      if (projection_.data) {
        auto a = activations.get(h);
        projection_.multiply(first + h, a.high, projection_slope);
        projection_.multiply(first + h, a.low, projection_slope);
      }
    }
  }

  Status end_cell(size_t position) {
    if (!hidden_.data) {
      return Status::ok;
    }
    auto* slopes = item_.slab(Slopes);
    for (size_t h = 0; h < config_.hidden; ++h) {
      auto total = hidden_.get(h);
      if (!total.valid() || !__builtin_isfinite(slopes[h])) {
        return Status::overflow;
      }
      auto accumulate = [&](const Sums& output, size_t index) {
        if (output.data) {
          output.multiply(index, total.high, slopes[h]);
          output.multiply(index, total.low, slopes[h]);
        }
      };
      accumulate(shift_, h);
      accumulate(encoder_, h);
      accumulate(predictor_, position * config_.hidden + h);
    }
    return Status::ok;
  }

  Status end_row(size_t time, Metrics& metrics) const {
    size_t start = item_.row(time) * config_.hidden;
    for (size_t i = 0; i < encoder_.count; ++i) {
      Status status = item_.data.write(DEncoder, start + i, encoder_.get(i).value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  Status finish(Metrics& metrics) const {
    size_t start = item_.index * predictor_.count;
    for (size_t i = 0; i < predictor_.count; ++i) {
      Status status = item_.data.write(DPredictor, start + i, predictor_.get(i).value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  const Example& item_;
  const Config& config_;
  Sums hidden_;
  Sums encoder_;
  Sums predictor_;
  Sums projection_;
  Sums shift_;
  Sums bias_;
};

} // namespace aigpu::dnn::rnnt::detail
