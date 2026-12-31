// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_CTC_H
#define AIGPU_DNN_CTC_H

#include "../../aigpu_flash/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_CTC_API __attribute__((visibility("default")))
#else
#define AIGPU_CTC_API
#endif

/* Connectionist temporal classification with batch-major emissions.
 * LOGITS computes log-softmax internally. LOG_PROBS takes supplied
 * log probabilities as independent values, giving -posterior before
 * objective scaling. PROJECTED expects the same log probabilities
 * and uses exp(score) - posterior in the normalized score tangent
 * space, following the PyTorch convention. */
enum {
  AIGPU_CTC_LOGITS,
  AIGPU_CTC_LOG_PROBS,
  AIGPU_CTC_PROJECTED
};

enum {
  AIGPU_CTC_ROWS,       /* one weighted loss per sequence */
  AIGPU_CTC_SUM,
  AIGPU_CTC_MEAN,       /* divide each by max(1, target_length), then average */
  AIGPU_CTC_BATCH_MEAN  /* divide sum by number of sequences */
};

enum {
  AIGPU_CTC_WEIGHTS = 1,
  AIGPU_CTC_BIAS = 2,
  AIGPU_CTC_WINDOWS = 4,
  AIGPU_CTC_ZERO_INFINITY = 8,
  AIGPU_CTC_POSTERIOR = 16,
  AIGPU_CTC_D_SCORES = 32,
  AIGPU_CTC_D_WEIGHTS = 64,
  AIGPU_CTC_D_BIAS = 128
};

/* B batches, T maximum input length, C classes including blank,
 * S maximum target length. B,T,C are positive. S may be zero.
 * Use blank in [0,C). Active labels must differ from blank.
 *
 * LOGITS uses positive scale, optional class bias and nonnegative
 * cap in that order. A positive cap applies cap*tanh(value/cap).
 * Other modes require scale=1, cap=0, no bias and nonpositive
 * active scores. Supply a checkpoint stride in [1,T] for posterior,
 * score or bias gradient requests. Use one to retain all alpha rows.
 * A larger stride stores chunk boundaries and replays each chunk.
 * Without those requests set stride to zero. Set reserved to zero.
 *
 * Optional half-open target windows constrain each label's occupied
 * timesteps. A window can be empty. Blank emissions are unrestricted.
 * Impossible paths fail the entire request unless ZERO_INFINITY is
 * set, which assigns zero loss, gradients and posterior to that item.
 * Such items remain in the batch denominator. */
typedef struct aigpu_ctc_shape {
  uint32_t batches;
  uint32_t tokens;
  uint32_t classes;
  uint32_t targets;
  uint32_t blank;
  uint32_t kind;
  uint32_t reduction;
  uint32_t flags;
  uint32_t stride;
  uint32_t reserved;
  float scale;
  float cap;
} aigpu_ctc_shape;

typedef struct aigpu_ctc_sizes {
  uint64_t score_elements;
  uint64_t target_elements;
  uint64_t loss_elements;
  uint64_t upstream_elements;
  uint64_t states;
  uint64_t checkpoint_rows;
  uint64_t score_record_bytes;
  uint64_t forward_bytes;
  uint64_t reverse_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_ctc_sizes;

/* Contiguous finite FP32 data, unsigned 32-bit labels and lengths.
 * The contents of padded target and window entries are ignored.
 * Posterior and d_scores are zero in padded time rows. The posterior
 * is the unweighted per-frame class occupancy. Supply an upstream
 * vector matching the loss exactly when requesting any derivative.
 * Use NULL for every omitted or zero-sized pointer. Inputs may alias.
 * All outputs must be disjoint from inputs and from each other.
 * No outputs publish until the entire computation succeeds. */
typedef struct aigpu_ctc_arrays {
  const float* scores;             /* [B,T,C] */
  const uint32_t* targets;         /* [B,S] */
  const uint32_t* input_lengths;   /* [B], from zero to T */
  const uint32_t* target_lengths;  /* [B], from zero to S */
  const uint32_t* first;           /* [B,S], inclusive */
  const uint32_t* stop;            /* [B,S], exclusive */
  const float* weights;            /* [B], nonnegative */
  const float* bias;               /* [C] */
  const float* upstream;
  float* loss;
  float* posterior;                /* [B,T,C] */
  float* d_scores;                 /* [B,T,C] */
  float* d_weights;                /* [B] */
  float* d_bias;                   /* [C] */
} aigpu_ctc_arrays;

AIGPU_CTC_API int32_t aigpu_ctc_requirements(const aigpu_ctc_shape* shape,
                                            aigpu_ctc_sizes* sizes);

AIGPU_CTC_API int32_t aigpu_ctc_host(const aigpu_ctc_shape* shape,
                                    const aigpu_ctc_arrays* arrays, uint32_t workers);

AIGPU_CTC_API int32_t aigpu_ctc_run(void* handle, const aigpu_ctc_shape* shape,
                                   const aigpu_ctc_arrays* arrays);

#undef AIGPU_CTC_API

#ifdef __cplusplus
}
#endif
#endif
