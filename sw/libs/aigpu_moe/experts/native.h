// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_MOE_EXPERTS_NATIVE_H
#define AIGPU_MOE_EXPERTS_NATIVE_H

#include "../../aigpu_flash/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_MOE_API __attribute__((visibility("default")))
#else
#define AIGPU_MOE_API
#endif

enum {
  AIGPU_MOE_SOFTMAX = 0,
  AIGPU_MOE_SIGMOID = 1
};

enum {
  AIGPU_MOE_GROUP_MAX = 0,
  AIGPU_MOE_CORRECTED_PAIR = 1
};

enum {
  AIGPU_MOE_RAW = 0,
  AIGPU_MOE_SELECTED = 1,
  AIGPU_MOE_ACCEPTED = 2
};

enum {
  AIGPU_MOE_TOKEN_FIRST = 0,
  AIGPU_MOE_PROBABILITY_FIRST = 1,
  AIGPU_MOE_CHOICE_FIRST = 2
};

enum {
  AIGPU_MOE_SILU = 0,
  AIGPU_MOE_GELU = 1,
  AIGPU_MOE_GELU_TANH = 2,
  AIGPU_MOE_RELU = 3
};

enum {
  AIGPU_MOE_BIASES = 1,
  AIGPU_MOE_RESIDUAL = 2,
  AIGPU_MOE_MASK = 4
};

/* Capacity zero admits all requests. Alignment, groups and selected_groups
 * are positive, with one as the ordinary default. The scale multiplies
 * mixing weights after normalization. Clip zero disables clipping.
 * Set the bias flag for all three projection bias matrices together. */
typedef struct aigpu_moe_shape {
  uint32_t tokens;
  uint32_t experts;
  uint32_t top;
  uint32_t input_width;
  uint32_t hidden_width;
  uint32_t output_width;
  uint32_t groups;
  uint32_t selected_groups;
  uint32_t capacity;
  uint32_t alignment;
  uint32_t scoring;
  uint32_t grouping;
  uint32_t normalize;
  uint32_t priority;
  uint32_t activation;
  uint32_t flags;
  float scale;
  float clip;
} aigpu_moe_shape;

typedef struct aigpu_moe_sizes {
  uint64_t input_elements;
  uint64_t logits_elements;
  uint64_t correction_elements;
  uint64_t gate_elements;
  uint64_t up_elements;
  uint64_t down_elements;
  uint64_t gate_bias_elements;
  uint64_t up_bias_elements;
  uint64_t down_bias_elements;
  uint64_t residual_elements;
  uint64_t enabled_bytes;
  uint64_t output_elements;
  uint64_t assignments;
  uint64_t packed_rows;
  uint64_t arena_bytes;
  uint64_t routing_bytes;
  uint64_t workspace_bytes;
  uint64_t device_bytes;
} aigpu_moe_sizes;

/* All matrices contiguous in C order. T=tokens, E=experts, K=top,
 * H=input_width, F=hidden_width, O=output_width. Optional inputs are
 * required exactly when their count from requirements is nonzero.
 * Correction is required for corrected pairs. Outputs must be disjoint
 * from one another and from every input. Only y is mandatory. */
typedef struct aigpu_moe_arrays {
  const float* input;       /* [T,H] */
  const float* logits;      /* [T,E] */
  const float* correction;  /* [E] */
  const float* gate;        /* [E,F,H] */
  const float* up;          /* [E,F,H] */
  const float* down;        /* [E,O,F] */
  const float* gate_bias;   /* [E,F] */
  const float* up_bias;     /* [E,F] */
  const float* down_bias;   /* [E,O] */
  const float* residual;    /* [T,O] */
  const uint8_t* enabled;   /* [T], one for active, zero for disabled */
  float* y;                 /* [T,O] */
  uint32_t* indices;        /* [T,K], UINT32_MAX for disabled tokens */
  float* weights;           /* [T,K], zero for disabled or dropped */
  uint32_t* counts;         /* [E], admitted rows per expert */
} aigpu_moe_arrays;

AIGPU_MOE_API int32_t aigpu_moe_requirements(const aigpu_moe_shape* shape, aigpu_moe_sizes* sizes);

/* Use the aigpu_flash_open handle and the combined RV64 module. The
 * calls share status codes and aigpu_flash_error diagnostics. */
AIGPU_MOE_API int32_t aigpu_moe_run(void* handle, const aigpu_moe_shape* shape,
                                    const aigpu_moe_arrays* arrays);

/* Explicit host execution. No device handle is used. */
AIGPU_MOE_API int32_t aigpu_moe_host(const aigpu_moe_shape* shape,
                                     const aigpu_moe_arrays* arrays, uint32_t workers);

#undef AIGPU_MOE_API

#ifdef __cplusplus
}
#endif
#endif
