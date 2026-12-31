// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_MATRIX_OPERATORS_H
#define AIGPU_MATRIX_OPERATORS_H

#include "../../aigpu_flash/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_OP_API __attribute__((visibility("default")))
#else
#define AIGPU_OP_API
#endif

enum {
  AIGPU_OP_LINEAR,
  AIGPU_OP_POINTWISE,
  AIGPU_OP_LAYER_NORM,
  AIGPU_OP_RMS_NORM,
  AIGPU_OP_SOFTMAX,
  AIGPU_OP_LOG_SOFTMAX
};

enum {
  AIGPU_ACT_IDENTITY,
  AIGPU_ACT_RELU,
  AIGPU_ACT_CLAMP,
  AIGPU_ACT_LEAKY_RELU,
  AIGPU_ACT_ELU,
  AIGPU_ACT_SIGMOID,
  AIGPU_ACT_TANH,
  AIGPU_ACT_SOFTPLUS,
  AIGPU_ACT_SILU,
  AIGPU_ACT_GELU,
  AIGPU_ACT_GELU_TANH,
  AIGPU_ACT_HARD_SWISH,
  AIGPU_ACT_MISH,
  AIGPU_ACT_SQUARED_RELU
};

enum {
  AIGPU_DOT_FMA,
  AIGPU_DOT_COMPENSATED,
  AIGPU_DOT_FP64
};

/* Operand indices. Use 1u << index in the optional or gradients mask.
 * Every derivative has the same shape as its corresponding input.
 * M=rows, N=cols, K=depth, R=rank. All external arrays use row-major FP32. */
enum {
  AIGPU_ARG_X,          /* [M,K] for linear and [M,N] otherwise */
  AIGPU_ARG_WEIGHT,     /* [N,K] */
  AIGPU_ARG_GAIN,       /* [N] */
  AIGPU_ARG_BIAS,       /* [N] */
  AIGPU_ARG_GATE,       /* [M,N] */
  AIGPU_ARG_RESIDUAL,   /* [M,N] */
  AIGPU_ARG_DOWN,       /* [R,K] */
  AIGPU_ARG_UP,         /* [N,R] */
  AIGPU_ARG_ROW_GAIN,   /* [M] */
  AIGPU_ARG_ROW_BIAS,   /* [M] */
  AIGPU_ARG_SCORE_BIAS, /* [M,N] */
  AIGPU_ARG_COUNT
};

/* All unused settings are zero. X is always present. Linear requires
 * weight and positive depth. Positive rank also requires down, up and a
 * nonzero adapter multiplier. Set optional bits for other operands only.
 *
 * Linear forms P = X weight^T + adapter (X down^T) up^T. Pointwise takes
 * P = X. Both apply alpha * P, row affine, column affine, beta * residual
 * addition, activation and multiplication by gate in that order. The
 * first and second parameters specify the clamp interval. Leaky ReLU
 * and ELU take their negative slope from first.
 *
 * Layer and RMS norm split the columns into groups, favoring earlier
 * groups for any remainder. They normalize alpha * X + beta * residual
 * using positive epsilon, then apply gain, bias and gate. unit_offset=1
 * replaces gain by 1+gain. Use groups=1 for an entire row.
 *
 * Softmax and log-softmax use positive alpha as the logit multiplier,
 * optional column bias and optional element-wise score bias. Positive
 * cap applies cap * tanh(score / cap) before normalizing each row.
 *
 * Set gradients to zero for forward only. For a pullback select the
 * desired operand bits, supply upstream and receive both the result and
 * the selected derivatives. A nonzero beta requires a residual and vice
 * versa. Use alpha=1 for an unscaled input. */
typedef struct aigpu_op_shape {
  uint32_t operation;
  uint32_t rows;
  uint32_t cols;
  uint32_t depth;
  uint32_t rank;
  uint32_t groups;
  uint32_t optional;
  uint32_t gradients;
  uint32_t activation;
  uint32_t arithmetic;
  uint32_t unit_offset;
  uint32_t reserved;
  float alpha;
  float beta;
  float adapter;
  float first;
  float second;
  float epsilon;
  float cap;
  uint32_t reserved_tail;
} aigpu_op_shape;

/* The device total includes alignment gaps, the FP32 temporary arena
 * and saved normalization records. It excludes session-owned resources. */
typedef struct aigpu_op_sizes {
  uint64_t elements[AIGPU_ARG_COUNT];
  uint64_t result_elements;
  uint64_t external_bytes;
  uint64_t temporary_bytes;
  uint64_t record_bytes;
  uint64_t device_bytes;
} aigpu_op_sizes;

/* Set all unused pointers to NULL. Reads may overlap. Each write must
 * be disjoint from all other writes and all reads. Upstream and result
 * are [M,N]. No outputs are changed on failure. */
typedef struct aigpu_op_arrays {
  const float* inputs[AIGPU_ARG_COUNT];
  const float* upstream;
  float* result;
  float* derivatives[AIGPU_ARG_COUNT];
} aigpu_op_arrays;

AIGPU_OP_API int32_t aigpu_op_requirements(const aigpu_op_shape* shape, aigpu_op_sizes* sizes);

AIGPU_OP_API int32_t aigpu_op_host(const aigpu_op_shape* shape, const aigpu_op_arrays* arrays,
                                   uint32_t workers);

/* Borrow the same live handle returned by aigpu_flash_open with a
 * combined operator module. Calls share status and diagnostic strings. */
AIGPU_OP_API int32_t aigpu_op_run(void* handle, const aigpu_op_shape* shape,
                                  const aigpu_op_arrays* arrays);

#undef AIGPU_OP_API

#ifdef __cplusplus
}
#endif
#endif
