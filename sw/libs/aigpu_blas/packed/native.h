// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_PACKED_MATRIX_H
#define AIGPU_PACKED_MATRIX_H

#include "../operators/native.h"
#include "../../aigpu_quant/delayed/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_MM_API __attribute__((visibility("default")))
#else
#define AIGPU_MM_API
#endif

enum {
  AIGPU_MM_UPSTREAM = AIGPU_ARG_COUNT,
  AIGPU_MM_INPUTS
};

enum {
  AIGPU_MM_PACKED = 1,
  AIGPU_MM_COLUMNS = 2
};

/* Zero selects contiguous row-major FP32. PACKED selects a format
 * from aigpu_quant/delayed/native.h. Add COLUMNS to use its column
 * payload and corresponding block-scale plane. */
typedef struct aigpu_mm_type {
  uint32_t format;
  uint32_t flags;
} aigpu_mm_type;

/* Linear operators only. For each batch, multiply X[M,K] by the
 * transpose of weight[N,K], including any optional adapter and
 * epilogue. The optional and gradients masks follow aigpu_op_shape.
 * Set shared bits for operands broadcast across all batches. Inputs
 * use the operand indices plus UPSTREAM for the [M,N] adjoint.
 *
 * X, weight, gate, residual, down, up and upstream may each use a
 * different packed type. Biases and gains are always FP32. Empty
 * arguments require zero type records. The result and gradients
 * use contiguous row-major FP32. A shared operand receives the sum
 * of the gradient contributions from every batch. */
typedef struct aigpu_mm_shape {
  aigpu_op_shape op;
  uint32_t batches;
  uint32_t shared;
  aigpu_mm_type types[AIGPU_MM_INPUTS];
} aigpu_mm_shape;

/* Counts cover all batch slices. Each packed slice needs one tensor
 * multiplier in addition to the optional block-scale bytes. Results
 * and requested derivatives have the indicated FP32 element counts.
 * device_bytes includes all operands for a single batch, scratch
 * space and shared gradient accumulation. staging_bytes is the size
 * of the private FP32 output copies for all batches. */
typedef struct aigpu_mm_sizes {
  uint64_t data_bytes[AIGPU_MM_INPUTS];
  uint64_t scale_bytes[AIGPU_MM_INPUTS];
  uint64_t multipliers[AIGPU_MM_INPUTS];
  uint64_t derivatives[AIGPU_ARG_COUNT];
  uint64_t result;
  uint64_t scratch_bytes;
  uint64_t reduction_bytes;
  uint64_t device_bytes;
  uint64_t staging_bytes;
} aigpu_mm_sizes;

/* The leading dimension indexes batches, with no gaps. Use one
 * slice for a shared input. Use summary.used_scale for each packed
 * slice. Supply scales only for block formats. Use NULL for every
 * absent pointer. Reads may overlap. No write may overlap any read
 * or other write. A failed call leaves all outputs unchanged.
 * Gradients refer to the reconstructed FP32 operands. Quantization
 * and the choice of scales are outside this derivative. */
typedef struct aigpu_mm_arrays {
  const void* data[AIGPU_MM_INPUTS];
  const uint8_t* scales[AIGPU_MM_INPUTS];
  const float* multipliers[AIGPU_MM_INPUTS];
  float* derivatives[AIGPU_ARG_COUNT];
  float* result;
} aigpu_mm_arrays;

AIGPU_MM_API int32_t aigpu_mm_requirements(const aigpu_mm_shape* shape, aigpu_mm_sizes* sizes);

AIGPU_MM_API int32_t aigpu_mm_host(const aigpu_mm_shape* shape, const aigpu_mm_arrays* arrays,
                                   uint32_t workers);

AIGPU_MM_API int32_t aigpu_mm_run(void* handle, const aigpu_mm_shape* shape,
                                  const aigpu_mm_arrays* arrays);

#undef AIGPU_MM_API

#ifdef __cplusplus
}
#endif
#endif
