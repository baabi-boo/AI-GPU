// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_SOFT_DTW_H
#define AIGPU_DNN_SOFT_DTW_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_DTW_API __attribute__((visibility("default")))
#else
#define AIGPU_DTW_API
#endif

enum {
  AIGPU_DTW_LENGTHS = 1,
  AIGPU_DTW_MASK = 2,
  AIGPU_DTW_METRIC = 4,
  AIGPU_DTW_GAPS = 8,
  AIGPU_DTW_WEIGHTS = 16,
  AIGPU_DTW_ALIGNMENT = 32,
  AIGPU_DTW_ZERO_INFINITY = 64,
  AIGPU_DTW_NORMALIZE = 128,
  AIGPU_DTW_ABSOLUTE = 256
};

enum {
  AIGPU_DTW_D_LEFT = 1,
  AIGPU_DTW_D_RIGHT = 2,
  AIGPU_DTW_D_METRIC = 4,
  AIGPU_DTW_D_GAPS = 8,
  AIGPU_DTW_D_WEIGHTS = 16,
  AIGPU_DTW_D_GAMMA = 32
};

enum {
  AIGPU_DTW_ROWS,
  AIGPU_DTW_SUM,
  AIGPU_DTW_MEAN
};

/* Global dynamic time warping of batched row sequences. From the
 * first pair of frames to the last, paths advance both streams or
 * just one at a time. Each visited pair costs a diagonal-weighted
 * squared distance, or absolute distance with ABSOLUTE. An advance
 * on only one stream pays its corresponding gap penalty. Require
 * |i-j| <= radius and mask=1 at every visited pair. UINT32_MAX
 * removes the radius constraint.
 *
 * Positive gamma gives -gamma * log(sum(exp(-cost/gamma))) over all
 * paths. Zero gamma selects minimum cost, breaking predecessor ties
 * by diagonal, left-stream advance, right-stream advance. Exclude
 * D_GAMMA for the hard mode. ALIGNMENT reports unscaled expected
 * cell visits or the selected hard path. Only loss is differentiated.
 * NORMALIZE divides each cost by the sum of its two active lengths.
 * Two empty sequences cost zero. Other infeasible pairs reject the
 * batch unless ZERO_INFINITY requests zero cost and derivatives.
 * Multiply each example by its weight before reduction. MEAN divides
 * by batches, including empty and infeasible examples. */
typedef struct aigpu_soft_dtw_shape {
  uint32_t batches;
  uint32_t left_frames;
  uint32_t right_frames;
  uint32_t features;
  uint32_t radius;
  uint32_t flags;
  uint32_t gradients;
  uint32_t reduction;
} aigpu_soft_dtw_shape;

typedef struct aigpu_soft_dtw_sizes {
  uint64_t left_elements;
  uint64_t right_elements;
  uint64_t cells;
  uint64_t loss_elements;
  uint64_t alignment_elements;
  uint64_t rolling_bytes;
  uint64_t transition_bytes;
  uint64_t adjoint_bytes;
  uint64_t partial_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_soft_dtw_sizes;

/* Contiguous finite FP32. Left [B,L,D], right [B,R,D], gamma [1],
 * metric [D], gaps [left-only,right-only], weights [B]. Gamma,
 * metric, gaps and weights are nonnegative. Defaults are ones for
 * metric and weights, zeros for gaps. Optional uint32 lengths [B]
 * and binary mask [B,L,R] apply to active frames only. Padded
 * gradients and alignments are zero. Upstream is required exactly
 * for derivative requests and follows loss ([B] for ROWS, otherwise
 * scalar). Alignment has mask shape. Unused pointers must be null.
 * Writes are disjoint from any other plane and publish together. */
typedef struct aigpu_soft_dtw_arrays {
  const float* left;
  const float* right;
  const float* gamma;
  const float* metric;
  const float* gaps;
  const float* weights;
  const float* upstream;
  const uint32_t* left_lengths;
  const uint32_t* right_lengths;
  const uint32_t* mask;
  float* loss;
  float* alignment;
  float* d_left;
  float* d_right;
  float* d_metric;
  float* d_gaps;
  float* d_weights;
  float* d_gamma;
} aigpu_soft_dtw_arrays;

AIGPU_DTW_API int32_t aigpu_soft_dtw_requirements(const aigpu_soft_dtw_shape* shape,
                                                 aigpu_soft_dtw_sizes* sizes);
AIGPU_DTW_API int32_t aigpu_soft_dtw_host(const aigpu_soft_dtw_shape* shape,
                                         const aigpu_soft_dtw_arrays* arrays, uint32_t workers);
AIGPU_DTW_API int32_t aigpu_soft_dtw_run(void* handle, const aigpu_soft_dtw_shape* shape,
                                        const aigpu_soft_dtw_arrays* arrays);

#undef AIGPU_DTW_API
#ifdef __cplusplus
}
#endif
#endif
