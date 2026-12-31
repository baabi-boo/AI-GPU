// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "operations.hpp"
#include "../../aigpu_blas/engine.hpp"

namespace aigpu::dnn::qkv {

using blas::device::Invocation;
using blas::device::Stage;

inline Invocation invocation(const HeadPass& op) {
  return {"aigpu_qkv_heads", op.tasks(), Stage::multiply};
}

inline Invocation invocation(const BiasGradient& op) {
  return {"aigpu_qkv_bias", op.tasks(), Stage::reduce};
}

inline Invocation invocation(const AffineGradient& op) {
  return {"aigpu_qkv_affine", op.tasks(), Stage::reduce};
}

inline Invocation invocation(const RotaryGradient& op) {
  return {"aigpu_qkv_coefficients", op.tasks(), Stage::reduce};
}

} // namespace aigpu::dnn::qkv
