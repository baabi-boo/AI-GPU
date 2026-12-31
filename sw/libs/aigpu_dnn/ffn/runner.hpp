// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "backward.hpp"
#include "forward.hpp"
#include "normalization.hpp"
#include "../../aigpu_blas/engine.hpp"

namespace aigpu::dnn::ffn {

using blas::device::Invocation;
using blas::device::Stage;

inline Invocation invocation(const Prepare& op) {
  return {"aigpu_ffn_prepare", op.tasks(), Stage::reduce};
}

inline Invocation invocation(const Expansion& op) {
  return {"aigpu_ffn_expand", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const Output& op) {
  return {"aigpu_ffn_contract", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const DownGradient& op) {
  return {"aigpu_ffn_down_gradient", op.tasks(), Stage::reduce};
}

inline Invocation invocation(const HiddenGradient& op) {
  return {"aigpu_ffn_hidden_gradient", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const ExpandGradient& op) {
  return {"aigpu_ffn_expand_gradient", op.tasks(), Stage::reduce};
}

inline Invocation invocation(const InputGradient& op) {
  return {"aigpu_ffn_input_gradient", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const Restore& op) {
  return {"aigpu_ffn_restore", op.tasks(), Stage::reduce};
}

inline Invocation invocation(const AffineGradient& op) {
  return {"aigpu_ffn_affine_gradient", op.tasks(), Stage::reduce};
}

/// The final projection's weight gradients must finish reading Hidden
/// before a checkpointed pullback repurposes that plane. Each call to
/// the backend completes its entire grid before the next call starts.
template <typename Backend>
blas::device::Outcome execute(Backend& backend, const Data& data) {
  const auto& model = data.model;
  blas::device::Outcome outcome;
  if (model.transform()) {
    outcome = backend.run(Prepare{data});
  }
  if (outcome.success()) {
    outcome = backend.run(Expansion{data});
  }
  if (outcome.success()) {
    outcome = backend.run(Output{data});
  }
  if (outcome.success() && model.last_parameters()) {
    outcome = backend.run(DownGradient{data});
  }
  if (outcome.success() && model.hidden_gradient()) {
    outcome = backend.run(HiddenGradient{data});
  }
  if (outcome.success() && model.first_parameters()) {
    outcome = backend.run(ExpandGradient{data});
  }
  if (outcome.success() && model.feature_gradient()) {
    outcome = backend.run(InputGradient{data});
  }
  if (outcome.success() && Normalize<true>::required(model)) {
    outcome = backend.run(Restore{data});
  }
  if (outcome.success() && model.affine_gradient()) {
    outcome = backend.run(AffineGradient{data});
  }
  return outcome;
}

} // namespace aigpu::dnn::ffn
