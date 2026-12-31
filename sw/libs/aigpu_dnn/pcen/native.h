// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_PCEN_H
#define AIGPU_DNN_PCEN_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_PCEN_API __attribute__((visibility("default")))
#else
#define AIGPU_PCEN_API
#endif

enum {
  AIGPU_PCEN_REFERENCE = 1,
  AIGPU_PCEN_INITIAL = 2,
  AIGPU_PCEN_LENGTHS = 4,
  AIGPU_PCEN_RESET = 8,
  AIGPU_PCEN_PRIME = 16,
  AIGPU_PCEN_TRACE = 32,
  AIGPU_PCEN_FINAL_SEED = 64
};

enum {
  AIGPU_PCEN_INPUT = 1,
  AIGPU_PCEN_REF = 2,
  AIGPU_PCEN_STATE = 4,
  AIGPU_PCEN_SMOOTHING = 8,
  AIGPU_PCEN_STRENGTH = 16,
  AIGPU_PCEN_BIAS = 32,
  AIGPU_PCEN_EXPONENT = 64,
  AIGPU_PCEN_EPSILON = 128
};

/* Streaming per-channel energy normalization.
 * At each step R is a channel-wise maximum within the inclusive
 * radius, clipped at both ends. The lower channel wins ties.
 * Use reference when supplied, otherwise the input E.
 *
 *   M = (1-smoothing)*M_previous + smoothing*R
 *   Y = (E*(epsilon+M)^(-strength) + bias)^exponent - bias^exponent
 *
 * At frame zero and each reset, start from the initial state or
 * zero. PRIME instead sets M directly to R on each such frame and
 * excludes INITIAL. An empty sequence preserves its initial state.
 * TRACE returns the successive M as diagnostic outputs.
 *
 * Supply all five parameter arrays. Set the corresponding parameter
 * bits in shared for scalar values shared by all channels. The other
 * parameters each contain channels elements. Require smoothing and
 * exponent in (0,1], strength in [0,1], positive bias and epsilon.
 * gradients selects a subset of the eight derivative bits. Require
 * stride in [1,frames] for a derivative call, zero otherwise. */
typedef struct aigpu_pcen_shape {
  uint32_t batches;
  uint32_t frames;
  uint32_t channels;
  uint32_t radius;
  uint32_t flags;
  uint32_t shared;
  uint32_t gradients;
  uint32_t stride;
} aigpu_pcen_shape;

typedef struct aigpu_pcen_sizes {
  uint64_t signal_elements;
  uint64_t state_elements;
  uint64_t parameter_elements;
  uint64_t output_elements;
  uint64_t checkpoint_rows;
  uint64_t checkpoint_bytes;
  uint64_t replay_bytes;
  uint64_t recurrence_bytes;
  uint64_t partial_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_pcen_sizes;

/* FP32 arrays are contiguous and finite. Input, reference and initial
 * are nonnegative. Signal shape [B,T,C]. State shape [B,C]. Optional
 * lengths select active prefixes, padding is ignored with zero outputs
 * and gradients. Reset is binary for each active frame. Upstream is
 * required exactly for derivative calls. FINAL_SEED optionally adds
 * a final_state cotangent. Unused pointers must be null. The outputs
 * must be disjoint from each other and all inputs, and publish together. */
typedef struct aigpu_pcen_arrays {
  const float* input;
  const float* reference;
  const float* initial;
  const float* smoothing;
  const float* strength;
  const float* bias;
  const float* exponent;
  const float* epsilon;
  const float* upstream;
  const float* final_upstream;
  const uint32_t* lengths;   /* [B], each <= T */
  const uint32_t* reset;     /* [B,T] */
  float* result;
  float* final_state;
  float* trace;
  float* d_input;
  float* d_reference;
  float* d_initial;
  float* d_smoothing;
  float* d_strength;
  float* d_bias;
  float* d_exponent;
  float* d_epsilon;
} aigpu_pcen_arrays;

AIGPU_PCEN_API int32_t aigpu_pcen_requirements(const aigpu_pcen_shape* shape,
                                              aigpu_pcen_sizes* sizes);

AIGPU_PCEN_API int32_t aigpu_pcen_host(const aigpu_pcen_shape* shape,
                                      const aigpu_pcen_arrays* arrays, uint32_t workers);

AIGPU_PCEN_API int32_t aigpu_pcen_run(void* handle, const aigpu_pcen_shape* shape,
                                     const aigpu_pcen_arrays* arrays);

#undef AIGPU_PCEN_API
#ifdef __cplusplus
}
#endif
#endif
