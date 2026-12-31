// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "backward.hpp"

namespace aigpu::dnn::soft_dtw {

namespace detail {

/// Example-local partials are unweighted. Apply the complete
/// upstream and normalization exactly once, then reduce in batch
/// order. Unmatched pairs contribute zero to every requested field.
struct Reduce {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.losses() + model.count(DWeights) + model.count(DMetric)
         + model.count(DGaps) + model.count(DGamma);
  }

  static size_t elements(const Model& model) {
    return tasks(model);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    size_t weights = data.model.losses();
    size_t metric = weights+data.model.count(DWeights);
    size_t gaps = metric+data.model.count(DMetric);
    size_t gamma = gaps+data.model.count(DGaps);
    for (size_t i = range.begin; i < range.end; ++i) {
      Status status;
      if (i < weights) {
        status = objective(data, i, false, metrics);
      } else if (i < metric) {
        status = objective(data, i-weights, true, metrics);
      } else if (i < gaps) {
        status = parameter(data, MetricSums, DMetric, i-metric, metrics);
      } else if (i < gamma) {
        status = parameter(data, GapSums, DGaps, i-gaps, metrics);
      } else {
        status = parameter(data, GammaSums, DGamma, 0, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  static Status objective(const Data& data, size_t index, bool derivative, Metrics& metrics) {
    bool single = derivative || data.model.config.reduction == AIGPU_DTW_ROWS;
    size_t first = single ? index : 0;
    size_t stop = single ? index+1 : data.model.config.batches;
    Total sum;
    for (size_t b = first; b < stop; ++b) {
      Sequence example(data, b);
      auto status = example.open_example();
      Cost cost;
      if (status == Status::ok) {
        status = Cost::load(example.block(Costs), cost);
      }
      if (status != Status::ok) {
        return status;
      }
      double factor = derivative ? example.upstream() : example.weight()/example.divisor();
      sum.merge(scaled(cost.value, factor));
    }
    return data.write(derivative ? DWeights : Loss, index, sum.value(), metrics);
  }

  static Status parameter(const Data& data, size_t source, size_t result,
                          size_t index, Metrics& metrics) {
    Total sum;
    for (size_t b = 0; b < data.model.config.batches; ++b) {
      Sequence example(data, b);
      auto status = example.open_example();
      if (status != Status::ok) {
        return status;
      }
      auto part = example.sums(source).get(index);
      sum.merge(scaled(part, example.upstream()*example.weight()));
    }
    return data.write(result, index, sum.value(), metrics);
  }
};

} // namespace detail

using Forward = batch::Pass<Model, detail::Forward>;
using Backward = batch::Pass<Model, detail::Backward>;
using Reduce = batch::Pass<Model, detail::Reduce>;

} // namespace aigpu::dnn::soft_dtw
