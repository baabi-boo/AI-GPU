// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "process.hpp"
#include "../ctc/indexed.hpp"

namespace aigpu::dnn::stft {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Prepare& op) {
  return {"aigpu_stft_prepare", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const Process& op) {
  return {"aigpu_stft_process", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const Reduce& op) {
  return {"aigpu_stft_reduce", op.tasks(), Stage::reduce};
}

struct Interface {
  using Arrays = aigpu_stft_arrays;
  using Sizes = aigpu_stft_sizes;

  static void describe(const Model& model, const Plan& plan, Sizes& sizes) {
    sizes.frames = model.frames();
    sizes.bins = model.bins();
    sizes.transform_size = model.transform().extent;
    sizes.signal_elements = model.signal();
    sizes.spectrum_elements = model.spectrum();
    sizes.input_elements = model.input();
    sizes.output_elements = model.output();
    sizes.upstream_elements = model.count(Upstream);
    sizes.table_bytes = plan.section(Spectrum).offset;
    sizes.transform_bytes = plan.section(Spectrum).bytes;
    sizes.overlap_bytes = plan.workspace() - plan.section(Overlap).offset;
  }

  static batch::Arguments<Model> arguments(const Arrays& a) {
    return {{a.output, a.d_input, a.d_window, a.envelope},
            {a.input, a.coefficients, a.upstream}, {ctc::bytes(a.lengths)}};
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

} // namespace aigpu::dnn::stft
