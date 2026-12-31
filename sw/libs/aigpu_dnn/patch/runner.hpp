// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "analysis.hpp"
#include "synthesis.hpp"
#include "../batch/plane.hpp"
#include "../batch/program.hpp"

namespace aigpu::dnn::patch {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Index& pass) {
  return {"aigpu_patch_index", pass.tasks(), Stage::quantize};
}

inline Invocation invocation(const Synthesis& pass) {
  return {"aigpu_patch_synthesis", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const Analysis& pass) {
  return {"aigpu_patch_analysis", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Weight& pass) {
  return {"aigpu_patch_weight", pass.tasks(), Stage::reduce};
}

template <typename Backend>
batch::Outcome execute(Backend& backend, const Data& data) {
  return batch::program<spatial::Index<Model>, detail::Synthesis,
                        detail::Analysis, detail::Weight>(backend, data);
}

using Bridge = batch::PlaneBridge<Model, Arrays, Sizes>;

} // namespace aigpu::dnn::patch
