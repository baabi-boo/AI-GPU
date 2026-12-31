// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_CONTRAST_H
#define AIGPU_DNN_CONTRAST_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_CONTRAST_API __attribute__((visibility("default")))
#else
#define AIGPU_CONTRAST_API
#endif

enum {
  AIGPU_CONTRAST_DOT,
  AIGPU_CONTRAST_COSINE,
  AIGPU_CONTRAST_DISTANCE
};

enum {
  AIGPU_CONTRAST_IDS = 1,
  AIGPU_CONTRAST_LEFT_BIAS = 2,
  AIGPU_CONTRAST_RIGHT_BIAS = 4,
  AIGPU_CONTRAST_LEFT_WEIGHT = 8,
  AIGPU_CONTRAST_RIGHT_WEIGHT = 16,
  AIGPU_CONTRAST_METRIC = 32,
  AIGPU_CONTRAST_STATS = 64,
  AIGPU_CONTRAST_SUM = 128,
  AIGPU_CONTRAST_SET = 256,
  AIGPU_CONTRAST_STRICT = 512
};

enum {
  AIGPU_CONTRAST_D_LEFT = 1,
  AIGPU_CONTRAST_D_RIGHT = 2,
  AIGPU_CONTRAST_D_SCALE = 4,
  AIGPU_CONTRAST_D_METRIC = 8,
  AIGPU_CONTRAST_D_LEFT_BIAS = 16,
  AIGPU_CONTRAST_D_RIGHT_BIAS = 32,
  AIGPU_CONTRAST_D_LEFT_WEIGHT = 64,
  AIGPU_CONTRAST_D_RIGHT_WEIGHT = 128
};

/* Directed retrieval over two embedding banks. Each anchor scores
 * every active vector of the opposite bank. Equal IDs are positives,
 * UINT32_MAX drops a row and UINT32_MAX-1 means negative-only. Without
 * IDS, require equal bank sizes and match diagonal entries. STRICT
 * rejects an unmatched ordinary ID. Otherwise an unmatched anchor
 * contributes zero but stays visible as a negative.
 *
 * DOT and COSINE take a metric-weighted dot product. COSINE first
 * divides each vector by sqrt(epsilon + sum(x*x)). DISTANCE uses
 * -0.5*sum(metric*(x-y)^2). The default metric is all ones. Compute
 * logits as scale*similarity + candidate_bias - margin*positive.
 * Loss per matched anchor is the mean negative log probability of
 * its positives or, with SET, the negative log of their total mass.
 * Smoothing mixes this objective with a uniform target over every
 * active candidate. Multiply by each anchor's weight (default one)
 * and sum per direction, dividing by the number of matched anchors
 * unless SUM is set. An empty direction contributes zero.
 * The scalar loss is the linear combination using left_factor and
 * right_factor respectively for anchors on each side.
 *
 * Require nonnegative factors with at least one positive, margin
 * nonnegative, smoothing in [0,1], epsilon positive for COSINE and
 * zero otherwise. STATS requires both row counts <= 2^24. */
typedef struct aigpu_contrast_shape {
  uint32_t left_rows;
  uint32_t right_rows;
  uint32_t features;
  uint32_t similarity;
  uint32_t flags;
  uint32_t gradients;
  float left_factor;
  float right_factor;
  float epsilon;
  float smoothing;
  float margin;
  uint32_t reserved;
} aigpu_contrast_shape;

typedef struct aigpu_contrast_sizes {
  uint64_t left_elements;
  uint64_t right_elements;
  uint64_t rows;
  uint64_t pairs;
  uint64_t statistics_elements;
  uint64_t normalization_bytes;
  uint64_t partition_bytes;
  uint64_t adjoint_bytes;
  uint64_t partial_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_contrast_sizes;

/* Contiguous finite FP32. The scale is one positive scalar. The
 * optional diagonal metric has features nonnegative entries.
 * Per-bank biases, nonnegative weights and IDs are row vectors
 * with one entry per example. A scalar upstream is required exactly
 * when gradients is nonzero. Loss and d_scale are scalars. Other
 * derivatives match their inputs. Unused pointers must be null.
 *
 * Optional diagnostic statistics [left_rows + right_rows, 6], left
 * anchors first, contain unweighted loss, number of positives,
 * best index, top probability, positive mass and one-based rank of
 * first positive. Break ties by lower index. Missing winner is -1,
 * missing rank is 0. Retrieval uses training logits including margin.
 * Only the scalar loss is differentiated. Outputs must be disjoint
 * from one another and inputs. Publication is all-or-nothing. */
typedef struct aigpu_contrast_arrays {
  const float* left;
  const float* right;
  const float* scale;
  const float* metric;
  const float* left_bias;
  const float* right_bias;
  const float* left_weight;
  const float* right_weight;
  const float* upstream;
  const uint32_t* left_ids;
  const uint32_t* right_ids;
  float* loss;
  float* statistics;
  float* d_left;
  float* d_right;
  float* d_scale;
  float* d_metric;
  float* d_left_bias;
  float* d_right_bias;
  float* d_left_weight;
  float* d_right_weight;
} aigpu_contrast_arrays;

AIGPU_CONTRAST_API int32_t aigpu_contrast_requirements(const aigpu_contrast_shape* shape,
                                                      aigpu_contrast_sizes* sizes);

AIGPU_CONTRAST_API int32_t aigpu_contrast_host(const aigpu_contrast_shape* shape,
                                              const aigpu_contrast_arrays* arrays,
                                              uint32_t workers);

AIGPU_CONTRAST_API int32_t aigpu_contrast_run(void* handle, const aigpu_contrast_shape* shape,
                                             const aigpu_contrast_arrays* arrays);

#undef AIGPU_CONTRAST_API
#ifdef __cplusplus
}
#endif
#endif
