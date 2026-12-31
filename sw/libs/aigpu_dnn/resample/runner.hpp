// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "process.hpp"
#include "../ctc/indexed.hpp"

namespace aigpu::dnn::resample {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Prepare& op) {
  return {"aigpu_resample_prepare", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const Process& op) {
  return {"aigpu_resample_process", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const Reduce& op) {
  return {"aigpu_resample_reduce", op.tasks(), Stage::reduce};
}

struct Interface {
  using Arrays = aigpu_resample_arrays;
  using Sizes = aigpu_resample_sizes;

  static void describe(const Model& model, const Plan& plan, Sizes& sizes) {
    auto grid = model.grid();
    sizes.up = grid.up;
    sizes.down = grid.down;
    sizes.radius = grid.radius;
    sizes.taps = grid.taps;
    sizes.phases = grid.phases;
    sizes.total_samples = grid.outputs(model.config.samples);
    sizes.selected_samples = grid.count;
    sizes.input_elements = model.count(Input);
    sizes.result_elements = model.count(Result);
    sizes.upstream_elements = model.count(Upstream);
    sizes.coefficient_bytes = plan.section(Coefficients).bytes;
    sizes.transpose_bytes = plan.section(InputSums).bytes;
    sizes.partial_bytes = plan.section(PartialsSlot).bytes;
  }

  static batch::Arguments<Model> arguments(const Arrays& a) {
    return {{a.result, a.d_input, a.d_delays, a.d_rolloff, a.d_beta},
            {a.input, a.delays, a.upstream}, {ctc::bytes(a.lengths)}};
  }

  template <typename Backend>
  static batch::Outcome evaluate(Backend& backend, const Data& data) {
    return batch::program<detail::Prepare, detail::Process, detail::Reduce>(backend, data);
  }

  static Status publish(const batch::Binding<Model>& bound, Buffer staging, const Arrays&) {
    return bound.publish(staging);
  }
};

using Bridge = ctc::Indexed<Model, Interface>;

} // namespace aigpu::dnn::resample
