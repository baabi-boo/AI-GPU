// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reverse.hpp"

namespace aigpu::dnn::rnnt {

namespace detail {

/// Parameter cells are reduced independently in a fixed batch order.
/// Forward-only and sample-weight-only uses share the loss reducer.
struct Reduce {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.count(Loss) + model.count(DWeights) + model.count(DProjection)
         + model.count(DJoint) + model.count(DBias);
  }

  static size_t elements(const Model& model) {
    return tasks(model);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    size_t weights = data.model.count(Loss);
    size_t projection = weights + data.model.count(DWeights);
    size_t joint = projection + data.model.count(DProjection);
    size_t classes = joint + data.model.count(DJoint);
    for (size_t i = range.begin; i < range.end; ++i) {
      Status status;
      if (i < weights) {
        status = loss(data, i, false, metrics);
      } else if (i < projection) {
        status = loss(data, i - weights, true, metrics);
      } else if (i < joint) {
        status = parameter(data, ProjectionPartials, DProjection, i - projection, metrics);
      } else if (i < classes) {
        status = parameter(data, JointPartials, DJoint, i - joint, metrics);
      } else {
        status = parameter(data, ClassPartials, DBias, i - classes, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  static Status loss(const Data& data, size_t at, bool derivative, Metrics& metrics) {
    bool single = derivative || data.model.config.reduction == AIGPU_CTC_ROWS;
    size_t first = single ? at : 0;
    size_t end = single ? at + 1 : data.model.config.batches;
    Total sum;
    for (size_t b = first; b < end; ++b) {
      Example item(data, b);
      Status status = item.open();
      Path likelihood;
      if (status == Status::ok) {
        status = item.read(likelihood);
      }
      if (status != Status::ok) {
        return status;
      }
      if (likelihood.reachable()) {
        double factor = derivative ? item.upstream() : item.weight() / item.divisor();
        ffn::multiply(sum, -factor, likelihood.log.high);
        ffn::multiply(sum, -factor, likelihood.log.low);
      }
    }
    return data.write(derivative ? DWeights : Loss, at, sum.value(), metrics);
  }

  static Status parameter(const Data& data, size_t partials, size_t result, size_t index,
                          Metrics& metrics) {
    Total sum;
    for (size_t b = 0; b < data.model.config.batches; ++b) {
      auto source = Example(data, b).partials(partials);
      sum.merge(source.get(index));
    }
    return data.write(result, index, sum.value(), metrics);
  }
};

} // namespace detail

using Reduce = batch::Pass<Model, detail::Reduce>;

} // namespace aigpu::dnn::rnnt
