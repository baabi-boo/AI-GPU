// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "training.hpp"
#include "fold_gradient.hpp"
#include "folded_inference.hpp"
#include "../runner.hpp"

namespace aigpu::flash::latent {

inline Invocation invocation(const Project& operation) {
  return {"aigpu_mla_project", operation.output.chunks(), Stage::multiply};
}

inline Invocation invocation(const Materialize& operation) {
  return {"aigpu_mla_materialize", operation.tasks(), Stage::multiply};
}

inline Invocation invocation(const Attention& operation) {
  return {"aigpu_mla_attention", operation.output.chunks(), Stage::multiply};
}

inline Invocation invocation(const Partial& operation) {
  return {"aigpu_mla_partial", operation.tasks(), Stage::multiply};
}

inline Invocation invocation(const WeightGradient& operation) {
  return {"aigpu_mla_weights", operation.output.chunks(), Stage::reduce};
}

inline Invocation invocation(const CacheGradient& operation) {
  return {"aigpu_mla_cache", operation.tasks(), Stage::reduce};
}

inline Invocation invocation(const Fold& operation) {
  return {"aigpu_mla_fold", operation.tasks(), Stage::multiply};
}

inline Invocation invocation(const FoldedMap& operation) {
  return {"aigpu_mla_folded_map", operation.output.chunks(), Stage::multiply};
}

inline Invocation invocation(const FoldedGradient& operation) {
  return {"aigpu_mla_folded_backward", operation.tasks(), Stage::reduce};
}

inline Invocation invocation(const UnfoldGradient& operation) {
  return {"aigpu_mla_unfold_backward", operation.tasks(), Stage::reduce};
}

} // namespace aigpu::flash::latent
