// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "passes.hpp"
#include "../batch/plane.hpp"
#include "../batch/program.hpp"

namespace aigpu::dnn::deform {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Prepare& pass) {
  return {"aigpu_deform_prepare", pass.tasks(), Stage::quantize};
}

inline Invocation invocation(const Sample& pass) {
  return {"aigpu_deform_sample", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Forward& pass) {
  return {"aigpu_deform_forward", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Filters& pass) {
  return {"aigpu_deform_filters", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const Transpose& pass) {
  return {"aigpu_deform_transpose", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Images& pass) {
  return {"aigpu_deform_images", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const Parameters& pass) {
  return {"aigpu_deform_parameters", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const Projection& pass) {
  return {"aigpu_deform_projection", pass.tasks(), Stage::reduce};
}

template <typename Backend>
batch::Outcome execute(Backend& backend, const Data& data) {
  return batch::program<detail::Prepare, detail::Lower<false>, detail::Forward, detail::Filters,
                        detail::Lower<true>, detail::Images, detail::Parameters,
                        detail::Projection>(backend, data);
}

using Bridge = batch::PlaneBridge<Model, Arrays, Sizes>;

} // namespace aigpu::dnn::deform
