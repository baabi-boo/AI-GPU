// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_LM_H
#define AIGPU_DNN_LM_H

#include "../objectives/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_LM_API __attribute__((visibility("default")))
#else
#define AIGPU_LM_API
#endif

enum {
  AIGPU_LM_BIAS = 1,
  AIGPU_LM_SAMPLE_WEIGHTS = 2,
  AIGPU_LM_CLASS_WEIGHTS = 4,
  AIGPU_LM_LOGITS = 8,
  AIGPU_LM_PREDICTION = 16,
  AIGPU_LM_LOG_PARTITION = 32,
  AIGPU_LM_D_INPUT = 64,
  AIGPU_LM_D_WEIGHT = 128,
  AIGPU_LM_D_BIAS = 256
};

/* Vocabulary projection and sparse cross entropy. All dimensions
 * are positive. Set chunk to zero for automatic selection or choose
 * a positive number of classes per backward block up to classes.
 * Reduction and ignore follow aigpu_ce_shape. Supply scale=1 for
 * an unscaled projection. Bias follows scaling. A positive cap C
 * applies C*tanh(score/C) before classification. */
typedef struct aigpu_lm_shape {
  uint32_t rows;
  uint32_t classes;
  uint32_t width;
  uint32_t chunk;
  uint32_t reduction;
  uint32_t flags;
  uint32_t ignore;
  uint32_t reserved;
  float scale;
  float cap;
  float smoothing;
  float z_loss;
} aigpu_lm_shape;

/* Counts in elements except fields ending in _bytes. Zero logits,
 * upstream or row output counts indicate omitted arrays. */
typedef struct aigpu_lm_sizes {
  uint64_t input;
  uint64_t weight;
  uint64_t logits;
  uint64_t prediction;
  uint64_t log_partition;
  uint64_t loss;
  uint64_t upstream;
  uint64_t chunk;
  uint64_t blocks;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_lm_sizes;

/* Same weighted objective as sparse cross entropy. hard_nll is the
 * unsmoothed, unweighted sum of negative hard-label log probabilities
 * over active rows. Divide by loss.active before exponentiating to
 * obtain perplexity. */
typedef struct aigpu_lm_summary {
  aigpu_ce_summary loss;
  double hard_nll;
} aigpu_lm_summary;

/* Contiguous arrays. Use NULL for omitted fields. Writable arrays
 * must be disjoint from one another and every source array. Supply
 * upstream exactly when any derivative is requested. Only the loss
 * contributes gradients. Diagnostics include ignored rows. All
 * caller results, including the required summary, commit together. */
typedef struct aigpu_lm_arrays {
  const float* input;           /* [rows,width] */
  const float* weight;          /* [classes,width] */
  const float* bias;            /* [classes] */
  const uint32_t* labels;       /* [rows] */
  const float* sample_weights;  /* [rows] */
  const float* class_weights;   /* [classes] */
  const float* upstream;        /* [rows] for AIGPU_CE_ROWS, scalar otherwise */
  float* loss;                  /* same shape as upstream */
  float* logits;                /* [rows,classes] after scale, bias and cap */
  uint32_t* prediction;         /* [rows] lowest class attaining the maximum */
  float* log_partition;         /* [rows] log-sum-exp of the logits */
  float* d_input;
  float* d_weight;
  float* d_bias;
  aigpu_lm_summary* summary;
} aigpu_lm_arrays;

AIGPU_LM_API int32_t aigpu_lm_requirements(const aigpu_lm_shape* shape, aigpu_lm_sizes* sizes);

AIGPU_LM_API int32_t aigpu_lm_host(const aigpu_lm_shape* shape, const aigpu_lm_arrays* arrays,
                                   uint32_t workers);

AIGPU_LM_API int32_t aigpu_lm_run(void* handle, const aigpu_lm_shape* shape,
                                  const aigpu_lm_arrays* arrays);

#undef AIGPU_LM_API

#ifdef __cplusplus
}
#endif
#endif
