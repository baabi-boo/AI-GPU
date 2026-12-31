// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_FROZEN_WEIGHTS_H
#define AIGPU_FROZEN_WEIGHTS_H

#include "../../aigpu_flash/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_WEIGHT_API __attribute__((visibility("default")))
#else
#define AIGPU_WEIGHT_API
#endif

enum {
  AIGPU_WEIGHT_SIGNED,  /* offset binary, implicit midpoint */
  AIGPU_WEIGHT_AFFINE,  /* unsigned codes minus stored zero point */
  AIGPU_WEIGHT_NF4,     /* normalized 4-bit codebook */
  AIGPU_WEIGHT_E2M1     /* normalized binary FP4 */
};

enum {
  AIGPU_WEIGHT_ORDER = 1
};

/* Weight matrix [rows, cols] split into contiguous column groups
 * after the optional permutation. Group size is in [1, cols].
 * Integer modes accept 2 through 8 bits. Floating modes need 4 bits.
 * Outliers is the maximum number of exact overrides per record,
 * from zero to min(32, group). ORDER stores both permutation maps. */
typedef struct aigpu_weight_shape {
  uint32_t rows;
  uint32_t cols;
  uint32_t group;
  uint32_t bits;
  uint32_t encoding;
  uint32_t outliers;
  uint32_t flags;
  uint32_t reserved;
} aigpu_weight_shape;

/* All multibyte fields in the image are little endian. The 64-byte
 * header is followed by optional [cols] uint32 maps, then one
 * record per (output row, column group), in row-major order.
 * Each record contains scale:f32, zero:u32, packed codes, zero fill
 * through the next 4-byte boundary, then outliers pairs of
 * (local_column:u32, value:f32). Codes use low bits first. */
typedef struct aigpu_weight_sizes {
  uint64_t groups;
  uint64_t image_bytes;
  uint64_t record_offset;
  uint64_t record_bytes;
  uint64_t code_bytes;
  uint64_t override_offset;
} aigpu_weight_sizes;

/* Optional importance[cols] supplies nonnegative squared-error weights.
 * Zero or one trial uses the full range. More trials (up to 128)
 * search a uniform grid of range fractions from one to minimum.
 * order[cols] maps packed columns to input columns when ORDER is set. */
typedef struct aigpu_weight_pack_args {
  const float* weight;
  const float* importance;
  const uint32_t* order;
  uint32_t trials;
  float minimum;
} aigpu_weight_pack_args;

typedef struct aigpu_weight_statistics {
  double squared_error;
  double weighted_error;
  double max_error;
  uint64_t zeros;
  uint64_t overrides;
  uint64_t clipped_groups;
} aigpu_weight_statistics;

enum {
  AIGPU_GPTQ_ADD_ONE = 1
};

/* GPTQ 32-bit packed tensors. Each word carries the next low bits,
 * including fields that cross word boundaries. qweight has shape
 * [ceil(cols*bits/32),rows], qzeros [groups,ceil(rows*bits/32)] and
 * scales [groups,rows]. ADD_ONE interprets stored zeros as zero-1.
 * Use AFFINE with no overrides. ORDER requires group_index[cols],
 * with the exact population of every group including the short tail. */
typedef struct aigpu_gptq_arrays {
  const uint32_t* qweight;
  const uint32_t* qzeros;
  const float* scales;
  const uint32_t* group_index;
  uint64_t weight_words;
  uint64_t zero_words;
  uint64_t scale_elements;
  uint64_t group_indices;
  uint32_t flags;
  uint32_t reserved;
} aigpu_gptq_arrays;

/* Host image utilities. Each output has exclusive storage and is
 * published only on success. Supply the exact image byte count.
 * Statistics may be NULL. describe validates all records and maps. */
AIGPU_WEIGHT_API int32_t aigpu_weight_requirements(const aigpu_weight_shape* shape,
                                                   aigpu_weight_sizes* sizes);

AIGPU_WEIGHT_API int32_t aigpu_weight_pack(const aigpu_weight_shape* shape,
                                          const aigpu_weight_pack_args* args,
                                          void* image, uint64_t bytes,
                                          aigpu_weight_statistics* statistics);

AIGPU_WEIGHT_API int32_t aigpu_weight_gptq(const aigpu_weight_shape* shape,
                                          const aigpu_gptq_arrays* arrays,
                                          void* image, uint64_t bytes);

AIGPU_WEIGHT_API int32_t aigpu_weight_describe(const void* image, uint64_t bytes,
                                              aigpu_weight_shape* shape,
                                              aigpu_weight_sizes* sizes);

