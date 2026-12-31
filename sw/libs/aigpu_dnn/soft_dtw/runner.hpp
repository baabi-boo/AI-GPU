// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reduce.hpp"
#include "../ctc/indexed.hpp"

namespace aigpu::dnn::soft_dtw {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Forward& pass) {
  return {"aigpu_soft_dtw_forward", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Backward& pass) {
  return {"aigpu_soft_dtw_backward", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Reduce& pass) {
  return {"aigpu_soft_dtw_reduce", pass.tasks(), Stage::reduce};
}

struct Interface {
  using Arrays = aigpu_soft_dtw_arrays;
  using Sizes = aigpu_soft_dtw_sizes;

  static void describe(const Model& model, const Plan& layout, Sizes& sizes) {
    sizes.left_elements = model.count(Left);
    sizes.right_elements = model.count(Right);
    sizes.cells = model.cells();
    sizes.loss_elements = model.losses();
    sizes.alignment_elements = model.count(Alignment);
    sizes.rolling_bytes = layout.section(Branches).offset;
    sizes.transition_bytes = layout.section(Branches).bytes;
    sizes.adjoint_bytes = layout.section(MetricSums).offset - layout.section(LeftSums).offset;
    sizes.partial_bytes = layout.workspace()-layout.section(MetricSums).offset;
  }

  static batch::Arguments<Model> arguments(const Arrays& a) {
    return {{a.loss, a.alignment, a.d_left, a.d_right, a.d_metric, a.d_gaps, a.d_weights, a.d_gamma},
            {a.left, a.right, a.gamma, a.metric, a.gaps, a.weights, a.upstream},
            {ctc::bytes(a.left_lengths), ctc::bytes(a.right_lengths), ctc::bytes(a.mask)}};
  }

  template <typename Backend>
  static batch::Outcome evaluate(Backend& backend, const Data& data) {
    return batch::program<detail::Forward, detail::Backward, detail::Reduce>(backend, data);
  }

  static Status publish(const batch::Binding<Model>& bound, Buffer staging, const Arrays&) {
    return bound.publish(staging);
  }
};

using Bridge = ctc::Indexed<Model, Interface>;

} // namespace aigpu::dnn::soft_dtw
