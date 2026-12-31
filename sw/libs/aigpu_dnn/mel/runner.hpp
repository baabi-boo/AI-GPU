// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "process.hpp"
#include "../ctc/indexed.hpp"

namespace aigpu::dnn::mel {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Prepare& op) {
  return {"aigpu_mel_prepare", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const Process& op) {
  return {"aigpu_mel_process", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const FilterGradient& op) {
  return {"aigpu_mel_filter_gradient", op.tasks(), Stage::reduce};
}

struct Interface {
  using Arrays = aigpu_mel_arrays;
  using Sizes = aigpu_mel_sizes;

  static void describe(const Model& model, const Plan& plan, Sizes& sizes) {
    sizes.bins = model.bins();
    sizes.channels = model.channels();
    sizes.input_elements = model.count(Input);
    sizes.filter_elements = model.count(Filter);
    sizes.result_elements = model.count(Result);
    sizes.upstream_elements = model.count(Upstream);
    sizes.bank_elements = model.count(Bank);
    sizes.table_bytes = plan.section(Energies).offset;
    sizes.energy_bytes = plan.section(Static).offset - sizes.table_bytes;
    sizes.feature_bytes = plan.section(Adjoint).offset - plan.section(Static).offset;
    sizes.adjoint_bytes = plan.workspace() - plan.section(Adjoint).offset;
  }

  static batch::Arguments<Model> arguments(const Arrays& a) {
    return {{a.result, a.d_input, a.d_filter, a.bank},
            {a.input, a.filter, a.upstream}, {ctc::bytes(a.lengths)}};
  }

  template <typename Backend>
  static batch::Outcome evaluate(Backend& backend, const Data& data) {
    return batch::program<detail::Prepare, detail::Process, detail::FilterGradient>(backend, data);
  }

  static Status publish(const batch::Binding<Model>& bound, Buffer staging, const Arrays&) {
    return bound.publish(staging);
  }
};

using Bridge = ctc::Indexed<Model, Interface>;

} // namespace aigpu::dnn::mel
