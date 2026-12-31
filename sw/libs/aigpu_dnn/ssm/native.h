// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_SSM_H
#define AIGPU_DNN_SSM_H

#include "../../aigpu_flash/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_SSM_API __attribute__((visibility("default")))
#else
#define AIGPU_SSM_API
#endif

/* Independent diagonal state-space recurrences. D channels split into
 * H equal contiguous heads, H heads into G equal contiguous groups.
 * T tokens per sequence, N states per channel. Use 1u << index for
 * optional and gradients. X through C are always present. */
enum {
  AIGPU_SSM_X,        /* [B,T,D] */
  AIGPU_SSM_DELTA,    /* [B,T,H] */
  AIGPU_SSM_A,        /* [H,N], or [H] with SCALAR_A */
  AIGPU_SSM_B,        /* [B,T,G,N], or [D,N] with FIXED_B */
  AIGPU_SSM_C,        /* [B,T,G,N], or [D,N] with FIXED_C */
  AIGPU_SSM_SKIP,     /* [D], or [H] with HEAD_SKIP */
  AIGPU_SSM_BIAS,     /* [H], added to DELTA before softplus */
  AIGPU_SSM_GATE,     /* [B,T,D] */
  AIGPU_SSM_INITIAL,  /* [B,D,N] */
  AIGPU_SSM_COUNT
};

enum {
  AIGPU_SSM_LOG_A = 1,
  AIGPU_SSM_SCALAR_A = 2,
  AIGPU_SSM_FIXED_B = 4,
  AIGPU_SSM_FIXED_C = 8,
  AIGPU_SSM_HEAD_SKIP = 16,
  AIGPU_SSM_SOFTPLUS = 32,
  AIGPU_SSM_EXACT_HOLD = 64,
  AIGPU_SSM_ENABLED = 128,
  AIGPU_SSM_RESET = 256,
  AIGPU_SSM_FINAL = 512,
  AIGPU_SSM_FINAL_UPSTREAM = 1024
};

/* At each enabled step, reset the prior state to zero if requested.
 * a = -exp(A) for LOG_A, else A. Require finite a <= 0.
 * dt = DELTA + optional BIAS, optionally transformed by softplus.
 * Positive minimum and maximum clamp dt, with unit slope at equality.
 * Zero means no bound. Require dt >= 0 after these transformations.
 * state = exp(dt*a)*prior + scale*B*X
 * scale = dt, or expm1(dt*a)/a with EXACT_HOLD (dt when a == 0).
 * result = (sum(C*state) + optional SKIP*X) * optional SiLU(GATE).
 *
 * Disabled steps retain state, ignore resets and emit zero. A positive
 * checkpoint interval (2 <= checkpoint < tokens) replays state blocks
 * for A, DELTA or BIAS gradients. Leave checkpoint zero otherwise.
 * FINAL_UPSTREAM requires FINAL and a nonempty gradients mask. */
typedef struct aigpu_ssm_shape {
  uint32_t batches;
  uint32_t tokens;
  uint32_t channels;
  uint32_t states;
  uint32_t heads;
  uint32_t groups;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
  uint32_t checkpoint;
  float minimum;
  float maximum;
} aigpu_ssm_shape;

typedef struct aigpu_ssm_sizes {
  uint64_t elements[AIGPU_SSM_COUNT];
  uint64_t result_elements;
  uint64_t final_elements;   /* zero without FINAL */
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_ssm_sizes;

/* Row-major FP32. Supply upstream exactly when gradients are requested.
 * Derivatives match their corresponding operands. All outputs must be
 * disjoint from sources and one another. Use NULL for absent pointers.
 * Results and gradients publish together on success. */
typedef struct aigpu_ssm_arrays {
  const float* inputs[AIGPU_SSM_COUNT];
  const float* upstream;        /* [B,T,D] */
  const float* final_upstream;  /* [B,D,N] */
  const uint8_t* enabled;       /* [B,T], zero or one */
  const uint8_t* reset;         /* [B,T], zero or one */
  float* result;                /* [B,T,D] */
  float* final_state;           /* [B,D,N] */
  float* derivatives[AIGPU_SSM_COUNT];
} aigpu_ssm_arrays;

AIGPU_SSM_API int32_t aigpu_ssm_requirements(const aigpu_ssm_shape* shape, aigpu_ssm_sizes* sizes);

AIGPU_SSM_API int32_t aigpu_ssm_host(const aigpu_ssm_shape* shape, const aigpu_ssm_arrays* arrays,
                                     uint32_t workers);

AIGPU_SSM_API int32_t aigpu_ssm_run(void* handle, const aigpu_ssm_shape* shape,
                                    const aigpu_ssm_arrays* arrays);

#undef AIGPU_SSM_API

#ifdef __cplusplus
}
#endif
#endif
