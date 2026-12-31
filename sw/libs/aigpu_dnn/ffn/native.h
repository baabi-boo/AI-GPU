// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_FFN_H
#define AIGPU_DNN_FFN_H

#include "../../aigpu_flash/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_FFN_API __attribute__((visibility("default")))
#else
#define AIGPU_FFN_API
#endif

/* Use 1u << index in the optional and gradients masks. T is rows,
 * D is input, H is hidden and O is output. X, GATE and DOWN are
 * required. UP selects a gated product. Leave unused pointers NULL. */
enum {
  AIGPU_FFN_X,          /* [T,D] */
  AIGPU_FFN_GATE,       /* [H,D] */
  AIGPU_FFN_UP,         /* [H,D] */
  AIGPU_FFN_DOWN,       /* [O,H] */
  AIGPU_FFN_GATE_BIAS,  /* [H] */
  AIGPU_FFN_UP_BIAS,    /* [H] */
  AIGPU_FFN_DOWN_BIAS,  /* [O] */
  AIGPU_FFN_GAIN,       /* [D] */
  AIGPU_FFN_OFFSET,     /* [D] */
  AIGPU_FFN_RESIDUAL,   /* [T,O] */
  AIGPU_FFN_CHANNEL,    /* [O] */
  AIGPU_FFN_COUNT
};

enum {
  AIGPU_FFN_IDENTITY,
  AIGPU_FFN_RELU,
  AIGPU_FFN_SILU,
  AIGPU_FFN_GELU,
  AIGPU_FFN_GELU_TANH,
  AIGPU_FFN_SIGMOID,
  AIGPU_FFN_SQUARED_RELU
};

enum {
  AIGPU_FFN_LINEAR,
  AIGPU_FFN_RMS,
  AIGPU_FFN_LAYER
};

enum {
  AIGPU_FFN_HIDDEN_KEEP = 1,
  AIGPU_FFN_OUTPUT_KEEP = 2,
  AIGPU_FFN_ENABLED = 4,
  AIGPU_FFN_UNIT_OFFSET = 8,
  AIGPU_FFN_CHECKPOINT = 16,
  AIGPU_FFN_GATE_MAX_ONLY = 32
};

/* Pre-normalize each input token, then apply gain and offset. The gate
 * and optional up projections take these features as input. Apply
 * optional symmetric clipping before activation and before up_shift.
 * GATE_MAX_ONLY replaces symmetric gate clipping by an upper bound.
 * SILU uses x * sigmoid(k*x) with k=silu_scale or 1 when zero.
 *
 * Hidden = activation(gate) * (up + up_shift) or activation(gate).
 * Apply hidden dropout, then the down projection including its bias.
 * Multiply by alpha and optional per-channel scales. Apply output
 * dropout, then add beta * residual when present. Disabled rows are
 * zero and contribute no derivatives. CHECKPOINT recomputes hidden
 * slopes in backward to save one hidden matrix. It requires at least
 * one derivative through a gate or up projection.
 *
 * Use positive epsilon for RMS/LAYER, nonzero alpha, nonzero beta only
 * with a residual, and multipliers >= 1 only with their keep masks.
 * UNIT_OFFSET adds one to the supplied gain. Unused fields are zero. */
typedef struct aigpu_ffn_shape {
  uint32_t rows;
  uint32_t input;
  uint32_t hidden;
  uint32_t output;
  uint32_t optional;
  uint32_t gradients;
  uint32_t activation;
  uint32_t normalization;
  uint32_t controls;
  uint32_t reserved;
  float epsilon;
  float alpha;
  float beta;
  float silu_scale;
  float gate_limit;
  float up_limit;
  float up_shift;
  float hidden_multiplier;
  float output_multiplier;
  uint32_t reserved_tail;
} aigpu_ffn_shape;

typedef struct aigpu_ffn_sizes {
  uint64_t elements[AIGPU_FFN_COUNT];
  uint64_t result_elements;
  uint64_t hidden_elements;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_ffn_sizes;

/* Contiguous row-major arrays. All sources can share storage.
 * Gradients match their selected operands. Supply upstream exactly
 * for nonempty gradients. Results and gradients must be disjoint from
 * each other and all inputs. They publish together on success. */
typedef struct aigpu_ffn_arrays {
  const float* inputs[AIGPU_FFN_COUNT];
  const float* upstream;           /* [T,O] */
  const uint8_t* hidden_keep;      /* [T,H], zero or one */
  const uint8_t* output_keep;      /* [T,O], zero or one */
  const uint8_t* enabled;          /* [T], zero or one */
  float* result;                   /* [T,O] */
  float* derivatives[AIGPU_FFN_COUNT];
} aigpu_ffn_arrays;

AIGPU_FFN_API int32_t aigpu_ffn_requirements(const aigpu_ffn_shape* shape, aigpu_ffn_sizes* sizes);

AIGPU_FFN_API int32_t aigpu_ffn_host(const aigpu_ffn_shape* shape, const aigpu_ffn_arrays* arrays,
                                     uint32_t workers);

AIGPU_FFN_API int32_t aigpu_ffn_run(void* handle, const aigpu_ffn_shape* shape,
                                    const aigpu_ffn_arrays* arrays);

#undef AIGPU_FFN_API

#ifdef __cplusplus
}
#endif
#endif
