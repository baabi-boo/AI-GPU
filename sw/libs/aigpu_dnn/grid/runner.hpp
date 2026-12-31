// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "affine.hpp"
#include "samples.hpp"
#include "gradient.hpp"
#include "../batch/plane.hpp"
#include "../batch/program.hpp"

namespace aigpu::dnn::grid {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Prepare& pass) {
  return {"aigpu_grid_prepare", pass.tasks(), Stage::quantize};
}

inline Invocation invocation(const Sample& pass) {
  return {"aigpu_grid_sample", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Slope& pass) {
  return {"aigpu_grid_slope", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const Parameters& pass) {
  return {"aigpu_grid_parameters", pass.tasks(), Stage::reduce};
}

template <typename Backend>
batch::Outcome execute(Backend& backend, const Data& data) {
  return batch::program<detail::Precompute, detail::Sample, detail::Slope,
                        detail::Parameters>(backend, data);
}

using Bridge = batch::PlaneBridge<Model, Arrays, Sizes>;

namespace affine {

inline Invocation invocation(const GeneratePass& pass) {
  return {"aigpu_affine_grid_generate", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const GradientPass& pass) {
  return {"aigpu_affine_grid_gradient", pass.tasks(), Stage::reduce};
}

template <typename Backend>
batch::Outcome execute(Backend& backend, const Data& data) {
  return batch::program<Generate, Gradient>(backend, data);
}

using Bridge = batch::PlaneBridge<Model, Arrays, Sizes>;

} // namespace affine
} // namespace aigpu::dnn::grid
