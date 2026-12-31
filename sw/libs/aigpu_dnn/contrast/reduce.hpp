// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "adjoint.hpp"

namespace aigpu::dnn::contrast {

namespace detail {

struct Reverse {
  static bool required(const Model& model) {
    return model.reverse();
  }

  static size_t tasks(const Model& model) {
    return model.rows();
  }

  static size_t elements(const Model& model) {
    return model.count(DLeft) + model.count(DRight)
         + model.count(DLeftBias) + model.count(DRightBias);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    for (size_t i = range.begin; i < range.end; ++i) {
      auto status = Adjoint(data, Index::at(data.model, i)).run(metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct Reduce {
  static bool required(const Model& model) {
    return model.wants(AIGPU_CONTRAST_D_SCALE | AIGPU_CONTRAST_D_METRIC);
  }

  static size_t tasks(const Model& model) {
    return model.count(DMetric) + model.count(DScale);
  }

  static size_t elements(const Model& model) {
    return tasks(model);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& model = data.model;
    for (size_t i = range.begin; i < range.end; ++i) {
      bool metric = i < model.count(DMetric);
      auto source = data.temporary(metric ? MetricSums : ScaleSums);
      size_t width = metric ? model.config.features : 1;
      size_t index = metric ? i : 0;
      Total sum;
      for (size_t j = 0; j < model.rows(); ++j) {
        size_t here = 2*(j*width+index);
        sum.merge({source[here], source[here+1]});
      }
      auto status = data.write(metric ? DMetric : DScale, index, sum.value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Prepare = batch::Pass<Model, detail::Prepare>;
using Forward = batch::Pass<Model, detail::Forward>;
using Objective = batch::Pass<Model, detail::Objective>;
using Reverse = batch::Pass<Model, detail::Reverse>;
using Reduce = batch::Pass<Model, detail::Reduce>;

} // namespace aigpu::dnn::contrast
