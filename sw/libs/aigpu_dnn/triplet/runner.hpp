// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reverse.hpp"
#include "../ctc/indexed.hpp"

namespace aigpu::dnn::triplet {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Prepare& pass) {
  return {"aigpu_triplet_prepare", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Select& pass) {
  return {"aigpu_triplet_select", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Objective& pass) {
  return {"aigpu_triplet_objective", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const Reverse& pass) {
  return {"aigpu_triplet_reverse", pass.tasks(), Stage::multiply};
}

struct Interface {
  using Arrays = aigpu_triplet_arrays;
  using Sizes = aigpu_triplet_sizes;

  static void describe(const Model& model, const Plan& layout, Sizes& sizes) {
    sizes.input_elements = model.count(Input);
    sizes.margin_elements = model.count(Margin);
    sizes.label_elements = model.count(Labels);
    sizes.tuple_elements = model.count(Tuples);
    sizes.report_elements = model.count(Report);
    sizes.normalization_bytes = layout.section(Normalizers).bytes;
    sizes.selection_bytes = layout.section(Selected).bytes + layout.section(Multiplier).bytes;
    sizes.incidence_bytes = layout.section(Components).offset - layout.section(Boundaries).offset;
    sizes.adjoint_bytes = layout.section(Components).bytes;
  }

  static batch::Arguments<Model> arguments(const Arrays& a) {
    return {{a.loss, a.report, a.d_input, a.d_metric, a.d_weights, a.d_margin},
            {a.input, a.margin, a.metric, a.weights, a.upstream},
            {ctc::bytes(a.labels), ctc::bytes(a.groups), ctc::bytes(a.tuples)}};
  }

  template <typename Backend>
  static batch::Outcome evaluate(Backend& backend, const Data& data) {
    return batch::program<detail::Prepare, detail::Select, detail::Objective,
                          detail::Reverse>(backend, data);
  }

  static Status publish(const batch::Binding<Model>& bound, Buffer staging, const Arrays&) {
    return bound.publish(staging);
  }
};

using Bridge = ctc::Indexed<Model, Interface>;

} // namespace aigpu::dnn::triplet
