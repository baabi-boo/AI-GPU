// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_CROSS_H
#define AIGPU_DNN_CROSS_H

#include "../../aigpu_flash/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_CROSS_API __attribute__((visibility("default")))
#else
#define AIGPU_CROSS_API
#endif

/* Token-major activations. B,Q,K are batches, queries, keys. I,C,O
 * are query input, memory input and output widths. H query heads
 * share G key/value heads in equal contiguous groups. D is the
 * query/key depth and V the value depth. F is one for SHARED and
 * B otherwise. All projection matrices store output rows first. */
enum {
  AIGPU_CROSS_X,             /* [B,Q,I] */
  AIGPU_CROSS_MEMORY,        /* [F,K,C] */
  AIGPU_CROSS_WQ,            /* [H,D,I] */
  AIGPU_CROSS_WK,            /* [G,D,C] */
  AIGPU_CROSS_WV,            /* [G,V,C] */
  AIGPU_CROSS_WO,            /* [O,H,V] */
  AIGPU_CROSS_BQ,            /* [H,D] */
  AIGPU_CROSS_BK,            /* [G,D] */
  AIGPU_CROSS_BV,            /* [G,V] */
  AIGPU_CROSS_BO,            /* [O] */
  AIGPU_CROSS_X_GAIN,        /* [I] post RMS */
  AIGPU_CROSS_MEMORY_GAIN,   /* [C] post RMS */
  AIGPU_CROSS_HEAD_SCALE,    /* [H] positive score multiplier */
  AIGPU_CROSS_SLOPE,         /* [H] adds slope * (key - query - offset) */
  AIGPU_CROSS_RESIDUAL,      /* [B,Q,O] */
  AIGPU_CROSS_LAYER_SCALE,   /* [O] */
  AIGPU_CROSS_COUNT
};

enum {
  AIGPU_CROSS_SHARED = 1,
  AIGPU_CROSS_RMS_X = 2,
  AIGPU_CROSS_RMS_MEMORY = 4,
  AIGPU_CROSS_QUERIES = 8,
  AIGPU_CROSS_KEYS = 16,
  AIGPU_CROSS_VISIBLE = 32,
  AIGPU_CROSS_KEEP = 64,
  AIGPU_CROSS_RECOMPUTE = 128
};

/* X through WO are required. Use 1u << index for optional operands
 * and gradients. The result is residual + layer_scale * (WO @
 * context + BO) with absent multipliers one and absent addends zero.
 *
 * With independent pre-RMS switches, set positive epsilon exactly
 * when normalizing either input. Per-channel gains require the
 * corresponding normalization. Positive scale multiplies the dot
 * product. Positive cap applies cap*tanh(score/cap) after the slope
 * term. Zero disables the cap. left/right specify inclusive key
 * distances relative to query + offset. UINT32_MAX is unbounded on
 * either side. For suffix causality use offset = K-Q, right = 0.
 * Set multiplier >= 1 with KEEP, otherwise zero. Dropout follows
 * softmax. RECOMPUTE omits the three projected forward caches.
 *
 * The controls authorize separate canonical byte masks. A zero query
 * disables the entire output, including its residual. An enabled
 * query with no visible keys has a zero attention context. Its output
 * bias, layer scale and residual still apply. Per-sample key masks
 * remain independent even when all samples share the same memory. */
typedef struct aigpu_cross_shape {
  uint32_t batches;
  uint32_t queries;
  uint32_t keys;
  uint32_t input;
  uint32_t memory;
  uint32_t output;
  uint32_t heads;
  uint32_t groups;
  uint32_t depth;
  uint32_t values;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
  uint32_t left;
  uint32_t right;
  int32_t offset;
  float scale;
  float cap;
  float epsilon;
  float multiplier;
} aigpu_cross_shape;

typedef struct aigpu_cross_sizes {
  uint64_t elements[AIGPU_CROSS_COUNT];
  uint64_t result_elements;
  uint64_t query_bytes;
  uint64_t key_bytes;
  uint64_t visible_bytes;
  uint64_t keep_bytes;
  uint64_t projection_bytes;
  uint64_t row_bytes;
  uint64_t context_bytes;
  uint64_t adjoint_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_cross_sizes;

/* All numeric data is contiguous finite FP32. Supply upstream exactly
 * when selecting derivatives. Set absent pointers to NULL. Inputs
 * can share storage. Results and derivatives require private buffers. */
typedef struct aigpu_cross_arrays {
  const float* inputs[AIGPU_CROSS_COUNT];
  const float* upstream;        /* [B,Q,O] */
  const uint8_t* queries;       /* [B,Q] */
  const uint8_t* keys;          /* [B,K] */
  const uint8_t* visible;       /* [B,Q,K] */
  const uint8_t* keep;          /* [B,Q,H,K] */
  float* result;                /* [B,Q,O] */
  float* derivatives[AIGPU_CROSS_COUNT];
} aigpu_cross_arrays;

AIGPU_CROSS_API int32_t aigpu_cross_requirements(const aigpu_cross_shape* shape,
                                                aigpu_cross_sizes* sizes);

AIGPU_CROSS_API int32_t aigpu_cross_host(const aigpu_cross_shape* shape,
                                        const aigpu_cross_arrays* arrays, uint32_t workers);

AIGPU_CROSS_API int32_t aigpu_cross_run(void* handle, const aigpu_cross_shape* shape,
                                       const aigpu_cross_arrays* arrays);

#undef AIGPU_CROSS_API

#ifdef __cplusplus
}
#endif
#endif
