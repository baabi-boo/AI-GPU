// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "projection.hpp"
#include "../engine.hpp"

namespace aigpu::blas::weights {

using device::Invocation;
using device::Stage;
using device::Outcome;

inline Invocation invocation(const Prepare& op) {
  return {"aigpu_weights_prepare", op.tasks(), Stage::quantize};
}

inline Invocation invocation(const Split& op) {
  return {"aigpu_weights_split", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const Forward& op) {
  return {"aigpu_weights_forward", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const Pullback& op) {
  return {"aigpu_weights_pullback", op.tasks(), Stage::reduce};
}

template <typename Backend>
Outcome execute(Backend& backend, const Data& data, Buffer image) {
  Outcome outcome;
  if (data.model.precast()) {
    outcome = backend.run(Prepare{data, image});
  }
  if (outcome.success() && data.model.split()) {
    outcome = backend.run(Split{data, image});
  }
  if (outcome.success()) {
    outcome = backend.run(Forward{data, image});
  }
  if (outcome.success() && data.model.delta()) {
    outcome = backend.run(Pullback{data, image});
  }
  return outcome;
}

} // namespace aigpu::blas::weights
