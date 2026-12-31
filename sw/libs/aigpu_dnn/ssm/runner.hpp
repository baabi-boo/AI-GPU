// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "backward.hpp"
#include "../../aigpu_blas/engine.hpp"

namespace aigpu::dnn::ssm {

using blas::device::Invocation;
using blas::device::Stage;

inline Invocation invocation(const Scan& op) {
  return {"aigpu_ssm_scan", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const Adjoint& op) {
  return {"aigpu_ssm_adjoint", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const ParameterGradient& op) {
  return {"aigpu_ssm_parameters", op.tasks(), Stage::reduce};
}

template <typename Backend>
blas::device::Outcome execute(Backend& backend, const Data& data) {
  auto outcome = backend.run(Scan{data});
  if (outcome.success() && data.model.reverse()) {
    outcome = backend.run(Adjoint{data});
  }
  if (outcome.success() && data.model.parameter_count()) {
    outcome = backend.run(ParameterGradient{data});
  }
  return outcome;
}

} // namespace aigpu::dnn::ssm
