// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "cooperative.hpp"
#include "cross_entropy.hpp"
#include "reduce.hpp"
#include "shards.hpp"
#include "../aigpu_blas/engine.hpp"

namespace aigpu::dnn {

using blas::device::Invocation;
using blas::device::Stage;

inline Invocation invocation(const Reduce& op) {
  return {"aigpu_reduce_rows", op.source.input.rows, Stage::reduce};
}

inline Invocation invocation(const PartialRows& op) {
  return {"aigpu_partial_rows", op.partials.tasks(), Stage::reduce};
}

inline Invocation invocation(const CombineRows& op) {
  return {"aigpu_combine_rows", op.partials.rows, Stage::reduce};
}

inline Invocation invocation(const Normalize& op) {
  return {"aigpu_normalize", op.output.rows, Stage::reduce};
}

inline Invocation invocation(const NormalizeBackward& op) {
  return {"aigpu_normalize_backward", op.d_input.rows, Stage::reduce};
}

inline Invocation invocation(const NormParameters& op) {
  return {"aigpu_norm_parameters", op.d_gain.chunks(), Stage::reduce};
}

inline Invocation invocation(const Softmax& op) {
  return {"aigpu_softmax", op.output.rows, Stage::reduce};
}

inline Invocation invocation(const SoftmaxBackward& op) {
  return {"aigpu_softmax_backward", op.d_input.rows, Stage::reduce};
}

inline Invocation invocation(const CrossEntropy& op) {
  return {"aigpu_cross_entropy", op.losses.rows, Stage::reduce};
}

inline Invocation invocation(const ReduceLoss&) {
  return {"aigpu_reduce_loss", 1, Stage::reduce};
}

inline Invocation invocation(const MeanGradient& op) {
  return {"aigpu_mean_gradient", op.output.chunks(), Stage::multiply};
}

inline Invocation invocation(const WarpNormalize& op) {
  size_t tasks = op.width == blas::wmma::warp_size ? op.operation.output.rows : 0;
  return {"aigpu_warp_norm", tasks, Stage::reduce, true};
}

inline Invocation invocation(const WarpSoftmax& op) {
  size_t tasks = op.width == blas::wmma::warp_size ? op.operation.output.rows : 0;
  return {"aigpu_warp_softmax", tasks, Stage::reduce, true};
}

inline Invocation invocation(const WarpNormalizeBackward& op) {
  size_t tasks = op.width == blas::wmma::warp_size ? op.operation.d_input.rows : 0;
  return {"aigpu_warp_norm_backward", tasks, Stage::reduce, true};
}

inline Invocation invocation(const WarpSoftmaxBackward& op) {
  size_t tasks = op.width == blas::wmma::warp_size ? op.operation.d_input.rows : 0;
  return {"aigpu_warp_softmax_backward", tasks, Stage::reduce, true};
}

inline Invocation invocation(const SplitScores& op) {
  return {"aigpu_split_scores", op.problem.pieces(), Stage::reduce};
}

inline Invocation invocation(const MergeScores& op) {
  return {"aigpu_merge_scores", op.problem.logits.input.rows, Stage::reduce};
}

inline Invocation invocation(const ApplyScores& op) {
  return {"aigpu_apply_scores", op.output.chunks(), Stage::reduce};
}

} // namespace aigpu::dnn
