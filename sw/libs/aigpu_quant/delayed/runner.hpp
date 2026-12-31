// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "cast.hpp"
#include "../../aigpu_blas/engine.hpp"

namespace aigpu::quant::delayed {

using blas::device::Invocation;
using blas::device::Stage;

inline Invocation invocation(const Observe& op) {
  return {"aigpu_q_observe", op.tasks(), Stage::reduce};
}

inline Invocation invocation(const Calibrate&) {
  return {"aigpu_q_calibrate", 1, Stage::reduce};
}

inline Invocation invocation(const Cast& op) {
  return {"aigpu_q_cast", op.output.chunks(), Stage::quantize};
}

} // namespace aigpu::quant::delayed
