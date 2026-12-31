// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "backward.hpp"
#include "forward.hpp"
#include "../../aigpu_blas/engine.hpp"

namespace aigpu::dnn::causal {

using blas::device::Invocation;
using blas::device::Stage;

inline Invocation invocation(const Index& op) {
  return {"aigpu_causal_index", op.tasks(), Stage::reduce};
}

inline Invocation invocation(const Precompute& op) {
  return {"aigpu_causal_prepare", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const Forward& op) {
  return {"aigpu_causal_forward", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const InputGradient& op) {
  return {"aigpu_causal_transpose", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const FilterGradient& op) {
  return {"aigpu_causal_parameters", op.tasks(), Stage::reduce};
}

template <typename Backend>
blas::device::Outcome execute(Backend& backend, const Data& data) {
  const Model& model = data.model;
  blas::device::Outcome outcome;
  if (model.indexed()) {
    outcome = backend.run(Index{data});
  }
  if (outcome.success() && model.cache()) {
    outcome = backend.run(Precompute{data});
  }
  if (outcome.success()) {
    outcome = backend.run(Forward{data});
  }
  if (outcome.success() && model.reverse()) {
    outcome = backend.run(InputGradient{data});
  }
  if (outcome.success() && model.parameters()) {
    outcome = backend.run(FilterGradient{data});
  }
  return outcome;
}

} // namespace aigpu::dnn::causal