AIGPU_WEIGHT_API int32_t aigpu_weight_unpack(const void* image, uint64_t bytes,
                                            float* weight, uint64_t elements);

/* Immutable weight copies. Tokens are process-local and nonzero.
 * A host token lives until explicit release. A native token belongs
 * to one live session and expires automatically on session close.
 * The original image may be freed after a successful load. */
AIGPU_WEIGHT_API int32_t aigpu_weight_load_host(const void* image, uint64_t bytes, uint64_t* token);

AIGPU_WEIGHT_API int32_t aigpu_weight_load_run(void* handle, const void* image,
                                              uint64_t bytes, uint64_t* token);

AIGPU_WEIGHT_API int32_t aigpu_weight_release_host(uint64_t token);

AIGPU_WEIGHT_API int32_t aigpu_weight_release_run(void* handle, uint64_t token);

typedef struct aigpu_weight_cache_info {
  uint64_t images;          /* currently live */
  uint64_t bytes;           /* currently retained */
  uint64_t successful_calls;
  uint64_t avoided_bytes;   /* reuse after an image's first successful projection */
} aigpu_weight_cache_info;

AIGPU_WEIGHT_API int32_t aigpu_weight_cache_host(aigpu_weight_cache_info* info);

AIGPU_WEIGHT_API int32_t aigpu_weight_cache_run(void* handle, aigpu_weight_cache_info* info);

enum {
  AIGPU_WEIGHT_X,         /* [tokens,cols] */
  AIGPU_WEIGHT_BIAS,      /* [rows] */
  AIGPU_WEIGHT_GATE,      /* [tokens,rows] */
  AIGPU_WEIGHT_RESIDUAL,  /* [tokens,rows] */
  AIGPU_WEIGHT_COUNT
};

enum {
  AIGPU_WEIGHT_IDENTITY,
  AIGPU_WEIGHT_RELU,
  AIGPU_WEIGHT_SILU,
  AIGPU_WEIGHT_GELU,
  AIGPU_WEIGHT_GELU_TANH,
  AIGPU_WEIGHT_SIGMOID,
  AIGPU_WEIGHT_SQUARED_RELU
};

enum {
  AIGPU_WEIGHT_F32,
  AIGPU_WEIGHT_F16,
  AIGPU_WEIGHT_BF16,
  AIGPU_WEIGHT_TF32
};

enum {
  AIGPU_WEIGHT_ENABLED = 1,
  AIGPU_WEIGHT_PRECAST = 2
};

/* result = activation(alpha * X @ weight.T + BIAS) * GATE + beta * RESIDUAL.
 * X is required. Use 1u << index for optional operands and gradients.
 * Inactive tokens contribute no output or gradients. Input and weight
 * arithmetic types round FP32 values to the named formats before use.
 * PRECAST caches the rounded input and requires a non-F32 input type.
 * Gradients are with respect to reconstructed operands. There is no
 * weight derivative. Use nonzero alpha, nonzero beta only with residual,
 * and 1..groups partitions of the inner dimension. */
typedef struct aigpu_weight_job {
  aigpu_weight_shape weight;
  uint32_t tokens;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
  uint32_t activation;
  uint32_t input_type;
  uint32_t weight_type;
  uint32_t partitions;
  float alpha;
  float beta;
} aigpu_weight_job;

typedef struct aigpu_weight_footprint {
  uint64_t elements[AIGPU_WEIGHT_COUNT];
  uint64_t result_elements;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;   /* per-call payload excluding resident image */
  uint64_t resident_bytes;
} aigpu_weight_footprint;

/* Contiguous row-major FP32. Provide upstream exactly when requesting
 * derivatives. Enabled uses one byte per token, zero or one. Use NULL
 * for absent pointers. All destinations are disjoint from every other
 * array and publish together on success. */
typedef struct aigpu_weight_arrays {
  const float* inputs[AIGPU_WEIGHT_COUNT];
  const float* upstream;
  const uint8_t* enabled;
  float* result;
  float* derivatives[AIGPU_WEIGHT_COUNT];
} aigpu_weight_arrays;

AIGPU_WEIGHT_API int32_t aigpu_weight_plan(const aigpu_weight_job* job,
                                          aigpu_weight_footprint* sizes);

AIGPU_WEIGHT_API int32_t aigpu_weight_host(uint64_t token, const aigpu_weight_job* job,
                                          const aigpu_weight_arrays* arrays, uint32_t workers);

AIGPU_WEIGHT_API int32_t aigpu_weight_run(void* handle, uint64_t token, const aigpu_weight_job* job,
                                         const aigpu_weight_arrays* arrays);

#undef AIGPU_WEIGHT_API

#ifdef __cplusplus
}
#endif
#endif
