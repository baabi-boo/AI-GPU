// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_OPTIM_H
#define AIGPU_DNN_OPTIM_H

#include "../../aigpu_flash/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_OPT_API __attribute__((visibility("default")))
#else
#define AIGPU_OPT_API
#endif

enum {
  AIGPU_OPT_HOLD,
  AIGPU_OPT_SGD,
  AIGPU_OPT_ADAM,
  AIGPU_OPT_ADAMW,
  AIGPU_OPT_LION,
  AIGPU_OPT_ADAGRAD,
  AIGPU_OPT_RMSPROP
};

enum {
  AIGPU_OPT_MAXIMIZE = 1,
  AIGPU_OPT_NESTEROV = 2,
  AIGPU_OPT_AMSGRAD = 4,
  AIGPU_OPT_CENTERED = 8
};

enum {
  AIGPU_OPT_FIRST = 1,
  AIGPU_OPT_SECOND = 2,
  AIGPU_OPT_THIRD = 4
};

enum {
  AIGPU_OPT_L2,
  AIGPU_OPT_L1,
  AIGPU_OPT_INFINITY
};

enum {
  AIGPU_OPT_ALLOW_SKIP = 1
};

/* Parameters and state use contiguous FP32 [rows, cols] storage. Unscale
 * active gradients, optionally clamp, then clip using the selected global
 * norm. Set loss_scale=1 without scaling. Zero turns either limit off.
 * A positive max_norm uses min(1, max_norm / (norm + clip_epsilon)).
 * With ALLOW_SKIP a nonfinite or out-of-FP32-range unscaled gradient
 * skips all groups and produces a successful summary with skipped=1. */
typedef struct aigpu_opt_shape {
  uint32_t rows;
  uint32_t cols;
  uint32_t groups;
  uint32_t norm;
  uint32_t flags;
  uint32_t reserved;
  float loss_scale;
  float max_norm;
  float clip_epsilon;
  float max_value;
} aigpu_opt_shape;

/* Ordered, nonempty, contiguous ranges of flattened logical elements.
 * end is exclusive. The final end must equal rows*cols. step is the
 * one-based update count for that group. Advance it after success
 * unless skipped. HOLD preserves a range and excludes its gradients
 * from statistics. For HOLD set every field except end to zero.
 *
 * Use beta1 for SGD or RMSProp momentum. Use beta2 for RMSProp alpha.
 * Set irrelevant hyperparameters to zero. Dampening is for SGD only.
 * Learning-rate decay is for AdaGrad only. Hyperparameters are finite
 * and nonnegative up to FLT_MAX. Betas must be < 1. Epsilon is required
 * for Adam, AdamW, AdaGrad and RMSProp and at least 2^-149. AdamW and
 * Lion use decoupled weight decay. Others use coupled weight decay. */
typedef struct aigpu_opt_group {
  uint64_t end;
  uint64_t step;
  uint32_t algorithm;
  uint32_t flags;
  double learning_rate;
  double beta1;
  double beta2;
  double epsilon;
  double weight_decay;
  double dampening;
  double lr_decay;
} aigpu_opt_group;

typedef struct aigpu_opt_sizes {
  uint64_t elements;
  uint64_t arena_bytes;
  uint64_t gradient_bytes;
  uint64_t group_bytes;
  uint64_t reduction_bytes;
  uint64_t device_bytes;
  uint32_t states;
  uint32_t reserved;
} aigpu_opt_sizes;

/* Active includes nonfinite entries. first_nonfinite is a flat
 * zero-based index, or UINT64_MAX. Norms cover finite active entries
 * after value clipping and before norm clipping. coefficient is the
 * norm clip factor, or zero on a skipped update. */
typedef struct aigpu_opt_summary {
  uint64_t active;
  uint64_t nonfinite;
  uint64_t clamped;
  uint64_t first_nonfinite;
  double l1;
  double l2;
  double maximum;
  double norm;
  double coefficient;
  uint32_t skipped;
  uint32_t reserved;
} aigpu_opt_summary;

/* All regions must be disjoint, including summary. Update is in place.
 * Supply exactly the states reported by the requirements query. Each
 * enabled state covers the full parameter shape. Unused entries retain
 * their previous finite values. Initialize state before the first step.
 * first is momentum (SGD, RMSProp) or the moving average (Adam, AdamW,
 * Lion). second stores the squared-gradient accumulator. third stores
 * AMSGrad's maximum or centered RMSProp's moving mean. */
typedef struct aigpu_opt_arrays {
  float* parameter;
  const float* gradient;
  float* first;
  float* second;
  float* third;
  aigpu_opt_summary* summary;
} aigpu_opt_arrays;

/* Dynamic loss scaling is optional. Call advance once per attempted
 * step with summary.skipped. tracker counts consecutive good updates
 * since the last scale change. Growth and backoff saturate at the bounds. */
typedef struct aigpu_opt_scaling {
  float minimum;
  float maximum;
  float growth;
  float backoff;
  uint32_t interval;
  uint32_t reserved;
} aigpu_opt_scaling;

typedef struct aigpu_opt_scale_state {
  float scale;
  uint32_t tracker;
} aigpu_opt_scale_state;

AIGPU_OPT_API int32_t aigpu_opt_requirements(const aigpu_opt_shape* shape, const aigpu_opt_group* groups,
                                             aigpu_opt_sizes* sizes);

AIGPU_OPT_API int32_t aigpu_opt_host(const aigpu_opt_shape* shape, const aigpu_opt_group* groups,
                                     const aigpu_opt_arrays* arrays, uint32_t workers);

AIGPU_OPT_API int32_t aigpu_opt_run(void* handle, const aigpu_opt_shape* shape,
                                    const aigpu_opt_group* groups, const aigpu_opt_arrays* arrays);

AIGPU_OPT_API int32_t aigpu_opt_advance(const aigpu_opt_scaling* policy, uint32_t skipped,
                                        aigpu_opt_scale_state* state);

#undef AIGPU_OPT_API

#ifdef __cplusplus
}
#endif
#endif
