// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "backward.hpp"
#include "forward.hpp"
#include "signals.hpp"
#include "../batch/sequence.hpp"

namespace aigpu::dnn::delta {

using batch::Invocation;
using batch::Stage;
using batch::Outcome;

inline Invocation invocation(const Prepare& pass) {
  return {"aigpu_delta_signals", pass.tasks(), Stage::quantize};
}

inline Invocation invocation(const Scan& pass) {
  return {"aigpu_delta_forward", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Pullback& pass) {
  return {"aigpu_delta_reverse", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Reduce& pass) {
  return {"aigpu_delta_parameters", pass.tasks(), Stage::reduce};
}

template <typename Backend>
Outcome execute(Backend& backend, const Data& data) {
  Outcome outcome;
  if (data.model.prepared()) {
    outcome = backend.run(Prepare{data});
  }
  if (outcome.success()) {
    outcome = backend.run(Scan{data});
  }
  if (outcome.success() && data.model.reverse()) {
    outcome = backend.run(Pullback{data});
  }
  if (outcome.success() && data.model.parameters()) {
    outcome = backend.run(Reduce{data});
  }
  return outcome;
}

using Bridge = batch::SequenceBridge<Model, Arrays, Sizes>;

} // namespace aigpu::dnn::delta
