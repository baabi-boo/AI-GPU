// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_RECURRENT_H
#define AIGPU_DNN_RECURRENT_H

#include "../../aigpu_flash/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_RECURRENT_API __attribute__((visibility("default")))
#else
#define AIGPU_RECURRENT_API
#endif

/* One layer with B sequences of T tokens, I input columns and H
 * units per direction. D=2 for bidirectional and D=1 otherwise.
 * P is projection when nonzero and H otherwise. Each LSTM state
 * holds S=P+H values, hidden first, then cell. Others use S=P.
 * Gate planes are contiguous, following the orders below. */
enum {
  AIGPU_RECURRENT_TANH,          /* G=1 */
  AIGPU_RECURRENT_RELU,          /* G=1 */
  AIGPU_RECURRENT_GRU_AFTER,     /* G=3 reset, update, candidate */
  AIGPU_RECURRENT_GRU_BEFORE,    /* G=3 reset, update, candidate */
  AIGPU_RECURRENT_LSTM,          /* G=4 input, forget, candidate, output */
  AIGPU_RECURRENT_COUPLED        /* G=3 forget, candidate, output */
};

enum {
  AIGPU_RECURRENT_FORWARD,
  AIGPU_RECURRENT_REVERSE,
  AIGPU_RECURRENT_BOTH           /* forward then reverse */
};

/* X, WI and WH are required. Other operands and derivatives use
 * one bit each at 1u << index. BI and BH are independent biases.
 * PEEPHOLE stores the LSTM gates in order, skipping the candidate.
 * X_SCALE and H_SCALE are per-sequence factors on the respective
 * linear map inputs. They can implement locked dropout. They do
 * not apply to the direct GRU carry or the LSTM cell. */
enum {
  AIGPU_RECURRENT_X,            /* [B,T,I] */
  AIGPU_RECURRENT_WI,           /* [D,G,H,I] */
  AIGPU_RECURRENT_WH,           /* [D,G,H,P] */
  AIGPU_RECURRENT_BI,           /* [D,G,H] */
  AIGPU_RECURRENT_BH,           /* [D,G,H] */
  AIGPU_RECURRENT_INITIAL,      /* [D,B,S] */
  AIGPU_RECURRENT_PEEPHOLE,     /* [D,G-1,H], LSTM only */
  AIGPU_RECURRENT_WP,           /* [D,P,H] */
  AIGPU_RECURRENT_BP,           /* [D,P] */
  AIGPU_RECURRENT_X_SCALE,      /* [D,B,I] */
  AIGPU_RECURRENT_H_SCALE,      /* [D,B,P] */
  AIGPU_RECURRENT_COUNT
};

enum {
  AIGPU_RECURRENT_ENABLED = 1,
  AIGPU_RECURRENT_RESET = 2,
  AIGPU_RECURRENT_FINAL = 4,
  AIGPU_RECURRENT_FINAL_UPSTREAM = 8,
  AIGPU_RECURRENT_RECOMPUTE = 16
};

/* The GRU update gate weights the previous hidden state. AFTER
 * multiplies the candidate recurrent affine by reset. BEFORE
 * multiplies the hidden vector by reset before that affine.
 *
 * Set projection in [1,H] only for an LSTM with WP. Leave it zero
 * for a direct hidden output. Optional positive clip magnitudes
 * apply symmetrically to the new cell before the output gate and
 * to the projected hidden output, respectively. At either bound
 * the derivative is zero. Both LSTM variants add forget_bias to
 * the forget preactivation. COUPLED uses input = 1 - forget.
 * Set unused controls and scalar fields to zero.
 *
 * Each direction traverses its own tokens in order. Disabled slots
 * emit zero, retain state and ignore reset. An enabled reset clears
 * both hidden and cell before reading that token. All token arrays
 * use chronological indices, independent of traversal direction.
 * FINAL_UPSTREAM requires FINAL and a nonempty derivative set.
 * RECOMPUTE regenerates gate activations during backpropagation. */
typedef struct aigpu_recurrent_shape {
  uint32_t batches;
  uint32_t tokens;
  uint32_t input;
  uint32_t hidden;
  uint32_t projection;
  uint32_t cell;
  uint32_t direction;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
  float forget_bias;
  float cell_clip;
  float projection_clip;
} aigpu_recurrent_shape;

typedef struct aigpu_recurrent_sizes {
  uint64_t elements[AIGPU_RECURRENT_COUNT];
  uint64_t result_elements;
  uint64_t final_elements;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_recurrent_sizes;

/* Contiguous finite FP32. Set unused pointers to NULL and supply
 * upstream exactly when gradients are selected. Inputs may share
 * storage. All results and derivatives must be mutually disjoint
 * and disjoint from all inputs. Publication is transactional. */
typedef struct aigpu_recurrent_arrays {
  const float* inputs[AIGPU_RECURRENT_COUNT];
  const float* upstream;         /* [B,T,D,P] */
  const float* final_upstream;   /* [D,B,S] */
  const uint8_t* enabled;        /* [B,T], zero or one */
  const uint8_t* reset;          /* [D,B,T], zero or one */
  float* result;                 /* [B,T,D,P] */
  float* final_state;            /* [D,B,S] */
  float* derivatives[AIGPU_RECURRENT_COUNT];
} aigpu_recurrent_arrays;

AIGPU_RECURRENT_API int32_t aigpu_recurrent_requirements(const aigpu_recurrent_shape* shape,
                                                        aigpu_recurrent_sizes* sizes);

AIGPU_RECURRENT_API int32_t aigpu_recurrent_host(const aigpu_recurrent_shape* shape,
                                                const aigpu_recurrent_arrays* arrays,
                                                uint32_t workers);

AIGPU_RECURRENT_API int32_t aigpu_recurrent_run(void* handle, const aigpu_recurrent_shape* shape,
                                               const aigpu_recurrent_arrays* arrays);

#undef AIGPU_RECURRENT_API

#ifdef __cplusplus
}
#endif
#endif
