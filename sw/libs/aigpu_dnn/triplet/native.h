// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_TRIPLET_H
#define AIGPU_DNN_TRIPLET_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_TRIPLET_API __attribute__((visibility("default")))
#else
#define AIGPU_TRIPLET_API
#endif

enum {
  AIGPU_TRIPLET_EXPLICIT,
  AIGPU_TRIPLET_HARD,
  AIGPU_TRIPLET_SEMI,
  AIGPU_TRIPLET_SEMI_ONLY
};

enum {
  AIGPU_TRIPLET_SQUARED,
  AIGPU_TRIPLET_EUCLIDEAN,
  AIGPU_TRIPLET_MANHATTAN
};

enum {
  AIGPU_TRIPLET_SUM,
  AIGPU_TRIPLET_MEAN,
  AIGPU_TRIPLET_ACTIVE_MEAN
};

enum {
  AIGPU_TRIPLET_METRIC = 1,
  AIGPU_TRIPLET_WEIGHTS = 2,
  AIGPU_TRIPLET_MARGINS = 4,
  AIGPU_TRIPLET_SWAP = 8,
  AIGPU_TRIPLET_GROUPS = 16,
  AIGPU_TRIPLET_STRICT = 32,
  AIGPU_TRIPLET_REPORT = 64
};

enum {
  AIGPU_TRIPLET_D_INPUT = 1,
  AIGPU_TRIPLET_D_METRIC = 2,
  AIGPU_TRIPLET_D_WEIGHTS = 4,
  AIGPU_TRIPLET_D_MARGIN = 8
};

/* Explicit triples contain three distinct zero-based row indices.
 * A triple of UINT32_MAX values disables that item. In mining modes,
 * items must equal rows. Each ordinary row seeks its most distant
 * other same-label positive. GROUPS excludes positives from the same
 * group as the anchor. UINT32_MAX labels drop rows, UINT32_MAX-1
 * labels permit only negative selection.
 *
 * HARD takes the nearest different-label negative. SEMI takes the
 * nearest negative strictly farther away than the positive, falling
 * back to the farthest negative. SEMI_ONLY disables that fallback.
 * SWAP uses min(d(anchor,negative), d(positive,negative)) during
 * selection and differentiation, favoring the anchor on equality.
 * All candidate ties favor the lower row. Missing triples contribute
 * zero. STRICT rejects missing triples for ordinary anchors.
 *
 * Positive epsilon normalizes each input by sqrt(epsilon+sum(x*x)).
 * Zero leaves input unchanged. A nonnegative metric weights squared
 * or absolute coordinate differences before summation. EUCLIDEAN
 * takes the square root of the squared distance. Differentiate
 * zero distances and absolute-value knots with zero slope.
 *
 * Apply max(0,z) to z = margin+d_positive-d_negative. Temperature t
 * above zero selects t*log(1+exp(z/t)) instead. Reduction averages
 * by available tuples (MEAN), active tuples (ACTIVE_MEAN), or sums.
 * Hinge equality is inactive. Softplus activates every valid tuple.
 * Empty reductions return zero. Selection and counts are stop-gradient. */
typedef struct aigpu_triplet_shape {
  uint32_t rows;
  uint32_t features;
  uint32_t items;
  uint32_t mining;
  uint32_t distance;
  uint32_t reduction;
  uint32_t flags;
  uint32_t gradients;
  float epsilon;
  float temperature;
} aigpu_triplet_shape;

typedef struct aigpu_triplet_sizes {
  uint64_t input_elements;
  uint64_t margin_elements;
  uint64_t label_elements;
  uint64_t tuple_elements;
  uint64_t report_elements;
  uint64_t normalization_bytes;
  uint64_t selection_bytes;
  uint64_t incidence_bytes;
  uint64_t adjoint_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_triplet_sizes;

/* Contiguous finite FP32 arrays and uint32 controls. Input shape
 * [rows,features]. Supply one nonnegative margin or, with MARGINS,
 * one per item. Optional nonnegative weights [items] and metric
 * [features] default to one. Use labels [rows] in mining modes,
 * tuples [items,3] in explicit mode. Groups have rows entries.
 *
 * A scalar upstream is required precisely for derivative requests.
 * Loss is scalar. Derivatives have the same shape as their inputs.
 * The diagnostic report [items,8] contains anchor, positive, negative,
 * swap indicator, positive distance, effective negative distance,
 * unweighted loss and active indicator. Inactive missing indices use
 * -1. REPORT requires rows <= 2^24. Only the loss receives a seed.
 * Use null pointers for unused fields. All writes must be disjoint
 * from other outputs and all inputs. Publication is all-or-nothing. */
typedef struct aigpu_triplet_arrays {
  const float* input;
  const float* margin;
  const float* metric;
  const float* weights;
  const float* upstream;
  const uint32_t* labels;
  const uint32_t* groups;
  const uint32_t* tuples;
  float* loss;
  float* report;
  float* d_input;
  float* d_metric;
  float* d_weights;
  float* d_margin;
} aigpu_triplet_arrays;

AIGPU_TRIPLET_API int32_t aigpu_triplet_requirements(const aigpu_triplet_shape* shape,
                                                    aigpu_triplet_sizes* sizes);
AIGPU_TRIPLET_API int32_t aigpu_triplet_host(const aigpu_triplet_shape* shape,
                                            const aigpu_triplet_arrays* arrays, uint32_t workers);
AIGPU_TRIPLET_API int32_t aigpu_triplet_run(void* handle, const aigpu_triplet_shape* shape,
                                           const aigpu_triplet_arrays* arrays);

#undef AIGPU_TRIPLET_API
#ifdef __cplusplus
}
#endif
#endif
