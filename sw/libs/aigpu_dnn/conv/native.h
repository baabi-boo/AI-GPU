// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_CONV_H
#define AIGPU_DNN_CONV_H

#include "../../aigpu_flash/native.h"
#include "../spatial/window.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_CONV_API __attribute__((visibility("default")))
#else
#define AIGPU_CONV_API
#endif

/* X and FILTER are required. Select optional operands and derivatives
 * with 1u << index. B batches, I input channels, O output channels,
 * G groups, S input spatial axes, R output axes and K kernel axes.
 * Both I and O must divide into G contiguous channel groups. */
enum {
  AIGPU_CONV_X,         /* [B,I,*S] or [B,*S,I] */
  AIGPU_CONV_FILTER,    /* [O,I/G,*K] or [I,O/G,*K] for TRANSPOSE */
  AIGPU_CONV_BIAS,      /* [O] */
  AIGPU_CONV_GAIN,      /* [O] */
  AIGPU_CONV_RESIDUAL,  /* [B,O,*R] or [B,*R,O] */
  AIGPU_CONV_COUNT
};

enum {
  AIGPU_CONV_IDENTITY,
  AIGPU_CONV_RELU,
  AIGPU_CONV_SILU,
  AIGPU_CONV_GELU,
  AIGPU_CONV_GELU_TANH,
  AIGPU_CONV_SIGMOID,
  AIGPU_CONV_SQUARED_RELU
};

enum {
  AIGPU_CONV_TRANSPOSE = 1,
  AIGPU_CONV_CHANNEL_LAST = 2,
  AIGPU_CONV_ENABLED = 4,
  AIGPU_CONV_INDEX = 8,
  AIGPU_CONV_LOWER = 16
};

/* Forward cross-correlation samples X at r*stride + k*dilation - before.
 * TRANSPOSE applies its adjoint, including the transpose of any border
 * extension. CHANNEL_LAST controls X, residual, result and upstream only.
 * INDEX precomputes the spatial index tables. Reverse traversal of
 * nonzero border modes always uses tables. LOWER materializes im2col
 * for direct cross-correlation and is unavailable for TRANSPOSE.
 *
 * Y = activation(alpha * convolution + bias) * gain + beta * residual.
 * Gain defaults to one, bias to zero. Alpha must be nonzero, beta
 * nonzero exactly with a residual. Disabled spatial outputs are zero. */
typedef struct aigpu_conv_shape {
  aigpu_spatial_window window;
  uint32_t batches;
  uint32_t input;
  uint32_t output;
  uint32_t groups;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
  uint32_t activation;
  float alpha;
  float beta;
} aigpu_conv_shape;

typedef struct aigpu_conv_sizes {
  uint32_t output[3];  /* spatial extents, unused entries zero */
  uint32_t indexed;    /* geometry tables allocated */
  uint64_t elements[AIGPU_CONV_COUNT];
  uint64_t result_elements;
  uint64_t index_bytes;
  uint64_t lowered_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_conv_sizes;

/* Contiguous row-major FP32 arrays. Upstream has result shape and is
 * required exactly with derivatives. The optional enabled array has
 * shape [B,*R] and uses one byte per spatial point, zero or one.
 * All destinations are disjoint and publish together on success.
 * Set every absent pointer to NULL. */
typedef struct aigpu_conv_arrays {
  const float* inputs[AIGPU_CONV_COUNT];
  const float* upstream;
  const uint8_t* enabled;
  float* result;
  float* derivatives[AIGPU_CONV_COUNT];
} aigpu_conv_arrays;

AIGPU_CONV_API int32_t aigpu_conv_requirements(const aigpu_conv_shape* shape, aigpu_conv_sizes* sizes);

AIGPU_CONV_API int32_t aigpu_conv_host(const aigpu_conv_shape* shape,
                                       const aigpu_conv_arrays* arrays, uint32_t workers);

AIGPU_CONV_API int32_t aigpu_conv_run(void* handle, const aigpu_conv_shape* shape,
                                      const aigpu_conv_arrays* arrays);

#undef AIGPU_CONV_API

#ifdef __cplusplus
}
#endif
#endif
