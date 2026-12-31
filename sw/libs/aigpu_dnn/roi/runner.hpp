// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "passes.hpp"
#include "../batch/plane.hpp"
#include "../batch/program.hpp"

namespace aigpu::dnn::roi {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Prepare& pass) {
  return {"aigpu_roi_prepare", pass.tasks(), Stage::quantize};
}

inline Invocation invocation(const Forward& pass) {
  return {"aigpu_roi_forward", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Images& pass) {
  return {"aigpu_roi_images", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const Parameters& pass) {
  return {"aigpu_roi_parameters", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const Boxes& pass) {
  return {"aigpu_roi_boxes", pass.tasks(), Stage::reduce};
}

template <typename Backend>
batch::Outcome execute(Backend& backend, const Data& data) {
  return batch::program<detail::Prepare, detail::Forward, detail::Images, detail::Parameters,
                        detail::Boxes>(backend, data);
}

using Bridge = batch::PlaneBridge<Model, Arrays, Sizes>;

} // namespace aigpu::dnn::roi
