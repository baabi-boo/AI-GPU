// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_EMBEDDING_H
#define AIGPU_EMBEDDING_H

#include "../../aigpu_quant/delayed/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_EMB_API __attribute__((visibility("default")))
#else
#define AIGPU_EMB_API
#endif

enum {
  AIGPU_EMB_LOOKUP,
  AIGPU_EMB_SUM,
  AIGPU_EMB_MEAN,
  AIGPU_EMB_MAX
};

enum {
  AIGPU_EMB_PADDING = 1,
  AIGPU_EMB_WEIGHTED = 2,
  AIGPU_EMB_FREQUENCY = 4,
  AIGPU_EMB_TABLE_GRAD = 8,
  AIGPU_EMB_SAMPLE_GRAD = 16,
  AIGPU_EMB_SPARSE = 32,
  AIGPU_EMB_RENORM = 64,
  AIGPU_EMB_PACKED = 128,
  AIGPU_EMB_COLUMNS = 256,
  AIGPU_EMB_SOURCE = 512
};

/* Table [rows,width] in contiguous FP32 or a delayed encoder format
 * with its used_scale multiplier. COLUMNS selects the column payload.
 * LOOKUP requires bags=0. For the other modes supply bags>0 and the
 * complete offsets vector of length bags+1, from zero to tokens.
 * Empty bags produce zeros. LOOKUP reads the stored padding row.
 * Bag modes ignore padding. Padding never receives a table gradient.
 *
 * WEIGHTED accepts one FP32 sample weight per token in SUM mode.
 * FREQUENCY divides each table derivative by the total occurrences
 * of that row in this request. SPARSE requests compact table gradients.
 * SOURCE returns the first winning token position per MAX output.
 *
 * RENORM clips only referenced rows, including any padding row.
 * Set max_norm>0, order>=1 or positive infinity, and epsilon>=0.
 * Above max_norm apply max_norm/(norm+epsilon) before lookup. Return
 * the replacement rows separately. Derivatives are with respect to
 * the resulting FP32 rows. Unused scalar fields must be zero. */
typedef struct aigpu_emb_shape {
  uint32_t rows;
  uint32_t width;
  uint32_t tokens;
  uint32_t bags;
  uint32_t mode;
  uint32_t flags;
  uint32_t padding;
  uint32_t format;
  float multiplier;
  float max_norm;
  float order;
  float epsilon;
} aigpu_emb_shape;

/* Table and scale lengths are bytes. Other array lengths count
 * elements. The output and upstream shape is [tokens,width] for
 * LOOKUP, [bags,width] otherwise. Compact outputs reserve capacity
 * for min(rows,tokens) distinct indices. */
typedef struct aigpu_emb_sizes {
  uint64_t table_bytes;
  uint64_t scale_bytes;
  uint64_t output;
  uint64_t d_table;
  uint64_t d_samples;
  uint64_t row_ids;
  uint64_t updated;
  uint64_t source;
  uint64_t workspace_bytes;
  uint64_t device_bytes;
  uint64_t staging_bytes;
  uint64_t planning_bytes;
} aigpu_emb_sizes;

/* Active counts nonpadding tokens. Unique counts distinct active
 * row IDs. Touched also includes a referenced padding row. Peak_norm
 * and clipped are zero unless RENORM was requested. */
typedef struct aigpu_emb_summary {
  uint32_t active;
  uint32_t unique;
  uint32_t touched;
  uint32_t empty_bags;
  uint32_t clipped;
  uint32_t reserved;
  double peak_norm;
} aigpu_emb_summary;

/* All arrays are contiguous. Supply upstream for any derivatives.
 * Dense d_table is [rows,width]. SPARSE d_table uses the first
 * unique entries of row_ids, sorted ascending. RENORM updated uses
 * the first touched entries of row_ids, with padding appended last
 * if present. Both use FP32 rows. Unused compact rows are zero.
 * Unused row IDs and empty MAX source entries equal UINT32_MAX.
 * The summary is mandatory. Omitted and zero-length pointers must
 * be NULL. Writes must be disjoint from all other arrays.
 * No outputs change on failure. */
typedef struct aigpu_emb_arrays {
  const void* table;
  const uint8_t* scales;
  const uint32_t* indices;
  const uint32_t* offsets;
  const float* samples;
  const float* upstream;
  float* output;
  float* d_table;
  float* d_samples;
  uint32_t* row_ids;
  float* updated;
  uint32_t* source;
  aigpu_emb_summary* summary;
} aigpu_emb_arrays;

AIGPU_EMB_API int32_t aigpu_emb_requirements(const aigpu_emb_shape* shape, aigpu_emb_sizes* sizes);

AIGPU_EMB_API int32_t aigpu_emb_host(const aigpu_emb_shape* shape, const aigpu_emb_arrays* arrays,
                                     uint32_t workers);

AIGPU_EMB_API int32_t aigpu_emb_run(void* handle, const aigpu_emb_shape* shape,
                                    const aigpu_emb_arrays* arrays);

#undef AIGPU_EMB_API

#ifdef __cplusplus
}
#endif
#endif
