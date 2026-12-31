// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_ATTENTION_H
#define AIGPU_ATTENTION_H

#include "../native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_ATTN_API __attribute__((visibility("default")))
#else
#define AIGPU_ATTN_API
#endif

enum {
  AIGPU_ATTN_HEAD_MAJOR = 0,  /* [batch, head, time, feature] */
  AIGPU_ATTN_TOKEN_MAJOR = 1  /* [batch, time, head, feature] */
};

/* Bias, visibility and keep masks each select which axes vary.
 * Retain selected dimensions in physical order and append keys.
 * For example AXIS_QUERY alone gives [queries, keys] in either order.
 * Zero axes gives one shared vector of length keys. */
enum {
  AIGPU_ATTN_AXIS_QUERY = 1,
  AIGPU_ATTN_AXIS_HEAD = 2,
  AIGPU_ATTN_AXIS_BATCH = 4
};

enum {
  AIGPU_ATTN_SEQUENCES = 1,
  AIGPU_ATTN_BIAS = 2,
  AIGPU_ATTN_MASK = 4,
  AIGPU_ATTN_KEEP = 8,
  AIGPU_ATTN_SLOPES = 16,
  AIGPU_ATTN_HEAD_SCALES = 32,
  AIGPU_ATTN_LOGSUMEXP = 64,
  AIGPU_ATTN_ENTROPY = 128,
  AIGPU_ATTN_G_LOGSUMEXP = 256,
  AIGPU_ATTN_G_ENTROPY = 512
};

enum {
  AIGPU_ATTN_D_QUERY = 1,
  AIGPU_ATTN_D_KEY = 2,
  AIGPU_ATTN_D_VALUE = 4,
  AIGPU_ATTN_D_BIAS = 8,
  AIGPU_ATTN_D_HEADS = 16,
  AIGPU_ATTN_D_SHARED = 32
};

enum {
  AIGPU_ATTN_BLOCK_SHARED = 0,
  AIGPU_ATTN_BLOCK_BATCH = 1,
  AIGPU_ATTN_BLOCK_HEAD = 2,
  AIGPU_ATTN_BLOCK_BATCH_HEAD = 3
};

enum {
  AIGPU_ATTN_ROTARY_INTERLEAVED = 0,
  AIGPU_ATTN_ROTARY_SPLIT_HALF = 1
};

/* Every count in a shape is a logical element count. Select zero
 * partitions for direct forward or 1..keys for split reduction.
 * Left and right are inclusive distances in absolute positions.
 * Use UINT32_MAX for unrestricted distance, right=0 for causal.
 * Sinks bypass the left boundary only. The default origin is zero
 * for both sequences, including when queries != keys.
 *
 * Set scale to a positive value. A positive cap applies C*tanh(x/C).
 * With KEEP, set multiplier >= 1 for inverted dropout, otherwise zero.
 * Block CSR and rotary tables are optional. Leave all corresponding
 * shape fields zero when omitted. Unselected flags and reserved fields
 * must be zero. */
typedef struct aigpu_attn_shape {
  uint32_t batches;
  uint32_t queries;
  uint32_t keys;
  uint32_t heads;
  uint32_t kv_heads;
  uint32_t width;
  uint32_t values;
  uint32_t order;
  uint32_t flags;
  uint32_t gradients;
  uint32_t partitions;
  uint32_t left;
  uint32_t right;
  uint32_t sinks;
  uint32_t bias_axes;
  uint32_t mask_axes;
  uint32_t keep_axes;
  uint32_t query_block;
  uint32_t key_block;
  uint32_t block_scope;
  uint32_t block_entries;
  uint32_t first_position;
  uint32_t positions;
  uint32_t first_feature;
  uint32_t rotary_features;
  uint32_t pairing;
  uint32_t reserved;
  float scale;
  float cap;
  float multiplier;
} aigpu_attn_shape;

/* Lengths occupy the leading positions within each fixed-size slot.
 * For suffix alignment set query_origin = keys - queries, key_origin=0
 * whenever keys >= queries. Empty slots are valid. */
typedef struct aigpu_attn_sequence {
  uint32_t queries;
  uint32_t keys;
  uint32_t query_origin;
  uint32_t key_origin;
} aigpu_attn_sequence;

/* Counts in elements, except fields ending in _bytes. Each derivative
 * matches its corresponding input shape. Logsumexp and entropy have
 * query_rows elements. Device bytes cover tensor arena, packed metadata,
 * tape and split workspace. */
typedef struct aigpu_attn_sizes {
  uint64_t query_rows;
  uint64_t kv_rows;
  uint64_t query_elements;
  uint64_t key_elements;
  uint64_t value_elements;
  uint64_t output_elements;
  uint64_t bias_elements;
  uint64_t mask_elements;
  uint64_t keep_elements;
  uint64_t rotary_elements;
  uint64_t offset_elements;
  uint64_t arena_bytes;
  uint64_t metadata_bytes;
  uint64_t tape_bytes;
  uint64_t split_bytes;
  uint64_t device_bytes;
} aigpu_attn_sizes;

/* Contiguous arrays. The number of query heads must be divisible by
 * kv_heads. Query heads within a group share one KV head. Supply null
 * for every omitted operand. All writable regions must be disjoint
 * from each other and all source arrays. */
typedef struct aigpu_attn_arrays {
  const float* query;
  const float* key;
  const float* value;
  const float* bias;
  const float* slopes;          /* [heads], adds slope * (key_pos - query_pos) */
  const float* head_scales;     /* [heads], positive multiplier of scale */
  const float* rotary;          /* [positions, rotary_features/2, 2] cosine then sine */
  const aigpu_attn_sequence* sequences;
  const uint8_t* mask;          /* 0 hidden, 1 visible */
  const uint8_t* keep;          /* 0 drop, 1 retain, applied after softmax */
  const uint32_t* offsets;      /* CSR row offsets starting at zero */
  const uint32_t* columns;      /* sorted, unique zero-based key blocks */
  const float* upstream;        /* required when gradients != 0 */
  const float* g_logsumexp;     /* optional derivative of returned logsumexp */
  const float* g_entropy;       /* optional derivative of returned entropy */
  float* output;
  float* logsumexp;
  float* entropy;
  float* d_query;
  float* d_key;
  float* d_value;
  float* d_bias;
  float* d_heads;               /* [heads, 2] head scale then slope */
  float* d_shared;              /* [2] scale then cap */
} aigpu_attn_arrays;

AIGPU_ATTN_API int32_t aigpu_attn_requirements(const aigpu_attn_shape* shape, aigpu_attn_sizes* sizes);

AIGPU_ATTN_API int32_t aigpu_attn_host(const aigpu_attn_shape* shape, const aigpu_attn_arrays* arrays,
                                       uint32_t workers);

AIGPU_ATTN_API int32_t aigpu_attn_run(void* handle, const aigpu_attn_shape* shape,
                                      const aigpu_attn_arrays* arrays);

#undef AIGPU_ATTN_API

#ifdef __cplusplus
}
#endif
#endif
