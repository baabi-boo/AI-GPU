// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "backward.hpp"
#include "forward.hpp"
#include "../batch/plane.hpp"

namespace aigpu::dnn::conv {

using batch::Invocation;
using batch::Stage;
using batch::Outcome;

inline Invocation invocation(const Index& pass) {
  return {"aigpu_conv_index", pass.tasks(), Stage::quantize};
}

inline Invocation invocation(const Lower& pass) {
  return {"aigpu_conv_lower", pass.tasks(), Stage::quantize};
}

inline Invocation invocation(const Forward& pass) {
  return {"aigpu_conv_forward", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Input& pass) {
  return {"aigpu_conv_input", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Parameters& pass) {
  return {"aigpu_conv_parameters", pass.tasks(), Stage::reduce};
}

template <typename Backend>
Outcome execute(Backend& backend, const Data& data) {
  Outcome outcome;
  if (data.model.indexed()) {
    outcome = backend.run(Index{data});
  }
  if (outcome.success() && data.model.lowered()) {
    outcome = backend.run(Lower{data});
  }
  if (outcome.success()) {
    outcome = backend.run(Forward{data});
  }
  if (outcome.success() && data.model.wants(AIGPU_CONV_X)) {
    outcome = backend.run(Input{data});
  }
  if (outcome.success() && data.model.parameters()) {
    outcome = backend.run(Parameters{data});
  }
  return outcome;
}

using Bridge = batch::PlaneBridge<Model, Arrays, Sizes>;

} // namespace aigpu::dnn::conv
