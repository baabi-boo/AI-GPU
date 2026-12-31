// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_UNPOOL_H
#define AIGPU_DNN_UNPOOL_H

#include "../../aigpu_flash/native.h"
#include "../spatial/sampling.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_UNPOOL_API __attribute__((visibility("default")))
#else
#define AIGPU_UNPOOL_API
#endif

enum {
  AIGPU_UNPOOL_X,
  AIGPU_UNPOOL_FILL,
  AIGPU_UNPOOL_COUNT
};

enum {
  AIGPU_UNPOOL_SUM,
  AIGPU_UNPOOL_MEAN,
  AIGPU_UNPOOL_FIRST,
  AIGPU_UNPOOL_LAST,
  AIGPU_UNPOOL_MAX,
  AIGPU_UNPOOL_REJECT
};

enum {
  AIGPU_UNPOOL_CHANNEL_LAST = 1,
  AIGPU_UNPOOL_ENABLED = 2
};

/* Per-channel index scatter. Each flattened spatial index is in
 * [0,product(output)) or -1 to skip a source. Duplicate destinations
 * follow collision in ascending source order. MAX selects the first
 * occurrence of the largest value. REJECT fails on a duplicate.
 * Select optional and gradient operands using 1u << index. FILL is
 * a per-channel vector, default zero, for unassigned output sites. */
typedef struct aigpu_unpool_shape {
  aigpu_spatial_pair shape;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
  uint32_t collision;
} aigpu_unpool_shape;

typedef struct aigpu_unpool_sizes {
  uint64_t elements[AIGPU_UNPOOL_COUNT];
  uint64_t result_elements;
  uint64_t indices_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_unpool_sizes;

/* Finite row-major FP32. Matching int64 sites use the input layout.
 * ENABLED supplies [B,*input] binary bytes. X and result use [B,C,*S]
 * or [B,*S,C] with CHANNEL_LAST. Provide output-shaped upstream
 * exactly for gradients. Set every absent pointer to NULL. */
typedef struct aigpu_unpool_arrays {
  const float* inputs[AIGPU_UNPOOL_COUNT];
  const int64_t* indices;
  const float* upstream;
  const uint8_t* enabled;
  float* result;
  float* derivatives[AIGPU_UNPOOL_COUNT];
} aigpu_unpool_arrays;

AIGPU_UNPOOL_API int32_t aigpu_unpool_requirements(const aigpu_unpool_shape* shape,
                                                 aigpu_unpool_sizes* sizes);

AIGPU_UNPOOL_API int32_t aigpu_unpool_host(const aigpu_unpool_shape* shape,
                                         const aigpu_unpool_arrays* arrays, uint32_t workers);

AIGPU_UNPOOL_API int32_t aigpu_unpool_run(void* handle, const aigpu_unpool_shape* shape,
                                        const aigpu_unpool_arrays* arrays);

#undef AIGPU_UNPOOL_API

#ifdef __cplusplus
}
#endif
#endif
