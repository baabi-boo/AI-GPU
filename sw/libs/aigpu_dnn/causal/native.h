// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_CAUSAL_H
#define AIGPU_DNN_CAUSAL_H

#include "../../aigpu_flash/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_CAUSAL_API __attribute__((visibility("default")))
#else
#define AIGPU_CAUSAL_API
#endif

/* Grouped one-dimensional causal convolution. B sequences of T tokens,
 * I input channels, O output channels, G contiguous groups. Each filter
 * has W taps in increasing time order. M = (W - 1) * dilation.
 * X and FILTER are required. Use 1u << index in optional and gradients. */
enum {
  AIGPU_CAUSAL_X,          /* [B,T,I] */
  AIGPU_CAUSAL_FILTER,     /* [O,I/G,W] */
  AIGPU_CAUSAL_BIAS,       /* [O] */
  AIGPU_CAUSAL_INITIAL,    /* [B,I,M], oldest to newest */
  AIGPU_CAUSAL_INPUT_GATE, /* [B,T,I] */
  AIGPU_CAUSAL_GATE,       /* [B,T,O] */
  AIGPU_CAUSAL_RESIDUAL,   /* [B,T,O] */
  AIGPU_CAUSAL_COUNT
};

enum {
  AIGPU_CAUSAL_IDENTITY,
  AIGPU_CAUSAL_RELU,
  AIGPU_CAUSAL_SILU,
  AIGPU_CAUSAL_GELU,
  AIGPU_CAUSAL_GELU_TANH,
  AIGPU_CAUSAL_SIGMOID,
  AIGPU_CAUSAL_SQUARED_RELU
};

enum {
  AIGPU_CAUSAL_ENABLED = 1,
  AIGPU_CAUSAL_RESET = 2,
  AIGPU_CAUSAL_FINAL = 4,
  AIGPU_CAUSAL_FINAL_UPSTREAM = 8,
  AIGPU_CAUSAL_RECOMPUTE = 16
};

/* For each enabled token, clear history if reset, then form
 * u = X * input_activation(INPUT_GATE), or X without INPUT_GATE.
 * Read the M previous u values and the current u in each channel,
 * sampled at the configured dilation. Compute the affine filter
 * response v including optional BIAS. The returned value is
 * activation(v) * gate_activation(GATE) + optional beta * RESIDUAL,
 * with a unit multiplier when GATE is absent. Append u to history.
 * Disabled tokens retain history, ignore reset and yield zero.
 *
 * Use G=I and O=I for depthwise convolution. W=1 has no initial or
 * final history. FINAL_UPSTREAM requires FINAL and nonempty gradients.
 * RECOMPUTE evaluates the input multiplier at each use to save its
 * full FP64 plane. It requires INPUT_GATE. Use nonzero beta only
 * with RESIDUAL and zero all other unused fields. */
typedef struct aigpu_causal_shape {
  uint32_t batches;
  uint32_t tokens;
  uint32_t input;
  uint32_t output;
  uint32_t groups;
  uint32_t width;
  uint32_t dilation;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
  uint32_t activation;
  uint32_t input_activation;
  uint32_t gate_activation;
  float beta;
} aigpu_causal_shape;

typedef struct aigpu_causal_sizes {
  uint64_t elements[AIGPU_CAUSAL_COUNT];
  uint64_t result_elements;
  uint64_t final_elements;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_causal_sizes;

/* Row-major FP32. Supply upstream exactly when gradients are requested.
 * Derivatives have the shapes of their corresponding inputs. Leave
 * unused pointers NULL. Each destination must be disjoint from every
 * other array. Results and derivatives publish together on success. */
typedef struct aigpu_causal_arrays {
  const float* inputs[AIGPU_CAUSAL_COUNT];
  const float* upstream;          /* [B,T,O] */
  const float* final_upstream;    /* [B,I,M] */
  const uint8_t* enabled;         /* [B,T], zero or one */
  const uint8_t* reset;           /* [B,T], zero or one */
  float* result;                  /* [B,T,O] */
  float* final_state;             /* [B,I,M] */
  float* derivatives[AIGPU_CAUSAL_COUNT];
} aigpu_causal_arrays;

AIGPU_CAUSAL_API int32_t aigpu_causal_requirements(const aigpu_causal_shape* shape,
                                                   aigpu_causal_sizes* sizes);

AIGPU_CAUSAL_API int32_t aigpu_causal_host(const aigpu_causal_shape* shape,
                                           const aigpu_causal_arrays* arrays, uint32_t workers);

AIGPU_CAUSAL_API int32_t aigpu_causal_run(void* handle, const aigpu_causal_shape* shape,
                                          const aigpu_causal_arrays* arrays);

#undef AIGPU_CAUSAL_API

#ifdef __cplusplus
}
#endif
#endif
