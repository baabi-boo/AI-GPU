// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_OBJECTIVES_H
#define AIGPU_DNN_OBJECTIVES_H

#include "../../aigpu_flash/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_LOSS_API __attribute__((visibility("default")))
#else
#define AIGPU_LOSS_API
#endif

enum {
  AIGPU_CE_ROWS,         /* one weighted loss per sample */
  AIGPU_CE_SUM,          /* scalar sum */
  AIGPU_CE_MEAN,         /* divide by number of active samples */
  AIGPU_CE_SAMPLE_MEAN,  /* divide by sum of active sample weights */
  AIGPU_CE_LABEL_MEAN    /* divide by sum of active sample * hard-label class weights */
};

enum {
  AIGPU_CE_DENSE = 1,
  AIGPU_CE_SAMPLE_WEIGHTS = 2,
  AIGPU_CE_CLASS_WEIGHTS = 4,
  AIGPU_CE_COLUMN_BIAS = 8,
  AIGPU_CE_SCORE_BIAS = 16,
  AIGPU_CE_TEMPERATURES = 32,
  AIGPU_CE_PROBABILITIES = 64,
  AIGPU_CE_D_LOGITS = 128,
  AIGPU_CE_D_MASS = 256
};

/* Use scale=1 for ordinary logits. Each temperature multiplier is
 * positive. Both biases follow scaling. A positive cap C applies
 * C*tanh(score/C) before log-softmax. Scores before normalization
 * also determine the optional squared log-partition penalty.
 *
 * Supply either labels or nonnegative masses normalized per row.
 * Dense labels require ignore=UINT32_MAX. LABEL_MEAN requires hard
 * labels. An empty denominator gives zero loss and derivatives.
 * Smoothing mixes normalized labels with a uniform target before
 * class weighting. Sample weighting applies to the entire loss. */
typedef struct aigpu_ce_shape {
  uint32_t rows;
  uint32_t classes;
  uint32_t reduction;
  uint32_t flags;
  uint32_t ignore;
  uint32_t reserved;
  float scale;
  float cap;
  float smoothing;
  float z_loss;
} aigpu_ce_shape;

/* Counts give elements, except fields ending in _bytes. Every
 * requested matrix has matrix_elements entries. Vectors have either
 * rows or classes entries as indicated by the array contract. */
typedef struct aigpu_ce_sizes {
  uint64_t matrix_elements;
  uint64_t loss_elements;
  uint64_t upstream_elements;
  uint64_t arena_bytes;
  uint64_t label_bytes;
  uint64_t record_bytes;
  uint64_t device_bytes;
} aigpu_ce_sizes;

/* Totals are computed before final FP32 loss conversion. The denominator
 * is one for ROWS or SUM. Correct counts the first maximum on each
 * active row. A zero-weight active row contributes to that count. */
typedef struct aigpu_ce_summary {
  uint64_t active;
  uint64_t ignored;
  uint64_t correct;
  double entropy;
  double regularization;
  double sample_weights;
  double denominator;
  double objective;
} aigpu_ce_summary;

/* C-order contiguous arrays. Set unselected pointers to NULL. Upstream
 * is required when requesting any gradient. Loss and upstream contain
 * one value per row for ROWS and one value otherwise. Supply a summary
 * destination to receive the reduced statistics. All writable regions
 * must be disjoint from each other and all source operands. */
typedef struct aigpu_ce_arrays {
  const float* logits;           /* [rows, classes] */
  const uint32_t* labels;        /* [rows] */
  const float* mass;             /* [rows, classes] */
  const float* sample_weights;   /* [rows] */
  const float* class_weights;    /* [classes] */
  const float* column_bias;      /* [classes] */
  const float* score_bias;       /* [rows, classes] */
  const float* temperatures;     /* [rows] */
  const float* upstream;
  float* loss;
  float* probabilities;          /* [rows, classes] */
  float* d_logits;               /* [rows, classes] */
  float* d_mass;                 /* [rows, classes] */
  aigpu_ce_summary* summary;
} aigpu_ce_arrays;

AIGPU_LOSS_API int32_t aigpu_ce_requirements(const aigpu_ce_shape* shape, aigpu_ce_sizes* sizes);

AIGPU_LOSS_API int32_t aigpu_ce_host(const aigpu_ce_shape* shape, const aigpu_ce_arrays* arrays,
                                     uint32_t workers);

AIGPU_LOSS_API int32_t aigpu_ce_run(void* handle, const aigpu_ce_shape* shape,
                                    const aigpu_ce_arrays* arrays);

#undef AIGPU_LOSS_API

#ifdef __cplusplus
}
#endif
#endif
