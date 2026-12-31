// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reduce.hpp"
#include "../ctc/indexed.hpp"

namespace aigpu::dnn::pcen {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Forward& pass) {
  return {"aigpu_pcen_forward", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Reverse& pass) {
  return {"aigpu_pcen_reverse", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Reduce& pass) {
  return {"aigpu_pcen_reduce", pass.tasks(), Stage::reduce};
}

struct Interface {
  using Arrays = aigpu_pcen_arrays;
  using Sizes = aigpu_pcen_sizes;

  static void describe(const Model& model, const Plan& layout, Sizes& sizes) {
    sizes.signal_elements = model.count(Input);
    sizes.state_elements = model.count(Final);
    sizes.parameter_elements = 0;
    for (size_t i = Smoothing; i <= Epsilon; ++i) {
      sizes.parameter_elements += model.count(i);
    }
    sizes.output_elements = model.count(Result);
    sizes.checkpoint_rows = model.checkpoints();
    sizes.checkpoint_bytes = layout.section(Checkpoints).bytes;
    sizes.replay_bytes = layout.section(Replay).bytes;
    sizes.recurrence_bytes = layout.section(ParameterSums).offset - layout.section(Current).offset;
    sizes.partial_bytes = layout.section(ParameterSums).bytes;
  }

  static batch::Arguments<Model> arguments(const Arrays& a) {
    return {{a.result, a.final_state, a.trace, a.d_input, a.d_reference, a.d_initial,
             a.d_smoothing, a.d_strength, a.d_bias, a.d_exponent, a.d_epsilon},
            {a.input, a.reference, a.initial, a.smoothing, a.strength, a.bias,
             a.exponent, a.epsilon, a.upstream, a.final_upstream},
            {ctc::bytes(a.lengths), ctc::bytes(a.reset)}};
  }

  template <typename Backend>
  static batch::Outcome evaluate(Backend& backend, const Data& data) {
    return batch::program<detail::Forward, detail::Reverse, detail::Reduce>(backend, data);
  }

  static Status publish(const batch::Binding<Model>& bound, Buffer staging, const Arrays&) {
    return bound.publish(staging);
  }
};

using Bridge = ctc::Indexed<Model, Interface>;

} // namespace aigpu::dnn::pcen
