// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reduce.hpp"
#include "../ctc/indexed.hpp"

namespace aigpu::dnn::rnnt {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Forward& pass) {
  return {"aigpu_rnnt_forward", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Reverse& pass) {
  return {"aigpu_rnnt_reverse", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Reduce& pass) {
  return {"aigpu_rnnt_reduce", pass.tasks(), Stage::reduce};
}

struct Interface {
  using Arrays = aigpu_rnnt_arrays;
  using Sizes = aigpu_rnnt_sizes;

  static void describe(const Model& model, const Plan& layout, Sizes& sizes) {
    sizes.cells = model.cells();
    sizes.score_elements = model.count(Scores);
    sizes.encoder_elements = model.count(Encoder);
    sizes.predictor_elements = model.count(Predictor);
    sizes.projection_elements = model.count(Projection);
    sizes.target_elements = model.count(Targets);
    sizes.loss_elements = model.count(Loss);
    sizes.upstream_elements = model.count(Upstream);
    sizes.checkpoint_rows = model.checkpoints();
    sizes.lattice_bytes = layout.section(Activations).offset;
    sizes.joint_bytes = layout.section(HiddenAdjoint).offset - sizes.lattice_bytes;
    sizes.adjoint_bytes = layout.workspace() - layout.section(HiddenAdjoint).offset;
  }

  static batch::Arguments<Model> arguments(const Arrays& a) {
    return {{a.loss, a.blank_posterior, a.label_posterior, a.d_scores, a.d_encoder,
             a.d_predictor, a.d_projection, a.d_joint_bias, a.d_bias, a.d_weights},
            {a.scores, a.encoder, a.predictor, a.projection, a.joint_bias, a.bias,
             a.weights, a.upstream},
            {ctc::bytes(a.targets), ctc::bytes(a.input_lengths), ctc::bytes(a.target_lengths),
             ctc::bytes(a.first), ctc::bytes(a.stop)}};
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

} // namespace aigpu::dnn::rnnt
