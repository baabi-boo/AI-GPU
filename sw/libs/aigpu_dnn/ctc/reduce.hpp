// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "forward.hpp"
#include "reverse.hpp"

namespace aigpu::dnn::ctc {

namespace detail {

/// Disjoint final destinations. Fixed batch order keeps reductions
/// independent of the worker count and alpha replay schedule.
struct Reduce {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.count(Loss) + model.count(WeightGradient) + model.count(BiasGradient);
  }

  static size_t elements(const Model& model) {
    return tasks(model);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    size_t first = data.model.count(Loss);
    size_t second = first + data.model.count(WeightGradient);
    for (size_t i = range.begin; i < range.end; ++i) {
      Status status;
      if (i < first) {
        status = loss(data, i, metrics);
      } else if (i < second) {
        status = weight(data, i - first, metrics);
      } else {
        status = bias(data, i - second, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  static Status loss(const Data& data, size_t index, Metrics& metrics) {
    const auto& c = data.model.config;
    bool row = c.reduction == AIGPU_CTC_ROWS;
    size_t first = row ? index : 0;
    size_t stop = row ? first + 1 : c.batches;
    Total sum;
    for (size_t b = first; b < stop; ++b) {
      Trace trace(data, b);
      Status status = trace.open();
      if (status != Status::ok) {
        return status;
      }
      Path result;
      status = trace.read(result);
      if (status != Status::ok) {
        return status;
      }
      if (result.reachable()) {
        double multiplier = -trace.factor() * trace.weight();
        ffn::multiply(sum, result.log.high, multiplier);
        ffn::multiply(sum, result.log.low, multiplier);
      }
    }
    return data.write(Loss, index, sum.value(), metrics);
  }

  static Status weight(const Data& data, size_t item, Metrics& metrics) {
    Trace trace(data, item);
    Status status = trace.open();
    if (status != Status::ok) {
      return status;
    }
    Path result;
    status = trace.read(result);
    if (status != Status::ok) {
      return status;
    }
    double value = result.reachable() ? -result.log.value() * trace.upstream() : 0;
    return data.write(WeightGradient, item, value, metrics);
  }

  static Status bias(const Data& data, size_t column, Metrics& metrics) {
    const auto& c = data.model.config;
    Total sum;
    for (size_t b = 0; b < c.batches; ++b) {
      auto parts = Trace(data, b).bias();
      sum.merge(parts.get(column).log);
    }
    return data.write(BiasGradient, column, sum.value(), metrics);
  }
};

} // namespace detail

using Reduce = batch::Pass<Model, detail::Reduce>;

} // namespace aigpu::dnn::ctc
