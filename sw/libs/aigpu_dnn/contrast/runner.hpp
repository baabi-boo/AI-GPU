// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reduce.hpp"
#include "../ctc/indexed.hpp"

namespace aigpu::dnn::contrast {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Prepare& pass) {
  return {"aigpu_contrast_prepare", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Forward& pass) {
  return {"aigpu_contrast_forward", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Objective& pass) {
  return {"aigpu_contrast_objective", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const Reverse& pass) {
  return {"aigpu_contrast_reverse", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Reduce& pass) {
  return {"aigpu_contrast_reduce", pass.tasks(), Stage::reduce};
}

struct Interface {
  using Arrays = aigpu_contrast_arrays;
  using Sizes = aigpu_contrast_sizes;

  static void describe(const Model& model, const Plan& layout, Sizes& sizes) {
    sizes.left_elements = model.count(Left);
    sizes.right_elements = model.count(Right);
    sizes.rows = model.rows();
    sizes.pairs = model.pairs();
    sizes.statistics_elements = model.count(Statistics);
    sizes.normalization_bytes = layout.section(Normalizers).bytes;
    sizes.partition_bytes = layout.section(Partitions).bytes + layout.section(Factors).bytes;
    sizes.adjoint_bytes = layout.section(VectorSums).bytes;
    sizes.partial_bytes = layout.section(ScaleSums).bytes + layout.section(MetricSums).bytes;
  }

  static batch::Arguments<Model> arguments(const Arrays& a) {
    return {{a.loss, a.statistics, a.d_left, a.d_right, a.d_scale, a.d_metric,
             a.d_left_bias, a.d_right_bias, a.d_left_weight, a.d_right_weight},
            {a.left, a.right, a.scale, a.metric, a.left_bias, a.right_bias, a.left_weight,
             a.right_weight, a.upstream},
            {ctc::bytes(a.left_ids), ctc::bytes(a.right_ids)}};
  }

  template <typename Backend>
  static batch::Outcome evaluate(Backend& backend, const Data& data) {
    return batch::program<detail::Prepare, detail::Forward, detail::Objective,
                          detail::Reverse, detail::Reduce>(backend, data);
  }

  static Status publish(const batch::Binding<Model>& bound, Buffer staging, const Arrays&) {
    return bound.publish(staging);
  }
};

using Bridge = ctc::Indexed<Model, Interface>;

} // namespace aigpu::dnn::contrast
