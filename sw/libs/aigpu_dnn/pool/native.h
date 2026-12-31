// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_POOL_H
#define AIGPU_DNN_POOL_H

#include "../../aigpu_flash/native.h"
#include "../spatial/window.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_POOL_API __attribute__((visibility("default")))
#else
#define AIGPU_POOL_API
#endif

enum {
  AIGPU_POOL_X,
  AIGPU_POOL_TEMPERATURE,  /* optional [C] replaces scalar temperature */
  AIGPU_POOL_COUNT
};

enum {
  AIGPU_POOL_MAX,
  AIGPU_POOL_MIN,
  AIGPU_POOL_SUM,
  AIGPU_POOL_MEAN,
  AIGPU_POOL_RMS,
  AIGPU_POOL_LP,
  AIGPU_POOL_LOGMEANEXP,
  AIGPU_POOL_SOFTMAX
};

enum {
  AIGPU_POOL_CHANNEL_LAST = 1,
  AIGPU_POOL_ENABLED = 2,
  AIGPU_POOL_ADAPTIVE = 4,
  AIGPU_POOL_CEIL = 8,
  AIGPU_POOL_INCLUDE_PAD = 16,
  AIGPU_POOL_INDEX = 32,
  AIGPU_POOL_RETURN_INDICES = 64
};

/* X and result use [B,C,*S] or [B,*S,C]. ENABLED uses a binary
 * [B,*output] byte mask. Select optional input and gradient operands
 * with 1u << index. RETURN_INDICES is available for MAX and MIN.
 * Indices are flattened spatial source positions within a channel,
 * first tap in case of ties, or -1 for an empty or disabled window.
 *
 * Fixed windows use zero output padding. CEIL permits a final
 * partial window starting before the end of the original input.
 * ADAPTIVE uses only window.rank, window.input and target extents.
 * Clear all unused fields and array entries.
 *
 * INCLUDE_PAD counts explicit zero padding in MEAN and RMS divisors.
 * Nonzero divisor overrides the count for those two operations.
 * LP computes the p-norm with power in [1,128]. LOGMEANEXP and
 * SOFTMAX use a positive scalar or per-channel temperature T. Their
 * results are T*log(mean(exp(x/T))) and sum(x*softmax(x/T)).
 * Zero padding never contributes a sample to these reductions. */
typedef struct aigpu_pool_shape {
  aigpu_spatial_window window;
  uint32_t batches;
  uint32_t channels;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
  uint32_t mode;
  uint32_t target[3];
  uint32_t divisor;
  float power;
  float temperature;
} aigpu_pool_shape;

typedef struct aigpu_pool_sizes {
  uint32_t output[3];
  uint32_t indexed;
  uint64_t elements[AIGPU_POOL_COUNT];
  uint64_t result_elements;
  uint64_t index_bytes;  /* spatial table workspace */
  uint64_t indices_bytes; /* optional int64 output */
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_pool_sizes;

/* Contiguous finite FP32 values. Supply result-shaped upstream exactly
 * with gradients. Optional int64 indices match result shape. Set absent
 * pointers to NULL. Destinations stay disjoint from all other arrays. */
typedef struct aigpu_pool_arrays {
  const float* inputs[AIGPU_POOL_COUNT];
  const float* upstream;
  const uint8_t* enabled;
  float* result;
  int64_t* indices;
  float* derivatives[AIGPU_POOL_COUNT];
} aigpu_pool_arrays;

AIGPU_POOL_API int32_t aigpu_pool_requirements(const aigpu_pool_shape* shape,
                                             aigpu_pool_sizes* sizes);

AIGPU_POOL_API int32_t aigpu_pool_host(const aigpu_pool_shape* shape,
                                     const aigpu_pool_arrays* arrays, uint32_t workers);

AIGPU_POOL_API int32_t aigpu_pool_run(void* handle, const aigpu_pool_shape* shape,
                                    const aigpu_pool_arrays* arrays);

#undef AIGPU_POOL_API

#ifdef __cplusplus
}
#endif
#endif
