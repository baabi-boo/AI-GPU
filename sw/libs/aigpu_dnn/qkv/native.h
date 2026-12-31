// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_QKV_H
#define AIGPU_QKV_H

#include "../../aigpu_flash/attention/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_QKV_API __attribute__((visibility("default")))
#else
#define AIGPU_QKV_API
#endif

enum {
  AIGPU_QKV_LINEAR,
  AIGPU_QKV_RMS,
  AIGPU_QKV_LAYER
};

enum {
  AIGPU_QKV_RESIDUAL = 1,
  AIGPU_QKV_BIAS = 2,
  AIGPU_QKV_Q_GAIN = 4,
  AIGPU_QKV_K_GAIN = 8,
  AIGPU_QKV_Q_BIAS = 16,
  AIGPU_QKV_K_BIAS = 32,
  AIGPU_QKV_PER_HEAD = 64,
  AIGPU_QKV_UNIT_OFFSET = 128,
  AIGPU_QKV_GROUPED = 256,
  AIGPU_QKV_ENABLED = 512,
  AIGPU_QKV_POSITION_IDS = 1024
};

enum {
  AIGPU_QKV_D_INPUT = 1,
  AIGPU_QKV_D_RESIDUAL = 2,
  AIGPU_QKV_D_BIAS = 4,
  AIGPU_QKV_D_Q_GAIN = 8,
  AIGPU_QKV_D_K_GAIN = 16,
  AIGPU_QKV_D_Q_BIAS = 32,
  AIGPU_QKV_D_K_BIAS = 64,
  AIGPU_QKV_D_ROTARY = 128
};

/* Input [B,T,C], C = H*D+K*(D+V). H is divisible by K. Pack all
 * query heads, then all key heads, then all value heads. GROUPED
 * instead packs H/K queries, one key and one value per KV group.
 * Output order and pairing use the AIGPU_ATTN_* enums.
 *
 * Form input + beta*residual + bias. RMS or LAYER normalizes each
 * Q and K head with positive epsilon. Optional gains and biases
 * follow this step, even when normalization is omitted. UNIT_OFFSET
 * adds 1 to all supplied gains. RoPE follows the affine. V receives
 * only the initial packed residual and bias. Unused fields are zero.
 *
 * To enable RoPE set positions>0, rotary_features positive and even.
 * Without POSITION_IDS use position = first_position + time in each
 * batch. Enabled tokens must fall in the supplied table window.
 * Disabled tokens do not contribute and produce zeros. */
typedef struct aigpu_qkv_shape {
  uint32_t batches;
  uint32_t tokens;
  uint32_t heads;
  uint32_t kv_heads;
  uint32_t width;
  uint32_t values;
  uint32_t order;
  uint32_t normalization;
  uint32_t flags;
  uint32_t gradients;
  uint32_t first_position;
  uint32_t positions;
  uint32_t first_feature;
  uint32_t rotary_features;
  uint32_t pairing;
  uint32_t reserved;
  float beta;
  float epsilon;
} aigpu_qkv_shape;

/* Counts in elements except explicit byte counts. Query and key
 * parameters count one enabled gain or bias array for that stream.
 * Each gradient has the shape of its corresponding input. */
typedef struct aigpu_qkv_sizes {
  uint64_t input;
  uint64_t channels;
  uint64_t query;
  uint64_t key;
  uint64_t value;
  uint64_t query_parameters;
  uint64_t key_parameters;
  uint64_t rotary;
  uint64_t token_count;
  uint64_t workspace_bytes;
  uint64_t device_bytes;
  uint64_t staging_bytes;
  uint64_t planning_bytes;
} aigpu_qkv_sizes;

/* Contiguous arrays. [B,T,H,D] or [B,H,T,D] queries and the same
 * order with K for keys and values, width V for values. Supply all
 * three upstream tensors when any derivative is requested. Omit all
 * unused pointers. Result ranges must be disjoint from each other
 * and all input ranges. No caller outputs change on failure. */
typedef struct aigpu_qkv_arrays {
  const float* input;
  const float* residual;
  const float* bias;             /* [C] */
  const float* q_gain;           /* [D] or [H,D] with PER_HEAD */
  const float* k_gain;           /* [D] or [K,D] with PER_HEAD */
  const float* q_bias;
  const float* k_bias;
  const float* rotary;           /* [positions, rotary_features/2, 2] cosine then sine */
  const uint32_t* position_ids;  /* [B,T] absolute positions */
  const uint8_t* enabled;        /* [B,T] 0 or 1 */
  const float* g_query;
  const float* g_key;
  const float* g_value;
  float* query;
  float* key;
  float* value;
  float* d_input;
  float* d_residual;
  float* d_bias;
  float* d_q_gain;
  float* d_k_gain;
  float* d_q_bias;
  float* d_k_bias;
  float* d_rotary;
} aigpu_qkv_arrays;

AIGPU_QKV_API int32_t aigpu_qkv_requirements(const aigpu_qkv_shape* shape, aigpu_qkv_sizes* sizes);

AIGPU_QKV_API int32_t aigpu_qkv_host(const aigpu_qkv_shape* shape, const aigpu_qkv_arrays* arrays,
                                     uint32_t workers);

AIGPU_QKV_API int32_t aigpu_qkv_run(void* handle, const aigpu_qkv_shape* shape,
                                    const aigpu_qkv_arrays* arrays);

#undef AIGPU_QKV_API

#ifdef __cplusplus
}
#endif
#endif
