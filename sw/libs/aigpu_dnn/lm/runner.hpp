// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "backward.hpp"
#include "forward.hpp"
#include "../../aigpu_blas/engine.hpp"

namespace aigpu::dnn::lm {

using blas::device::Invocation;
using blas::device::Stage;

inline Invocation invocation(const Project& op) {
  return {"aigpu_lm_project", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const Classify& op) {
  return {"aigpu_lm_classify", op.tasks(), Stage::reduce};
}

inline Invocation invocation(const Summarize& op) {
  return {"aigpu_lm_batch", op.tasks(), Stage::reduce};
}

inline Invocation invocation(const Differentiate& op) {
  return {"aigpu_lm_derivative", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const Parameters& op) {
  return {"aigpu_lm_parameters", op.tasks(), Stage::reduce};
}

inline Invocation invocation(const Activation& op) {
  return {"aigpu_lm_activation", op.tasks(), Stage::reduce};
}

} // namespace aigpu::dnn::lm
