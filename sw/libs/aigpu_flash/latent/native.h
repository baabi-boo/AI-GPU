// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_FLASH_LATENT_NATIVE_H
#define AIGPU_FLASH_LATENT_NATIVE_H

#include "../native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_MLA_API __attribute__((visibility("default")))
#else
#define AIGPU_MLA_API
#endif

/* A query has content + rotary features. The projection matrix is
 * grouped by kv_heads. The normalized latent vector and the rotary
 * key are each shared by all heads. Query and key rotary components
 * have already been rotated at their absolute positions. */
typedef struct aigpu_mla_shape {
  uint32_t queries;
  uint32_t keys;
  uint32_t heads;
  uint32_t kv_heads;
  uint32_t content;
  uint32_t rotary;
  uint32_t values;
  uint32_t rank;
  uint32_t window;
  uint32_t page_size;
  uint32_t page_count;
  uint32_t first_offset;
  uint32_t partitions;
  float scale;
  float cap;
} aigpu_mla_shape;

typedef struct aigpu_mla_sizes {
  uint64_t q_elements;
  uint64_t latent_elements;
  uint64_t pe_elements;
  uint64_t projection_elements;
  uint64_t y_elements;
  uint64_t page_ids;
  uint64_t arena_bytes;
  uint64_t metadata_bytes;
  uint64_t workspace_bytes;
  uint64_t device_bytes;
} aigpu_mla_sizes;

AIGPU_MLA_API int32_t aigpu_mla_requirements(const aigpu_mla_shape* shape, aigpu_mla_sizes* sizes);

/* Run through an aigpu_flash_open handle loaded with the MLA module.
 * Contiguous FP32 arrays in C order
 * q[queries, heads, content + rotary], y[queries, heads, values],
 * kv_b_proj[kv_heads, content + values, rank].
 * Dense cache arrays use latent[keys, rank], pe[keys, rotary].
 * Paged arrays use latent[page_count, page_size, rank] and
 * pe[page_count, page_size, rotary]. Both use the same uint32_t page
 * map. Window, causal alignment, partition count, buffer ownership
 * and error semantics match aigpu_flash_run. */
AIGPU_MLA_API int32_t aigpu_mla_run(void* handle, const aigpu_mla_shape* shape,
                                  const float* q, const float* latent, const float* pe,
                                  const float* kv_b_proj, const uint32_t* pages, float* y);

#undef AIGPU_MLA_API

#ifdef __cplusplus
}
#endif
#endif
