// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "mass_gradient.hpp"
#include "../runner.hpp"

namespace aigpu::dnn::objectives {

inline Invocation invocation(const Samples& operation) {
  return {"aigpu_ce_samples", operation.logits.input.rows, Stage::reduce};
}

inline Invocation invocation(const Finalize&) {
  return {"aigpu_ce_finalize", 1, Stage::reduce};
}

inline Invocation invocation(const LogitGradient& operation) {
  return {"aigpu_ce_logit_gradient", operation.output.rows, Stage::multiply};
}

inline Invocation invocation(const MassGradient& operation) {
  return {"aigpu_ce_mass_gradient", operation.output.rows, Stage::reduce};
}

} // namespace aigpu::dnn::objectives
