// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_DELTA_H
#define AIGPU_DNN_DELTA_H

#include "../../aigpu_flash/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_DELTA_API __attribute__((visibility("default")))
#else
#define AIGPU_DELTA_API
#endif

/* Grouped gated delta rule and gated linear attention.
 * B sequences, T tokens, G shared query/key groups, H value heads,
 * D key features and V value features. G divides H. Each contiguous
 * range of H/G heads uses a common Q and K. Select optional operands
 * and derivatives with 1u << index. Q, K and V are required. */
enum {
  AIGPU_DELTA_Q,             /* [B,T,G,D] */
  AIGPU_DELTA_K,             /* [B,T,G,D] */
  AIGPU_DELTA_V,             /* [B,T,H,V] */
  AIGPU_DELTA_BETA,          /* [B,T,H] */
  AIGPU_DELTA_DECAY,         /* [B,T,H] or [B,T,H,D] with KEY_DECAY */
  AIGPU_DELTA_VALUE_DECAY,   /* [B,T,H,V] direct log retention */
  AIGPU_DELTA_GATE,          /* [B,T,H,V] */
  AIGPU_DELTA_INITIAL,       /* [B,H,D,V] */
  AIGPU_DELTA_LOG_A,         /* [H], requires SOFTPLUS */
  AIGPU_DELTA_DT_BIAS,       /* [H], requires SOFTPLUS */
  AIGPU_DELTA_COUNT
};

enum {
  AIGPU_DELTA_NORMALIZE_Q = 1,
  AIGPU_DELTA_NORMALIZE_K = 2,
  AIGPU_DELTA_SIGMOID_BETA = 4,
  AIGPU_DELTA_KEY_DECAY = 8,
  AIGPU_DELTA_SOFTPLUS = 16,
  AIGPU_DELTA_ADDITIVE = 32,
  AIGPU_DELTA_SILU_GATE = 64,
  AIGPU_DELTA_ENABLED = 128,
  AIGPU_DELTA_RESET = 256,
  AIGPU_DELTA_FINAL = 512,
  AIGPU_DELTA_FINAL_UPSTREAM = 1024
};

/* At each enabled step optionally reset the prior matrix to zero.
 * Normalize selected Q and K vectors by sqrt(epsilon + sum(x*x)).
 * beta defaults to 1. Supply [0,2] or enable SIGMOID_BETA for logits.
 * DECAY defaults to 0 and by default is a nonpositive log retention.
 * SOFTPLUS transforms it to -exp(LOG_A)*softplus(DECAY+DT_BIAS)
 * with absent LOG_A and DT_BIAS interpreted as zero.
 *
 * P[d,v] = prior[d,v] * exp(log_retention[d] + VALUE_DECAY[v])
 * r = V - K^T P, or V with ADDITIVE
 * state = P + beta * outer(K,r)
 * result = scale * Q^T state * gate
 *
 * The optional output gate is raw or SiLU. Disabled tokens keep
 * state, ignore resets and emit zeros. Require positive scale and
 * positive epsilon only with normalization. All unused fields zero.
 * checkpoint=0 retains the states needed for reverse mode. Values
 * 2 <= checkpoint < T request block replay for gradients requiring
 * history. FINAL_UPSTREAM requires FINAL and a derivative request. */
typedef struct aigpu_delta_shape {
  uint32_t batches;
  uint32_t tokens;
  uint32_t heads;
  uint32_t groups;
  uint32_t keys;
  uint32_t values;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
  uint32_t checkpoint;
  float scale;
  float epsilon;
} aigpu_delta_shape;

typedef struct aigpu_delta_sizes {
  uint64_t elements[AIGPU_DELTA_COUNT];
  uint64_t result_elements;   /* [B,T,H,V] */
  uint64_t final_elements;    /* [B,H,D,V] or zero */
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_delta_sizes;

/* Contiguous FP32 sources and destinations. Supply upstream exactly
 * when requesting derivatives. Boolean masks use one byte per token.
 * Absent arrays are NULL. All outputs are disjoint from every other
 * array and publish together after all checks and launches succeed. */
typedef struct aigpu_delta_arrays {
  const float* inputs[AIGPU_DELTA_COUNT];
  const float* upstream;
  const float* final_upstream;
  const uint8_t* enabled;
  const uint8_t* reset;
  float* result;
  float* final_state;
  float* derivatives[AIGPU_DELTA_COUNT];
} aigpu_delta_arrays;

AIGPU_DELTA_API int32_t aigpu_delta_requirements(const aigpu_delta_shape* shape,
                                                 aigpu_delta_sizes* sizes);

AIGPU_DELTA_API int32_t aigpu_delta_host(const aigpu_delta_shape* shape,
                                         const aigpu_delta_arrays* arrays, uint32_t workers);

AIGPU_DELTA_API int32_t aigpu_delta_run(void* handle, const aigpu_delta_shape* shape,
                                        const aigpu_delta_arrays* arrays);

#undef AIGPU_DELTA_API

#ifdef __cplusplus
}
#endif
#endif
