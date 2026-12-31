// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "resample.hpp"
#include "../batch/plane.hpp"
#include "../batch/program.hpp"

namespace aigpu::dnn::resize {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Filter& pass) {
  return {"aigpu_resize_filter", pass.tasks(), Stage::quantize};
}

inline Invocation invocation(const Inverse& pass) {
  return {"aigpu_resize_inverse", pass.tasks(), Stage::quantize};
}

inline Invocation invocation(const Resample& pass) {
  return {"aigpu_resize_resample", pass.tasks(), pass.reverse ? Stage::reduce : Stage::multiply};
}

inline Invocation invocation(const Parameters& pass) {
  return {"aigpu_resize_parameters", pass.tasks(), Stage::reduce};
}

template <typename Backend>
batch::Outcome execute(Backend& backend, const Data& data) {
  auto outcome = batch::program<detail::Precompute<false>, detail::Precompute<true>>(backend, data);
  uint32_t rank = data.model.config.shape.rank;
  for (uint32_t step = 0; step < rank && outcome.success(); ++step) {
    outcome = backend.run(Resample{data, step, 0});
  }
  // Forward intermediates have no remaining consumers and can
  // carry their own adjoints in reverse order.
  if (data.model.inverse()) {
    for (uint32_t step = rank; step && outcome.success(); --step) {
      outcome = backend.run(Resample{data, step - 1, 1});
    }
  }
  return outcome.success() ? batch::program<detail::Parameters>(backend, data) : outcome;
}

using Bridge = batch::PlaneBridge<Model, Arrays, Sizes>;

} // namespace aigpu::dnn::resize
