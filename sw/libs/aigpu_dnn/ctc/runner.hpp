// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reduce.hpp"
#include "indexed.hpp"

namespace aigpu::dnn::ctc {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Forward& pass) {
  return {"aigpu_ctc_forward", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Reverse& pass) {
  return {"aigpu_ctc_reverse", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Reduce& pass) {
  return {"aigpu_ctc_reduce", pass.tasks(), Stage::reduce};
}

struct Interface {
  using Arrays = aigpu_ctc_arrays;
  using Sizes = aigpu_ctc_sizes;

  static void describe(const Model& model, const Plan& plan, Sizes& sizes) {
    auto length = [&](size_t slot) {
      return plan.section(slot).bytes;
    };
    sizes.score_elements = model.count(Scores);
    sizes.target_elements = model.count(Targets);
    sizes.loss_elements = model.count(Loss);
    sizes.upstream_elements = model.count(Upstream);
    sizes.states = model.states();
    sizes.checkpoint_rows = model.checkpoints();
    sizes.score_record_bytes = length(Normalizers);
    sizes.forward_bytes = length(Alpha) + length(Checkpoints) + length(Likelihood);
    sizes.reverse_bytes = length(Beta) + length(Branch) + length(BiasPartials);
  }

  static batch::Arguments<Model> arguments(const Arrays& a) {
    return {{a.loss, a.posterior, a.d_scores, a.d_weights, a.d_bias},
            {a.scores, a.weights, a.bias, a.upstream},
            {bytes(a.targets), bytes(a.input_lengths), bytes(a.target_lengths),
             bytes(a.first), bytes(a.stop)}};
  }

  template <typename Backend>
  static batch::Outcome evaluate(Backend& backend, const Data& data) {
    return batch::program<detail::Forward, detail::Reverse, detail::Reduce>(backend, data);
  }

  static Status publish(const batch::Binding<Model>& bound, Buffer staging, const Arrays&) {
    return bound.publish(staging);
  }
};

using Bridge = Indexed<Model, Interface>;

} // namespace aigpu::dnn::ctc
