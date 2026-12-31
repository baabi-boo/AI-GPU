// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_FLASH_NATIVE_H
#define AIGPU_FLASH_NATIVE_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_FLASH_API __attribute__((visibility("default")))
#else
#define AIGPU_FLASH_API
#endif

enum aigpu_flash_status {
  AIGPU_FLASH_OK = 0,
  AIGPU_FLASH_INVALID = 1,
  AIGPU_FLASH_NO_SPACE = 2,
  AIGPU_FLASH_UNSUPPORTED = 3,
  AIGPU_FLASH_BUSY = 4,
  AIGPU_FLASH_RUNTIME = 5,
  AIGPU_FLASH_NUMERIC = 6,
  AIGPU_FLASH_INTERNAL = 7
};

/* All counts are in elements. One batch, causal query origins keys-queries.
 * Zero window means the entire past. A positive window includes the query
 * itself. Set all paging fields to zero and pages to NULL for dense K/V.
 * A scale must be positive. A cap of zero disables soft-capping. */
typedef struct aigpu_flash_shape {
  uint32_t queries;
  uint32_t keys;
  uint32_t heads;
  uint32_t kv_heads;
  uint32_t width;
  uint32_t values;
  uint32_t window;
  uint32_t page_size;
  uint32_t page_count;
  uint32_t first_offset;
  uint32_t partitions;
  float scale;
  float cap;
} aigpu_flash_shape;

/* Device allocations for one run, excluding the module, queue and
 * persistent per-worker reports. Host buffer lengths are element counts. */
typedef struct aigpu_flash_sizes {
  uint64_t q_elements;
  uint64_t k_elements;
  uint64_t v_elements;
  uint64_t y_elements;
  uint64_t page_ids;
  uint64_t arena_bytes;
  uint64_t metadata_bytes;
  uint64_t workspace_bytes;
  uint64_t device_bytes;
} aigpu_flash_sizes;

/* Validation and size computation only. No device is opened. */
AIGPU_FLASH_API int32_t aigpu_flash_requirements(const aigpu_flash_shape* shape,
                                                aigpu_flash_sizes* sizes);

/* One live session at a time. Load a trusted module built for this ABI.
 * A successful open owns the device, queue, module and reusable launch
 * state until close. A closed handle must never be reused. */
AIGPU_FLASH_API int32_t aigpu_flash_open(const char* module_path, uint32_t max_blocks,
                                        void** handle);

AIGPU_FLASH_API int32_t aigpu_flash_close(void* handle);

/* Contiguous row-major tensors in these orders
 * q[queries, heads, width], y[queries, heads, values]
 * dense k[keys, kv_heads, width], v[keys, kv_heads, values]
 * paged k[page_count, page_size, kv_heads, width] and v likewise.
 * Key i lives in pages[(first_offset + i) / page_size] at token
 * (first_offset + i) % page_size. Physical storage must be entirely
 * initialized with finite FP32. Input arrays may alias one another.
 * Keep y disjoint. Failure leaves the caller's y unchanged. */
AIGPU_FLASH_API int32_t aigpu_flash_run(void* handle, const aigpu_flash_shape* shape,
                                       const float* q, const float* k, const float* v,
                                       const uint32_t* pages, float* y);

/* A thread-local message valid until the next call on this thread. */
AIGPU_FLASH_API const char* aigpu_flash_error(void);

#undef AIGPU_FLASH_API

#ifdef __cplusplus
}
#endif
#endif
